import hashlib
import io
import json
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import httpx2
import pytest
from pydantic import ValidationError

import fetch as bundle_fetch
from common.constants import DEFAULT_BRANCHES
from common.files import load_json, save_json
from common.repositories import build_raw_url, build_repo_url

PATCH_LIST_BARRIER_TIMEOUT_SECONDS = 5
DOWNLOAD_WAIT_TIMEOUT_SECONDS = 5
HTTP_NOT_FOUND = 404


class TestConditionalFile:
    @pytest.fixture(autouse=True)
    def prepare(self, block_network) -> None:
        url = build_raw_url("github", "owner/alpha", "main", "patches-bundle.json")
        assert url is not None
        self.url = url
        self.open_url = block_network
        self.open_url.side_effect = None
        self.response = httpx2.Response(
            200,
            headers={"ETag": '"new-hash"'},
            content=b'{"download_url": "bundle.mpp"}',
        )
        self.open_url.return_value = self.response

    @pytest.mark.parametrize("etag", ('"new-hash"', 'W/"new-hash"'))
    def test_changed_metadata_uses_one_conditional_get_with_response_etag(self, etag) -> None:
        self.response.headers["ETag"] = etag
        result = bundle_fetch.get_conditional_file(self.url, "old-hash")
        assert result == ("new-hash", self.response.content)
        self.open_url.assert_called_once()
        request = self.open_url.call_args.args[0]
        assert request.method == "GET"
        assert request.headers["Accept-Encoding"] == "identity"
        assert request.headers["If-None-Match"] == '"old-hash"'

    def test_unconfirmed_metadata_uses_unconditional_get(self) -> None:
        bundle_fetch.get_conditional_file(self.url, None)
        assert self.open_url.call_args.args[0].headers.get("If-None-Match") is None

    def test_not_modified_preserves_hash_without_returning_body(self) -> None:
        self.open_url.return_value = httpx2.Response(304)
        assert bundle_fetch.get_conditional_file(self.url, "old-hash") == (
            "old-hash",
            None,
        )
        self.open_url.assert_called_once()

    def test_missing_etag_uses_content_hash(self) -> None:
        self.response.headers.clear()
        assert bundle_fetch.get_conditional_file(self.url, None) == (
            hashlib.sha256(self.response.content).hexdigest(),
            self.response.content,
        )


@pytest.mark.parametrize("failure", (None, httpx2.ConnectError("Download failed")))
def test_concurrent_targets_share_download_without_blocking_other_urls(
    failure: BaseException | None,
) -> None:
    shared_url = "https://example.com/shared.mpp"
    other_url = "https://example.com/other.mpp"
    download_started = threading.Event()
    release_download = threading.Event()
    downloads = bundle_fetch.BundleDownloads()

    def download(url: str) -> httpx2.Response:
        if url == shared_url:
            download_started.set()
            assert release_download.wait(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS)
            if failure is not None:
                raise failure
        return httpx2.Response(200, content=url.encode())

    with (
        patch.object(bundle_fetch, "request", side_effect=download) as request,
        ThreadPoolExecutor(max_workers=3) as executor,
    ):
        first = executor.submit(downloads.download, shared_url)
        try:
            assert download_started.wait(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS)
            second = executor.submit(downloads.download, shared_url)
            other = executor.submit(downloads.download, other_url)
            assert other.result(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS) == other_url.encode()
        finally:
            release_download.set()
        for result in (first, second):
            if failure is None:
                assert result.result(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS) == shared_url.encode()
            else:
                with pytest.raises(type(failure)) as raised:
                    result.result(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS)
                assert raised.value is failure
    assert request.call_count == 2


def test_repository_lookup_is_shared_without_blocking_other_urls() -> None:
    shared_url = "https://github.com/owner/old"
    other_url = "https://github.com/owner/other"
    details = {"full_name": "owner/new"}
    started = threading.Event()
    release = threading.Event()
    cache = bundle_fetch.RepositoryDetails()

    def lookup(url: str) -> dict:
        if url == shared_url:
            started.set()
            assert release.wait(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS)
        return details

    with (
        patch.object(bundle_fetch, "fetch_repo_details", side_effect=lookup) as request,
        ThreadPoolExecutor(max_workers=3) as executor,
    ):
        first = executor.submit(cache.get, shared_url)
        try:
            assert started.wait(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS)
            second = executor.submit(cache.get, shared_url.upper())
            other = executor.submit(cache.get, other_url)
            assert other.result(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS) == details
        finally:
            release.set()
        assert first.result(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS) == details
        assert second.result(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS) == details
    assert request.call_count == 2


