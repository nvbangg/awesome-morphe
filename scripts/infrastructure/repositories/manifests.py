import contextlib
import json
import re
import urllib.parse
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any

import httpx2

from application.ports import BranchFetchResult, BranchTask, FileSnapshot, RepositoryResult
from common.constants import CONCURRENCY, HASH_REQUEST_HEADERS, MILLISECONDS_PER_SECOND, UNAVAILABLE_HTTP_CODES
from domain.branches import matches_download
from domain.repositories import build_repo_url, parse_repo_url
from infrastructure.http import request
from infrastructure.mpp import BundleDownloads, extract_mpp_name, verify_mpp_signature
from infrastructure.patches import parse_patches_list
from infrastructure.repositories.urls import build_raw_url
from infrastructure.schemas import BUNDLE_MANIFEST


def _parse_timestamp(timestamp: Any) -> int:
    if not timestamp:
        return 0
    with contextlib.suppress(ValueError, OverflowError, OSError):
        if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
            return max(0, int(timestamp))
        if isinstance(timestamp, str) and timestamp.isdigit():
            return int(timestamp)
        parsed_datetime = datetime.fromisoformat(str(timestamp))
        tz_aware = parsed_datetime if parsed_datetime.tzinfo else parsed_datetime.replace(tzinfo=UTC)
        return max(0, int(tz_aware.timestamp() * MILLISECONDS_PER_SECOND))
    return 0


def _process_repo_branch(
    source: str,
    repo: str,
    branch: str,
    current_hash: str | None,
    bundle_downloads: BundleDownloads | None = None,
    *,
    repo_id: str = "",
    source_ids: Mapping[str, str] | None = None,
    verify: bool = False,
    force: bool = False,
    manifest: FileSnapshot | None = None,
) -> BranchFetchResult:
    download_url: str | None = None

    def failed(message: str | None, unavailable: bool = False) -> BranchFetchResult:
        result = BranchFetchResult(source, repo, branch, current_hash, download_url=download_url, repo_id=repo_id)
        result.mark_failed(message, unavailable)
        return result

    if source in ("github", "gitlab"):
        if manifest is None:
            return failed("Missing GraphQL manifest result")
        if manifest.error or manifest.unavailable:
            return failed(manifest.error, unavailable=manifest.unavailable)
        remote_hash, bundle_content = manifest.hash, manifest.content
        if not remote_hash or bundle_content is None:
            return failed("Incomplete GraphQL manifest result")
    else:
        bundle_url = build_raw_url(source, repo, branch, "patches-bundle.json")
        if not bundle_url:
            return failed("Metadata hash is unavailable", unavailable=True)
        try:
            response = request(
                bundle_url,
                HASH_REQUEST_HEADERS,
                current_hash=None if (verify or force) else current_hash,
                auth=True,
            )
            if response.status_code == HTTPStatus.NOT_MODIFIED:
                return BranchFetchResult(source, repo, branch, current_hash, repo_id=repo_id)
            remote_hash = response.headers.get("ETag")
            if not remote_hash:
                return failed("Missing file ETag")
            bundle_content = response.content
        except httpx2.HTTPStatusError as error:
            return failed(
                None if error.response.status_code == HTTPStatus.NOT_FOUND else str(error),
                unavailable=error.response.status_code in UNAVAILABLE_HTTP_CODES,
            )
        except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
            return failed(str(error))

    try:
        bundle_data = BUNDLE_MANIFEST.validate_json(bundle_content)
    except ValueError:
        return failed("Invalid data", unavailable=True)
    mpp_url = bundle_data["download_url"]
    download_url = mpp_url
    try:
        parsed_mpp_url = urllib.parse.urlsplit(mpp_url)
    except ValueError:
        return failed("Invalid `download_url`", unavailable=True)
    if parsed_mpp_url.scheme != "https" or not parsed_mpp_url.hostname:
        return failed("Invalid `download_url`", unavailable=True)

    download_source, download_repo = parse_repo_url(mpp_url)
    if download_repo is not None:
        download_repo_url = build_repo_url(download_source, download_repo)
        download_id = source_ids.get(download_repo_url.lower()) if (source_ids and download_repo_url) else None
        if not matches_download(source, repo, repo_id, download_source, download_repo, download_id):
            return failed(
                f"Download belongs to another repository ({download_repo_url})",
                unavailable=True,
            )

    if not force and remote_hash == current_hash:
        return BranchFetchResult(
            source,
            repo,
            branch,
            current_hash,
            verification_url=mpp_url if verify else None,
            download_url=mpp_url,
            repo_id=repo_id,
        )

    updated_at = _parse_timestamp(bundle_data.get("created_at"))
    raw_version = bundle_data.get("version")
    version = raw_version if isinstance(raw_version, str) else ""

    try:
        mpp_content = (bundle_downloads or BundleDownloads()).download(mpp_url)
        signing_key = verify_mpp_signature(mpp_content, bundle_data.get("public_key"))
    except httpx2.HTTPStatusError as error:
        return failed(str(error), unavailable=error.response.status_code in UNAVAILABLE_HTTP_CODES)
    except ValueError as error:
        return failed(str(error), unavailable=True)
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL) as error:
        return failed(str(error))
    bundle_name = extract_mpp_name(mpp_content)

    patches_url = build_raw_url(source, repo, branch, "patches-list.json")
    assert patches_url is not None
    try:
        patches_content = request(patches_url, auth=True).content
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError):
        patches_content = None

    if patches_content is not None:
        try:
            patches_data = json.loads(patches_content)
            bundle_version, patches_version = (
                re.sub(r"^v(?=\d)", "", item.strip()) if isinstance(item, str) else ""
                for item in (
                    version,
                    patches_data.get("version") if isinstance(patches_data, dict) else None,
                )
            )
            if not bundle_version or bundle_version != patches_version:
                patches_content = None
            else:
                parsed, _ = parse_patches_list(patches_data, {})
                if not parsed:
                    patches_content = None
        except (ValueError, RecursionError):
            patches_content = None

    needs_parse = patches_content is None
    return BranchFetchResult(
        source,
        repo,
        branch,
        remote_hash,
        status_changed=True,
        needs_parse=needs_parse,
        bundle_name=bundle_name,
        signing_key=signing_key,
        download_url=mpp_url,
        updated_at=updated_at,
        version=version,
        patches_content=patches_content,
        mpp_content=mpp_content if needs_parse else None,
        repo_id=repo_id,
    )


