from html.parser import HTMLParser
from http import HTTPStatus
from urllib.parse import urldefrag, urlsplit

import httpx2
from markdown_it import MarkdownIt

from common.constants import (
    DEAD_LINK_HTTP_CODES,
    GIT_HOSTS,
    README_PATH,
)
from domain.repositories import build_repo_url, parse_repo_url
from infrastructure.http import request

OTHER_ERROR_HTTP_CODES = (HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS)
IGNORED_COMMENT_PREFIX = "ignore:"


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


def read_links(markdown: str) -> tuple[list[str], list[str]]:
    renderer = MarkdownIt("commonmark")
    public = _ReadmeLinks()
    public.feed(renderer.render(markdown))
    hidden = _ReadmeLinks()
    for comment in public.comments:
        if comment.lstrip().lower().startswith(IGNORED_COMMENT_PREFIX):
            continue
        hidden.feed(renderer.render(comment))
    return list(public.links), [url for url in hidden.links if url not in public.links]


def targets(urls: list[str], *, include_parent_repos: bool) -> tuple[dict[str, str], list[str]]:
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


def read_readme_repos() -> list[str]:
    public_urls, _ = read_links(README_PATH.read_text(encoding="utf-8"))
    public_repos, _ = targets(public_urls, include_parent_repos=True)
    return list(public_repos.values())


def check_readme_link(url: str) -> dict:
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
        return {"error": str(error), "is_restricted": error.response.status_code in OTHER_ERROR_HTTP_CODES}
    except (httpx2.RequestError, httpx2.InvalidURL, ValueError) as error:
        return {"error": str(error)}
