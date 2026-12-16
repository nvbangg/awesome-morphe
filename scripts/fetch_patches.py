# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import base64
import contextlib
import hashlib
import io
import json
import re
import subprocess
import sys
import urllib.parse
import zipfile
import zlib
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import Message
from http import HTTPStatus
from threading import Lock
from typing import Any

import httpx2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from common.constants import (
    BUNDLES_JSON_PATH,
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    GIT_HOSTS,
    PATCHES_DIR,
    REPO_GROUPS,
    REPOS_JSON_PATH,
    SCRIPTS_DIR,
    STATE_PATH,
    UNAVAILABLE_HTTP_CODES,
)
from common.files import load_json, save_json
from common.http import get_conditional_file, request
from common.log import format_elapsed, log_block, report_sync_errors, start_timer
from common.models import (
    BUNDLE_MANIFEST,
    REPOSITORY_REGISTRY,
    SOURCES,
    UPDATE_STATE,
    BranchState,
    RepositoryRegistry,
    UpdateState,
)
from common.patches import parse_patches_list, select_repo_branch
from common.repositories import (
    apply_source_config,
    build_raw_url,
    build_repo_url,
    bundle_file_stem,
    get_disabled_ids,
    get_repo_branches,
    parse_repo_url,
)

BUNDLE_PARSER_DIR = SCRIPTS_DIR / "bundle-parser"
MPP_DIR = BUNDLE_PARSER_DIR / "mpp"
UPDATED_FILES_PATH = BUNDLE_PARSER_DIR / "updated_files.txt"
PARSED_FILES_PATH = BUNDLE_PARSER_DIR / "parsed_files.txt"
GRADLE_EXECUTABLE_NAME = "gradlew.bat" if sys.platform == "win32" else "gradlew"
GRADLE_EXECUTABLE_PATH = BUNDLE_PARSER_DIR / GRADLE_EXECUTABLE_NAME
MORPHE_SIGNATURE_MAGIC = b"MorpheSig1"
MORPHE_SIGNATURE_PARTS = 3
ZIP_EOCD_SIGNATURE = b"PK\x05\x06"
ZIP_EOCD_SIZE = 22
ZIP_MAX_COMMENT_SIZE = 0xFFFF
ZIP_COMMENT_LENGTH_BYTES = 2
SIGNING_KEY_HEX_LENGTH = 16
SIGNING_KEY_GROUP_SIZE = 4


def parse_timestamp(timestamp: Any) -> int:
    if not timestamp:
        return 0
    with contextlib.suppress(ValueError, OverflowError, OSError):
        if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
            return max(0, int(timestamp))
        if isinstance(timestamp, str) and timestamp.isdigit():
            return int(timestamp)
        parsed_datetime = datetime.fromisoformat(str(timestamp))
        tz_aware = parsed_datetime if parsed_datetime.tzinfo else parsed_datetime.replace(tzinfo=UTC)
        return max(0, int(tz_aware.timestamp() * 1000))
    return 0


def verify_mpp_signature(mpp_file: bytes, expected_public_key: str | None = None) -> str | None:
    expected = expected_public_key.strip() if expected_public_key and expected_public_key.strip() else None
    length = len(mpp_file)
    comment_offset = None
    if length >= ZIP_EOCD_SIZE:
        tail_start = max(0, length - (ZIP_EOCD_SIZE + ZIP_MAX_COMMENT_SIZE))
        for position in range(length - ZIP_EOCD_SIZE, tail_start - 1, -1):
            if mpp_file[position : position + len(ZIP_EOCD_SIGNATURE)] == ZIP_EOCD_SIGNATURE:
                comment_length = int.from_bytes(
                    mpp_file[position + ZIP_EOCD_SIZE - ZIP_COMMENT_LENGTH_BYTES : position + ZIP_EOCD_SIZE],
                    "little",
                )
                if position + ZIP_EOCD_SIZE + comment_length == length:
                    comment_offset = position + ZIP_EOCD_SIZE
                    break
    if comment_offset is None or not mpp_file[comment_offset:].startswith(MORPHE_SIGNATURE_MAGIC + b" "):
        if expected:
            raise ValueError("Invalid bundle signature")
        return None
    try:
        parts = mpp_file[comment_offset:].decode("ascii").split(" ")
        if len(parts) != MORPHE_SIGNATURE_PARTS:
            raise ValueError("Invalid bundle signature")
        public_key_b64, signature_b64 = parts[1], parts[2]
        if expected and public_key_b64 != expected:
            raise ValueError("Invalid bundle signature")
        public_key_bytes = base64.b64decode(public_key_b64, validate=True)
        signature_bytes = base64.b64decode(signature_b64, validate=True)
        digest = hashlib.sha256(
            mpp_file[: comment_offset - ZIP_COMMENT_LENGTH_BYTES] + bytes(ZIP_COMMENT_LENGTH_BYTES)
        ).digest()
        Ed25519PublicKey.from_public_bytes(public_key_bytes).verify(signature_bytes, MORPHE_SIGNATURE_MAGIC + digest)
    except (UnicodeDecodeError, ValueError, InvalidSignature) as error:
        raise ValueError("Invalid bundle signature") from error
    hex_digest = hashlib.sha256(public_key_bytes).hexdigest()[:SIGNING_KEY_HEX_LENGTH]
    return " ".join(
        hex_digest[index : index + SIGNING_KEY_GROUP_SIZE]
        for index in range(0, SIGNING_KEY_HEX_LENGTH, SIGNING_KEY_GROUP_SIZE)
    )


