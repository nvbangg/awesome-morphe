# Copyright (c) 2026 nvbangg (github.com/nvbangg)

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

from common.constants import (
    BUNDLES_DIR,
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    DEFAULT_BRANCHES,
    DISCOVERY_JSON_PATH,
    PATCHES_DIR,
    REPOS_JSON_PATH,
    SCRIPTS_DIR,
    STATE_PATH,
    UNAVAILABLE_HTTP_CODES,
)
from common.files import load_json, save_json
from common.http import request
from common.images import extract_accent_color, fetch_icon_color, fetch_icon_colors, normalize_image_url
from common.models import (
    BUNDLE_MANIFEST,
    DISCOVERY,
    REPOSITORIES,
    SOURCES,
    UPDATE_STATE,
    BundleManifest,
    DiscoveryState,
)
from common.repositories import (
    build_raw_url,
    build_repo_url,
    bundle_file_stem,
    fetch_repo_details,
    get_repository_api,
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
DOWNLOAD_PROVIDER = "bundle-downloads"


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


def get_remote_file_hash(url: str, source: str, fallback: str | None = None) -> str:
    response = request(url, HASH_REQUEST_HEADERS, "HEAD")
    header_name = "ETag" if get_repository_api(source) == "github" else "x-gitlab-content-sha256"
    if remote_hash := response.headers.get(header_name):
        return remote_hash.removeprefix("W/").strip('"')
    if fallback is not None:
        return fallback
    raise ValueError(f"Missing `{header_name}` header")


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
    bundle_content = None
    try:
        if get_repository_api(source) in ("github", "gitea"):
            remote_sha, bundle_content = get_conditional_file(bundle_url, current_sha)
        else:
            remote_sha = get_remote_file_hash(bundle_url, source)
    except httpx2.HTTPStatusError as error:
        return failed(
            str(error),
            "metadata",
            error.response.status_code in UNAVAILABLE_HTTP_CODES,
        )
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        return failed(str(error), "metadata")

    if not remote_sha:
        return failed(
            "Metadata hash is unavailable",
            "metadata",
            True,
        )
    try:
        if bundle_content is None and remote_sha != current_sha:
            bundle_content = request(bundle_url).content
    except httpx2.HTTPStatusError as error:
        return failed(
            str(error),
            "metadata",
            error.response.status_code in UNAVAILABLE_HTTP_CODES,
        )
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL) as error:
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
        if urllib.parse.urlsplit(mpp_url).path.lower().endswith(".rvp"):
            return failed("Download filename must end with `.mpp`", "bundle", True)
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
        bundle_data=bundle_data,
        patches_content=patches_content,
        mpp_content=mpp_content,
    )


def save_branch_files(results: list[BranchFetchResult], registry: DiscoveryState) -> None:
    pending = [result for result in results if result.mpp_content is not None]
    if not pending:
        return
    for result in pending:
        registry["repositories"][result.repo_url].setdefault("branchHashes", {})[result.branch] = None
    save_json(DISCOVERY_JSON_PATH, DISCOVERY.validate_python(registry))
    for result in pending:
        save_json(BUNDLES_DIR / f"{result.target_name}.json", result.bundle_data)
        assert result.mpp_content is not None
        (MPP_DIR / f"{result.target_name}.mpp").write_bytes(result.mpp_content)
        if result.patches_content is not None:
            (PATCHES_DIR / f"{result.target_name}.json").write_bytes(result.patches_content)


def verify_bundle_downloads(results: list[BranchFetchResult], downloads: BundleDownloads) -> None:
    targets = [result for result in results if result.verification_url]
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


def process_image(
    source: str, repo: str, current_image: str | None, current_color: str | None = None
) -> tuple[str | None, str | None, str | None]:
    repo_url = build_repo_url(source, repo)
    try:
        image_url = build_raw_url(source, repo, "main", "patches-bundle.png")
        if get_repository_api(source) == "gitea" and image_url:
            remote_sha, content = get_conditional_file(image_url, current_image)
        else:
            remote_sha = get_remote_file_hash(image_url, source, "exists") if image_url else None
            content = None
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        if isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in UNAVAILABLE_HTTP_CODES:
            return None, current_color if not current_image else None, None
        return current_image, current_color, f"{repo_url}: {error}"
    if remote_sha != current_image and image_url:
        current_color, _ = extract_accent_color(content) if content is not None else fetch_icon_color(image_url)
    return remote_sha, current_color, None


