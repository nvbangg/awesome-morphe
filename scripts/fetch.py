# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import urllib.parse
import zipfile
import zlib
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from email.message import Message
from http import HTTPStatus
from itertools import batched
from threading import Lock

import httpx2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from common.constants import (
    BUNDLE_SEARCH_TIMEOUT_SECONDS,
    BUNDLES_DIR,
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    DEFAULT_BRANCHES,
    GIT_HOSTS,
    PATCHES_DIR,
    REPOS_JSON_PATH,
    SCRIPTS_DIR,
    STATE_PATH,
    UNAVAILABLE_HTTP_CODES,
)
from common.files import load_json, save_json
from common.http import request
from common.images import normalize_image_url
from common.models import (
    BUNDLE_MANIFEST,
    GITHUB_FUNDING_RESPONSE,
    REPOSITORY_REGISTRY,
    SOURCES,
    UPDATE_STATE,
    BundleManifest,
    RepositoryRegistry,
)
from common.repositories import (
    apply_source_config,
    build_raw_url,
    build_repo_url,
    bundle_file_stem,
    fetch_repo_details,
    get_disabled_ids,
    get_repo_branches,
    parse_repo_url,
)
from common.summary import append_step_summary, format_summary_section

BUNDLE_PARSER_DIR = SCRIPTS_DIR / "bundle-parser"
MPP_DIR = BUNDLE_PARSER_DIR / "mpp"
UPDATED_FILES_PATH = BUNDLE_PARSER_DIR / "updated_files.txt"
PARSED_FILES_PATH = BUNDLE_PARSER_DIR / "parsed_files.txt"
GRADLE_EXECUTABLE_NAME = "gradlew.bat" if sys.platform == "win32" else "gradlew"
GRADLE_EXECUTABLE_PATH = BUNDLE_PARSER_DIR / GRADLE_EXECUTABLE_NAME
FETCH_ERROR_SECTIONS = {
    "metadata": "Bundle metadata",
    "bundle": "Bundle download",
    "patch_list": "Patch list",
    "repo_metadata": "Repository metadata",
    "image": "Bundle image",
}
HASH_REQUEST_HEADERS = {"Accept-Encoding": "identity"}
REPO_GROUPS = 4
GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"
GITHUB_FUNDING_BATCH_SIZE = 50
GITHUB_FUNDING_CONCURRENCY = 4
MORPHE_SIGNATURE_MAGIC = b"MorpheSig1"
MORPHE_SIGNATURE_PARTS = 3
ZIP_EOCD_SIGNATURE = b"PK\x05\x06"
ZIP_EOCD_SIZE = 22
ZIP_MAX_COMMENT_SIZE = 0xFFFF
ZIP_COMMENT_LENGTH_BYTES = 2
SIGNING_KEY_HEX_LENGTH = 16
SIGNING_KEY_GROUP_SIZE = 4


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
    error_category: str | None = None
    verification_url: str | None = None
    bundle_data: BundleManifest | None = None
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


def get_remote_file_hash(url: str, source: str) -> str:
    response = request(url, HASH_REQUEST_HEADERS, "HEAD")
    header_name = "ETag" if GIT_HOSTS[source]["api"] == "github" else "x-gitlab-content-sha256"
    if remote_hash := response.headers.get(header_name):
        return remote_hash.removeprefix("W/").strip('"')
    return "exists"


def get_conditional_file(url: str, current_sha: str | None) -> tuple[str, bytes | None]:
    headers = dict(HASH_REQUEST_HEADERS)
    if current_sha:
        headers["If-None-Match"] = f'"{current_sha}"'
    try:
        response = request(url, headers)
        remote_hash = response.headers.get("ETag")
        if not remote_hash:
            remote_hash = hashlib.sha256(response.content).hexdigest()
        return remote_hash.removeprefix("W/").strip('"'), response.content
    except httpx2.HTTPStatusError as error:
        if error.response.status_code == HTTPStatus.NOT_MODIFIED and current_sha:
            return current_sha, None
        raise