def extract_mpp_name(mpp_file: bytes) -> str | None:
    with (
        contextlib.suppress(
            zipfile.BadZipFile,
            KeyError,
            UnicodeDecodeError,
            EOFError,
            OSError,
            RuntimeError,
            zlib.error,
        ),
        zipfile.ZipFile(io.BytesIO(mpp_file), "r") as zip_file,
    ):
        manifest_text = zip_file.read("META-INF/MANIFEST.MF").decode("utf-8")
        for line in manifest_text.splitlines():
            if line.startswith("Name:"):
                return line.split(":", 1)[1].strip()
    return None


def check_mpp_filename(url: str, response: httpx2.Response) -> bool:
    message = Message()
    message["Content-Disposition"] = response.headers.get("Content-Disposition", "")
    filename = message.get_filename()
    if not filename:
        filename = urllib.parse.unquote(urllib.parse.urlsplit(str(response.url)).path.rsplit("/", 1)[-1])
        if "." not in filename:
            filename = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    if "." not in filename:
        return False
    if not filename.lower().endswith(".mpp"):
        raise ValueError("Download filename must end with `.mpp`")
    return True


class BundleDownloads:
    def __init__(self) -> None:
        self.futures: dict[str, Future[bytes]] = {}
        self.lock = Lock()

    def download(self, url: str) -> bytes:
        with self.lock:
            future = self.futures.get(url)
            if future is None:
                future = Future()
                self.futures[url] = future
                owns_download = True
            else:
                owns_download = False
        if owns_download:
            try:
                response = request(url)
                if not check_mpp_filename(url, response):
                    raise ValueError("Could not determine an `.mpp` filename")
                future.set_result(response.content)
            except BaseException as error:
                future.set_exception(error)
                raise
        return future.result()

    def verify(self, url: str) -> None:
        with self.lock:
            download = self.futures.get(url)
        if download is not None:
            download.result()
        else:
            try:
                response = request(url, method="HEAD")
                if not check_mpp_filename(url, response):
                    self.download(url)
            except httpx2.HTTPStatusError as error:
                if error.response.status_code not in (HTTPStatus.METHOD_NOT_ALLOWED, HTTPStatus.NOT_IMPLEMENTED):
                    raise
                self.download(url)


@dataclass
class BranchFetchResult:
    source: str
    repo: str
    branch: str
    new_sha: str | None
    status_changed: bool = False
    needs_parse: bool = False
    bundle_name: str | None = None
    signing_key: str | None = None
    error_message: str | None = None
    verification_url: str | None = None
    download_url: str | None = None
    updated_at: int = 0
    version: str = ""
    patches_content: bytes | None = None
    mpp_content: bytes | None = None

    @property
    def target_name(self) -> str:
        return bundle_file_stem(self.source, self.repo, self.branch)

    @property
    def repo_url(self) -> str:
        url = build_repo_url(self.source, self.repo)
        assert url is not None
        return url.lower()