def verify_bundle_downloads(results: list[BranchFetchResult], downloads: BundleDownloads) -> None:
    targets = [result for result in results if result.verification_url]
    if not targets:
        return
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        checks = {
            url: executor.submit(downloads.verify, url)
            for url in {result.verification_url for result in targets}
            if url is not None
        }
        for result in targets:
            assert result.verification_url is not None
            try:
                checks[result.verification_url].result()
            except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
                unavailable = isinstance(error, ValueError) or (
                    isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in UNAVAILABLE_HTTP_CODES
                )
                result.mark_failed(str(error), unavailable)


def _manifest_snapshot(source: str, snapshot: RepositoryResult | None, branch: str) -> FileSnapshot | None:
    if source not in ("github", "gitlab"):
        return None
    if snapshot and (manifest := snapshot.manifests.get(branch)):
        return manifest
    return FileSnapshot(
        error=(snapshot.details.get("error") if snapshot else None) or "Missing GraphQL manifest result"
    )


def fetch_branches(
    downloads: BundleDownloads,
    tasks: list[BranchTask],
    source_ids: dict[str, str],
    snapshots: dict[str, RepositoryResult],
    verify: bool,
    force: bool,
) -> list[BranchFetchResult]:
    if not tasks:
        return []
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = (
            executor.submit(
                _process_repo_branch,
                source,
                repo,
                branch,
                manifest_hash,
                bundle_downloads=downloads,
                repo_id=repo_id,
                source_ids=source_ids,
                verify=verify,
                force=force,
                manifest=_manifest_snapshot(source, snapshots.get(repo_id), branch),
            )
            for repo_id, source, repo, branch, manifest_hash in tasks
        )
        return [future.result() for future in as_completed(futures)]