def process_repo_branch(
    source: str,
    repo: str,
    branch: str,
    current_sha: str | None,
    bundle_downloads: BundleDownloads | None = None,
) -> BranchFetchResult:
    bundle_data: BundleManifest | None = None

    def failed(message: str, category: str, unavailable: bool = False) -> BranchFetchResult:
        return BranchFetchResult(
            source,
            repo,
            branch,
            None if unavailable else current_sha,
            status_changed=unavailable,
            error_message=message,
            error_category=category,
            bundle_data=bundle_data,
        )

    bundle_file = BUNDLES_DIR / f"{bundle_file_stem(source, repo, branch)}.json"
    bundle_url = build_raw_url(source, repo, branch, "patches-bundle.json")
    if not bundle_url:
        return failed("Metadata hash is unavailable", "metadata", True)
    try:
        if GIT_HOSTS[source]["api"] in ("github", "gitea"):
            remote_sha, bundle_content = get_conditional_file(bundle_url, current_sha)
        else:
            response = request(bundle_url)
            bundle_content = response.content
            remote_sha = response.headers.get("x-gitlab-content-sha256") or hashlib.sha256(bundle_content).hexdigest()
    except httpx2.HTTPStatusError as error:
        return failed(
            str(error),
            "metadata",
            error.response.status_code in UNAVAILABLE_HTTP_CODES,
        )
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        return failed(str(error), "metadata")

    try:
        bundle_data = (
            BUNDLE_MANIFEST.validate_json(bundle_content)
            if bundle_content is not None
            else BUNDLE_MANIFEST.validate_python(load_json(bundle_file))
        )
    except ValueError:
        return failed("Invalid data", "metadata", True)
    mpp_url = bundle_data["download_url"]
    try:
        urllib.parse.urlsplit(mpp_url)
    except ValueError:
        return failed("Invalid `download_url`", "bundle", True)

    download_source, download_repo = parse_repo_url(mpp_url)
    if download_repo is not None and (download_source != source or download_repo.lower() != repo.lower()):
        return failed(
            f"Download belongs to another repository ({build_repo_url(download_source, download_repo)})", "bundle", True
        )

    if remote_sha == current_sha:
        return BranchFetchResult(source, repo, branch, current_sha, verification_url=mpp_url, bundle_data=bundle_data)

    try:
        mpp_content = (bundle_downloads or BundleDownloads()).download(mpp_url)
        signing_key = verify_mpp_signature(mpp_content, bundle_data.get("public_key"))
    except httpx2.HTTPStatusError as error:
        return failed(
            str(error),
            "bundle",
            error.response.status_code in UNAVAILABLE_HTTP_CODES,
        )
    except ValueError as error:
        return failed(str(error), "bundle", True)
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL) as error:
        return failed(str(error), "bundle")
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
                re.sub(r"^v(?=\d)", "", version.strip()) if isinstance(version, str) else ""
                for version in (
                    bundle_data.get("version"),
                    patches_data.get("version") if isinstance(patches_data, dict) else None,
                )
            )
            if not bundle_version or bundle_version != patches_version:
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
        bundle_data=bundle_data,
        patches_content=patches_content,
        mpp_content=mpp_content,
    )


def save_branch_files(results: list[BranchFetchResult], registry: RepositoryRegistry) -> None:
    pending = [result for result in results if result.mpp_content is not None]
    if not pending:
        return
    for result in pending:
        registry["sources"][result.repo_url].setdefault("branchHashes", {})[result.branch] = None
    save_json(REPOS_JSON_PATH, registry)
    for result in pending:
        save_json(BUNDLES_DIR / f"{result.target_name}.json", result.bundle_data)
        assert result.mpp_content is not None
        (MPP_DIR / f"{result.target_name}.mpp").write_bytes(result.mpp_content)
        if result.patches_content is not None:
            (PATCHES_DIR / f"{result.target_name}.json").write_bytes(result.patches_content)


def verify_bundle_downloads(
    results: list[BranchFetchResult],
    downloads: BundleDownloads,
    repo_group: int | None = None,
) -> None:
    targets = [
        result
        for result in results
        if result.verification_url
        and (repo_group is None or zlib.crc32(result.repo_url.encode()) % REPO_GROUPS == repo_group)
    ]
    if not targets:
        return
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        checks = {}
        for result in targets:
            url = result.verification_url
            assert url is not None
            if url not in checks:
                checks[url] = executor.submit(downloads.verify, url)
        for result in targets:
            assert result.verification_url is not None
            try:
                checks[result.verification_url].result()
            except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
                result.error_message = str(error)
                result.error_category = "bundle"
                if isinstance(error, ValueError) or (
                    isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in UNAVAILABLE_HTTP_CODES
                ):
                    result.new_sha = None
                    result.status_changed = True


