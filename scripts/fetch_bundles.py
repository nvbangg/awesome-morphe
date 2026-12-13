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
from email.message import Message
from http import HTTPStatus
from threading import Lock

import httpx2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from common.constants import (
    BUNDLES_DIR,
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    DEFAULT_BRANCHES,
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
from common.log import append_step_summary, format_summary, log_block, log_group, report_group
from common.models import (
    BUNDLE_MANIFEST,
    REPOSITORY_REGISTRY,
    SOURCES,
    UPDATE_STATE,
    BranchState,
    BundleManifest,
    RepositoryRegistry,
    UpdateState,
)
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
HASH_REQUEST_HEADERS = {"Accept-Encoding": "identity"}
ARCHIVED_REPOSITORY_MESSAGE = "Repository is archived"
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
        registry["sources"][result.repo_url].setdefault("branches", {})[result.branch] = None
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
    repo_group: int,
) -> None:
    targets = [
        result
        for result in results
        if result.verification_url and zlib.crc32(result.repo_url.encode()) % REPO_GROUPS == repo_group
    ]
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
    with log_block(f"[fetch-bundles] Parsing {len(targets)} bundles..."):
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
        if output_name in successful_files and (PATCHES_DIR / output_name).is_file():
            parsed_count += 1
            continue
        target.new_sha = None
        target.bundle_name = None
        target.error_category = "patch_list"
        target.error_message = "Failed to generate `patches-list.json`"
    print(f"[fetch-bundles] Parsed {parsed_count}/{len(targets)} bundles")


def _split_fetch_errors(results: Iterable[BranchFetchResult]) -> tuple[list[str], list[str]]:
    ignored: list[str] = []
    issues: list[str] = []
    for result in results:
        if not result.error_message:
            continue
        entry = f"{result.repo_url} ({result.branch}): {result.error_message}"
        if result.status_changed or result.error_category == "patch_list":
            ignored.append(entry)
        else:
            issues.append(entry)
    return ignored, issues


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


def apply_branch_results(discovered: dict, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed:
            branches = discovered[result.repo_url].setdefault("branches", {})
            updated_count += result.new_sha is not None or branches.get(result.branch) is not None
            branch: BranchState | None = None
            if result.new_sha is not None:
                branch = {"hash": result.new_sha, "name": result.bundle_name or ""}
                if result.signing_key:
                    branch["signingKey"] = result.signing_key
            branches[result.branch] = branch
    return updated_count


def fetch_branches(registry: RepositoryRegistry, repo_group: int) -> None:
    discovered = registry["sources"]
    disabled_owners = apply_source_config(registry, SOURCES.validate_python(load_json(CUSTOM_JSON_PATH)))
    if not discovered:
        raise ValueError("No discovered repositories; fetch stopped")
    initial_repos = registry["repositories"]
    disabled_ids = get_disabled_ids(discovered)
    BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    MPP_DIR.mkdir(parents=True, exist_ok=True)
    pending = list(discovered)
    processed = set()
    download_urls = set()
    results = []
    downloads = BundleDownloads()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        while pending:
            tasks: list[tuple[str, str, str, str | None]] = []
            for url in pending:
                processed.add(url)
                entry = discovered[url]
                if entry.get("disabled") is True or entry.get("id") in disabled_ids:
                    continue
                default_branch = initial_repos.get(entry.get("id"), {}).get("defaultBranch")
                if (
                    "branches" in entry
                    and not any(entry["branches"].values())
                    and (not default_branch or default_branch in entry["branches"])
                    and zlib.crc32(url.encode()) % REPO_GROUPS != repo_group
                ):
                    continue
                source, repo = parse_repo_url(url)
                if source is None or repo is None:
                    continue
                for branch in get_repo_branches(default_branch, DEFAULT_BRANCHES):
                    tasks.append(
                        (
                            source,
                            repo,
                            branch,
                            branch_state["hash"] if (branch_state := entry.get("branches", {}).get(branch)) else None,
                        )
                    )
            print(f"[fetch-bundles] Checking {len(tasks)} branch targets...")
            futures = (executor.submit(process_repo_branch, *task, bundle_downloads=downloads) for task in tasks)
            batch = [future.result() for future in as_completed(futures)]
            results.extend(batch)
            download_urls.update(add_download_repositories(registry, batch, disabled_owners))
            pending = sorted(download_urls - processed)
    verify_bundle_downloads(results, downloads, repo_group)
    results.sort(key=lambda result: (result.repo_url, result.branch))
    save_branch_files(results, registry)
    run_bundle_parser([result for result in results if result.needs_parse])
    updated_count = apply_branch_results(discovered, results)
    save_json(REPOS_JSON_PATH, registry)
    ignored, issues = _split_fetch_errors(results)
    issues = sorted(set(issues), key=str.lower)
    summary = report_group("fetch-bundles", "Errors", issues)
    log_group("[fetch-bundles] Ignored logs", sorted(ignored, key=str.lower))
    append_step_summary(format_summary("📥 Fetch bundles", summary, len(issues)))
    print(f"[fetch-bundles] Done: {updated_count} targets updated")


def run(registry: RepositoryRegistry | None = None, state: UpdateState | None = None) -> None:
    if registry is None:
        registry = load_json(REPOS_JSON_PATH)
        REPOSITORY_REGISTRY.validate_python(registry)
    if state is None:
        state = load_json(STATE_PATH)
        UPDATE_STATE.validate_python(state)
    repo_group = state.get("nextBundleGroup", 0) % REPO_GROUPS
    fetch_branches(registry, repo_group)
    state["nextBundleGroup"] = (repo_group + 1) % REPO_GROUPS
    save_json(STATE_PATH, state)