def process_repo_branch(
    source: str,
    repo: str,
    branch: str,
    current_sha: str | None,
    bundle_downloads: BundleDownloads | None = None,
    *,
    verify: bool = False,
    force: bool = False,
) -> BranchFetchResult:
    download_url: str | None = None

    def failed(message: str, unavailable: bool = False) -> BranchFetchResult:
        return BranchFetchResult(
            source,
            repo,
            branch,
            None if unavailable else current_sha,
            status_changed=unavailable,
            error_message=message,
            download_url=download_url,
        )

    bundle_url = build_raw_url(source, repo, branch, "patches-bundle.json")
    if not bundle_url:
        return failed("Metadata hash is unavailable", unavailable=True)
    try:
        if GIT_HOSTS[source]["api"] in ("github", "gitea"):
            remote_sha, bundle_content = get_conditional_file(bundle_url, None if (verify or force) else current_sha)
        else:
            response = request(bundle_url)
            bundle_content = response.content
            remote_sha = response.headers.get("x-gitlab-content-sha256") or hashlib.sha256(bundle_content).hexdigest()
    except httpx2.HTTPStatusError as error:
        return failed(str(error), unavailable=error.response.status_code in UNAVAILABLE_HTTP_CODES)
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        return failed(str(error))

    if bundle_content is None:
        return BranchFetchResult(source, repo, branch, current_sha)

    try:
        bundle_data = BUNDLE_MANIFEST.validate_json(bundle_content)
    except ValueError:
        return failed("Invalid data", unavailable=True)
    mpp_url = bundle_data["download_url"]
    download_url = mpp_url
    try:
        urllib.parse.urlsplit(mpp_url)
    except ValueError:
        return failed("Invalid `download_url`", unavailable=True)

    download_source, download_repo = parse_repo_url(mpp_url)
    if download_repo is not None and (download_source != source or download_repo.lower() != repo.lower()):
        return failed(
            f"Download belongs to another repository ({build_repo_url(download_source, download_repo)})",
            unavailable=True,
        )

    if not force and remote_sha == current_sha:
        return BranchFetchResult(
            source,
            repo,
            branch,
            current_sha,
            verification_url=mpp_url if verify else None,
            download_url=mpp_url,
        )

    updated_at = parse_timestamp(bundle_data.get("created_at"))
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
        patches_content = request(patches_url).content
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL):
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
        except ValueError:
            patches_content = None

    return BranchFetchResult(
        source,
        repo,
        branch,
        remote_sha,
        status_changed=True,
        needs_parse=patches_content is None,
        bundle_name=bundle_name,
        signing_key=signing_key,
        download_url=mpp_url,
        updated_at=updated_at,
        version=version,
        patches_content=patches_content,
        mpp_content=mpp_content,
    )


def save_branch_files(results: list[BranchFetchResult], registry: RepositoryRegistry) -> None:
    pending = [result for result in results if result.mpp_content is not None]
    if not pending:
        return
    for result in pending:
        registry["sources"][result.repo_url].setdefault("branches", {})[result.branch] = None
    save_json(REPOS_JSON_PATH, registry)
    for result in pending:
        assert result.mpp_content is not None
        (MPP_DIR / f"{result.target_name}.mpp").write_bytes(result.mpp_content)
        result.mpp_content = None
        if result.patches_content is not None:
            (PATCHES_DIR / f"{result.target_name}.json").write_bytes(result.patches_content)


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
                result.error_message = str(error)
                if isinstance(error, ValueError) or (
                    isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in UNAVAILABLE_HTTP_CODES
                ):
                    result.new_sha = None
                    result.status_changed = True


def run_bundle_parser(targets: list[BranchFetchResult]) -> None:
    if not targets:
        UPDATED_FILES_PATH.unlink(missing_ok=True)
        return
    started_at = start_timer()
    UPDATED_FILES_PATH.write_text(
        "\n".join(f"mpp/{target.target_name}.mpp" for target in targets),
        encoding="utf-8",
    )
    PARSED_FILES_PATH.unlink(missing_ok=True)
    with log_block(f"[fetch-patches] Parsing {len(targets)} bundles..."):
        subprocess.run(
            [str(GRADLE_EXECUTABLE_PATH), "run", "--args=updated_files.txt"],
            cwd=str(BUNDLE_PARSER_DIR),
            text=True,
            check=True,
        )
    if not PARSED_FILES_PATH.is_file():
        raise RuntimeError("bundle-parser did not write parsed_files.txt")
    successful_files = set(PARSED_FILES_PATH.read_text(encoding="utf-8").splitlines())
    parsed_count = 0
    for target in targets:
        output_name = f"{target.target_name}.json"
        output_path = PATCHES_DIR / output_name
        if output_name in successful_files and output_path.is_file():
            try:
                parsed, reason = parse_patches_list(load_json(output_path), {})
            except (json.JSONDecodeError, UnicodeDecodeError):
                parsed, reason = None, "Invalid data"
            if parsed:
                parsed_count += 1
                continue
            output_path.unlink(missing_ok=True)
            target.error_message = reason or "Invalid data"
        else:
            target.error_message = "Failed to generate `patches-list.json`"
        target.new_sha = None
        target.bundle_name = None
    print(f"[fetch-patches] Parsed {parsed_count}/{len(targets)} bundles ({format_elapsed(started_at)})")