def run_bundle_parser(targets: list[BranchFetchResult]) -> None:
    if not targets:
        UPDATED_FILES_PATH.unlink(missing_ok=True)
        return
    UPDATED_FILES_PATH.write_text(
        "\n".join(f"mpp/{target.target_name}.mpp" for target in targets),
        encoding="utf-8",
    )
    PARSED_FILES_PATH.unlink(missing_ok=True)
    print(f"\nParsing {len(targets)} bundles...")
    subprocess.run(
        [str(GRADLE_EXECUTABLE_PATH), "run", "--args=updated_files.txt"],
        cwd=str(BUNDLE_PARSER_DIR),
        text=True,
        check=True,
    )
    if not PARSED_FILES_PATH.is_file():
        raise RuntimeError("bundle-parser did not write parsed_files.txt")
    successful_files = set(PARSED_FILES_PATH.read_text(encoding="utf-8").splitlines())
    for target in targets:
        output_name = f"{target.target_name}.json"
        if output_name in successful_files and (PATCHES_DIR / output_name).is_file():
            continue
        target.new_sha = None
        target.bundle_name = None
        target.error_category = "patch_list"
        target.error_message = "Failed to generate `patches-list.json`"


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


def _branch_priority(branch: str) -> tuple[int, str]:
    if branch in DEFAULT_BRANCHES:
        return (DEFAULT_BRANCHES.index(branch), branch)
    return (len(DEFAULT_BRANCHES), branch)


def collect_fetch_errors(results: Iterable[BranchFetchResult]) -> dict[str, list[str]]:
    errors = {category: [] for category in FETCH_ERROR_SECTIONS}
    grouped_results: dict[tuple[str, str], list[BranchFetchResult]] = {}
    for result in results:
        grouped_results.setdefault((result.source, result.repo), []).append(result)
    expected_branches = set(DEFAULT_BRANCHES)
    for (source, repo), branch_results in grouped_results.items():
        if not expected_branches.issubset({result.branch for result in branch_results}) or any(
            not result.error_message for result in branch_results
        ):
            continue
        repo_url = build_repo_url(source, repo)
        first_result = branch_results[0]
        assert first_result.error_category is not None
        if all(
            (result.error_category, result.error_message) == (first_result.error_category, first_result.error_message)
            for result in branch_results
        ):
            errors[first_result.error_category].append(f"{repo_url}: {first_result.error_message}")
        else:
            category_errors: dict[str, list[str]] = {}
            for result in sorted(branch_results, key=lambda result: _branch_priority(result.branch)):
                assert result.error_category is not None
                category_errors.setdefault(result.error_category, []).append(
                    f"({result.branch}) {result.error_message}"
                )
            for category, reasons in category_errors.items():
                errors[category].append(f"{repo_url}: {'; '.join(reasons)}")
    return errors


def add_download_repositories(
    registry: RepositoryRegistry, results: list[BranchFetchResult], disabled_owners: set[str]
) -> set[str]:
    urls = set()
    for result in results:
        if not result.bundle_data:
            continue
        source, repo = parse_repo_url(result.bundle_data["download_url"])
        url = build_repo_url(source, repo)
        if url and url.lower() != result.repo_url:
            urls.add(url.lower())
    disabled_owner_prefixes = tuple(f"{owner_url}/" for owner_url in disabled_owners)
    for url in sorted(urls):
        entry = registry["sources"].setdefault(url, {})
        if url.startswith(disabled_owner_prefixes):
            entry["disabled"] = True
    return urls