def collect_fetch_errors(results: Iterable[BranchFetchResult]) -> dict[str, list[str]]:
    errors = {category: [] for category in FETCH_ERROR_SECTIONS}
    grouped_results: dict[tuple[str, str], list[BranchFetchResult]] = {}
    for result in results:
        grouped_results.setdefault((result.source, result.repo), []).append(result)
    expected_branches = set(DEFAULT_BRANCHES)
    for (source, repo), branch_results in grouped_results.items():
        if {result.branch for result in branch_results} != expected_branches or any(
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
            for result in sorted(branch_results, key=lambda result: DEFAULT_BRANCHES.index(result.branch)):
                assert result.error_category is not None
                category_errors.setdefault(result.error_category, []).append(
                    f"({result.branch}) {result.error_message}"
                )
            for category, reasons in category_errors.items():
                errors[category].append(f"{repo_url}: {'; '.join(reasons)}")
    return errors


def add_download_repositories(
    registry: DiscoveryState, results: list[BranchFetchResult], disabled_owners: set[str]
) -> set[str]:
    urls = set()
    for result in results:
        bundle_data = result.bundle_data
        if bundle_data is None and result.new_sha:
            bundle_data = load_json(BUNDLES_DIR / f"{result.target_name}.json")
        if not bundle_data:
            continue
        source, repo = parse_repo_url(bundle_data["download_url"])
        url = build_repo_url(source, repo)
        if url and url.lower() != result.repo_url:
            urls.add(url.lower())
    for url in sorted(urls):
        entry = registry["repositories"].setdefault(url, {})
        if any(url.startswith(f"{owner_url}/") for owner_url in disabled_owners):
            entry["enabled"] = False
    return urls


def refresh_repo_metadata(
    discovered: dict, existing: dict, repo_group: int | None = None
) -> tuple[dict, list[tuple[str, str]]]:
    repositories = {
        entry["id"]: dict(existing[entry["id"]])
        for entry in discovered.values()
        if existing.get(entry.get("id"), {}).get("repo")
    }
    warnings = []
    disabled_ids = {entry["id"] for entry in discovered.values() if entry.get("enabled") is False and entry.get("id")}
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = {}
        for url, entry in discovered.items():
            repo_id = entry.get("id")
            if (
                entry.get("enabled") is False
                or repo_id in disabled_ids
                or not any(entry.get("branchHashes", {}).get(branch) for branch in DEFAULT_BRANCHES)
            ):
                continue
            cached = existing.get(repo_id, {})
            if repo_group is not None and repo_id and zlib.crc32(url.encode()) % REPO_GROUPS != repo_group:
                continue
            etag = entry.get("etag") if url.startswith("https://github.com/") and cached.get("repo") else None
            futures[url] = (
                executor.submit(fetch_repo_details, url, etag) if etag else executor.submit(fetch_repo_details, url)
            )
        for url, future in futures.items():
            entry = discovered[url]
            details = future.result()
            if details.get("not_modified"):
                details["id"] = entry["id"]
            if details.get("error") or not details.get("id"):
                warnings.append((url, details.get("error") or "Invalid repository data"))
                if details.get("is_404") or details.get("is_451"):
                    entry.setdefault("branchHashes", {}).update({branch: None for branch in DEFAULT_BRANCHES})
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
                metadata.update(
                    repo=details["full_name"],
                    description=details.get("description") or "",
                    avatarUrl=normalize_image_url(details.get("avatar_url")),
                    stars=details.get("stars", 0),
                )
                if details.get("is_archived"):
                    metadata["isArchived"] = True
                else:
                    metadata.pop("isArchived", None)
            if metadata.get("isArchived"):
                warnings.append((url, "Repository is archived"))
    active_ids = {entry.get("id") for entry in discovered.values()}
    warnings = [
        (url, message)
        for url, message in warnings
        if discovered[url].get("id") not in disabled_ids
        and (message != "Repository is archived" or repositories.get(discovered[url].get("id"), {}).get("isArchived"))
    ]
    return {repo_id: metadata for repo_id, metadata in repositories.items() if repo_id in active_ids}, warnings


def apply_branch_results(discovered: dict, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed:
            branch_hashes = discovered[result.repo_url].setdefault("branchHashes", {})
            updated_count += result.new_sha is not None or branch_hashes.get(result.branch) is not None
            branch_hashes[result.branch] = result.new_sha
    return updated_count


def update_bundle_names(
    discovered: dict,
    previous_discovered: dict,
    repos_data: dict,
    results: list[BranchFetchResult],
    downloads: BundleDownloads,
) -> None:
    previous_preferred = {}
    for branch in DEFAULT_BRANCHES:
        for entry in previous_discovered.values():
            if entry.get("id") and entry.get("branchHashes", {}).get(branch):
                previous_preferred.setdefault(entry["id"], branch)
    grouped: dict[str, list[BranchFetchResult]] = {}
    for result in results:
        repo_id = discovered[result.repo_url].get("id")
        if (
            repo_id in repos_data
            and discovered[result.repo_url].get("branchHashes", {}).get(result.branch)
            and not result.error_message
        ):
            grouped.setdefault(repo_id, []).append(result)
    for repo_id, targets in grouped.items():
        metadata = repos_data[repo_id]
        canonical = str(build_repo_url(repo_id.split(":", 1)[0], metadata["repo"])).lower()
        chosen = min(
            targets,
            key=lambda result: (DEFAULT_BRANCHES.index(result.branch), result.repo_url != canonical, result.repo_url),
        )
        if chosen.bundle_name:
            metadata["name"] = chosen.bundle_name
        elif chosen.mpp_content is not None:
            metadata.setdefault("name", "")
        elif metadata.get("name") is None or previous_preferred.get(repo_id) != chosen.branch:
            path = MPP_DIR / f"{chosen.target_name}.mpp"
            try:
                content = (
                    path.read_bytes()
                    if path.is_file()
                    else downloads.download(load_json(BUNDLES_DIR / f"{chosen.target_name}.json")["download_url"])
                )
                metadata["name"] = extract_mpp_name(content) or ""
            except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
                print(f"[warning] {chosen.repo_url}: Failed to read bundle name: {error}")


def refresh_bundle_images(repos_data: dict, repo_ids: Iterable[str], initial_repos: dict) -> tuple[list[str], int]:
    updated_count = 0
    image_errors = []
    avatar_targets = {}
    image_ids = list(repo_ids)
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = [
            executor.submit(
                process_image,
                repo_id.split(":", 1)[0],
                repos_data[repo_id]["repo"],
                repos_data[repo_id].get("image"),
                repos_data[repo_id].get("accentColor"),
            )
            for repo_id in image_ids
        ]
        for repo_id, future in zip(image_ids, futures):
            image_sha, accent_color, error = future.result()
            if image_sha != repos_data[repo_id].get("image"):
                repos_data[repo_id]["image"] = image_sha
                updated_count += 1
            metadata = repos_data[repo_id]
            if accent_color:
                metadata["accentColor"] = accent_color
            else:
                metadata.pop("accentColor", None)
            previous = initial_repos.get(repo_id, {})
            if not image_sha and (previous.get("image") or metadata.get("avatarUrl") != previous.get("avatarUrl")):
                metadata.pop("accentColor", None)
                if avatar_url := metadata.get("avatarUrl"):
                    avatar_targets[repo_id] = avatar_url
            if error:
                image_errors.append(error)
    avatar_colors = fetch_icon_colors(avatar_targets.values())
    for repo_id, url in avatar_targets.items():
        if color := avatar_colors.get(url):
            repos_data[repo_id]["accentColor"] = color
    return image_errors, updated_count


def fetch_all_repos(repo_group: int | None = None) -> None:
    if repo_group is not None:
        repo_group %= REPO_GROUPS
    initial_discovery = load_json(DISCOVERY_JSON_PATH, {"providers": {}, "repositories": {}})
    registry = DISCOVERY.validate_python(initial_discovery)
    discovered = registry["repositories"]
    if not discovered:
        raise ValueError("No discovered repositories; fetch stopped")
    initial_repos = REPOSITORIES.validate_python(load_json(REPOS_JSON_PATH))
    disabled_ids = {entry["id"] for entry in discovered.values() if entry.get("enabled") is False and entry.get("id")}
    disabled_owners = {
        url.lower().rstrip("/")
        for url, config in SOURCES.validate_python(load_json(CUSTOM_JSON_PATH)).items()
        if config.get("enabled") is False and "/" not in urllib.parse.urlsplit(url).path.strip("/")
    }
    BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    MPP_DIR.mkdir(parents=True, exist_ok=True)
    pending = list(discovered)
    processed = set()
    download_urls = set()
    results = []
    total_target_count = 0
    downloads = BundleDownloads()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        while pending:
            tasks = []
            for url in pending:
                processed.add(url)
                entry = discovered[url]
                if entry.get("enabled") is False or entry.get("id") in disabled_ids:
                    continue
                source, repo = parse_repo_url(url)
                if source is None or repo is None:
                    continue
                for branch in DEFAULT_BRANCHES:
                    tasks.append((source, repo, branch, entry.get("branchHashes", {}).get(branch)))
            print(f"Processing {len(tasks)} branch targets...")
            total_target_count += len(tasks)
            futures = (executor.submit(process_repo_branch, *task, bundle_downloads=downloads) for task in tasks)
            batch = [future.result() for future in as_completed(futures)]
            results.extend(batch)
            download_urls.update(add_download_repositories(registry, batch, disabled_owners))
            pending = sorted(download_urls - processed)
    registry["providers"][DOWNLOAD_PROVIDER] = sorted(download_urls)
    verify_bundle_downloads(results, downloads)
    results.sort(key=lambda result: (result.repo_url, DEFAULT_BRANCHES.index(result.branch)))
    save_branch_files(results, registry)
    run_bundle_parser([result for result in results if result.needs_parse])
    updated_count = apply_branch_results(discovered, results)
    scope = "all groups" if repo_group is None else f"group {repo_group + 1}/{REPO_GROUPS}"
    print(f"Refreshing repository metadata: {scope}.")
    repos_data, repository_warnings = refresh_repo_metadata(discovered, initial_repos, repo_group)
    update_bundle_names(discovered, initial_discovery["repositories"], repos_data, results, downloads)
    disabled_ids = {entry["id"] for entry in discovered.values() if entry.get("enabled") is False and entry.get("id")}
    image_ids = {
        entry["id"]
        for entry in discovered.values()
        if entry.get("id") in repos_data
        and entry["id"] not in disabled_ids
        and any(entry.get("branchHashes", {}).get(branch) for branch in DEFAULT_BRANCHES)
    }
    image_errors, updated_images = refresh_bundle_images(repos_data, image_ids, initial_repos)
    updated_count += updated_images
    if repos_data != initial_repos:
        save_json(REPOS_JSON_PATH, REPOSITORIES.validate_python(dict(sorted(repos_data.items()))))
    save_json(DISCOVERY_JSON_PATH, DISCOVERY.validate_python(registry))
    errors = collect_fetch_errors(results)
    errors["image"].extend(image_errors)
    errors["repo_metadata"].extend(f"{url}: {message}" for url, message in dict.fromkeys(repository_warnings))
    total_repo_count = total_target_count // len(DEFAULT_BRANCHES)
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
    state = UPDATE_STATE.validate_python(load_json(STATE_PATH))
    repo_group = state.get("nextRepoGroup", 0)
    fetch_all_repos(repo_group)
    state["nextRepoGroup"] = (repo_group + 1) % REPO_GROUPS
    save_json(STATE_PATH, UPDATE_STATE.validate_python(state))