def _split_fetch_errors(results: Iterable[BranchFetchResult]) -> tuple[list[str], list[str]]:
    ignored: list[str] = []
    issues: list[str] = []
    for result in results:
        if not result.error_message:
            continue
        entry = f"{result.repo_url} ({result.branch}): {result.error_message}"
        (ignored if result.status_changed else issues).append(entry)
    return ignored, issues


def add_download_repositories(
    registry: RepositoryRegistry, results: list[BranchFetchResult], disabled_owners: set[str]
) -> set[str]:
    urls = set()
    for result in results:
        if not result.download_url:
            continue
        source, repo = parse_repo_url(result.download_url)
        url = build_repo_url(source, repo)
        if url and url.lower() != result.repo_url:
            urls.add(url.lower())
    disabled_owner_prefixes = tuple(f"{owner_url}/" for owner_url in disabled_owners)
    for url in sorted(urls):
        entry = registry["sources"].setdefault(url, {})
        if url.startswith(disabled_owner_prefixes):
            entry["disabled"] = True
    return urls


def _result_to_branch_state(result: BranchFetchResult) -> BranchState | None:
    if result.new_sha is None:
        return None
    branch: BranchState = {
        "hash": result.new_sha,
        "name": result.bundle_name or "",
        "updatedAt": result.updated_at,
        "version": result.version,
    }
    if result.signing_key:
        branch["signingKey"] = result.signing_key
    return branch


def _collect_refetch_targets(
    registry: RepositoryRegistry,
    results: list[BranchFetchResult],
    main_patch_names: dict[str, list[str]],
    existing_bundles: dict[str, tuple[str, str, int]],
) -> list[tuple[str, str, str, str]]:
    discovered = registry["sources"]
    repos_data = registry["repositories"]
    disabled_ids = get_disabled_ids(discovered)
    preview_branches: dict[str, dict[str, BranchState | None]] = {
        url: dict(entry.get("branches", {})) for url, entry in discovered.items()
    }
    fetched_keys: set[tuple[str, str]] = set()
    for result in results:
        if result.mpp_content is not None:
            fetched_keys.add((result.repo_url, result.branch))
        if result.status_changed:
            preview_branches.setdefault(result.repo_url, {})[result.branch] = _result_to_branch_state(result)

    grouped: dict[str, list[tuple[str, dict]]] = {}
    for url, entry in discovered.items():
        repo_id = entry.get("id")
        if repo_id in repos_data and repo_id not in disabled_ids and entry.get("disabled") is not True:
            grouped.setdefault(repo_id, []).append((url, {"branches": preview_branches.get(url, {})}))

    refetch_map: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    for repo_id, entries in grouped.items():
        repo_metadata = repos_data[repo_id]
        source = repo_id.split(":", 1)[0]
        canonical_url = str(build_repo_url(source, repo_metadata["repo"])).lower()
        chosen, main_target = select_repo_branch(canonical_url, repo_metadata.get("defaultBranch"), entries)
        if chosen is None:
            continue

        chosen_sig = (chosen.branch, chosen.metadata["version"], chosen.metadata["updatedAt"])
        existing_sig = existing_bundles.get(repo_id)
        chosen_url = str(build_repo_url(chosen.source, chosen.repo)).lower()
        if existing_sig != chosen_sig and (chosen_url, chosen.branch) not in fetched_keys:
            refetch_map[(chosen_url, chosen.branch)] = (
                chosen.source,
                chosen.repo,
                chosen.branch,
                chosen.metadata["hash"],
            )

        if chosen.branch != "main" and main_target is not None:
            main_url = str(build_repo_url(main_target.source, main_target.repo)).lower()
            has_saved_main = repo_id in main_patch_names or (existing_sig is not None and existing_sig[0] == "main")
            if not has_saved_main and (main_url, "main") not in fetched_keys:
                refetch_map[(main_url, "main")] = (
                    main_target.source,
                    main_target.repo,
                    "main",
                    main_target.metadata["hash"],
                )
    return list(refetch_map.values())


