# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import json
import os
import urllib.parse
import zlib
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from itertools import batched

import httpx2

from common.constants import (
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    DEFAULT_BRANCHES,
    GIT_HOSTS,
    REPO_GROUPS,
    REPOS_JSON_PATH,
    STATE_PATH,
    UNAVAILABLE_HTTP_CODES,
)
from common.files import load_json, save_json
from common.http import HASH_REQUEST_HEADERS, get_conditional_file, request
from common.images import normalize_image_url
from common.log import append_step_summary, format_summary, log_group, report_group
from common.models import (
    GITHUB_FUNDING_RESPONSE,
    REPOSITORY_REGISTRY,
    SOURCES,
    UPDATE_STATE,
    RepositoryRegistry,
    UpdateState,
)
from common.repositories import (
    apply_source_config,
    build_raw_url,
    build_repo_url,
    fetch_repo_details,
    get_disabled_ids,
    get_repo_branches,
)

ARCHIVED_REPOSITORY_MESSAGE = "Repository is archived"
GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"
GITHUB_FUNDING_BATCH_SIZE = 50
GITHUB_FUNDING_CONCURRENCY = 4


def get_remote_file_hash(url: str, source: str) -> str:
    response = request(url, HASH_REQUEST_HEADERS, "HEAD")
    header_name = "ETag" if GIT_HOSTS[source]["api"] == "github" else "x-gitlab-content-sha256"
    if remote_hash := response.headers.get(header_name):
        return remote_hash.removeprefix("W/").strip('"')
    return "exists"


def process_image(source: str, repo: str, current_image: str | None) -> tuple[str | None, str | None]:
    repo_url = build_repo_url(source, repo)
    try:
        image_url = build_raw_url(source, repo, "main", "patches-bundle.png")
        if GIT_HOSTS[source]["api"] == "gitea" and image_url:
            remote_sha, _ = get_conditional_file(image_url, current_image)
        else:
            remote_sha = get_remote_file_hash(image_url, source) if image_url else None
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        if isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in UNAVAILABLE_HTTP_CODES:
            return None, None
        return current_image, f"{repo_url}: {error}"
    return remote_sha, None


def refresh_repo_metadata(
    discovered: dict,
    existing: dict,
    repo_group: int,
) -> tuple[dict, list[tuple[str, str, bool]]]:
    repositories = {
        entry["id"]: dict(existing[entry["id"]])
        for entry in discovered.values()
        if existing.get(entry.get("id"), {}).get("repo")
    }
    warnings = []
    disabled_ids = get_disabled_ids(discovered)
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = {}
        for url, entry in discovered.items():
            repo_id = entry.get("id")
            if entry.get("disabled") is True or repo_id in disabled_ids:
                continue
            cached = existing.get(repo_id, {})
            if cached.get("repo") and zlib.crc32(url.encode()) % REPO_GROUPS != repo_group:
                continue
            etag = entry.get("etag") if url.startswith("https://github.com/") and cached.get("repo") else None
            futures[url] = executor.submit(fetch_repo_details, url, etag)
        for url, future in futures.items():
            details = future.result()
            entry = discovered[url]
            if details.get("not_modified"):
                details["id"] = entry["id"]
            if details.get("error") or not details.get("id"):
                unavailable = bool(details.get("is_404") or details.get("is_451"))
                warnings.append((url, details.get("error") or "Invalid repository data", unavailable))
                if unavailable:
                    branches = entry.setdefault("branches", {})
                    branches.update({branch: None for branch in (*DEFAULT_BRANCHES, *branches)})
                continue
            repo_id = details["id"]
            entry["id"] = repo_id
            metadata = repositories.setdefault(repo_id, dict(existing.get(repo_id, {})))
            if url.startswith("https://github.com/"):
                if etag := details.get("etag"):
                    entry["etag"] = etag
                else:
                    entry.pop("etag", None)
            if not details.get("not_modified"):
                avatar_url = normalize_image_url(details.get("avatar_url"))
                if not metadata.get("image") and avatar_url != metadata.get("avatarUrl"):
                    metadata.pop("accentColor", None)
                metadata.update(
                    repo=details["full_name"],
                    description=details.get("description") or "",
                    avatarUrl=avatar_url,
                    stars=details.get("stars", 0),
                )
                default_branch = details.get("default_branch")
                if default_branch and default_branch not in DEFAULT_BRANCHES:
                    metadata["defaultBranch"] = default_branch
                else:
                    metadata.pop("defaultBranch", None)
                if details.get("is_archived"):
                    metadata["isArchived"] = True
                else:
                    metadata.pop("isArchived", None)
            if metadata.get("isArchived"):
                warnings.append((url, ARCHIVED_REPOSITORY_MESSAGE, True))
    active_ids = {entry.get("id") for entry in discovered.values()}
    repositories = {repo_id: metadata for repo_id, metadata in repositories.items() if repo_id in active_ids}
    for entry in discovered.values():
        branches = entry.get("branches")
        if not branches:
            continue
        allowed = set(get_repo_branches(repositories.get(entry.get("id"), {}).get("defaultBranch"), DEFAULT_BRANCHES))
        for branch in list(branches):
            if branch not in allowed:
                del branches[branch]
    disabled_ids = get_disabled_ids(discovered)
    warnings = [
        (url, message, is_ignored)
        for url, message, is_ignored in warnings
        if discovered[url].get("id") not in disabled_ids
        and (
            message != ARCHIVED_REPOSITORY_MESSAGE or repositories.get(discovered[url].get("id"), {}).get("isArchived")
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
        or zlib.crc32(repo_id.encode()) % REPO_GROUPS == repo_group
    ]
    if not image_ids:
        return [], 0
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = [
            executor.submit(
                process_image,
                repo_id.split(":", 1)[0],
                repos_data[repo_id]["repo"],
                repos_data[repo_id].get("image"),
            )
            for repo_id in image_ids
        ]
        for repo_id, future in zip(image_ids, futures):
            image_sha, error = future.result()
            if image_sha != repos_data[repo_id].get("image"):
                repos_data[repo_id]["image"] = image_sha
                repos_data[repo_id].pop("accentColor", None)
                updated_count += 1
            if error:
                image_errors.append(error)
    return image_errors, updated_count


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
            not (existing and existing.get(repo_id, {}).get("repo"))
            or zlib.crc32(repo_id.encode()) % REPO_GROUPS == repo_group
        )
    )
    if not github_repos:
        return 0

    def fetch_batch(batch: tuple[tuple[str, str], ...]) -> tuple[dict[str, str | None], str | None]:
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

    updated_count = 0
    with ThreadPoolExecutor(max_workers=GITHUB_FUNDING_CONCURRENCY) as executor:
        for batch_results, error in executor.map(fetch_batch, batched(github_repos, GITHUB_FUNDING_BATCH_SIZE)):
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


