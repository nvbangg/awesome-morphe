# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import compress

import httpx2

from common.constants import (
    CONCURRENCY,
    DEAD_LINK_HTTP_CODES,
    PROJECTS_JSON_PATH,
    REPOS_JSON_PATH,
    ROOT_DIR,
)
from common.files import load_json, save_json
from common.http import request
from common.models import PROJECTS, REPOSITORY_REGISTRY
from common.repositories import build_raw_url, parse_repo_url
from common.summary import append_step_summary, format_summary_section

SEARCH_KEYWORDS = ["morphe"]
EXCLUDED_USERS = []
API_EXCLUDED_KEYWORDS = ["morpheus", "morpheme", "morphelab"]
STANDALONE_NAME_KEYWORDS = []
EXCLUDED_KEYWORDS = []

TARGET_USERS = ["MorpheApp", "rushiranpise"]

CREATED_AFTER: str | None = "2026-01-01"
CREATED_WITHIN_DAYS: int | None = 60
PUSHED_WITHIN_DAYS = 30

PAGE_SIZE = 100
MAX_PAGES = 10


def build_date_filters() -> list[str]:
    parts = []
    if CREATED_WITHIN_DAYS:
        created_after = (datetime.now(UTC) - timedelta(days=CREATED_WITHIN_DAYS)).strftime("%Y-%m-%d")
        parts.append(f"created:>{created_after}")
    elif CREATED_AFTER:
        parts.append(f"created:>{CREATED_AFTER}")

    if PUSHED_WITHIN_DAYS:
        pushed_after = (datetime.now(UTC) - timedelta(days=PUSHED_WITHIN_DAYS)).strftime("%Y-%m-%d")
        parts.append(f"pushed:>{pushed_after}")
    return parts


def build_search_query(keyword: str) -> str:
    parts = [keyword, "size:>0", "archived:false", "fork:false"]
    parts.extend(f"-user:{user}" for user in EXCLUDED_USERS)
    parts.extend(build_date_filters())
    parts.extend(f"NOT {forbidden}" for forbidden in API_EXCLUDED_KEYWORDS)
    return " ".join(parts)


def build_user_query(user: str) -> str:
    parts = [f"user:{user}", "size:>0", "archived:false", "fork:false"]
    parts.extend(build_date_filters())
    return " ".join(parts)


def _file_exists(url: str) -> bool | None:
    try:
        request(url, method="HEAD")
        return True
    except httpx2.HTTPStatusError as error:
        if error.response.status_code in DEAD_LINK_HTTP_CODES:
            return False
        print(f"[-] Failed to check {url}: {error}")
    except (httpx2.RequestError, httpx2.InvalidURL, ValueError) as error:
        print(f"[-] Failed to check {url}: {error}")
    return None


def is_valid_candidate(repo: dict) -> bool:
    full_name = repo.get("full_name", "")
    readme_url = build_raw_url("github", full_name, repo.get("default_branch") or "main", "README.md")
    return readme_url is not None and _file_exists(readme_url) is True


def matches_filter_criteria(repo: dict) -> bool:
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


def search_repos() -> list[dict]:
    unique_repos: dict[int, dict] = {}
    queries = [build_search_query(kw) for kw in SEARCH_KEYWORDS] + [build_user_query(user) for user in TARGET_USERS]

    for query in queries:
        print(f"\nSearching GitHub: {query}")
        encoded_query = urllib.parse.quote(query)
        page = 1

        while True:
            url = f"https://api.github.com/search/repositories?q={encoded_query}&sort=updated&per_page={PAGE_SIZE}&page={page}"
            try:
                page_data = request(url).json()
            except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
                print(f"Failed to fetch page {page}: {error}")
                break

            items = page_data.get("items", []) if isinstance(page_data, dict) else []
            if not items:
                break

            total_count = page_data.get("total_count", 0)
            print(f"Fetched page {page} ({len(items)} items, total: {total_count})")

            for repo in items:
                repo_id = repo.get("id")
                if isinstance(repo_id, int) and not isinstance(repo_id, bool):
                    unique_repos.setdefault(repo_id, repo)

            if page * PAGE_SIZE >= total_count or page >= MAX_PAGES:
                break

            page += 1

    return list(unique_repos.values())


def filter_repos(repos: list[dict]) -> list[dict]:
    if not repos:
        print("Repository list is empty. Skipping filter step.")
        return []

    projects = PROJECTS.validate_python(load_json(PROJECTS_JSON_PATH))
    sources = REPOSITORY_REGISTRY.validate_python(load_json(REPOS_JSON_PATH))["sources"]
    readme_repos = {(parse_repo_url(link)[1] or link).lower() for link in projects["readmeRepos"]}
    excluded_ids = set(projects["excludedRepos"]) | {entry["id"] for entry in sources.values() if entry.get("id")}
    print(
        f"Loaded {len(readme_repos)} README repositories, {len(projects['excludedRepos'])} excluded IDs, and {len(sources)} bundle sources"
    )

    candidates = [
        repo
        for repo in repos
        if f"github:{repo['id']}" not in excluded_ids
        and repo.get("full_name", "").lower() not in readme_repos
        and repo.get("html_url", "").lower() not in sources
        and matches_filter_criteria(repo)
    ]
    print(f"Filtered {len(candidates)} candidate repositories (excluded {len(repos) - len(candidates)} repositories).")

    return candidates


def verify_and_export_repos(candidates: list[dict]) -> str:
    valid_repos = []
    if candidates:
        print(f"Checking {len(candidates)} candidates for README...\n")
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
            valid_repos = list(compress(candidates, executor.map(is_valid_candidate, candidates)))
    else:
        print("Candidate list is empty. Skipping verification.")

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

    queries = [build_search_query(kw) for kw in SEARCH_KEYWORDS] + [build_user_query(user) for user in TARGET_USERS]
    query_lines = "\n".join(f"- `{query}`" for query in queries)
    excluded_keywords = ", ".join(EXCLUDED_KEYWORDS)
    if excluded_keywords:
        query_lines += f"\n\nExcluded keywords: {excluded_keywords}"
    summary_sections = []
    if not repos:
        summary_sections.append("No new standalone repositories found.")
    else:
        for repo in repos:
            desc = f"\n  - Description: {repo['description']}" if repo["description"] else ""
            summary_sections.append(
                f"- [{repo['full_name']}]({repo['url']}) | ⭐ {repo['stars']}\n"
                f"  - Created: `{repo['created_at']}` | Updated: `{repo['pushed_at']}`{desc}"
            )

    summary_sections.append(format_summary_section("Search queries", query_lines, heading_level=None))
    if repos:
        projects = load_json(PROJECTS_JSON_PATH)
        PROJECTS.validate_python(projects)
        updated_new_repos = {**projects["newRepos"], **{repo["id"]: repo["url"] for repo in repos}}
        if updated_new_repos != projects["newRepos"]:
            projects["newRepos"] = updated_new_repos
            save_json(PROJECTS_JSON_PATH, projects)
        print(
            f"Saved {len(repos)} URLs to {PROJECTS_JSON_PATH.relative_to(ROOT_DIR)} (excluded {len(candidates) - len(repos)} without README)"
        )
    return format_summary_section(
        "🧭 New Projects",
        "\n\n".join(summary_sections),
        len(repos),
        heading_level=2,
    )


def run() -> None:
    raw_repos = search_repos()
    candidates = filter_repos(raw_repos)
    summary = verify_and_export_repos(candidates)
    append_step_summary(summary)