class TestBundleFetch:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context, http_error) -> None:
        self.patch_context = patch_context
        self.http_error = http_error
        self.root = tmp_path
        self.parser_dir = self.root / "bundle-parser"
        self.parser_dir.mkdir()
        self.bundles_dir = self.root / "bundles"
        self.patches_dir = self.root / "patches"
        self.mpp_dir = self.parser_dir / "mpp"
        self.repos_path = self.root / "repos.json"
        self.updated_path = self.parser_dir / "updated_files.txt"
        self.parsed_path = self.parser_dir / "parsed_files.txt"
        self.initial_repos: dict[str, dict] = {
            "github:1": {
                "repo": "owner/alpha",
                "stars": 1,
                "description": "",
                "avatarUrl": "",
                "name": "Alpha old",
                "main": "main-old",
                "dev": "dev-old",
                "image": "image-old",
            }
        }
        self.patch_context.enter_context(
            patch.object(
                bundle_fetch,
                "fetch_repo_details",
                side_effect=lambda url: {
                    "id": "github:1" if url.endswith("owner/alpha") else "github:2",
                    "full_name": "owner/alpha",
                    "stars": 1,
                },
            )
        )
        self.discovery_path = self.root / "discovery.json"
        save_json(self.repos_path, self.initial_repos)
        save_json(self.discovery_path, {"providers": {}, "repositories": {"https://github.com/owner/alpha": {}}})
        self.bundle_data = {
            "version": "1.0.0",
            "download_url": "https://github.com/owner/alpha/releases/download/latest/bundle.mpp",
        }
        self.patches_data = {"version": "1.0.0", "patches": [{"name": "Valid patch"}]}
        mpp_buffer = io.BytesIO()
        with zipfile.ZipFile(mpp_buffer, "w") as archive:
            archive.writestr("META-INF/MANIFEST.MF", "Name: Alpha new\n")
        self.mpp_bytes = mpp_buffer.getvalue()
        self.responses: dict[str, bytes | Exception] = {self.bundle_data["download_url"]: self.mpp_bytes}
        for branch in DEFAULT_BRANCHES:
            self.responses[self.url(branch, "patches-bundle.json")] = json.dumps(self.bundle_data).encode()
            self.responses[self.url(branch, "patches-list.json")] = json.dumps(self.patches_data).encode()
        self.patch_context.enter_context(
            patch.multiple(
                bundle_fetch,
                BUNDLE_PARSER_DIR=self.parser_dir,
                BUNDLES_DIR=self.bundles_dir,
                PATCHES_DIR=self.patches_dir,
                MPP_DIR=self.mpp_dir,
                REPOS_JSON_PATH=self.repos_path,
                DISCOVERY_JSON_PATH=self.discovery_path,
                UPDATED_FILES_PATH=self.updated_path,
                PARSED_FILES_PATH=self.parsed_path,
                DEFAULT_BRANCHES=("main",),
            )
        )
        self.fetch_request = self.patch_context.enter_context(
            patch.object(bundle_fetch, "request", side_effect=self.download)
        )
        self.fetch_hash = MagicMock(return_value="main-new")
        self.image_hash = MagicMock(return_value="image-old")
        self.head_request = MagicMock(return_value=httpx2.Response(200))

        def file_hash(url: str, source: str, fallback: str | None = None) -> str:
            if url.endswith("patches-bundle.png"):
                return self.image_hash(url, source, fallback)
            return self.fetch_hash(url, source)

        self.patch_context.enter_context(patch.object(bundle_fetch, "get_remote_file_hash", side_effect=file_hash))
        self.github_metadata_request = self.patch_context.enter_context(
            patch.object(bundle_fetch, "get_conditional_file", side_effect=self.github_metadata)
        )
        self.patch_context.enter_context(patch.object(bundle_fetch, "append_step_summary"))
        self.run_process = self.patch_context.enter_context(patch.object(bundle_fetch.subprocess, "run"))

    def save_repos(self, repositories: dict) -> None:
        save_json(self.repos_path, repositories)

    def url(self, branch: str, filename: str) -> str:
        url = build_raw_url("github", "owner/alpha", branch, filename)
        assert url is not None
        return url

    def download(self, url: str, method: str = "GET") -> httpx2.Response:
        if method == "HEAD":
            return self.head_request(url)
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return httpx2.Response(200, content=response)

    def github_metadata(self, url: str, current_sha: str | None) -> tuple[str, bytes | None]:
        remote_sha = self.fetch_hash(url, "github")
        if current_sha and remote_sha == current_sha:
            return (current_sha, None)
        return (remote_sha, self.fetch_request(url).content)

    def seed_target(self) -> dict[Path, bytes]:
        old_contents = {
            self.bundles_dir / "github-1-main.json": json.dumps({**self.bundle_data, "version": "old"}).encode(),
            self.patches_dir / "github-1-main.json": b'{"patches": [{"name": "Old patch"}]}',
            self.mpp_dir / "github-1-main.mpp": b"old mpp",
        }
        for path, content in old_contents.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return old_contents

    def test_patch_lists_download_concurrently_and_keep_targets_separate(self) -> None:
        barrier = threading.Barrier(len(DEFAULT_BRANCHES))
        patch_urls = {self.url(branch, "patches-list.json") for branch in DEFAULT_BRANCHES}

        def download(url: str) -> httpx2.Response:
            if url in patch_urls:
                assert threading.current_thread() is not threading.main_thread()
                barrier.wait(timeout=PATCH_LIST_BARRIER_TIMEOUT_SECONDS)
            return self.download(url)

        self.fetch_request.side_effect = download
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-new"
        self.updated_path.write_text("mpp/stale.mpp", encoding="utf-8")
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        for branch in DEFAULT_BRANCHES:
            file_prefix = f"github-1-{branch}"
            assert load_json(self.bundles_dir / f"{file_prefix}.json") == self.bundle_data
            assert load_json(self.patches_dir / f"{file_prefix}.json") == self.patches_data
            assert (self.mpp_dir / f"{file_prefix}.mpp").read_bytes() == self.mpp_bytes
        updated_repo = load_json(self.repos_path)["github:1"]
        assert updated_repo["name"] == "Alpha new"
        for branch in DEFAULT_BRANCHES:
            assert updated_repo[branch] == f"{branch}-new"
        assert not self.updated_path.exists()
        self.run_process.assert_not_called()
        assert self.fetch_request.call_args_list.count(call(self.bundle_data["download_url"])) == 1

    def test_different_bundle_urls_are_downloaded_separately(self) -> None:
        dev_bundle_data = {
            **self.bundle_data,
            "download_url": "https://github.com/owner/alpha/releases/download/dev/bundle.mpp",
        }
        self.responses[self.url("dev", "patches-bundle.json")] = json.dumps(dev_bundle_data).encode()
        self.responses[dev_bundle_data["download_url"]] = self.mpp_bytes
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        for url in (self.bundle_data["download_url"], dev_bundle_data["download_url"]):
            assert self.fetch_request.call_args_list.count(call(url)) == 1
        for branch in DEFAULT_BRANCHES:
            assert (self.mpp_dir / f"github-1-{branch}.mpp").read_bytes() == self.mpp_bytes

    def test_bundle_downloads_are_not_reused_between_fetch_runs(self) -> None:
        bundle_fetch.fetch_all_repos()
        self.save_repos(self.initial_repos)
        bundle_fetch.fetch_all_repos()
        assert self.fetch_request.call_args_list.count(call(self.bundle_data["download_url"])) == 2

    @pytest.mark.parametrize(
        "content",
        (
            None,
            b"invalid json",
            b"[]",
            b'{"patches": [{"name": "Valid patch"}]}',
            403,
            429,
            503,
            httpx2.ConnectError("Patch list unavailable"),
            httpx2.ReadTimeout("Patch list timed out"),
        ),
    )
    def test_unusable_patch_list_queues_downloaded_mpp(self, content) -> None:
        url = self.url("main", "patches-list.json")
        self.responses[url] = (
            self.http_error(url, HTTP_NOT_FOUND if content is None else content)
            if content is None or isinstance(content, int)
            else content
        )
        old_contents = self.seed_target()
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", repo_id="github:1")
        assert result.needs_parse
        assert result.new_sha == "main-new"
        assert (self.mpp_dir / f"{result.target_name}.mpp").read_bytes() == self.mpp_bytes
        assert self.fetch_request.call_args_list.count(call(self.bundle_data["download_url"])) == 1
        patches_path = self.patches_dir / f"{result.target_name}.json"
        assert patches_path.read_bytes() == old_contents[patches_path]
        self.run_process.assert_not_called()

    @pytest.mark.parametrize("data", ({}, {"patches": []}, {"patches": [{"name": 42}]}))
    def test_patch_structure_is_left_to_update(self, data) -> None:
        content = json.dumps({"version": "1.0.0", **data}).encode()
        self.responses[self.url("main", "patches-list.json")] = content
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", repo_id="github:1")
        assert not result.needs_parse
        assert (self.patches_dir / f"{result.target_name}.json").read_bytes() == content

    @pytest.mark.parametrize(
        "bundle_version,patches_version,needs_parse",
        (
            (" v1.0.0 ", "1.0.0", False),
            ("1.0.0-dev.1", " v1.0.0-dev.1 ", False),
            ("1.54.0", "4.3.0", True),
            ("1.0.0-dev.1", "1.0.0", True),
            ("1.0.0-dev.1", "1.0.0-dev.2", True),
            ("1.0.0+build.1", "1.0.0+build.2", True),
            ("vv1.0.0", "1.0.0", True),
            (None, "1.0.0", True),
            ("1.0.0", " ", True),
            ("1.0.0", 1, True),
        ),
    )
    def test_remote_patch_list_requires_matching_release_version(
        self, bundle_version, patches_version, needs_parse
    ) -> None:
        self.responses[self.url("main", "patches-bundle.json")] = json.dumps(
            {**self.bundle_data, "version": bundle_version}
        ).encode()
        patches_content = json.dumps({**self.patches_data, "version": patches_version}).encode()
        self.responses[self.url("main", "patches-list.json")] = patches_content
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", repo_id="github:1")
        assert result.needs_parse is needs_parse
        assert result.new_sha == "main-new"
        patches_path = self.patches_dir / f"{result.target_name}.json"
        if needs_parse:
            assert not patches_path.exists()
        else:
            assert patches_path.read_bytes() == patches_content

    def test_unchanged_target_skips_downloads_without_local_mpp(self) -> None:
        save_json(self.bundles_dir / "github-1-main.json", self.bundle_data)
        save_json(self.patches_dir / "github-1-main.json", self.patches_data)
        self.fetch_hash.return_value = "main-old"
        original_content = self.repos_path.read_bytes()
        bundle_fetch.fetch_all_repos()
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")
        self.run_process.assert_not_called()
        assert self.repos_path.read_bytes() == original_content
        self.github_metadata_request.assert_called_once_with(self.url("main", "patches-bundle.json"), "main-old")

    @pytest.mark.parametrize("directory_name", ("bundles", "patches"))
    def test_missing_json_refetches_even_with_unchanged_hash(self, directory_name) -> None:
        self.fetch_hash.return_value = "main-old"
        missing_directory = {"bundles": self.bundles_dir, "patches": self.patches_dir}[directory_name]
        self.seed_target()
        save_json(self.bundles_dir / "github-1-main.json", self.bundle_data)
        (missing_directory / "github-1-main.json").unlink()
        self.fetch_request.reset_mock()
        self.github_metadata_request.reset_mock()
        bundle_fetch.fetch_all_repos()
        assert load_json(self.patches_dir / "github-1-main.json") == self.patches_data
        assert self.fetch_request.call_count == (3 if directory_name == "bundles" else 2)
        self.github_metadata_request.assert_called_once_with(
            self.url("main", "patches-bundle.json"), None if directory_name == "bundles" else "main-old"
        )

    def test_null_sha_refetches_despite_existing_local_files(self) -> None:
        self.seed_target()
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", None, repo_id="github:1")
        self.github_metadata_request.assert_called_once_with(self.url("main", "patches-bundle.json"), None)
        assert result.new_sha == "main-new"
        assert result.status_changed

    def test_metadata_200_skips_download_when_etag_matches_saved_sha(self) -> None:
        self.seed_target()
        self.github_metadata_request.side_effect = None
        self.github_metadata_request.return_value = (
            "main-old",
            json.dumps(self.bundle_data).encode(),
        )
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", repo_id="github:1")
        assert not result.status_changed
        assert result.new_sha == "main-old"
        self.fetch_request.assert_not_called()

    def test_gitlab_unchanged_metadata_still_skips_get(self) -> None:
        self.fetch_hash.return_value = "main-old"
        save_json(self.bundles_dir / "gitlab-1-main.json", self.bundle_data)
        save_json(self.patches_dir / "gitlab-1-main.json", self.patches_data)
        result = bundle_fetch.process_repo_branch("gitlab", "owner/alpha", "main", "main-old", repo_id="gitlab:1")
        assert result.new_sha == "main-old"
        assert not result.status_changed
        self.fetch_hash.assert_called_once_with(
            build_raw_url("gitlab", "owner/alpha", "main", "patches-bundle.json"),
            "gitlab",
        )
        self.github_metadata_request.assert_not_called()
        self.fetch_request.assert_not_called()

    @pytest.mark.parametrize(
        "stage,failure_kind",
        (
            ("hash", "timeout"),
            ("metadata", 503),
            ("mpp", "network"),
            ("mpp", "invalid-url"),
        ),
    )
    def test_request_failure_preserves_saved_target(self, stage, failure_kind) -> None:
        urls = {
            "metadata": self.url("main", "patches-bundle.json"),
            "mpp": self.bundle_data["download_url"],
            "patches": self.url("main", "patches-list.json"),
        }
        if failure_kind == "timeout":
            failure = TimeoutError("Timed out")
        elif failure_kind == "network":
            failure = httpx2.ConnectError("DNS failure")
        elif failure_kind == "invalid-url":
            failure = httpx2.InvalidURL("Invalid download URL")
        else:
            failure = self.http_error(urls[stage], failure_kind)
        if stage == "hash":
            self.fetch_hash.side_effect = failure
        else:
            self.responses[urls[stage]] = failure
        old_contents = self.seed_target()
        bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path) == self.initial_repos
        for path, content in old_contents.items():
            assert path.read_bytes() == content
        self.run_process.assert_not_called()

    def test_missing_metadata_is_grouped_by_source_and_repository(self) -> None:
        results = [
            bundle_fetch.BranchFetchResult(
                source,
                repo,
                branch,
                None,
                error_category="metadata",
                error_message="HTTP Error 404: Request failed",
                repo_id=source + ":1",
            )
            for source, repo, branch in (
                ("github", "owner/alpha", "main"),
                ("gitlab", "owner/alpha", "dev"),
                ("github", "owner/beta", "dev"),
            )
        ]
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            assert not any(bundle_fetch.collect_fetch_errors(results).values())
            results.append(
                bundle_fetch.BranchFetchResult(
                    "gitlab",
                    "owner/alpha",
                    "main",
                    None,
                    error_category="metadata",
                    error_message="HTTP Error 404: Request failed",
                    repo_id="gitlab:1",
                )
            )
            errors = bundle_fetch.collect_fetch_errors(results)
        assert len(errors["metadata"]) == 1
        assert "https://gitlab.com/owner/alpha" in errors["metadata"][0]
        assert "404" in errors["metadata"][0]
        assert sum(len(messages) for messages in errors.values()) == 1

    @pytest.mark.parametrize(
        "categories,expected_counts",
        (
            (("bundle", "bundle"), {"bundle": 1}),
            (("metadata", "bundle"), {"metadata": 1, "bundle": 1}),
        ),
    )
    def test_errors_are_deduplicated_per_repository_and_stage(self, categories, expected_counts) -> None:
        results = [
            bundle_fetch.BranchFetchResult(
                "github",
                "owner/alpha",
                branch,
                None,
                error_category=category,
                error_message="HTTP 503",
                repo_id="github:1",
            )
            for branch, category in zip(DEFAULT_BRANCHES, categories, strict=True)
        ]
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            errors = bundle_fetch.collect_fetch_errors(results)
        assert {category: len(messages) for category, messages in errors.items() if messages} == expected_counts
        assert all("https://github.com/owner/alpha" in message for messages in errors.values() for message in messages)

    @pytest.mark.parametrize("category", ("metadata", "bundle", "patch_list"))
    def test_branch_errors_are_suppressed_when_the_other_branch_succeeds(self, category) -> None:
        results = [
            bundle_fetch.BranchFetchResult(
                "github",
                "owner/alpha",
                "main",
                "main-old",
                error_category=category,
                error_message="HTTP Error 503: Request failed",
                repo_id="github:1",
            ),
            bundle_fetch.BranchFetchResult("github", "owner/alpha", "dev", "dev-new", repo_id="github:1"),
        ]
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            assert not any(bundle_fetch.collect_fetch_errors(results).values())

    def test_failed_parser_batch_does_not_confirm_branches(
        self,
    ) -> None:
        for branch in DEFAULT_BRANCHES:
            url = self.url(branch, "patches-list.json")
            self.responses[url] = self.http_error(url, HTTP_NOT_FOUND)

        def run_parser(*_args: object, **_kwargs: object) -> None:
            self.parsed_path.write_text("", encoding="utf-8")

        self.run_process.side_effect = run_parser
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        self.run_process.assert_called_once()
        for branch in DEFAULT_BRANCHES:
            assert load_json(self.repos_path)["github:1"][branch] is None

    @pytest.mark.parametrize("stage,code", (("hash", 404), ("metadata", 451), ("mpp", 404)))
    def test_unavailable_metadata_and_mpp_clear_sha_without_deleting_files(self, stage, code) -> None:
        original_responses = self.responses.copy()
        self.save_repos(self.initial_repos)
        self.responses = original_responses.copy()
        self.fetch_hash.side_effect = (
            self.http_error(self.url("main", "patches-bundle.json"), code) if stage == "hash" else None
        )
        if stage != "hash":
            url = self.url("main", "patches-bundle.json") if stage == "metadata" else self.bundle_data["download_url"]
            self.responses[url] = self.http_error(url, code)
        old_contents = self.seed_target()
        bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["github:1"]["main"] is None
        for path, content in old_contents.items():
            assert path.read_bytes() == content
        self.run_process.assert_not_called()

    @pytest.mark.parametrize(
        "content",
        [
            b"{broken",
            b"{}",
            b'{"download_url": ""}',
        ],
    )
    def test_invalid_metadata_clears_target(self, content) -> None:
        self.responses[self.url("main", "patches-bundle.json")] = content
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", repo_id="github:1")
        assert result.new_sha is None
        assert not result.needs_parse
        assert result.error_message
        assert result.error_category == "metadata"
        assert result.error_message in ("Invalid data", "Invalid `download_url`")

    def test_unreadable_manifest_keeps_existing_display_name(self) -> None:
        self.responses[self.bundle_data["download_url"]] = b"not a zip archive"
        bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["github:1"]
        assert updated_repo["name"] == "Alpha old"
        assert updated_repo["main"] == "main-new"

    @pytest.mark.parametrize("source", ("github", "gitlab", "codeberg"))
    @pytest.mark.parametrize("destination_id,tracked", ((1, True), (2, True), (2, False)))
    def test_download_repository_is_checked_by_id(self, source, destination_id, tracked) -> None:
        download_url = f"{build_repo_url(source, 'owner/old')}/releases/download/latest/bundle.mpp"
        manifest_url = build_raw_url(source, "owner/alpha", "main", "patches-bundle.json")
        patch_url = build_raw_url(source, "owner/alpha", "main", "patches-list.json")
        assert manifest_url is not None and patch_url is not None
        self.responses[manifest_url] = json.dumps({**self.bundle_data, "download_url": download_url}).encode()
        self.responses[download_url] = self.mpp_bytes
        self.responses[patch_url] = json.dumps(self.patches_data).encode()
        with patch.object(
            bundle_fetch,
            "fetch_repo_details",
            return_value={"id": f"{source}:{destination_id}", "full_name": "owner/alpha"},
        ):
            details = bundle_fetch.RepositoryDetails(existing={f"{source}:{destination_id}": {}} if tracked else {})
            result = bundle_fetch.process_repo_branch(
                source, "owner/alpha", "main", "main-old", f"{source}:1", repository_details=details
            )
        accepted = destination_id == 1 or not tracked
        assert result.new_sha == ("main-new" if accepted else None)
        assert bool(result.error_message) != accepted
        assert (call(download_url) in self.fetch_request.call_args_list) == accepted

    @pytest.mark.parametrize("project_id,tracked", ((1, True), (2, True), (2, False)))
    def test_gitlab_numeric_download_project_uses_tracked_ids(self, project_id, tracked) -> None:
        download_url = f"https://gitlab.com/api/v4/projects/{project_id}/packages/generic/patches/1/bundle.mpp"
        manifest_url = build_raw_url("gitlab", "owner/alpha", "main", "patches-bundle.json")
        patch_url = build_raw_url("gitlab", "owner/alpha", "main", "patches-list.json")
        assert manifest_url is not None and patch_url is not None
        self.responses[manifest_url] = json.dumps({**self.bundle_data, "download_url": download_url}).encode()
        self.responses[download_url] = self.mpp_bytes
        self.responses[patch_url] = json.dumps(self.patches_data).encode()
        details = bundle_fetch.RepositoryDetails(existing={f"gitlab:{project_id}": {}} if tracked else {})
        with patch.object(bundle_fetch, "fetch_repo_details") as lookup:
            result = bundle_fetch.process_repo_branch(
                "gitlab", "owner/alpha", "main", "main-old", "gitlab:1", repository_details=details
            )
        accepted = project_id == 1 or not tracked
        assert result.new_sha == ("main-new" if accepted else None)
        assert (call(download_url) in self.fetch_request.call_args_list) == accepted
        lookup.assert_not_called()

    @pytest.mark.parametrize(
        "download_url",
        (
            "https://files.example.org/download?version=1",
            "https://cdn.jsdelivr.net/gh/owner/alpha@v1/dist/bundle.mpp",
            "http://github.com/OWNER/ALPHA/releases/download/latest/bundle.mpp",
            "https://api.github.com/repos/owner/alpha/releases/assets/123",
        ),
    )
    def test_direct_downloads_do_not_require_a_repository_or_mpp_suffix(self, download_url) -> None:
        self.responses[self.url("main", "patches-bundle.json")] = json.dumps(
            {**self.bundle_data, "download_url": download_url}
        ).encode()
        self.responses[download_url] = self.mpp_bytes
        with patch.object(bundle_fetch, "fetch_repo_details") as lookup:
            result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", "github:1")
        assert result.new_sha == "main-new"
        assert not result.error_message
        assert call(download_url) in self.fetch_request.call_args_list
        lookup.assert_not_called()

    @pytest.mark.parametrize("source", ("gitlab", "codeberg"))
    @pytest.mark.parametrize("tracked", (False, True))
    def test_cross_platform_download_uses_platform_and_id(self, source, tracked) -> None:
        download_url = f"{build_repo_url(source, 'owner/alpha')}/releases/v1/downloads/bundle.mpp"
        self.responses[self.url("main", "patches-bundle.json")] = json.dumps(
            {**self.bundle_data, "download_url": download_url}
        ).encode()
        self.responses[download_url] = self.mpp_bytes
        details = bundle_fetch.RepositoryDetails(existing={f"{source}:1": {}} if tracked else {})
        with patch.object(bundle_fetch, "fetch_repo_details", return_value={"id": f"{source}:1"}):
            result = bundle_fetch.process_repo_branch(
                "github", "owner/alpha", "main", "main-old", "github:1", repository_details=details
            )
        assert result.new_sha == (None if tracked else "main-new")
        assert (call(download_url) in self.fetch_request.call_args_list) != tracked

    @pytest.mark.parametrize("current_sha,cached", (("main-old", True), (None, True), (None, False)))
    @pytest.mark.parametrize("code", (404, 451, 503, None))
    def test_download_identity_failure_keeps_only_previously_accepted_branches(self, current_sha, cached, code) -> None:
        old_contents = self.seed_target() if cached else {}
        download_url = "https://github.com/owner/other/releases/download/latest/bundle.mpp"
        self.responses[self.url("main", "patches-bundle.json")] = json.dumps(
            {**self.bundle_data, "download_url": download_url}
        ).encode()
        error = self.http_error(download_url, code) if code else httpx2.ConnectError("DNS failure")
        details = {"error": str(error)}
        if code in (404, 451):
            details[f"is_{code}"] = True
        with patch.object(bundle_fetch, "fetch_repo_details", return_value=details):
            result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", current_sha, "github:1")
        unavailable = code in (404, 451)
        assert result.new_sha == (None if unavailable else current_sha)
        assert result.status_changed == unavailable
        assert result.error_message == str(error)
        assert not result.needs_parse
        assert call(download_url) not in self.fetch_request.call_args_list
        for path, content in old_contents.items():
            assert path.read_bytes() == content

    @pytest.mark.parametrize("disabled", (False, True))
    def test_unchanged_manifest_is_rechecked_against_all_current_repository_ids(self, disabled) -> None:
        self.seed_target()
        self.fetch_hash.return_value = "main-old"
        download_url = "https://github.com/owner/beta/releases/download/latest/bundle.mpp"
        save_json(self.bundles_dir / "github-1-main.json", {**self.bundle_data, "download_url": download_url})
        self.initial_repos["github:2"] = {"repo": "owner/beta", "main": None, "enabled": not disabled}
        self.save_repos(self.initial_repos)
        entry = {"id": "github:2"}
        if disabled:
            entry["enabled"] = False
        save_json(
            self.discovery_path,
            {
                "providers": {},
                "repositories": {
                    "https://github.com/owner/alpha": {"id": "github:1"},
                    "https://github.com/owner/beta": entry,
                },
            },
        )
        beta_manifest_url = build_raw_url("github", "owner/beta", "main", "patches-bundle.json")
        assert beta_manifest_url is not None
        self.responses[beta_manifest_url] = self.http_error(beta_manifest_url, HTTP_NOT_FOUND)
        with patch.object(
            bundle_fetch,
            "fetch_repo_details",
            side_effect=lambda url: {
                "id": "github:2" if url.endswith("/beta") else "github:1",
                "full_name": "owner/beta" if url.endswith("/beta") else "owner/alpha",
            },
        ) as lookup:
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["github:1"]["main"] is None
        assert lookup.call_count == (1 if disabled else 2)
        self.head_request.assert_not_called()
        self.image_hash.assert_not_called()
        assert call(download_url) not in self.fetch_request.call_args_list

    @pytest.mark.parametrize("code", (405, 501))
    def test_unsupported_head_falls_back_to_one_shared_download(self, code) -> None:
        self.seed_target()
        self.fetch_hash.return_value = "main-old"
        self.head_request.side_effect = self.http_error(self.bundle_data["download_url"], code)
        bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["github:1"]["main"] == "main-old"
        assert self.fetch_request.call_args_list == [
            call(self.bundle_data["download_url"], method="HEAD"),
            call(self.bundle_data["download_url"]),
        ]
        self.run_process.assert_not_called()

    @pytest.mark.parametrize("changed_branch", (None, "main", "dev"))
    @pytest.mark.parametrize("status_code", (None, HTTP_NOT_FOUND))
    def test_shared_mpp_is_checked_once_and_preserves_branch_state(self, changed_branch, status_code) -> None:
        for branch in DEFAULT_BRANCHES:
            save_json(self.bundles_dir / f"github-1-{branch}.json", self.bundle_data)
            save_json(self.patches_dir / f"github-1-{branch}.json", self.patches_data)
        self.fetch_hash.side_effect = lambda url, _source: next(
            f"{branch}-{'new' if branch == changed_branch else 'old'}"
            for branch in DEFAULT_BRANCHES
            if f"/{branch}/" in url
        )

        if status_code is not None:
            self.head_request.side_effect = self.http_error(self.bundle_data["download_url"], status_code)
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["github:1"]
        for branch in DEFAULT_BRANCHES:
            expected_sha = f"{branch}-{'new' if branch == changed_branch else 'old'}"
            assert updated_repo[branch] == (None if changed_branch is None and status_code else expected_sha)
            assert (self.patches_dir / f"github-1-{branch}.json").exists()
        assert self.head_request.call_count == (changed_branch is None)
        assert self.fetch_request.call_args_list.count(call(self.bundle_data["download_url"])) == (
            changed_branch is not None
        )

    def test_download_check_failure_preserves_sha(self) -> None:
        save_json(self.bundles_dir / "github-1-main.json", self.bundle_data)
        save_json(self.patches_dir / "github-1-main.json", self.patches_data)
        self.fetch_hash.return_value = "main-old"
        self.head_request.side_effect = TimeoutError("Check failed")
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old", repo_id="github:1")
        bundle_fetch.verify_bundle_downloads([result], bundle_fetch.BundleDownloads())
        assert result.new_sha == "main-old"
        assert not result.status_changed
        assert result.error_message == "Check failed"
        assert result.error_category == "bundle"
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")

    def test_image_check_skips_repository_without_usable_branch(self) -> None:
        self.fetch_hash.side_effect = self.http_error(self.url("main", "patches-bundle.json"), HTTP_NOT_FOUND)
        bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["github:1"]
        assert updated_repo["image"] == "image-old"
        assert updated_repo["main"] is None
        assert updated_repo["name"] == "Alpha old"
        self.image_hash.assert_not_called()

    @pytest.mark.parametrize("image_failure", (False, True))
    def test_image_is_checked_even_when_manifest_is_unchanged(self, image_failure) -> None:
        self.seed_target()
        self.fetch_hash.return_value = "main-old"
        self.image_hash.return_value = "image-new"
        if image_failure:
            self.image_hash.side_effect = TimeoutError("Image check failed")
        with patch.object(bundle_fetch, "fetch_icon_color", return_value=(None, False)):
            bundle_fetch.fetch_all_repos()
        metadata = load_json(self.repos_path)["github:1"]
        assert metadata["main"] == "main-old"
        assert metadata["image"] == ("image-old" if image_failure else "image-new")
        self.image_hash.assert_called_once()
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")

    def test_file_write_failure_stops_fetch(self) -> None:
        with (
            patch.object(bundle_fetch, "save_json", side_effect=PermissionError("Cannot write")),
            pytest.raises(PermissionError),
        ):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path) == self.initial_repos

    def test_parser_failure_stops_before_saving_repos(self) -> None:
        patch_url = self.url("main", "patches-list.json")
        self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.run_process.side_effect = OSError("Cannot launch parser")
        with pytest.raises(OSError):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path) == self.initial_repos

    def test_partial_parser_batch_publishes_only_successful_target(self) -> None:
        for branch in DEFAULT_BRANCHES:
            patch_url = self.url(branch, "patches-list.json")
            self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.responses[self.url("main", "patches-list.json")] = json.dumps(
            {**self.patches_data, "version": "4.3.0"}
        ).encode()
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-new"
        save_json(self.patches_dir / "github-1-dev.json", self.patches_data)
        parsed_data = {**self.patches_data, "version": "2.0.0"}

        def run_parser(*_args: object, **_kwargs: object) -> bundle_fetch.subprocess.CompletedProcess:
            assert not self.parsed_path.exists()
            save_json(self.patches_dir / "github-1-main.json", parsed_data)
            self.parsed_path.write_text("github-1-main.json", encoding="utf-8")
            return bundle_fetch.subprocess.CompletedProcess([], 0)

        self.run_process.side_effect = run_parser
        with (
            patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES),
        ):
            bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["github:1"]
        assert updated_repo["main"] == "main-new"
        assert updated_repo["dev"] is None
        assert updated_repo["name"] == "Alpha new"
        assert load_json(self.patches_dir / "github-1-main.json") == parsed_data
        self.run_process.assert_called_once()

    def test_main_name_wins_independently_of_worker_completion_order(self) -> None:

        def process(
            source: str, repo: str, branch: str, _sha: str | None, repo_id: str, **_kwargs: object
        ) -> bundle_fetch.BranchFetchResult:
            return bundle_fetch.BranchFetchResult(
                source, repo, branch, "new", status_changed=True, bundle_name=f"{branch} name", repo_id=repo_id
            )

        with (
            patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES),
            patch.object(bundle_fetch, "process_repo_branch", side_effect=process),
        ):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["github:1"]["name"] == "main name"

    def test_dev_update_downloads_bundle_but_keeps_existing_main_name(self) -> None:
        self.seed_target()
        save_json(self.bundles_dir / "github-1-main.json", self.bundle_data)
        self.fetch_hash.side_effect = lambda url, _source: "main-old" if "/main/" in url else "dev-new"
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["github:1"]["name"] == "Alpha old"
        self.fetch_request.assert_any_call(self.url("dev", "patches-list.json"))
        assert (self.mpp_dir / "github-1-dev.mpp").is_file()

    def test_skipped_metadata_still_fetches_bundle_and_preserves_custom(self) -> None:
        url = "https://github.com/owner/alpha"
        save_json(self.discovery_path, {"providers": {}, "repositories": {url: {"id": "github:1", "revancedStars": 5}}})
        with (
            patch.object(bundle_fetch, "REPO_GROUPS", 2),
            patch.object(bundle_fetch, "fetch_repo_details", side_effect=AssertionError("Metadata not scheduled")),
        ):
            bundle_fetch.fetch_all_repos(4)
        saved = load_json(self.repos_path)["github:1"]
        assert saved["main"] == "main-new"
        assert saved["revancedStars"] == 5
        self.fetch_request.assert_any_call(self.bundle_data["download_url"])

    def test_new_empty_repository_entry_is_fetched(self) -> None:
        self.save_repos({})
        with patch.object(bundle_fetch, "fetch_icon_color", return_value=(None, False)):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["github:1"]["main"] == "main-new"
        assert load_json(self.repos_path)["github:1"]["name"] == "Alpha new"
        assert load_json(self.discovery_path)["repositories"]["https://github.com/owner/alpha"]["id"] == "github:1"