def apply_branch_results(discovered: dict, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed:
            branches = discovered[result.repo_url].setdefault("branches", {})
            updated_count += result.new_sha is not None or branches.get(result.branch) is not None
            branches[result.branch] = _result_to_branch_state(result)
    return updated_count


def fetch_branches(
    registry: RepositoryRegistry,
    repo_group: int,
    main_patch_names: dict[str, list[str]] | None = None,
) -> None:
    started_at = start_timer()
    discovered = registry["sources"]
    disabled_owners = apply_source_config(registry, SOURCES.validate_python(load_json(CUSTOM_JSON_PATH)))
    if not discovered:
        raise ValueError("No discovered repositories; fetch stopped")
    initial_repos = registry["repositories"]
    disabled_ids = get_disabled_ids(discovered)
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    for stale_file in PATCHES_DIR.glob("*.json"):
        stale_file.unlink()
    MPP_DIR.mkdir(parents=True, exist_ok=True)
    pending = list(discovered)
    processed = set()
    results = []
    downloads = BundleDownloads()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        while pending:
            tasks: list[tuple[str, str, str, str | None, bool]] = []
            for url in pending:
                processed.add(url)
                entry = discovered[url]
                if entry.get("disabled") is True or entry.get("id") in disabled_ids:
                    continue
                default_branch = initial_repos.get(entry.get("id"), {}).get("defaultBranch")
                in_group = zlib.crc32(url.encode()) % REPO_GROUPS == repo_group
                if (
                    "branches" in entry
                    and not any(entry["branches"].values())
                    and (not default_branch or default_branch in entry["branches"])
                    and not in_group
                ):
                    continue
                source, repo = parse_repo_url(url)
                if source is None or repo is None:
                    continue
                for branch in get_repo_branches(default_branch):
                    branch_state = entry.get("branches", {}).get(branch)
                    tasks.append((source, repo, branch, branch_state["hash"] if branch_state else None, in_group))
            print(f"[fetch-patches] Checking {len(tasks)} branch targets...")
            futures = (
                executor.submit(
                    process_repo_branch, source, repo, branch, sha, bundle_downloads=downloads, verify=verify
                )
                for source, repo, branch, sha, verify in tasks
            )
            batch = [future.result() for future in as_completed(futures)]
            results.extend(batch)
            download_urls = add_download_repositories(registry, batch, disabled_owners)
            pending = sorted(download_urls - processed)
        verify_bundle_downloads(results, downloads)
        existing_bundles = {
            bundle["id"]: (
                bundle.get("branch", "main"),
                bundle.get("version", ""),
                bundle.get("updatedAt", 0),
            )
            for bundle in load_json(BUNDLES_JSON_PATH).get("bundles", [])
            if isinstance(bundle, dict) and bundle.get("id")
        }
        refetch_targets = _collect_refetch_targets(
            registry,
            results,
            main_patch_names if main_patch_names is not None else {},
            existing_bundles,
        )
        if refetch_targets:
            print(f"[fetch-patches] Refetching {len(refetch_targets)} branch targets for catalog sync...")
            refetch_futures = (
                executor.submit(process_repo_branch, source, repo, branch, sha, bundle_downloads=downloads, force=True)
                for source, repo, branch, sha in refetch_targets
            )
            refetched = {
                (res.repo_url, res.branch): res for res in (future.result() for future in as_completed(refetch_futures))
            }
            results = [refetched.pop((res.repo_url, res.branch), res) for res in results]
            results.extend(refetched.values())
    del downloads
    results.sort(key=lambda result: (result.repo_url, result.branch))
    save_branch_files(results, registry)
    run_bundle_parser([result for result in results if result.needs_parse])
    updated_count = apply_branch_results(discovered, results)
    save_json(REPOS_JSON_PATH, registry)
    ignored, issues = _split_fetch_errors(results)
    report_sync_errors("fetch-patches", "📥 Fetch patches", issues, ignored)
    print(f"[fetch-patches] Done: {updated_count} targets updated ({format_elapsed(started_at)})")


def run(registry: RepositoryRegistry | None = None, state: UpdateState | None = None) -> None:
    if registry is None:
        registry = load_json(REPOS_JSON_PATH)
        REPOSITORY_REGISTRY.validate_python(registry)
    if state is None:
        state = load_json(STATE_PATH)
        UPDATE_STATE.validate_python(state)
    repo_group = state.get("nextBundleGroup", 0) % REPO_GROUPS
    fetch_branches(registry, repo_group, state["mainPatchNames"])
    state["nextBundleGroup"] = (repo_group + 1) % REPO_GROUPS
    save_json(STATE_PATH, state)