def refresh_repositories(registry: RepositoryRegistry, repo_group: int) -> None:
    discovered = registry["sources"]
    apply_source_config(registry, SOURCES.validate_python(load_json(CUSTOM_JSON_PATH)))
    initial_repos = registry["repositories"]
    print(f"[refresh-repos] Refreshing metadata (group {repo_group + 1}/{REPO_GROUPS})...")
    repos_data, repository_warnings = refresh_repo_metadata(discovered, initial_repos, repo_group)
    disabled_ids = get_disabled_ids(discovered)
    active_ids = {
        entry["id"]
        for entry in discovered.values()
        if entry.get("id") in repos_data and entry["id"] not in disabled_ids and any(entry.get("branches", {}).values())
    }
    issues, updated_images = refresh_bundle_images(repos_data, active_ids, repo_group, initial_repos)
    updated_funding = refresh_github_funding_links(repos_data, active_ids, repo_group, initial_repos, issues)
    registry["repositories"] = dict(sorted(repos_data.items()))
    save_json(REPOS_JSON_PATH, registry)
    ignored = []
    for url, message, is_ignored in repository_warnings:
        (ignored if is_ignored else issues).append(f"{url}: {message}")
    issues = sorted(set(issues), key=str.lower)
    summary = report_group("refresh-repos", "Errors", issues)
    log_group("[refresh-repos] Ignored logs", sorted(set(ignored), key=str.lower))
    append_step_summary(format_summary("🔄 Refresh repos", summary, len(issues)))
    print(f"[refresh-repos] Done: {updated_images} images and {updated_funding} funding links updated")


def run(registry: RepositoryRegistry | None = None, state: UpdateState | None = None) -> None:
    if registry is None:
        registry = load_json(REPOS_JSON_PATH)
        REPOSITORY_REGISTRY.validate_python(registry)
    if state is None:
        state = load_json(STATE_PATH)
        UPDATE_STATE.validate_python(state)
    repo_group = state.get("nextRepoGroup", 0) % REPO_GROUPS
    refresh_repositories(registry, repo_group)
    state["nextRepoGroup"] = (repo_group + 1) % REPO_GROUPS
    save_json(STATE_PATH, state)
