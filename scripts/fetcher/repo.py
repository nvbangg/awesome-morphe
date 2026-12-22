import time
from collections import Counter
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from typing import Any

import httpx2

from common.constants import (
    CONCURRENCY,
    DEFAULT_BRANCHES,
    HASH_REQUEST_HEADERS,
    MAX_IMAGE_BYTES,
    UNAVAILABLE_HTTP_CODES,
)
from common.http import request
from common.images import extract_accent_color, fetch_icon_colors, has_versioned_avatar_url, normalize_image_url
from common.log import format_elapsed
from common.models import FileSnapshot, RepositoryResult
from common.repositories import (
    build_raw_url,
    build_repo_url,
    get_disabled_rules,
    is_source_disabled,
    parse_repo_url,
)
from common.repository_api import fetch_repositories

ARCHIVED_REPOSITORY_MESSAGE = "Repository is archived"


def _clone_repo_state(metadata: Mapping[str, Any]) -> dict[str, Any]:
    cloned = dict(metadata)
    if isinstance(branches := cloned.get("branches"), Mapping):
        cloned["branches"] = dict(branches)
    return cloned


def _canonical_repo_url(repo_id: str | None, repos: Mapping[str, Any]) -> str | None:
    if not repo_id or not (repo := repos.get(repo_id, {}).get("repo")):
        return None
    url = build_repo_url(repo_id.split(":", 1)[0], repo)
    return url.lower() if url else None


def refresh_repo_metadata(
    sources: dict,
    existing: dict,
    custom: Mapping[str, Any] | None = None,
) -> tuple[dict, list[tuple[str, str, bool]], dict[str, RepositoryResult]]:
    started_at = time.perf_counter()
    repositories = {
        repo_id: _clone_repo_state(metadata) for repo_id, metadata in existing.items() if metadata.get("repo")
    }
    disabled_urls, disabled_owners, disabled_ids = get_disabled_rules(sources, custom)
    targets = [
        url
        for url, entry in sources.items()
        if not is_source_disabled(url, entry, disabled_urls, disabled_owners, disabled_ids)
    ]
    counts = Counter(source for url in targets if (source := parse_repo_url(url)[0]))
    if counts:
        details = ", ".join(f"{source}: {count}" for source, count in sorted(counts.items()))
        print(f"[fetch-repos] Refreshing {sum(counts.values())} repository URLs ({details})...")
    results = fetch_repositories(targets, sync=True)
    resolved_ids = {
        result.details["id"]
        for result in results.values()
        if result.details.get("id") and not (result.details.get("is_404") or result.details.get("is_451"))
    }
    snapshots: dict[str, RepositoryResult] = {}
    warnings: list[tuple[str, str, bool]] = []

    def canonical_result(url: str) -> bool:
        details = results[url].details
        canonical = build_repo_url(details.get("id", ":").split(":", 1)[0], details.get("full_name"))
        return bool(canonical and url.lower() == canonical.lower())

    for url in sorted(results, key=canonical_result):
        result = results[url]
        details = result.details
        entry = sources[url]
        previous_id = entry.get("id")
        unavailable = bool(details.get("is_404") or details.get("is_451"))
        if details.get("error") or not details.get("id"):
            warnings.append((url, details.get("error") or "Invalid repository data", unavailable))
            if unavailable:
                if (
                    previous_id
                    and previous_id.split(":", 1)[0] in ("github", "gitlab")
                    and previous_id not in resolved_ids
                    and previous_id in repositories
                ):
                    metadata = repositories[previous_id]
                    metadata["branches"] = {branch: None for branch in DEFAULT_BRANCHES}
                    snapshots[previous_id] = RepositoryResult(
                        details,
                        {branch: FileSnapshot(unavailable=True) for branch in DEFAULT_BRANCHES},
                        FileSnapshot(unavailable=True),
                    )
                if url != _canonical_repo_url(previous_id, existing):
                    entry["id"] = None
            elif (
                previous_id
                and details.get("id") == previous_id
                and details.get("full_name", "").lower() == existing.get(previous_id, {}).get("repo", "").lower()
                and previous_id not in snapshots
            ):
                snapshots[previous_id] = result
            continue
        repo_id = details["id"]
        entry["id"] = repo_id
        full_name = details["full_name"]
        canonical_url = build_repo_url(repo_id.split(":", 1)[0], full_name)
        if canonical_url:
            sources.setdefault(canonical_url.lower(), {})["id"] = repo_id
        snapshots[repo_id] = result
        metadata = repositories.setdefault(repo_id, _clone_repo_state(existing.get(repo_id, {})))
        avatar_url = normalize_image_url(details.get("avatar_url"))
        if not metadata.get("imageHash") and avatar_url != metadata.get("avatarUrl"):
            metadata.pop("accentColor", None)
        metadata.update(
            repo=full_name,
            description=details.get("description") or "",
            avatarUrl=avatar_url,
            stars=details.get("stars", 0),
        )
        for name, value in (("isArchived", details.get("is_archived")), ("forkedFrom", details.get("forked_from"))):
            if value:
                metadata[name] = value
            else:
                metadata.pop(name, None)
        if "donate" in details:
            if details["donate"]:
                metadata["donate"] = details["donate"]
            else:
                metadata.pop("donate", None)
        if metadata.get("isArchived"):
            warnings.append((url, ARCHIVED_REPOSITORY_MESSAGE, True))
    _, _, disabled_ids = get_disabled_rules(sources, custom)
    enabled_ids = {entry["id"] for entry in sources.values() if entry.get("id") not in disabled_ids and entry.get("id")}
    repositories = {repo_id: metadata for repo_id, metadata in repositories.items() if repo_id in enabled_ids}
    warnings = [
        (url, message, ignored)
        for url, message, ignored in warnings
        if sources.get(url, {}).get("id") not in disabled_ids
    ]
    if counts:
        print(f"[fetch-repos] Refreshed repository metadata | {format_elapsed(started_at)}")
    return repositories, warnings, snapshots


