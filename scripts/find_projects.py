# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import re
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx2

import audit_readme
from common.constants import (
    CONCURRENCY,
    DEAD_LINK_HTTP_CODES,
    PROJECTS_JSON_PATH,
    SOURCES_JSON_PATH,
)
from common.files import load_model, save_json
from common.http import request
from common.log import append_step_summary, format_elapsed, format_summary, log_block
from common.models import PROJECTS, SOURCE_MAP, SourceMap
from common.repositories import build_raw_url, parse_repo_url

SEARCH_KEYWORDS = ["morphe"]
EXCLUDED_USERS = []
API_EXCLUDED_KEYWORDS = ["morpheus", "morpheme", "morphelab"]
STANDALONE_NAME_KEYWORDS = []
EXCLUDED_KEYWORDS = []

TARGET_USERS = ["MorpheApp", "rushiranpise"]

CREATED_AFTER: str | None = "2026-01-01"
CREATED_WITHIN_DAYS: int | None = 90
PUSHED_WITHIN_DAYS = 30

PAGE_SIZE = 100
MAX_PAGES = 10


def _build_queries() -> list[str]:
    date_filters = []
    if CREATED_WITHIN_DAYS:
        created_after = (datetime.now(UTC) - timedelta(days=CREATED_WITHIN_DAYS)).strftime("%Y-%m-%d")
        date_filters.append(f"created:>{created_after}")
    elif CREATED_AFTER:
        date_filters.append(f"created:>{CREATED_AFTER}")
    if PUSHED_WITHIN_DAYS:
        pushed_after = (datetime.now(UTC) - timedelta(days=PUSHED_WITHIN_DAYS)).strftime("%Y-%m-%d")
        date_filters.append(f"pushed:>{pushed_after}")
    keyword_queries = [
        " ".join(
            [
                keyword,
                "size:>0",
                "archived:false",
                "fork:false",
                *(f"-user:{user}" for user in EXCLUDED_USERS),
                *date_filters,
                *(f"NOT {forbidden}" for forbidden in API_EXCLUDED_KEYWORDS),
            ]
        )
        for keyword in SEARCH_KEYWORDS
    ]
    user_queries = [
        " ".join([f"user:{user}", "size:>0", "archived:false", "fork:false", *date_filters]) for user in TARGET_USERS
    ]
    return keyword_queries + user_queries


def _check_readme(repo: dict) -> bool | None:
    readme_url = build_raw_url("github", repo.get("full_name", ""), repo.get("default_branch") or "main", "README.md")
    if readme_url is None:
        return False
    try:
        request(readme_url, method="HEAD")
        return True
    except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        if isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in DEAD_LINK_HTTP_CODES:
            return False
        print(f"[warning] Failed to check {readme_url} | {error}")
        return None


def _matches_filter_criteria(repo: dict) -> bool:
    owner = repo.get("full_name", "").split("/")[0].lower()
    if owner in {user.lower() for user in TARGET_USERS}:
        return True

    repo_name = repo.get("name", "")
    desc = repo.get("description") or ""
    combined_text = f"{repo.get('full_name', '')} {desc}".lower()

    if any(keyword.lower() in combined_text for keyword in EXCLUDED_KEYWORDS):
        return False

    if STANDALONE_NAME_KEYWORDS:
        return any(
            re.search(
                rf"(?<![a-zA-Z0-9]){re.escape(kw)}(?![a-zA-Z0-9])",
                repo_name,
                re.IGNORECASE,
            )
            for kw in STANDALONE_NAME_KEYWORDS
        )

    return True


def _search_repos(queries: list[str]) -> list[dict] | None:
    unique_repos: dict[int, dict] = {}

    for query in queries:
        for page in range(1, MAX_PAGES + 1):
            try:
                page_data = request(
                    "https://api.github.com/search/repositories",
                    params={"q": query, "sort": "updated", "per_page": PAGE_SIZE, "page": page},
                    auth=True,
                ).json()
            except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
                print(f"[warning] GitHub search failed (page {page}): {error}")
                return None

            if not isinstance(page_data, dict) or not isinstance(items := page_data.get("items"), list):
                print(f"[warning] GitHub returned an invalid repository search response (page {page})")
                return None
            if page_data.get("incomplete_results"):
                print(f"[warning] GitHub returned incomplete repository search results (page {page})")
                return None
            if not items:
                break

            for repo in items:
                repo_id = repo.get("id")
                if isinstance(repo_id, int) and not isinstance(repo_id, bool):
                    unique_repos.setdefault(repo_id, repo)

            if page * PAGE_SIZE >= page_data.get("total_count", 0):
                break

    return list(unique_repos.values())


