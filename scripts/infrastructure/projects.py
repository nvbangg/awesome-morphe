from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx2

from application.ports import ProjectCandidate
from common.constants import (
    CONCURRENCY,
    DEAD_LINK_HTTP_CODES,
    TARGET_USERS,
)
from infrastructure.http import request
from infrastructure.repositories.urls import build_raw_url

SEARCH_KEYWORDS = ["morphe"]
EXCLUDED_USERS = []
API_EXCLUDED_KEYWORDS = ["morpheus", "morpheme", "morphelab"]

CREATED_AFTER: str | None = "2026-01-01"
CREATED_WITHIN_DAYS: int | None = 90
PUSHED_WITHIN_DAYS = 30

PAGE_SIZE = 100
MAX_PAGES = 10
ISO_DATE_LENGTH = 10


def build_queries() -> list[str]:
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


def _to_candidate(repo: object) -> ProjectCandidate | None:
    if not isinstance(repo, dict):
        return None
    repo_id = repo.get("id")
    if not isinstance(repo_id, int) or isinstance(repo_id, bool):
        return None
    return ProjectCandidate(
        id=f"github:{repo_id}",
        name=repo.get("name") or "",
        full_name=repo.get("full_name") or "",
        stars=repo.get("stargazers_count", 0),
        description=repo.get("description") or "",
        created_at=(repo.get("created_at") or "")[:ISO_DATE_LENGTH],
        pushed_at=(repo.get("pushed_at") or "")[:ISO_DATE_LENGTH],
        url=repo.get("html_url") or "",
        default_branch=repo.get("default_branch") or "main",
    )


def _check_readme(candidate: ProjectCandidate) -> bool | None:
    readme_url = build_raw_url("github", candidate.full_name, candidate.default_branch, "README.md")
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


def check_readmes(candidates: list[ProjectCandidate]) -> list[bool | None]:
    if not candidates:
        return []
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        return list(executor.map(_check_readme, candidates))


def search_repos(queries: list[str]) -> list[ProjectCandidate] | None:
    unique_repos: dict[str, ProjectCandidate] = {}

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
                if (candidate := _to_candidate(repo)) is not None:
                    unique_repos.setdefault(candidate.id, candidate)

            if page * PAGE_SIZE >= page_data.get("total_count", 0):
                break

    return list(unique_repos.values())
