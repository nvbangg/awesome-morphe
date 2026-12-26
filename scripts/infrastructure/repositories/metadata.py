from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus

import httpx2

from application.ports import FileSnapshot, ImageFetchTarget, RepositoryResult
from common.constants import (
    CONCURRENCY,
    HASH_REQUEST_HEADERS,
    MAX_IMAGE_BYTES,
    UNAVAILABLE_HTTP_CODES,
)
from infrastructure.http import request
from infrastructure.images import extract_accent_color, normalize_image_url
from infrastructure.repositories.api import fetch_repositories
from infrastructure.repositories.urls import build_raw_url


def load_metadata(targets: list[str]) -> dict[str, RepositoryResult]:
    results = fetch_repositories(targets, sync=True)
    for result in results.values():
        if avatar_url := result.details.get("avatar_url"):
            result.details["avatar_url"] = normalize_image_url(avatar_url)
    return results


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


def fetch_bundle_images(targets: list[ImageFetchTarget]) -> dict[str, tuple[FileSnapshot, str | None]]:
    if not targets:
        return {}
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        pending = {
            target.repo_id: executor.submit(
                _process_image,
                target.source,
                target.repo,
                target.current_hash,
                target.color_known,
                target.snapshot,
            )
            for target in targets
        }
        return {repo_id: future.result() for repo_id, future in pending.items()}
