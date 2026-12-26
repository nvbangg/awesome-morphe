import re
from collections.abc import Iterable

from application.ports import ProjectCandidate
from common.constants import TARGET_USERS
from domain.models import SourceMap

STANDALONE_NAME_KEYWORDS: list[str] = []
EXCLUDED_KEYWORDS: list[str] = []


def _matches_filter_criteria(repo: ProjectCandidate) -> bool:
    owner = repo.full_name.split("/")[0].lower()
    if owner in {user.lower() for user in TARGET_USERS}:
        return True

    combined_text = f"{repo.full_name} {repo.description}".lower()

    if any(keyword.lower() in combined_text for keyword in EXCLUDED_KEYWORDS):
        return False

    if STANDALONE_NAME_KEYWORDS:
        return any(
            re.search(
                rf"(?<![a-zA-Z0-9]){re.escape(kw)}(?![a-zA-Z0-9])",
                repo.name,
                re.IGNORECASE,
            )
            for kw in STANDALONE_NAME_KEYWORDS
        )

    return True


def filter_repos(
    repos: list[ProjectCandidate], sources: SourceMap, excluded: Iterable[str], readme_repo_names: set[str]
) -> list[ProjectCandidate]:
    excluded_ids = set(excluded) | {entry["id"] for entry in sources.values() if entry.get("id")}

    return [
        repo
        for repo in repos
        if repo.id not in excluded_ids
        and repo.full_name.lower() not in readme_repo_names
        and repo.url.lower() not in sources
        and _matches_filter_criteria(repo)
    ]


def verify(candidates: list[ProjectCandidate], checks: Iterable[bool | None]) -> list[ProjectCandidate] | None:
    valid_repos: list[ProjectCandidate] = []
    for repo, has_readme in zip(candidates, checks, strict=True):
        if has_readme is None:
            return None
        if has_readme:
            valid_repos.append(repo)

    valid_repos.sort(
        key=lambda item: (
            item.stars,
            item.created_at,
            item.pushed_at,
            item.full_name.lower(),
        ),
        reverse=True,
    )

    return valid_repos