def refresh_repo_metadata(
    discovered: dict,
    existing: dict,
    repo_group: int | None = None,
    prefetched: dict[str, dict] | None = None,
) -> tuple[dict, list[tuple[str, str]]]:
    repositories = {
        entry["id"]: dict(existing[entry["id"]])
        for entry in discovered.values()
        if existing.get(entry.get("id"), {}).get("repo")
    }
    warnings = []
    disabled_ids = get_disabled_ids(discovered)
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        prefetched_details: dict[str, dict] = {}
        futures = {}
        for url, entry in discovered.items():
            repo_id = entry.get("id")
            if (
                entry.get("disabled") is True
                or repo_id in disabled_ids
                or not any(entry.get("branchHashes", {}).values())
            ):
                continue
            if prefetched and url in prefetched:
                prefetched_details[url] = prefetched[url]
                continue
            cached = existing.get(repo_id, {})
            if repo_group is not None and cached.get("repo") and zlib.crc32(url.encode()) % REPO_GROUPS != repo_group:
                continue
            etag = entry.get("etag") if url.startswith("https://github.com/") and cached.get("repo") else None
            futures[url] = executor.submit(fetch_repo_details, url, etag)
        for url, details in [
            *prefetched_details.items(),
            *((url, future.result()) for url, future in futures.items()),
        ]:
            entry = discovered[url]
            if details.get("not_modified"):
                details["id"] = entry["id"]
            if details.get("error") or not details.get("id"):
                warnings.append((url, details.get("error") or "Invalid repository data"))
                if details.get("is_404") or details.get("is_451"):
                    branch_hashes = entry.setdefault("branchHashes", {})
                    branch_hashes.update({branch: None for branch in (*DEFAULT_BRANCHES, *branch_hashes)})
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
                warnings.append((url, "Repository is archived"))
    active_ids = {entry.get("id") for entry in discovered.values()}
    repositories = {repo_id: metadata for repo_id, metadata in repositories.items() if repo_id in active_ids}
    for entry in discovered.values():
        branch_hashes = entry.get("branchHashes")
        if not branch_hashes:
            continue
        allowed = set(get_repo_branches(repositories.get(entry.get("id"), {}).get("defaultBranch"), DEFAULT_BRANCHES))
        for branch in list(branch_hashes):
            if branch not in allowed:
                del branch_hashes[branch]
    warnings = [
        (url, message)
        for url, message in warnings
        if discovered[url].get("id") not in disabled_ids
        and (message != "Repository is archived" or repositories.get(discovered[url].get("id"), {}).get("isArchived"))
    ]
    return repositories, warnings


