import json
import os
import urllib.parse
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import Any

import httpx2

from common.constants import (
    CONCURRENCY,
    DEFAULT_BRANCHES,
    GIT_HOSTS,
    HASH_REQUEST_HEADERS,
    UNAVAILABLE_HTTP_CODES,
)
from common.http import fetch_repo_details, get_conditional_file, request
from common.images import normalize_image_url
from common.models import GITHUB_FUNDING_RESPONSE
from common.repositories import (
    build_raw_url,
    build_repo_url,
    get_disabled_rules,
    get_repo_branches,
    is_in_repo_group,
    is_source_disabled,
)

ARCHIVED_REPOSITORY_MESSAGE = "Repository is archived"
GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"
GITHUB_FUNDING_BATCH_SIZE = 50
GITHUB_FUNDING_CONCURRENCY = 4


def _clone_repo_state(metadata: Mapping[str, Any]) -> dict[str, Any]:
    cloned = dict(metadata)
    if isinstance(branches := cloned.get("branches"), Mapping):
        cloned["branches"] = dict(branches)
    return cloned


def _get_or_create_repo_state(
    repo_id: str,
    repositories: dict[str, dict[str, Any]],
    existing: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    if repo_id not in repositories:
        repositories[repo_id] = _clone_repo_state(existing.get(repo_id, {}))
    return repositories[repo_id]


def _canonical_repo_url(repo_id: str | None, repos: Mapping[str, Any]) -> str | None:
    if not repo_id:
        return None
    repo = repos.get(repo_id, {}).get("repo")
    if not repo:
        return None
    url = build_repo_url(repo_id.split(":", 1)[0], repo)
    return url.lower() if url else None


def _get_remote_file_hash(url: str, source: str) -> str:
    response = request(url, HASH_REQUEST_HEADERS, "HEAD")
    header_name = "ETag" if GIT_HOSTS[source]["api"] == "github" else "x-gitlab-content-sha256"
    if remote_hash := response.headers.get(header_name):
        return remote_hash.removeprefix("W/").strip('"')
    return "exists"


def _process_image(source: str, repo: str, current_image: str | None) -> tuple[str | None, str | None]:
    repo_url = build_repo_url(source, repo)
    try:
        image_url = build_raw_url(source, repo, "main", "patches-bundle.png")
        if GIT_HOSTS[source]["api"] == "gitea" and image_url:
            remote_hash, _ = get_conditional_file(image_url, current_image)
        else:
            remote_hash = _get_remote_file_hash(image_url, source) if image_url else None
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        if isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in UNAVAILABLE_HTTP_CODES:
            return None, None
        return current_image, f"{repo_url}: {error}"
    return remote_hash, None


def refresh_repo_metadata(
    sources: dict,
    existing: dict,
    repo_group: int,
    custom: Mapping[str, Any] | None = None,
) -> tuple[dict, list[tuple[str, str, bool]]]:
    repositories = {
        repo_id: _clone_repo_state(metadata) for repo_id, metadata in existing.items() if metadata.get("repo")
    }

    warnings: list[tuple[str, str, bool]] = []
    disabled_urls, disabled_owners, disabled_ids = get_disabled_rules(sources, custom)
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = {}
        fetched_canonical: dict[str, str | None] = {}
        for url in sorted(sources):
            entry = sources[url]
            if is_source_disabled(url, entry, disabled_urls, disabled_owners, disabled_ids):
                continue
            repo_id = entry.get("id")
            cached = existing.get(repo_id, {}) if repo_id else {}
            if "id" in entry and (repo_id is None or cached.get("repo")) and not is_in_repo_group(url, repo_group):
                continue
            canonical_url = _canonical_repo_url(repo_id, existing)
            fetched_canonical[url] = canonical_url
            etag = cached.get("etag") if url.startswith("https://github.com/") and url == canonical_url else None
            futures[url] = executor.submit(fetch_repo_details, url, etag)
        for url, future in futures.items():
            details = future.result()
            entry = sources[url]
            previous_id = entry.get("id")
            canonical_url = fetched_canonical[url]
            if details.get("not_modified"):
                if previous_id and url == canonical_url and (etag := details.get("etag")):
                    _get_or_create_repo_state(previous_id, repositories, existing)["etag"] = etag
                if previous_id and repositories.get(previous_id, {}).get("isArchived"):
                    warnings.append((url, ARCHIVED_REPOSITORY_MESSAGE, True))
                continue
            if details.get("error") or not details.get("id"):
                unavailable = bool(details.get("is_404") or details.get("is_451"))
                warnings.append((url, details.get("error") or "Invalid repository data", unavailable))
                if unavailable and url != canonical_url:
                    entry["id"] = None
                continue
            repo_id = details["id"]
            entry["id"] = repo_id
            source = repo_id.split(":", 1)[0]
            full_name = details["full_name"]
            new_canonical_url = build_repo_url(source, full_name)
            new_canonical_lower = new_canonical_url.lower() if new_canonical_url else None
            if new_canonical_lower:
                sources.setdefault(new_canonical_lower, {})["id"] = repo_id
            metadata = _get_or_create_repo_state(repo_id, repositories, existing)
            previous_repo = metadata.get("repo")
            avatar_url = normalize_image_url(details.get("avatar_url"))
            if not metadata.get("image") and avatar_url != metadata.get("avatarUrl"):
                metadata.pop("accentColor", None)
            metadata.update(
                repo=full_name,
                description=details.get("description") or "",
                avatarUrl=avatar_url,
                stars=details.get("stars", 0),
            )
            if previous_repo and previous_repo.lower() != full_name.lower():
                metadata.pop("etag", None)
            if url.startswith("https://github.com/") and url == new_canonical_lower:
                if etag := details.get("etag"):
                    metadata["etag"] = etag
                else:
                    metadata.pop("etag", None)
            default_branch = details.get("default_branch")
            if default_branch and default_branch not in DEFAULT_BRANCHES:
                metadata["defaultBranch"] = default_branch
            else:
                metadata.pop("defaultBranch", None)
            if details.get("is_archived"):
                metadata["isArchived"] = True
            else:
                metadata.pop("isArchived", None)
            if forked_from := details.get("forked_from"):
                metadata["forkedFrom"] = forked_from
            else:
                metadata.pop("forkedFrom", None)
            if metadata.get("isArchived"):
                warnings.append((url, ARCHIVED_REPOSITORY_MESSAGE, True))
    _, _, disabled_ids = get_disabled_rules(sources, custom)
    enabled_ids = {
        repo_id for entry in sources.values() if (repo_id := entry.get("id")) and repo_id not in disabled_ids
    }
    repositories = {
        repo_id: metadata
        for repo_id, metadata in repositories.items()
        if repo_id in enabled_ids and metadata.get("repo")
    }
    for metadata in repositories.values():
        branches = metadata.get("branches")
        if not branches:
            continue
        allowed = get_repo_branches(metadata.get("defaultBranch"))
        for branch in list(branches):
            if branch not in allowed:
                del branches[branch]
    warnings = [
        (url, message, is_ignored)
        for url, message, is_ignored in warnings
        if sources.get(url, {}).get("id") not in disabled_ids
        and (
            message != ARCHIVED_REPOSITORY_MESSAGE
            or repositories.get(sources.get(url, {}).get("id"), {}).get("isArchived")
        )
    ]
    return repositories, warnings


def refresh_bundle_images(
    repos_data: dict,
    repo_ids: Iterable[str],
    repo_group: int,
    existing: dict | None = None,
) -> tuple[list[str], int]:
    updated_count = 0
    image_errors = []
    image_ids = [
        repo_id
        for repo_id in repo_ids
        if not (existing and "image" in existing.get(repo_id, {}))
        or (
            (repo_url := _canonical_repo_url(repo_id, repos_data)) is not None
            and is_in_repo_group(repo_url, repo_group)
        )
    ]
    if not image_ids:
        return [], 0
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = [
            executor.submit(
                _process_image,
                repo_id.split(":", 1)[0],
                repos_data[repo_id]["repo"],
                repos_data[repo_id].get("image"),
            )
            for repo_id in image_ids
        ]
        for repo_id, future in zip(image_ids, futures):
            image_hash, error = future.result()
            if error:
                image_errors.append(error)
                continue
            metadata = repos_data[repo_id]
            if image_hash != metadata.get("image"):
                metadata.pop("accentColor", None)
                updated_count += 1
            metadata["image"] = image_hash
    return image_errors, updated_count


def _fetch_github_funding_batch(batch: tuple[tuple[str, str], ...]) -> tuple[dict[str, str | None], str | None]:
    fields = " ".join(
        f"r{index}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ fundingLinks {{ platform url }} }}"
        for index, (_, repo) in enumerate(batch)
        for owner, name in (repo.split("/", 1),)
    )
    try:
        data = GITHUB_FUNDING_RESPONSE.validate_python(
            request(
                GITHUB_GRAPHQL_URL,
                method="POST",
                json={"query": f"query {{ {fields} }}"},
            ).json()
        )["data"]
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        return {}, f"Failed to refresh GitHub funding links: {error}"
    results: dict[str, str | None] = {}
    for index, (repo_id, _) in enumerate(batch):
        repository = data.get(f"r{index}")
        if repository is None:
            continue
        donate_url = None
        if repository["fundingLinks"]:
            link = repository["fundingLinks"][0]
            donate_url = link["url"]
            if link["platform"] == "GITHUB":
                parsed = urllib.parse.urlsplit(donate_url)
                path = parsed.path.strip("/")
                if parsed.hostname == "github.com" and path and "/" not in path:
                    donate_url = f"https://github.com/sponsors/{path}"
        results[repo_id] = donate_url
    return results, None


def refresh_github_funding_links(
    repos_data: dict,
    repo_ids: Iterable[str],
    repo_group: int,
    existing: dict | None = None,
    errors: list[str] | None = None,
) -> int:
    if not os.environ.get("GITHUB_TOKEN"):
        return 0
    github_repos = sorted(
        (repo_id, repos_data[repo_id]["repo"])
        for repo_id in repo_ids
        if repo_id.startswith("github:")
        and "/" in repos_data[repo_id].get("repo", "")
        and (
            not (existing and any((existing.get(repo_id, {}).get("branches") or {}).values()))
            or (
                (repo_url := _canonical_repo_url(repo_id, repos_data)) is not None
                and is_in_repo_group(repo_url, repo_group)
            )
        )
    )
    if not github_repos:
        return 0

    updated_count = 0
    with ThreadPoolExecutor(max_workers=GITHUB_FUNDING_CONCURRENCY) as executor:
        for batch_results, error in executor.map(
            _fetch_github_funding_batch, batched(github_repos, GITHUB_FUNDING_BATCH_SIZE)
        ):
            if error and errors is not None:
                errors.append(error)
            for repo_id, donate_url in batch_results.items():
                metadata = repos_data[repo_id]
                if donate_url != metadata.get("donate"):
                    updated_count += 1
                    if donate_url:
                        metadata["donate"] = donate_url
                    else:
                        metadata.pop("donate", None)
    return updated_count
