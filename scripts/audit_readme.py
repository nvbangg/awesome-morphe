# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http import HTTPStatus
from urllib.parse import urldefrag, urlsplit

import httpx2
from markdown_it import MarkdownIt

from common.constants import (
    CONCURRENCY,
    DEAD_LINK_HTTP_CODES,
    GIT_HOSTS,
    PROJECTS_JSON_PATH,
    ROOT_DIR,
)
from common.files import load_model, save_json
from common.http import request
from common.log import append_step_summary, format_elapsed, format_summary, report_group
from common.models import PROJECTS
from common.repositories import build_repo_url, parse_repo_url
from common.repository_api import fetch_repositories

README_PATH = ROOT_DIR / "README.md"
IGNORED_COMMENT_PREFIX = "ignore:"
OTHER_ERROR_HTTP_CODES = (HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS)


class _ReadmeLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: dict[str, None] = {}
        self.comments: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        href = dict(attrs).get("href")
        if href:
            url, _ = urldefrag(href)
            parsed = urlsplit(url)
            if parsed.scheme in ("https", "http") and parsed.hostname:
                if parsed.path == "/":
                    url = parsed._replace(path="").geturl()
                self.links.setdefault(url, None)

    def handle_comment(self, data: str) -> None:
        self.comments.append(data)


def _read_links(markdown: str) -> tuple[list[str], list[str]]:
    renderer = MarkdownIt("commonmark")
    public = _ReadmeLinks()
    public.feed(renderer.render(markdown))
    hidden = _ReadmeLinks()
    for comment in public.comments:
        if comment.lstrip().lower().startswith(IGNORED_COMMENT_PREFIX):
            continue
        hidden.feed(renderer.render(comment))
    return list(public.links), [url for url in hidden.links if url not in public.links]


def _targets(urls: list[str], *, include_parent_repos: bool) -> tuple[dict[str, str], list[str]]:
    repos = {}
    links = []
    for url in urls:
        parsed = urlsplit(url)
        if parsed.query:
            links.append(url)
            continue
        source, repo = parse_repo_url(url)
        if source and repo and (repo_url := build_repo_url(source, repo)):
            is_root = (
                parsed.hostname == GIT_HOSTS[source]["host"]
                and parsed.path.strip("/").removesuffix(".git").lower() == repo.lower()
            )
            if is_root or include_parent_repos:
                repos.setdefault(repo_url.lower(), repo_url)
            if is_root:
                continue
        links.append(url)
    return repos, links


def _check_readme_link(url: str) -> dict:
    parsed = urlsplit(url)
    parts = parsed.path.strip("/").split("/", 3)
    if parsed.hostname == "github.com" and len(parts) == 4 and parts[2] == "blob":
        owner, repo, _, file_path = parts
        url = parsed._replace(netloc="raw.githubusercontent.com", path=f"/{owner}/{repo}/{file_path}").geturl()
    try:
        response = request(url)
        final_url = str(response.url).rstrip("/")
        original_url = str(httpx2.URL(url)).rstrip("/")
        if final_url != original_url:
            return {"is_redirect": True, "final_url": final_url}
        return {"is_active": True}
    except httpx2.HTTPStatusError as error:
        if error.response.status_code in DEAD_LINK_HTTP_CODES:
            return {"is_dead": True, "error": str(error)}
        return {"error": str(error), "status_code": error.response.status_code}
    except (httpx2.RequestError, httpx2.InvalidURL, ValueError) as error:
        return {"error": str(error)}


def run() -> None:
    started_at = time.perf_counter()
    print("[audit] Auditing README...")
    try:
        public_urls, hidden_urls = _read_links(README_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        append_step_summary(format_summary("📋 README Audit", "- Could not read README links", 1))
        print(f"[audit] Could not read README links: {error} | {format_elapsed(started_at)}")
        return

    projects = load_model(PROJECTS_JSON_PATH, PROJECTS)
    public_repos, link_urls = _targets(public_urls, include_parent_repos=True)
    hidden_repos, hidden_links = _targets(hidden_urls, include_parent_repos=False)
    public_url_keys = {url.lower().rstrip("/").removesuffix(".git") for url in public_urls}
    hidden_repos = {key: url for key, url in hidden_repos.items() if key not in public_url_keys}
    repo_urls = list(public_repos.values())
    if repo_urls != projects["readmeRepos"] or link_urls != projects["readmeLinks"]:
        projects["readmeRepos"] = repo_urls
        projects["readmeLinks"] = link_urls
        save_json(PROJECTS_JSON_PATH, projects)

    issues: list[str] = []
    other_errors: list[str] = []
    available: list[str] = []

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        repos = hidden_repos | public_repos
        repo_future = executor.submit(fetch_repositories, repos.values())
        link_futures = {url: executor.submit(_check_readme_link, url) for url in (*link_urls, *hidden_links)}

        repo_results = repo_future.result()
        for key, url in repos.items():
            details = repo_results[url].details
            if details.get("is_404"):
                unavailable = "404 Not Found"
            elif details.get("is_451"):
                unavailable = "451 Unavailable For Legal Reasons"
            elif details.get("is_archived"):
                unavailable = "Repository is archived"
            else:
                unavailable = None
            if unavailable:
                if key in public_repos:
                    issues.append(f"{url} | {unavailable}")
            elif details.get("error"):
                other_errors.append(f"{url} | {details['error']}")
            elif full_name := details.get("full_name"):
                source, original_repo = parse_repo_url(url)
                renamed = original_repo and full_name.lower() != original_repo.lower()
                line = f"{url} -> {build_repo_url(source, full_name)}" if renamed else url
                if renamed and key in public_repos:
                    issues.append(line)
                if key in hidden_repos:
                    available.append(line)

        hidden_link_set = set(hidden_links)
        for url, future in link_futures.items():
            status = future.result()
            hidden = url in hidden_link_set
            if status.get("is_redirect"):
                original = urlsplit(url)
                final = urlsplit(status["final_url"])
                is_login_redirect = (
                    original.hostname == final.hostname
                    and final.path.rstrip("/").endswith("/login")
                    and bool(final.query)
                )
                if not is_login_redirect:
                    (available if hidden else issues).append(f"{url} -> {status['final_url']}")
            elif status.get("status_code") in OTHER_ERROR_HTTP_CODES:
                other_errors.append(f"{url} | {status['error']}")
            elif status.get("is_dead") or status.get("error"):
                if not hidden:
                    issues.append(f"{url} | {status.get('error', 'Dead')}")
            elif hidden and status.get("is_active"):
                available.append(url)

    errors_summary = report_group("audit", "Errors", sorted(issues))
    other_summary = report_group("audit", "Other errors", sorted(other_errors), details=True)
    available_summary = report_group("audit", "Hidden links available for review", sorted(available), details=True)
    summary_body = "\n\n".join(filter(None, (errors_summary, other_summary, available_summary)))
    summary = format_summary("📋 README Audit", summary_body, len(issues))
    append_step_summary(summary)
    print(
        f"[audit] Done: {len(repos)} repos and {len(link_futures)} links checked, "
        f"{len(issues) + len(other_errors)} issues | {format_elapsed(started_at)}"
    )