def _filter_repos(
    repos: list[dict],
    sources: SourceMap | None = None,
    readme_repos: Iterable[str] | None = None,
) -> list[dict]:
    if not repos:
        return []

    projects = load_model(PROJECTS_JSON_PATH, PROJECTS)
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    if readme_repos is None:
        readme_repos = audit_readme.read_readme_repos()
    readme_repo_names = {(parse_repo_url(link)[1] or link).lower() for link in readme_repos}
    excluded_ids = set(projects["excluded"]) | {entry["id"] for entry in sources.values() if entry.get("id")}

    return [
        repo
        for repo in repos
        if f"github:{repo['id']}" not in excluded_ids
        and repo.get("full_name", "").lower() not in readme_repo_names
        and repo.get("html_url", "").lower() not in sources
        and _matches_filter_criteria(repo)
    ]


def _verify_and_export_repos(candidates: list[dict], scanned_count: int, started_at: float | None = None) -> str:
    elapsed_start = time.perf_counter() if started_at is None else started_at
    valid_repos = []
    if candidates:
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
            for repo, has_readme in zip(candidates, executor.map(_check_readme, candidates), strict=True):
                if has_readme is None:
                    print(f"[projects] Skipped: README check failed | {format_elapsed(elapsed_start)}")
                    return ""
                if has_readme:
                    valid_repos.append(repo)

    repos = [
        {
            "id": f"github:{repo['id']}",
            "full_name": repo.get("full_name", ""),
            "stars": repo.get("stargazers_count", 0),
            "description": repo.get("description") or "",
            "created_at": (repo.get("created_at") or "")[:10],
            "pushed_at": (repo.get("pushed_at") or "")[:10],
            "url": repo.get("html_url", ""),
        }
        for repo in valid_repos
    ]
    repos.sort(
        key=lambda item: (
            item["stars"],
            item["created_at"],
            item["pushed_at"],
            item["full_name"].lower(),
        ),
        reverse=True,
    )

    summary_sections = []
    for repo in repos:
        clean_desc = " ".join(repo["description"].split())
        desc = f"\n  - Description: {clean_desc}" if clean_desc else ""
        summary_sections.append(
            f"- [{repo['full_name']}]({repo['url']}) | ⭐ {repo['stars']}\n"
            f"  - Created: `{repo['created_at']}` | Updated: `{repo['pushed_at']}`{desc}"
        )

    projects = load_model(PROJECTS_JSON_PATH, PROJECTS)
    new_projects = {repo["id"]: repo["url"] for repo in repos}
    if new_projects != projects["new"]:
        projects["new"] = new_projects
        save_json(PROJECTS_JSON_PATH, projects)
    print(
        f"[projects] Done: {len(repos)} new projects ({scanned_count} scanned, {len(candidates)} candidates) "
        f"| {format_elapsed(elapsed_start)}"
    )
    return format_summary("🧭 New Projects", "\n\n".join(summary_sections), len(repos))


def run(
    sources: SourceMap | None = None,
    readme_repos: Iterable[str] | None = None,
) -> None:
    started_at = time.perf_counter()
    if readme_repos is None:
        try:
            readme_repos = audit_readme.read_readme_repos()
        except (OSError, ValueError) as error:
            print(f"[projects] Skipped: could not read README ({error}) | {format_elapsed(started_at)}")
            return
    queries = _build_queries()
    if not queries:
        print(f"[projects] Done: no search queries | {format_elapsed(started_at)}")
        return
    with log_block("[projects] Search queries"):
        print("\n".join(queries))
        if EXCLUDED_KEYWORDS:
            print(f"\nExcluded keywords: {', '.join(EXCLUDED_KEYWORDS)}")
    raw_repos = _search_repos(queries)
    if raw_repos is None:
        print(f"[projects] Skipped: search incomplete | {format_elapsed(started_at)}")
        return
    candidates = _filter_repos(raw_repos, sources, readme_repos)
    summary = _verify_and_export_repos(candidates, len(raw_repos), started_at)
    append_step_summary(summary)