def apply_branch_results(discovered: dict, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed:
            branch_hashes = discovered[result.repo_url].setdefault("branchHashes", {})
            updated_count += result.new_sha is not None or branch_hashes.get(result.branch) is not None
            branch_hashes[result.branch] = result.new_sha
    return updated_count


def update_bundle_metadata(
    discovered: dict,
    previous_discovered: dict,
    repos_data: dict,
    results: list[BranchFetchResult],
    downloads: BundleDownloads,
) -> None:
    previous_preferred: dict[str, str] = {}
    for entry in previous_discovered.values():
        repo_id = entry.get("id")
        if not repo_id:
            continue
        for branch, sha in entry.get("branchHashes", {}).items():
            if sha and (
                repo_id not in previous_preferred
                or _branch_priority(branch) < _branch_priority(previous_preferred[repo_id])
            ):
                previous_preferred[repo_id] = branch
    grouped: dict[str, list[BranchFetchResult]] = {}
    for result in results:
        repo_id = discovered[result.repo_url].get("id")
        if (
            repo_id in repos_data
            and discovered[result.repo_url].get("branchHashes", {}).get(result.branch)
            and not result.error_message
        ):
            grouped.setdefault(repo_id, []).append(result)
    backfill_targets: list[tuple[str, BranchFetchResult, bool, str | None]] = []
    for repo_id, targets in grouped.items():
        metadata = repos_data[repo_id]
        canonical = str(build_repo_url(repo_id.split(":", 1)[0], metadata["repo"])).lower()
        chosen = min(
            targets,
            key=lambda result: (_branch_priority(result.branch), result.repo_url != canonical, result.repo_url),
        )
        expected_public_key = chosen.bundle_data.get("public_key") if chosen.bundle_data else None
        needs_name = not chosen.bundle_name and (
            metadata.get("name") is None or previous_preferred.get(repo_id) != chosen.branch
        )
        needs_signature = bool(expected_public_key and expected_public_key.strip() and "signingKey" not in metadata)
        if chosen.bundle_name:
            metadata["name"] = chosen.bundle_name
        if chosen.mpp_content is not None:
            metadata.setdefault("name", "")
            if chosen.signing_key:
                metadata["signingKey"] = chosen.signing_key
            else:
                metadata.pop("signingKey", None)
        elif needs_name or needs_signature:
            backfill_targets.append((repo_id, chosen, needs_name, expected_public_key))
    if not backfill_targets:
        return

    def read_metadata(
        item: tuple[str, BranchFetchResult, bool, str | None],
    ) -> tuple[str, BranchFetchResult, str | None, str | None, str | None] | None:
        repo_id, chosen, needs_name, expected_public_key = item
        path = MPP_DIR / f"{chosen.target_name}.mpp"
        try:
            content = (
                path.read_bytes()
                if path.is_file()
                else downloads.download(load_json(BUNDLES_DIR / f"{chosen.target_name}.json")["download_url"])
            )
        except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
            print(f"[warning] {chosen.repo_url}: Failed to read bundle metadata: {error}")
            return None
        try:
            signing_key = verify_mpp_signature(content, expected_public_key)
        except ValueError as error:
            return repo_id, chosen, None, None, str(error)
        name = extract_mpp_name(content) or "" if needs_name else None
        return repo_id, chosen, name, signing_key, None

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        for item in executor.map(read_metadata, backfill_targets):
            if item is None:
                continue
            repo_id, chosen, name, signing_key, signature_error = item
            metadata = repos_data[repo_id]
            if signature_error:
                chosen.new_sha = None
                chosen.status_changed = True
                chosen.error_message = signature_error
                chosen.error_category = "bundle"
                discovered[chosen.repo_url].setdefault("branchHashes", {})[chosen.branch] = None
                metadata.pop("signingKey", None)
                continue
            if name is not None:
                metadata["name"] = name
            if signing_key:
                metadata["signingKey"] = signing_key
            else:
                metadata.pop("signingKey", None)


def refresh_bundle_images(
    repos_data: dict,
    repo_ids: Iterable[str],
    repo_group: int | None = None,
    existing: dict | None = None,
) -> tuple[list[str], int]:
    updated_count = 0
    image_errors = []
    image_ids = [
        repo_id
        for repo_id in repo_ids
        if repo_group is None
        or not (existing and "image" in existing.get(repo_id, {}))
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
    repo_group: int | None = None,
    existing: dict | None = None,
) -> int:
    if not os.environ.get("GITHUB_TOKEN"):
        return 0
    github_repos = sorted(
        (repo_id, repos_data[repo_id]["repo"])
        for repo_id in repo_ids
        if repo_id.startswith("github:")
        and "/" in repos_data[repo_id].get("repo", "")
        and (
            repo_group is None
            or not (existing and existing.get(repo_id, {}).get("repo"))
            or zlib.crc32(repo_id.encode()) % REPO_GROUPS == repo_group
        )
    )
    if not github_repos:
        return 0

    def fetch_batch(batch: tuple[tuple[str, str], ...]) -> dict[str, str | None]:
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
                    timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS,
                ).json()
            )["data"]
        except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
            print(f"[warning] Failed to refresh GitHub funding links: {error}")
            return {}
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
        return results

    updated_count = 0
    with ThreadPoolExecutor(max_workers=GITHUB_FUNDING_CONCURRENCY) as executor:
        for batch_results in executor.map(fetch_batch, batched(github_repos, GITHUB_FUNDING_BATCH_SIZE)):
            for repo_id, donate_url in batch_results.items():
                metadata = repos_data[repo_id]
                if donate_url != metadata.get("donate"):
                    updated_count += 1
                    if donate_url:
                        metadata["donate"] = donate_url
                    else:
                        metadata.pop("donate", None)
    return updated_count