class TestRepositoryMetadataRefresh:
    def test_conditional_metadata_reuses_cache_and_detects_reused_url(self, block_network, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        url = "https://github.com/owner/repo"
        discovered = {url: {}}
        existing = {}
        block_network.side_effect = [
            httpx2.Response(
                200, headers={"ETag": 'W/"first"'}, json={"id": 1, "full_name": "owner/repo", "stargazers_count": 8}
            ),
            httpx2.Response(304),
            httpx2.Response(200, json={"id": 2, "full_name": "owner/repo", "stargazers_count": 3}),
        ]
        current, warnings, failed = bundle_fetch.refresh_repo_metadata(
            discovered, existing, bundle_fetch.RepositoryDetails(discovered, existing)
        )
        assert discovered[url] == {"id": "github:1", "etag": 'W/"first"'}
        assert current["github:1"]["stars"] == 8
        current["github:1"]["main"] = "saved"
        cached, warnings, failed = bundle_fetch.refresh_repo_metadata(
            discovered, current, bundle_fetch.RepositoryDetails(discovered, current)
        )
        assert cached == current
        assert not warnings and not failed
        replaced, warnings, failed = bundle_fetch.refresh_repo_metadata(
            discovered, cached, bundle_fetch.RepositoryDetails(discovered, cached)
        )
        assert discovered[url] == {"id": "github:2"}
        assert set(replaced) == {"github:2"}
        assert replaced["github:2"]["stars"] == 3
        assert "main" not in replaced["github:2"]
        assert not warnings and not failed
        assert [request.args[0].headers.get("If-None-Match") for request in block_network.call_args_list] == [
            None,
            'W/"first"',
            'W/"first"',
        ]
        assert all(
            request.args[0].headers["Authorization"] == "Bearer test-token" for request in block_network.call_args_list
        )

    @pytest.mark.parametrize("alias_status", (200, 404, "timeout", "invalid"))
    @pytest.mark.parametrize("reverse", (False, True))
    def test_cached_alias_does_not_override_fresh_metadata_or_clear_hash(
        self, alias_status, reverse, block_network
    ) -> None:
        cached_url = "https://github.com/owner/old"
        alias_url = "https://github.com/owner/new"
        discovered = {cached_url: {"id": "github:1", "etag": '"old"'}, alias_url: {"id": "github:1", "etag": '"new"'}}
        if reverse:
            discovered = dict(reversed(discovered.items()))
        existing = {"github:1": {"repo": "owner/new", "stars": 5, "main": "saved", "isArchived": True}}

        def respond(request):
            if request.url.path.endswith("/old"):
                assert request.headers["If-None-Match"] == '"old"'
                return httpx2.Response(304)
            assert request.headers["If-None-Match"] == '"new"'
            if alias_status == "timeout":
                raise httpx2.ReadTimeout("timed out", request=request)
            if alias_status == "invalid":
                return httpx2.Response(200, headers={"ETag": '"invalid"'}, json={"id": 1})
            return httpx2.Response(
                alias_status,
                headers={"ETag": '"changed"'},
                json={"id": 1, "full_name": "Owner/New", "stargazers_count": 10, "archived": False},
            )

        block_network.side_effect = respond
        cache = bundle_fetch.RepositoryDetails(discovered, existing)
        actual, warnings, failed = bundle_fetch.refresh_repo_metadata(discovered, existing, cache)
        assert actual["github:1"]["main"] == "saved"
        assert not failed
        if alias_status == 200:
            assert actual["github:1"]["repo"] == "Owner/New"
            assert actual["github:1"]["stars"] == 10
            assert "isArchived" not in actual["github:1"]
            assert not warnings
            assert discovered[alias_url]["etag"] == '"changed"'
        else:
            assert actual == existing
            assert warnings
            assert discovered[alias_url]["etag"] == '"new"'
        assert cache.get(cached_url)["id"] == "github:1"
        assert block_network.call_count == 2

    @pytest.mark.parametrize("existing", ({}, {"github:1": {}}))
    def test_etag_without_cached_metadata_uses_unconditional_request(self, existing, block_network) -> None:
        url = "https://github.com/owner/repo"
        discovered = {url: {"id": "github:1", "etag": '"stale"'}}
        block_network.side_effect = None
        block_network.return_value = httpx2.Response(200, json={"id": 1, "full_name": "owner/repo"})
        bundle_fetch.refresh_repo_metadata(discovered, existing, bundle_fetch.RepositoryDetails(discovered, existing))
        assert "If-None-Match" not in block_network.call_args.args[0].headers
        assert discovered[url] == {"id": "github:1"}

    @pytest.mark.parametrize("config", ({}, {"revancedStars": 5}, {"enabled": False, "revancedStars": 5}))
    def test_aliases_merge_by_id_and_later_config_replaces_previous(self, config) -> None:
        old_url = "https://github.com/owner/old"
        new_url = "https://github.com/owner/new"
        existing = {
            "github:1": {
                "repo": "owner/old",
                "main": "saved",
                "enabled": False,
                "revancedStars": 99,
                "isArchived": True,
            }
        }
        discovered = {new_url: {"revancedStars": 99}, old_url: dict(config)}
        with patch.object(
            bundle_fetch, "fetch_repo_details", return_value={"id": "github:1", "full_name": "Owner/New", "stars": 10}
        ) as lookup:
            actual, warnings, failed = bundle_fetch.refresh_repo_metadata(
                discovered, existing, bundle_fetch.RepositoryDetails()
            )
        assert lookup.call_count == 2
        assert set(actual) == {"github:1"}
        assert actual["github:1"]["repo"] == "Owner/New"
        assert actual["github:1"]["main"] == "saved"
        assert discovered[old_url]["id"] == discovered[new_url]["id"] == "github:1"
        assert {
            field: actual["github:1"][field] for field in ("enabled", "revancedStars") if field in actual["github:1"]
        } == config
        assert "isArchived" not in actual["github:1"]
        assert not failed
        assert not warnings

    def test_disabled_identity_skips_known_urls_and_tracks_unknown_aliases(self) -> None:
        old_url = "https://github.com/owner/old"
        new_url = "https://github.com/owner/new"
        existing = {
            "github:1": {"repo": "owner/old", "main": "saved"},
            "github:3": {"repo": "owner/removed"},
        }
        details = {
            old_url: {"id": "github:2", "full_name": "owner/old"},
            new_url: {"id": "github:1", "full_name": "owner/new", "is_archived": True},
        }
        discovered = {old_url: {"id": "github:1", "enabled": False}, new_url: {}}
        with patch.object(bundle_fetch, "fetch_repo_details", side_effect=details.__getitem__) as lookup:
            actual, warnings, failed = bundle_fetch.refresh_repo_metadata(
                discovered, existing, bundle_fetch.RepositoryDetails()
            )
        lookup.assert_called_once_with(new_url)
        assert set(actual) == {"github:1"}
        assert actual["github:1"]["main"] == "saved"
        assert actual["github:1"]["enabled"] is False
        assert discovered[old_url]["id"] == discovered[new_url]["id"] == "github:1"
        assert not warnings
        assert not failed

        with patch.object(bundle_fetch, "fetch_repo_details") as lookup:
            repeated, warnings, failed = bundle_fetch.refresh_repo_metadata(
                discovered, actual, bundle_fetch.RepositoryDetails()
            )
        lookup.assert_not_called()
        assert repeated == actual
        assert not warnings
        assert not failed

        discovered[old_url].pop("enabled")
        with patch.object(bundle_fetch, "fetch_repo_details", side_effect=details.__getitem__) as lookup:
            enabled, _warnings, failed = bundle_fetch.refresh_repo_metadata(
                discovered, repeated, bundle_fetch.RepositoryDetails()
            )
        assert lookup.call_count == 2
        assert set(enabled) == {"github:1", "github:2"}
        assert enabled["github:1"]["main"] == "saved"
        assert all("enabled" not in metadata for metadata in enabled.values())
        assert "main" not in enabled["github:2"]
        assert discovered[old_url]["id"] == "github:2"
        assert not failed

    @pytest.mark.parametrize(
        "error,alias_error,expected_sha",
        (
            ({"error": "timed out"}, {"error": "timed out"}, "saved"),
            ({"error": "HTTP 404", "is_404": True}, {"error": "HTTP 404", "is_404": True}, None),
            ({"error": "HTTP 451", "is_451": True}, {"error": "HTTP 451", "is_451": True}, None),
            ({"error": "HTTP 404", "is_404": True}, {"error": "timed out"}, None),
        ),
    )
    def test_metadata_failure_preserves_identity_and_only_clears_unavailable_hash(
        self, error, alias_error, expected_sha
    ) -> None:
        url = "https://github.com/owner/old"
        alias_url = "https://github.com/owner/new"
        unknown_url = "https://github.com/owner/unknown"
        existing = {"github:1": {"repo": "owner/new", "main": "saved"}, "github:2": {"repo": "owner/removed"}}
        responses = {url: error, alias_url: alias_error, unknown_url: error}
        with patch.object(bundle_fetch, "fetch_repo_details", side_effect=responses.__getitem__):
            actual, warnings, failed = bundle_fetch.refresh_repo_metadata(
                {url: {"id": "github:1"}, alias_url: {"id": "github:1"}, unknown_url: {}},
                existing,
                bundle_fetch.RepositoryDetails(),
            )
        assert actual["github:1"]["repo"] == "owner/new"
        assert actual["github:1"]["main"] == expected_sha
        assert failed == {"github:1"}
        assert set(actual) == {"github:1"}
        assert warnings == [(url, error["error"]), (alias_url, alias_error["error"]), (unknown_url, error["error"])]

    def test_disabled_repositories_resolve_once_and_skip_bundle_and_summary(self, tmp_path: Path) -> None:
        url = "https://github.com/owner/disabled"
        discovery_path = tmp_path / "discovery.json"
        repos_path = tmp_path / "repos.json"
        save_json(discovery_path, {"providers": {}, "repositories": {url: {"enabled": False}}})
        with (
            patch.multiple(
                bundle_fetch,
                DISCOVERY_JSON_PATH=discovery_path,
                REPOS_JSON_PATH=repos_path,
                BUNDLES_DIR=tmp_path / "bundles",
                PATCHES_DIR=tmp_path / "patches",
                MPP_DIR=tmp_path / "mpp",
            ),
            patch.object(
                bundle_fetch,
                "fetch_repo_details",
                return_value={"id": "github:1", "full_name": "owner/new", "stars": 8},
            ) as metadata,
            patch.object(bundle_fetch, "process_repo_branch", side_effect=AssertionError("Disabled bundle")) as branch,
            patch.object(bundle_fetch, "run_bundle_parser"),
            patch.object(bundle_fetch, "process_image", side_effect=AssertionError("Disabled image")) as image,
            patch.object(bundle_fetch, "append_step_summary") as summary,
        ):
            bundle_fetch.fetch_all_repos()
            bundle_fetch.fetch_all_repos()
        metadata.assert_called_once_with(url)
        branch.assert_not_called()
        image.assert_not_called()
        assert load_json(repos_path)["github:1"]["enabled"] is False
        summary.assert_called()
        for summary_call in summary.call_args_list:
            report = summary_call.args[0]
            assert "(0/0)" in report
            assert url not in report
            assert "owner/new" not in report


def test_run_rotates_groups_and_preserves_other_state(monkeypatch, tmp_path) -> None:
    state_path = tmp_path / "state.json"
    state = {
        "lastDaily": "2026-12-01",
        "nextRepoGroup": 2,
        "appHashes": {"github:1": {"app": "hash"}},
        "history": {},
    }
    save_json(state_path, state)
    monkeypatch.setattr(bundle_fetch, "STATE_PATH", state_path)
    monkeypatch.setattr(bundle_fetch, "REPO_GROUPS", 3)
    with patch.object(bundle_fetch, "fetch_all_repos") as fetch:
        for next_group in (0, 1, 2):
            bundle_fetch.run()
            assert load_json(state_path) == {**state, "nextRepoGroup": next_group}
        assert fetch.call_args_list == [call(2), call(0), call(1)]


def test_run_failure_does_not_advance_group(monkeypatch, tmp_path) -> None:
    state_path = tmp_path / "state.json"
    save_json(state_path, {"nextRepoGroup": 1, "appHashes": {}, "history": {}})
    initial_state = state_path.read_bytes()
    monkeypatch.setattr(bundle_fetch, "STATE_PATH", state_path)
    with (
        patch.object(bundle_fetch, "fetch_all_repos", side_effect=RuntimeError("Fetch failed")),
        pytest.raises(RuntimeError, match="Fetch failed"),
    ):
        bundle_fetch.run()
    assert state_path.read_bytes() == initial_state


def test_run_requires_saved_state(monkeypatch, tmp_path) -> None:
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(bundle_fetch, "STATE_PATH", state_path)
    with patch.object(bundle_fetch, "fetch_all_repos") as fetch, pytest.raises(ValidationError):
        bundle_fetch.run()
    fetch.assert_not_called()
    assert not state_path.exists()


@pytest.mark.parametrize(
    "groups,partitions,missing_group",
    ((2, ((2, 4, 6), (1, 3, 5)), 1), (3, ((3, 6), (1, 4), (2, 5)), 0), (4, ((4,), (1, 5), (2, 6), (3,)), 3)),
)
def test_metadata_groups_keep_cached_repos_and_always_resolve_new_urls(
    groups, partitions, missing_group, monkeypatch
) -> None:
    monkeypatch.setattr(bundle_fetch, "REPO_GROUPS", groups)
    existing = {
        f"github:{number}": {"repo": f"owner/repo-{number}", "main": "saved", "stars": 1} for number in range(1, 7)
    }
    registry: dict[str, dict] = {
        f"https://github.com/owner/repo-{number}": {"id": f"github:{number}"} for number in range(1, 7)
    }
    registry.update(
        {
            "https://github.com/owner/alias": {"id": "github:2", "revancedStars": 5},
            "https://github.com/owner/missing": {"id": "github:99"},
            "https://github.com/owner/new": {},
            "https://github.com/owner/disabled": {"id": "github:7", "enabled": False},
            "https://gitlab.com/group/repo": {"id": "gitlab:1"},
            "https://codeberg.org/owner/repo": {"id": "codeberg:1"},
        }
    )

    for group, partition in [(None, tuple(range(1, 7))), *enumerate(partitions)]:
        discovered = {url: dict(entry) for url, entry in registry.items()}

        def lookup(url):
            repo_id = registry[url].get("id", "github:100")
            return {"id": repo_id, "full_name": url.split("/", 3)[3], "stars": 10}

        with patch.object(bundle_fetch, "fetch_repo_details", side_effect=lookup) as request:
            actual, warnings, failed = bundle_fetch.refresh_repo_metadata(
                discovered, existing, bundle_fetch.RepositoryDetails(discovered, existing), group
            )
        selected_ids = {f"github:{number}" for number in partition} | {"gitlab:1", "codeberg:1"}
        expected_urls = {url for url, entry in registry.items() if entry.get("id") in selected_ids}
        expected_urls.add("https://github.com/owner/new")
        if group is None or group == missing_group:
            expected_urls.add("https://github.com/owner/missing")
        assert {call.args[0] for call in request.call_args_list} == expected_urls
        assert not warnings and not failed
        assert set(existing) <= actual.keys()
        for number in range(1, 7):
            assert actual[f"github:{number}"]["main"] == "saved"
            assert actual[f"github:{number}"]["stars"] == (10 if number in partition else 1)
        assert actual["github:2"]["revancedStars"] == 5
        assert actual["github:7"]["enabled"] is False
        assert ("github:99" in actual) == (group is None or group == missing_group)
        assert discovered["https://github.com/owner/new"]["id"] == "github:100"


@pytest.mark.parametrize("status,expected", ((200, "new-hash"), (304, "old-hash"), (404, None), (503, "old-hash")))
def test_codeberg_images_use_conditional_get_without_head(status, expected, block_network) -> None:
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(status, headers={"ETag": '"new-hash"'}, content=b"image")
    image, color, error = bundle_fetch.process_image("codeberg", "owner/alpha", "old-hash")
    assert image == expected
    assert color is None
    assert bool(error) == (status == 503)
    block_network.assert_called_once()
    request = block_network.call_args.args[0]
    assert request.method == "GET"
    assert str(request.url) == "https://codeberg.org/api/v1/repos/owner/alpha/raw/patches-bundle.png?ref=main"
    assert request.headers["If-None-Match"] == '"old-hash"'


@pytest.mark.parametrize("remote_hash", ("old-hash", "new-hash"))
def test_bundle_color_is_downloaded_only_when_image_hash_changes(remote_hash) -> None:
    with (
        patch.object(bundle_fetch, "get_remote_file_hash", return_value=remote_hash),
        patch.object(bundle_fetch, "fetch_icon_color", return_value=("#dc3c28", True)) as color,
    ):
        image_hash, accent, error = bundle_fetch.process_image("github", "owner/alpha", "old-hash", "#518cfc")
    assert image_hash == remote_hash
    assert error is None
    assert accent == ("#dc3c28" if remote_hash == "new-hash" else "#518cfc")
    assert color.call_count == int(remote_hash == "new-hash")


def test_removed_bundle_image_switches_color_to_repository_avatar() -> None:
    previous = {"github:1": {"repo": "owner/alpha", "main": "hash", "image": "old-image", "accentColor": "#dc3c28"}}
    current = {"github:1": {**previous["github:1"], "avatarUrl": "https://example.org/owner.png"}}
    with (
        patch.object(bundle_fetch, "process_image", return_value=(None, None, None)),
        patch.object(bundle_fetch, "fetch_icon_colors", return_value={"https://example.org/owner.png": "#518cfc"}),
    ):
        errors, _ = bundle_fetch.refresh_bundle_images(current, current, previous)
    assert errors == []
    assert current["github:1"]["accentColor"] == "#518cfc"


def test_self_hosted_branch_downloads_and_publishes_validated_patch_list(tmp_path):
    source = "gitea.com"
    repo = "owner/alpha"
    manifest_url = build_raw_url(source, repo, "main", "patches-bundle.json")
    patch_url = build_raw_url(source, repo, "main", "patches-list.json")
    download_url = "https://gitea.com/owner/alpha/releases/download/v1/bundle.mpp"
    manifest = {"version": "1.0.0", "download_url": download_url}
    patch_list = {"version": "1.0.0", "patches": [{"name": "Patch"}]}
    content = {
        manifest_url: json.dumps(manifest).encode(),
        patch_url: json.dumps(patch_list).encode(),
        download_url: b"mpp-content",
    }
    with (
        patch.multiple(bundle_fetch, BUNDLES_DIR=tmp_path / "bundles", PATCHES_DIR=tmp_path / "patches"),
        patch.object(
            bundle_fetch, "request", side_effect=lambda url, *_args: httpx2.Response(200, content=content[url])
        ),
    ):
        result = bundle_fetch.process_repo_branch(source, repo, "main", None, "gitea.com:1")
    assert result.error_message is None
    assert not result.needs_parse
    assert result.new_sha == hashlib.sha256(content[manifest_url]).hexdigest()
    assert load_json(tmp_path / "bundles/gitea.com-1-main.json") == manifest
    assert load_json(tmp_path / "patches/gitea.com-1-main.json") == patch_list


@pytest.mark.parametrize(
    "api,headers,expected",
    (
        ("github", {"ETag": '"sha"'}, "sha"),
        ("gitlab", {"x-gitlab-content-sha256": "sha"}, "sha"),
    ),
)
def test_self_hosted_image_hash_uses_configured_api_family(monkeypatch, api, headers, expected):
    monkeypatch.setitem(bundle_fetch.GIT_HOSTS, "git.example.org", {"api": api})
    with patch.object(bundle_fetch, "request", return_value=httpx2.Response(200, headers=headers)):
        assert bundle_fetch.get_remote_file_hash("https://git.example.org/image.png", "git.example.org") == expected