def _process_image(
    source: str,
    repo: str,
    current_image_hash: str | None,
    color_known: bool,
    snapshot: FileSnapshot | None,
) -> tuple[FileSnapshot, str | None]:
    image_url = build_raw_url(source, repo, "main", "patches-bundle.png")
    if image_url is None:
        return FileSnapshot(error="Invalid bundle image URL"), None
    try:
        if source in ("github", "gitlab"):
            if snapshot is None:
                return FileSnapshot(error="Missing GraphQL image result"), None
            if snapshot.error or snapshot.unavailable:
                return snapshot, None
            if not snapshot.hash:
                return FileSnapshot(error="Missing GraphQL image OID"), None
            if snapshot.hash == current_image_hash and color_known:
                return snapshot, None
            content = request(image_url, auth=True, max_bytes=MAX_IMAGE_BYTES).content
        else:
            response = request(
                image_url,
                HASH_REQUEST_HEADERS,
                current_hash=current_image_hash if color_known else None,
                auth=True,
                max_bytes=MAX_IMAGE_BYTES,
            )
            if response.status_code == HTTPStatus.NOT_MODIFIED:
                return FileSnapshot(hash=current_image_hash), None
            fingerprint = response.headers.get("ETag")
            if not fingerprint:
                return FileSnapshot(error="Missing file ETag"), None
            snapshot = FileSnapshot(hash=fingerprint)
            content = response.content
        color, loaded = extract_accent_color(content)
        if not loaded:
            return FileSnapshot(error="Could not read bundle image"), None
        return snapshot, color
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        unavailable = (
            source not in ("github", "gitlab")
            and isinstance(error, httpx2.HTTPStatusError)
            and error.response.status_code in UNAVAILABLE_HTTP_CODES
        )
        return FileSnapshot(error=None if unavailable else str(error), unavailable=unavailable), None


def refresh_bundle_images(
    repos_data: dict,
    repo_ids: Iterable[str],
    snapshots: Mapping[str, RepositoryResult],
    *,
    daily: bool = False,
) -> tuple[list[str], int]:
    updated_count = 0
    errors = []
    sorted_ids = sorted(repo_ids)
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        pending = {}
        for repo_id in sorted_ids:
            metadata = repos_data[repo_id]
            result = snapshots.get(repo_id)
            pending[repo_id] = executor.submit(
                _process_image,
                repo_id.split(":", 1)[0],
                metadata["repo"],
                metadata.get("imageHash"),
                "accentColor" in metadata,
                result.image if result else None,
            )
        for repo_id, future in pending.items():
            snapshot, color = future.result()
            metadata = repos_data[repo_id]
            if snapshot.error and not snapshot.unavailable:
                errors.append(f"{_canonical_repo_url(repo_id, repos_data)} | {snapshot.error}")
                continue
            if snapshot.unavailable:
                if metadata.get("imageHash"):
                    metadata.pop("accentColor", None)
                    updated_count += 1
                metadata["imageHash"] = None
            elif snapshot.hash != metadata.get("imageHash") or "accentColor" not in metadata:
                metadata["imageHash"] = snapshot.hash
                metadata["accentColor"] = color
                updated_count += 1

    avatar_targets = {
        repo_id: avatar_url
        for repo_id in sorted_ids
        if not (metadata := repos_data[repo_id]).get("imageHash")
        and (avatar_url := metadata.get("avatarUrl"))
        and ("accentColor" not in metadata or (daily and not has_versioned_avatar_url(avatar_url)))
    }
    if avatar_targets:
        colors = fetch_icon_colors(avatar_targets.values())
        for repo_id, url in avatar_targets.items():
            if url not in colors:
                continue
            color = colors[url]
            if "accentColor" not in repos_data[repo_id] or repos_data[repo_id]["accentColor"] != color:
                updated_count += 1
            repos_data[repo_id]["accentColor"] = color
    return errors, updated_count