def fetch_all_repos(repo_group: int | None = None) -> None:
    if repo_group is not None:
        repo_group %= REPO_GROUPS
    registry = load_json(REPOS_JSON_PATH)
    initial_sources = REPOSITORY_REGISTRY.validate_python(registry)["sources"]
    discovered = registry["sources"]
    disabled_owners = apply_source_config(registry, SOURCES.validate_python(load_json(CUSTOM_JSON_PATH)))
    if not discovered:
        raise ValueError("No discovered repositories; fetch stopped")
    initial_repos = registry["repositories"]
    disabled_ids = get_disabled_ids(discovered)
    BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    MPP_DIR.mkdir(parents=True, exist_ok=True)
    tasks: list[tuple[str, str, str, str | None]] = []
    pending = list(discovered)
    processed = set()
    probed = set()
    probed_details: dict[str, dict] = {}
    download_urls = set()
    results = []
    downloads = BundleDownloads()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        while pending or tasks:
            for url in pending:
                processed.add(url)
                entry = discovered[url]
                if entry.get("disabled") is True or entry.get("id") in disabled_ids:
                    continue
                if (
                    repo_group is not None
                    and "branchHashes" in entry
                    and not any(entry["branchHashes"].values())
                    and zlib.crc32(url.encode()) % REPO_GROUPS != repo_group
                ):
                    continue
                source, repo = parse_repo_url(url)
                if source is None or repo is None:
                    continue
                default_branch = initial_repos.get(entry.get("id"), {}).get("defaultBranch")
                for branch in get_repo_branches(default_branch, DEFAULT_BRANCHES):
                    tasks.append((source, repo, branch, entry.get("branchHashes", {}).get(branch)))
            print(f"Processing {len(tasks)} branch targets...")
            futures = (executor.submit(process_repo_branch, *task, bundle_downloads=downloads) for task in tasks)
            batch = [future.result() for future in as_completed(futures)]
            tasks = []
            results.extend(batch)
            download_urls.update(add_download_repositories(registry, batch, disabled_owners))
            pending = sorted(download_urls - processed)
            if pending:
                continue
            results_by_url: dict[str, list[BranchFetchResult]] = {}
            for result in results:
                results_by_url.setdefault(result.repo_url, []).append(result)
            probe_urls = [
                url
                for url in sorted(processed - probed)
                if not discovered[url].get("disabled")
                and not discovered[url].get("id")
                and "branchHashes" not in discovered[url]
                and (url_results := results_by_url.get(url))
                and all(
                    result.status_changed and result.new_sha is None and result.error_category == "metadata"
                    for result in url_results
                )
            ]
            probed.update(probe_urls)
            for url, future in {url: executor.submit(fetch_repo_details, url) for url in probe_urls}.items():
                details = future.result()
                if details.get("error") or not details.get("id"):
                    continue
                discovered[url]["id"] = details["id"]
                if details["id"] in disabled_ids:
                    continue
                probed_details[url] = details
                default_branch = details.get("default_branch")
                if default_branch and default_branch not in DEFAULT_BRANCHES:
                    source, repo = parse_repo_url(url)
                    if source is not None and repo is not None:
                        tasks.append((source, repo, default_branch, None))
    verify_bundle_downloads(results, downloads, repo_group)
    results.sort(key=lambda result: (result.repo_url, _branch_priority(result.branch)))
    save_branch_files(results, registry)
    run_bundle_parser([result for result in results if result.needs_parse])
    updated_count = apply_branch_results(discovered, results)
    scope = "all groups" if repo_group is None else f"group {repo_group + 1}/{REPO_GROUPS}"
    print(f"Refreshing repository metadata: {scope}.")
    repos_data, repository_warnings = refresh_repo_metadata(discovered, initial_repos, repo_group, probed_details)
    update_bundle_metadata(discovered, initial_sources, repos_data, results, downloads)
    disabled_ids = get_disabled_ids(discovered)
    active_ids = {
        entry["id"]
        for entry in discovered.values()
        if entry.get("id") in repos_data
        and entry["id"] not in disabled_ids
        and any(entry.get("branchHashes", {}).values())
    }
    image_errors, updated_images = refresh_bundle_images(repos_data, active_ids, repo_group, initial_repos)
    updated_count += updated_images + refresh_github_funding_links(repos_data, active_ids, repo_group, initial_repos)
    registry["repositories"] = dict(sorted(repos_data.items()))
    save_json(REPOS_JSON_PATH, registry)
    errors = collect_fetch_errors(results)
    errors["image"].extend(image_errors)
    errors["repo_metadata"].extend(f"{url}: {message}" for url, message in dict.fromkeys(repository_warnings))
    total_repo_count = len({result.repo_url for result in results})
    successful_repo_count = len(
        {
            result.repo_url
            for result in results
            if discovered[result.repo_url].get("branchHashes", {}).get(result.branch) and not result.error_message
        }
    )
    summary_sections = [f"## 📥 Fetch ({successful_repo_count}/{total_repo_count}):"]
    for category, title in FETCH_ERROR_SECTIONS.items():
        if not errors[category]:
            continue
        sorted_errors = sorted(errors[category], key=str.lower)
        print(f"[warning] {title}: {len(sorted_errors)} repositories with issues")
        content = "\n".join(f"- {error}" for error in sorted_errors)
        summary_sections.append(
            format_summary_section(
                title, content, len(sorted_errors), display="details-open" if category == "patch_list" else "details"
            )
        )
    append_step_summary("\n\n".join(summary_sections))
    print(f"Fetch completed. Updated {updated_count} targets.")


def run() -> None:
    state = load_json(STATE_PATH)
    UPDATE_STATE.validate_python(state)
    repo_group = state.get("nextRepoGroup", 0)
    fetch_all_repos(repo_group)
    state["nextRepoGroup"] = (repo_group + 1) % REPO_GROUPS
    save_json(STATE_PATH, state)
