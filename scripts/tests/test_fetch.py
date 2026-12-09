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
from common.constants import DEFAULT_BRANCHES, GIT_HOSTS
from common.files import load_json, save_json
from common.repositories import build_raw_url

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
        return httpx2.Response(200, content=url.encode(), request=httpx2.Request("GET", url))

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


@pytest.mark.parametrize(
    "url,filename,accepted",
    (
        ("https://example.org/BUNDLE.MPP?download=1", None, True),
        ("https://example.org/download/123", "bundle.mpp", True),
        ("https://example.org/bundle.rvp", None, False),
        ("https://example.org/download/123", "bundle.rvp", False),
        ("https://example.org/download/123", None, False),
    ),
)
def test_download_requires_an_mpp_filename(url, filename, accepted):
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else {}
    response = httpx2.Response(200, content=b"bundle", headers=headers, request=httpx2.Request("GET", url))
    with patch.object(bundle_fetch, "request", return_value=response):
        if accepted:
            assert bundle_fetch.BundleDownloads().download(url) == b"bundle"
        else:
            with pytest.raises(ValueError):
                bundle_fetch.BundleDownloads().download(url)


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
        self.custom_path = self.root / "custom.json"
        save_json(self.custom_path, {})
        self.updated_path = self.parser_dir / "updated_files.txt"
        self.parsed_path = self.parser_dir / "parsed_files.txt"
        self.initial_repos: dict[str, dict] = {
            "github:1": {
                "repo": "owner/alpha",
                "stars": 1,
                "description": "",
                "avatarUrl": "",
                "name": "Alpha old",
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
        save_json(
            self.repos_path,
            {
                "excludedRepos": [],
                "repositories": self.initial_repos,
                "sources": {
                    "https://github.com/owner/alpha": {
                        "id": "github:1",
                        "branchHashes": {"main": "main-old", "dev": "dev-old"},
                    }
                },
            },
        )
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
                CUSTOM_JSON_PATH=self.custom_path,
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
        registry = load_json(self.repos_path)
        registry["repositories"] = repositories
        save_json(self.repos_path, registry)

    def url(self, branch: str, filename: str, repo: str = "owner/alpha") -> str:
        url = build_raw_url("github", repo, branch, filename)
        assert url is not None
        return url

    def download(self, url: str, method: str = "GET") -> httpx2.Response:
        if method == "HEAD":
            response = self.head_request(url)
            response.request = httpx2.Request(method, url)
            return response
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return httpx2.Response(200, content=response, request=httpx2.Request(method, url))

    def github_metadata(self, url: str, current_sha: str | None) -> tuple[str, bytes | None]:
        remote_sha = self.fetch_hash(url, "github")
        if current_sha and remote_sha == current_sha:
            return (current_sha, None)
        return (remote_sha, self.fetch_request(url).content)

    def seed_target(self) -> dict[Path, bytes]:
        old_contents = {
            self.bundles_dir / "github~owner~alpha~main.json": json.dumps(
                {**self.bundle_data, "version": "old"}
            ).encode(),
            self.patches_dir / "github~owner~alpha~main.json": b'{"patches": [{"name": "Old patch"}]}',
            self.mpp_dir / "github~owner~alpha~main.mpp": b"old mpp",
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
            file_prefix = f"github~owner~alpha~{branch}"
            assert load_json(self.bundles_dir / f"{file_prefix}.json") == self.bundle_data
            assert load_json(self.patches_dir / f"{file_prefix}.json") == self.patches_data
            assert (self.mpp_dir / f"{file_prefix}.mpp").read_bytes() == self.mpp_bytes
        updated_repo = load_json(self.repos_path)["repositories"]["github:1"]
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert updated_repo["name"] == "Alpha new"
        for branch in DEFAULT_BRANCHES:
            assert updated_source["branchHashes"][branch] == f"{branch}-new"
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
            assert (self.mpp_dir / f"github~owner~alpha~{branch}.mpp").read_bytes() == self.mpp_bytes

    def test_bundle_downloads_are_not_reused_between_fetch_runs(self) -> None:
        bundle_fetch.fetch_all_repos()
        self.save_repos(self.initial_repos)
        registry = load_json(self.repos_path)
        registry["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"] = "main-old"
        save_json(self.repos_path, registry)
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
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert result.needs_parse
        assert result.new_sha == "main-new"
        assert result.mpp_content == self.mpp_bytes
        assert self.fetch_request.call_args_list.count(call(self.bundle_data["download_url"])) == 1
        patches_path = self.patches_dir / f"{result.target_name}.json"
        assert patches_path.read_bytes() == old_contents[patches_path]
        self.run_process.assert_not_called()

    @pytest.mark.parametrize("data", ({}, {"patches": []}, {"patches": [{"name": 42}]}))
    def test_patch_structure_is_left_to_update(self, data) -> None:
        content = json.dumps({"version": "1.0.0", **data}).encode()
        self.responses[self.url("main", "patches-list.json")] = content
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert not result.needs_parse
        assert result.patches_content == content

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
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert result.needs_parse is needs_parse
        assert result.new_sha == "main-new"
        patches_path = self.patches_dir / f"{result.target_name}.json"
        if needs_parse:
            assert not patches_path.exists()
        else:
            assert result.patches_content == patches_content

    def test_unchanged_target_skips_downloads_without_local_mpp(self) -> None:
        save_json(self.bundles_dir / "github~owner~alpha~main.json", self.bundle_data)
        save_json(self.patches_dir / "github~owner~alpha~main.json", self.patches_data)
        self.fetch_hash.return_value = "main-old"
        original_metadata = load_json(self.repos_path)["repositories"]
        bundle_fetch.fetch_all_repos()
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")
        self.run_process.assert_not_called()
        assert load_json(self.repos_path)["repositories"] == original_metadata
        self.github_metadata_request.assert_called_once_with(self.url("main", "patches-bundle.json"), "main-old")

    def test_null_sha_refetches_despite_existing_local_files(self) -> None:
        self.seed_target()
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", None)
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
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert not result.status_changed
        assert result.new_sha == "main-old"
        self.fetch_request.assert_not_called()

    @pytest.mark.parametrize("has_hash_header", (True, False))
    def test_gitlab_unchanged_manifest_uses_one_get_without_reading_local_data(self, has_hash_header) -> None:
        manifest = {
            **self.bundle_data,
            "download_url": "https://gitlab.com/owner/alpha/-/releases/v1/downloads/bundle.mpp",
        }
        content = json.dumps(manifest).encode()
        saved_hash = hashlib.sha256(content).hexdigest()
        response = httpx2.Response(
            200, content=content, headers={"x-gitlab-content-sha256": saved_hash} if has_hash_header else {}
        )
        with (
            patch.object(bundle_fetch, "request", return_value=response) as request,
            patch.object(bundle_fetch, "load_json", side_effect=AssertionError("Manifest must come from GET")),
        ):
            result = bundle_fetch.process_repo_branch("gitlab", "owner/alpha", "main", saved_hash)
        assert result.new_sha == saved_hash
        assert not result.status_changed
        assert result.bundle_data == manifest
        assert result.verification_url == manifest["download_url"]
        request.assert_called_once_with(
            build_raw_url("gitlab", "owner/alpha", "main", "patches-bundle.json"),
        )
        self.fetch_hash.assert_not_called()
        self.github_metadata_request.assert_not_called()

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
        _observed, uncertain = bundle_fetch.fetch_all_repos()
        assert uncertain == {"https://github.com/owner/alpha"}
        assert load_json(self.repos_path)["repositories"] == self.initial_repos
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
            ),
            bundle_fetch.BranchFetchResult("github", "owner/alpha", "dev", "dev-new"),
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
            assert (
                load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"][branch] is None
            )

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
        _observed, uncertain = bundle_fetch.fetch_all_repos()
        assert uncertain == set()
        assert load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"] is None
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
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert result.new_sha is None
        assert not result.needs_parse
        assert result.error_message
        assert result.error_category == "metadata"
        assert result.error_message in ("Invalid data", "Invalid `download_url`")

    def test_unreadable_manifest_keeps_existing_display_name(self) -> None:
        self.responses[self.bundle_data["download_url"]] = b"not a zip archive"
        bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["repositories"]["github:1"]
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert updated_repo["name"] == "Alpha old"
        assert updated_source["branchHashes"]["main"] == "main-new"

    @pytest.mark.parametrize("code", (405, 501))
    def test_unsupported_head_falls_back_to_one_shared_download(self, code) -> None:
        self.seed_target()
        self.fetch_hash.return_value = "main-old"
        self.head_request.side_effect = self.http_error(self.bundle_data["download_url"], code)
        bundle_fetch.fetch_all_repos()
        assert (
            load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"]
            == "main-old"
        )
        assert self.fetch_request.call_args_list == [
            call(self.bundle_data["download_url"], method="HEAD"),
            call(self.bundle_data["download_url"]),
        ]
        self.run_process.assert_not_called()

    @pytest.mark.parametrize("changed_branch", (None, "main", "dev"))
    @pytest.mark.parametrize("status_code", (None, HTTP_NOT_FOUND))
    def test_shared_mpp_is_checked_once_and_preserves_branch_state(self, changed_branch, status_code) -> None:
        for branch in DEFAULT_BRANCHES:
            save_json(self.bundles_dir / f"github~owner~alpha~{branch}.json", self.bundle_data)
            save_json(self.patches_dir / f"github~owner~alpha~{branch}.json", self.patches_data)
        self.fetch_hash.side_effect = lambda url, _source: next(
            f"{branch}-{'new' if branch == changed_branch else 'old'}"
            for branch in DEFAULT_BRANCHES
            if f"/{branch}/" in url
        )

        if status_code is not None:
            self.head_request.side_effect = self.http_error(self.bundle_data["download_url"], status_code)
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        for branch in DEFAULT_BRANCHES:
            expected_sha = f"{branch}-{'new' if branch == changed_branch else 'old'}"
            assert updated_source["branchHashes"][branch] == (
                None if changed_branch is None and status_code else expected_sha
            )
            assert (self.patches_dir / f"github~owner~alpha~{branch}.json").exists()
        assert self.head_request.call_count == (changed_branch is None)
        assert self.fetch_request.call_args_list.count(call(self.bundle_data["download_url"])) == (
            changed_branch is not None
        )

    def test_download_check_failure_preserves_sha(self) -> None:
        save_json(self.bundles_dir / "github~owner~alpha~main.json", self.bundle_data)
        save_json(self.patches_dir / "github~owner~alpha~main.json", self.patches_data)
        self.fetch_hash.return_value = "main-old"
        self.head_request.side_effect = TimeoutError("Check failed")
        result = bundle_fetch.process_repo_branch("github", "owner/alpha", "main", "main-old")
        bundle_fetch.verify_bundle_downloads([result], bundle_fetch.BundleDownloads())
        assert result.new_sha == "main-old"
        assert not result.status_changed
        assert result.error_message == "Check failed"
        assert result.error_category == "bundle"
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")

    def test_image_check_skips_repository_without_usable_branch(self) -> None:
        self.fetch_hash.side_effect = self.http_error(self.url("main", "patches-bundle.json"), HTTP_NOT_FOUND)
        bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["repositories"]["github:1"]
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert updated_repo["image"] == "image-old"
        assert updated_source["branchHashes"]["main"] is None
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
        metadata = load_json(self.repos_path)["repositories"]["github:1"]
        assert (
            load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"]
            == "main-old"
        )
        assert metadata["image"] == ("image-old" if image_failure else "image-new")
        self.image_hash.assert_called_once()
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")

    def test_file_write_failure_stops_fetch(self) -> None:
        with (
            patch.object(bundle_fetch, "save_json", side_effect=PermissionError("Cannot write")),
            pytest.raises(PermissionError),
        ):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["repositories"] == self.initial_repos

    def test_parser_failure_stops_before_saving_repos(self) -> None:
        self.seed_target()
        patch_url = self.url("main", "patches-list.json")
        self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.run_process.side_effect = OSError("Cannot launch parser")
        with pytest.raises(OSError):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["repositories"] == self.initial_repos
        assert load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"] is None

    def test_partial_parser_batch_publishes_only_successful_target(self) -> None:
        for branch in DEFAULT_BRANCHES:
            patch_url = self.url(branch, "patches-list.json")
            self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.responses[self.url("main", "patches-list.json")] = json.dumps(
            {**self.patches_data, "version": "4.3.0"}
        ).encode()
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-new"
        save_json(self.patches_dir / "github~owner~alpha~dev.json", self.patches_data)
        parsed_data = {**self.patches_data, "version": "2.0.0"}

        def run_parser(*_args: object, **_kwargs: object) -> bundle_fetch.subprocess.CompletedProcess:
            assert not self.parsed_path.exists()
            save_json(self.patches_dir / "github~owner~alpha~main.json", parsed_data)
            self.parsed_path.write_text("github~owner~alpha~main.json", encoding="utf-8")
            return bundle_fetch.subprocess.CompletedProcess([], 0)

        self.run_process.side_effect = run_parser
        with (
            patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES),
        ):
            bundle_fetch.fetch_all_repos()
        updated_repo = load_json(self.repos_path)["repositories"]["github:1"]
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert updated_source["branchHashes"]["main"] == "main-new"
        assert updated_source["branchHashes"]["dev"] is None
        assert updated_repo["name"] == "Alpha new"
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == parsed_data
        self.run_process.assert_called_once()

    def test_main_name_wins_independently_of_worker_completion_order(self) -> None:

        def process(
            source: str, repo: str, branch: str, _sha: str | None, **_kwargs: object
        ) -> bundle_fetch.BranchFetchResult:
            return bundle_fetch.BranchFetchResult(
                source, repo, branch, "new", status_changed=True, bundle_name=f"{branch} name"
            )

        with (
            patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES),
            patch.object(bundle_fetch, "process_repo_branch", side_effect=process),
        ):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["repositories"]["github:1"]["name"] == "main name"

    def test_dev_update_downloads_bundle_but_keeps_existing_main_name(self) -> None:
        self.seed_target()
        save_json(self.bundles_dir / "github~owner~alpha~main.json", self.bundle_data)
        self.fetch_hash.side_effect = lambda url, _source: "main-old" if "/main/" in url else "dev-new"
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["repositories"]["github:1"]["name"] == "Alpha old"
        self.fetch_request.assert_any_call(self.url("dev", "patches-list.json"))
        assert (self.mpp_dir / "github~owner~alpha~dev.mpp").is_file()

    def test_switching_from_main_to_cached_dev_refreshes_bundle_name(self) -> None:
        save_json(self.bundles_dir / "github~owner~alpha~dev.json", self.bundle_data)
        save_json(self.patches_dir / "github~owner~alpha~dev.json", self.patches_data)
        self.mpp_dir.mkdir()
        (self.mpp_dir / "github~owner~alpha~dev.mpp").write_bytes(self.mpp_bytes)

        def file_hash(url, _source):
            if "/main/" in url:
                raise self.http_error(url, HTTP_NOT_FOUND)
            return "dev-old"

        self.fetch_hash.side_effect = file_hash
        with patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            bundle_fetch.fetch_all_repos()
        assert load_json(self.repos_path)["repositories"]["github:1"]["name"] == "Alpha new"
        self.fetch_request.assert_called_once_with(self.bundle_data["download_url"], method="HEAD")

    def test_skipped_metadata_still_fetches_bundle_and_preserves_custom(self) -> None:
        url = "https://github.com/owner/alpha"
        save_json(
            self.repos_path,
            {
                "excludedRepos": [],
                "sources": {url: {"id": "github:1", "revancedStars": 5}},
                "repositories": self.initial_repos,
            },
        )
        save_json(self.custom_path, {url: {"revancedStars": 5}})
        with (
            patch.object(bundle_fetch, "REPO_GROUPS", 2),
            patch.object(bundle_fetch, "fetch_repo_details", side_effect=AssertionError("Metadata not scheduled")),
        ):
            bundle_fetch.fetch_all_repos(4)
        assert load_json(self.repos_path)["sources"][url]["branchHashes"]["main"] == "main-new"
        assert load_json(self.repos_path)["sources"][url]["revancedStars"] == 5
        self.fetch_request.assert_any_call(self.bundle_data["download_url"])

    def test_new_empty_repository_entry_is_fetched(self) -> None:
        self.save_repos({})
        with patch.object(bundle_fetch, "fetch_icon_color", return_value=(None, False)):
            bundle_fetch.fetch_all_repos()
        assert (
            load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"]
            == "main-new"
        )
        assert load_json(self.repos_path)["repositories"]["github:1"]["name"] == "Alpha new"
        assert load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["id"] == "github:1"

    def test_custom_repository_is_fetched_without_discovery(self) -> None:
        registry = load_json(self.repos_path)
        registry["sources"] = {}
        save_json(self.repos_path, registry)
        save_json(self.custom_path, {"https://github.com/owner/alpha": {}})
        bundle_fetch.fetch_all_repos()
        entry = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert entry["id"] == "github:1"
        assert entry["branchHashes"]["main"] == "main-new"

    @pytest.mark.parametrize("unchanged", (False, True))
    def test_renamed_download_source_is_rejected_and_target_is_fetched_in_same_run(self, unchanged) -> None:
        target_url = "https://github.com/owner/renamed"
        download_url = f"{target_url}/releases/download/latest/bundle.mpp"
        manifest = {**self.bundle_data, "download_url": download_url}
        self.responses[download_url] = self.mpp_bytes
        for branch in DEFAULT_BRANCHES:
            self.responses[self.url(branch, "patches-bundle.json")] = json.dumps(manifest).encode()
            self.responses[self.url(branch, "patches-bundle.json", "owner/renamed")] = json.dumps(manifest).encode()
            self.responses[self.url(branch, "patches-list.json", "owner/renamed")] = json.dumps(
                self.patches_data
            ).encode()
            if unchanged:
                save_json(self.bundles_dir / f"github~owner~alpha~{branch}.json", manifest)
                save_json(self.patches_dir / f"github~owner~alpha~{branch}.json", self.patches_data)
        self.fetch_hash.side_effect = lambda url, _source: next(
            f"{branch}-{'old' if unchanged else 'new'}" for branch in DEFAULT_BRANCHES if f"/{branch}/" in url
        )
        with (
            patch.object(bundle_fetch, "DEFAULT_BRANCHES", DEFAULT_BRANCHES),
            patch.object(
                bundle_fetch, "fetch_repo_details", return_value={"id": "github:1", "full_name": "Owner/Renamed"}
            ) as lookup,
        ):
            observed, uncertain = bundle_fetch.fetch_all_repos(1)
            assert observed == {target_url}
            assert uncertain == set()
            lookup.assert_called_once_with(target_url)
            registry = load_json(self.repos_path)
            assert registry["sources"]["https://github.com/owner/alpha"]["branchHashes"] == {
                branch: None for branch in DEFAULT_BRANCHES
            }
            assert registry["sources"][target_url] == {
                "id": "github:1",
                "branchHashes": {branch: f"{branch}-{'old' if unchanged else 'new'}" for branch in DEFAULT_BRANCHES},
            }
            assert load_json(self.repos_path)["repositories"]["github:1"]["repo"] == "Owner/Renamed"
            for repo in ("owner/alpha", "owner/renamed"):
                for branch in DEFAULT_BRANCHES:
                    url = build_raw_url("github", repo, branch, "patches-bundle.json")
                    assert sum(call.args[0] == url for call in self.github_metadata_request.call_args_list) == 1
            for branch in DEFAULT_BRANCHES:
                assert call(self.url(branch, "patches-list.json")) not in self.fetch_request.call_args_list
            assert self.fetch_request.call_args_list.count(call(download_url)) == 1

    @pytest.mark.parametrize("failure", (404, 503, "disabled", "excluded", "cycle"))
    def test_download_targets_without_ready_files_do_not_request_metadata(self, failure) -> None:
        target_url = "https://github.com/blocked/target"
        download_url = f"{target_url}/releases/download/latest/bundle.mpp"
        manifest_url = self.url("main", "patches-bundle.json", "blocked/target")
        self.responses[self.url("main", "patches-bundle.json")] = json.dumps(
            {**self.bundle_data, "download_url": download_url}
        ).encode()
        self.responses[download_url] = self.mpp_bytes
        if failure == "disabled":
            save_json(self.custom_path, {"https://github.com/blocked": {"disabled": True}})
        elif failure == "excluded":
            registry = load_json(self.repos_path)
            registry["excludedRepos"] = [target_url]
            save_json(self.repos_path, registry)
        elif failure == "cycle":
            self.responses[manifest_url] = json.dumps(self.bundle_data).encode()
        else:
            self.responses[manifest_url] = self.http_error(manifest_url, failure)
        with patch.object(bundle_fetch, "fetch_repo_details") as lookup:
            for _ in range(2):
                bundle_fetch.fetch_all_repos(1)
        lookup.assert_not_called()
        assert call(download_url) not in self.fetch_request.call_args_list
        target = load_json(self.repos_path)["sources"][target_url]
        assert "id" not in target
        if failure in ("disabled", "excluded"):
            assert target["disabled"] is True
        assert sum(call.args[0] == manifest_url for call in self.github_metadata_request.call_args_list) == (
            0 if failure in ("disabled", "excluded") else 2
        )

    @pytest.mark.parametrize(
        "source,repo,download_url,accepted",
        (
            ("github", "owner/alpha", "https://github.com/OWNER/ALPHA/releases/download/v1/bundle.mpp", True),
            ("github", "owner/alpha", "https://github.com/owner/other/releases/download/v1/bundle.mpp", False),
            ("codeberg", "owner/alpha", "https://github.com/owner/alpha/releases/download/v1/bundle.mpp", False),
            (
                "gitlab",
                "group/sub/project",
                "https://gitlab.com/group/sub/project/-/releases/v1/downloads/bundle.mpp",
                True,
            ),
            (
                "gitlab",
                "group/sub/project",
                "https://gitlab.com/api/v4/projects/group%2Fsub%2Fother/packages/generic/bundle/v1/bundle.mpp",
                False,
            ),
            (
                "gitlab",
                "group/sub/project",
                "https://gitlab.com/api/v4/projects/123/packages/generic/bundle/v1/bundle.mpp",
                True,
            ),
            ("gitlab", "group/sub/project", "https://gitlab.com/-/project/123/uploads/hash/bundle.mpp", True),
            ("gitea.com", "owner/alpha", "https://gitea.com/owner/alpha/releases/download/v1/bundle.mpp", True),
            ("github", "owner/alpha", "https://example.org/bundle.mpp", True),
        ),
    )
    def test_download_repository_is_checked_before_download(self, source, repo, download_url, accepted) -> None:
        manifest_url = build_raw_url(source, repo, "main", "patches-bundle.json")
        patches_url = build_raw_url(source, repo, "main", "patches-list.json")
        assert manifest_url is not None and patches_url is not None
        self.responses[manifest_url] = json.dumps({**self.bundle_data, "download_url": download_url}).encode()
        self.responses[patches_url] = json.dumps(self.patches_data).encode()
        self.responses[download_url] = self.mpp_bytes
        result = bundle_fetch.process_repo_branch(source, repo, "main", "saved")
        assert (result.mpp_content is not None) is accepted
        if not accepted:
            assert result.new_sha is None and result.error_category == "bundle"
            assert call(download_url) not in self.fetch_request.call_args_list
            assert call(patches_url) not in self.fetch_request.call_args_list

    @pytest.mark.parametrize("usable", (True, False))
    def test_repository_metadata_is_requested_only_after_bundle_files_are_ready(self, usable) -> None:
        if not usable:
            self.responses[self.url("main", "patches-bundle.json")] = b"{}"

        def lookup(url):
            assert (self.bundles_dir / "github~owner~alpha~main.json").is_file()
            assert (self.patches_dir / "github~owner~alpha~main.json").is_file()
            return {"id": "github:1", "full_name": "Owner/Alpha"}

        with patch.object(bundle_fetch, "fetch_repo_details", side_effect=lookup) as metadata:
            bundle_fetch.fetch_all_repos()
        assert metadata.call_count == int(usable)

    @pytest.mark.parametrize("rule", ("excluded", "custom"))
    def test_disabled_repository_skips_source_and_known_aliases_before_bundle_requests(self, rule) -> None:
        excluded = ["https://github.com/OWNER/ALPHA"] if rule == "excluded" else []
        if rule == "custom":
            save_json(self.custom_path, {"https://github.com/OWNER/ALPHA": {"disabled": True}})
        save_json(
            self.repos_path,
            {
                "excludedRepos": excluded,
                "repositories": self.initial_repos,
                "sources": {
                    "https://github.com/owner/alpha": {"id": "github:1"},
                    "https://github.com/owner/alias": {"id": "github:1"},
                },
            },
        )
        with patch.object(bundle_fetch, "fetch_repo_details") as metadata:
            bundle_fetch.fetch_all_repos()
        metadata.assert_not_called()
        self.fetch_request.assert_not_called()
        self.image_hash.assert_not_called()
        registry = load_json(self.repos_path)
        assert registry["excludedRepos"] == excluded
        assert registry["sources"]["https://github.com/owner/alpha"]["disabled"] is True


class TestRepositoryMetadataRefresh:
    def test_conditional_metadata_reuses_cache_and_detects_reused_url(self, block_network, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        url = "https://github.com/owner/repo"
        discovered = {url: {"branchHashes": {"main": "saved"}}}
        block_network.side_effect = [
            httpx2.Response(
                200, headers={"ETag": 'W/"first"'}, json={"id": 1, "full_name": "Owner/Repo", "stargazers_count": 8}
            ),
            httpx2.Response(304),
            httpx2.Response(200, json={"id": 2, "full_name": "owner/repo", "stargazers_count": 3}),
        ]
        current, warnings = bundle_fetch.refresh_repo_metadata(discovered, {})
        assert discovered[url] == {"branchHashes": {"main": "saved"}, "id": "github:1", "etag": 'W/"first"'}
        assert current["github:1"]["repo"] == "Owner/Repo"
        assert current["github:1"]["stars"] == 8
        cached, warnings = bundle_fetch.refresh_repo_metadata(discovered, current)
        assert cached == current
        replaced, warnings = bundle_fetch.refresh_repo_metadata(discovered, cached)
        assert discovered[url] == {"branchHashes": {"main": "saved"}, "id": "github:2"}
        assert set(replaced) == {"github:2"}
        assert replaced["github:2"]["stars"] == 3
        assert not warnings
        assert [call.args[0].headers.get("If-None-Match") for call in block_network.call_args_list] == [
            None,
            'W/"first"',
            'W/"first"',
        ]

    @pytest.mark.parametrize("alias_status", (200, 404, "timeout"))
    @pytest.mark.parametrize("reverse", (False, True))
    def test_cached_alias_does_not_override_fresh_metadata_or_clear_other_url_hash(
        self, alias_status, reverse, block_network
    ) -> None:
        old_url = "https://github.com/owner/old"
        new_url = "https://github.com/owner/new"
        discovered: dict[str, dict] = {
            url: {"id": "github:1", "branchHashes": {"main": "saved"}, "etag": '"old"'} for url in (old_url, new_url)
        }
        if reverse:
            discovered = dict(reversed(discovered.items()))
        existing = {"github:1": {"repo": "owner/new", "stars": 5, "isArchived": True}}

        def respond(request):
            if request.url.path.endswith("/old"):
                return httpx2.Response(304)
            if alias_status == "timeout":
                raise httpx2.ReadTimeout("timed out", request=request)
            return httpx2.Response(
                alias_status,
                headers={"ETag": '"changed"'},
                json={"id": 1, "full_name": "Owner/New", "stargazers_count": 10, "archived": False},
            )

        block_network.side_effect = respond
        actual, warnings = bundle_fetch.refresh_repo_metadata(discovered, existing)
        assert discovered[old_url]["branchHashes"]["main"] == "saved"
        assert discovered[new_url]["branchHashes"]["main"] == (None if alias_status == 404 else "saved")
        if alias_status == 200:
            assert actual["github:1"]["repo"] == "Owner/New"
            assert actual["github:1"]["stars"] == 10
            assert "isArchived" not in actual["github:1"]
            assert not warnings
        else:
            assert actual == existing
            assert warnings

    @pytest.mark.parametrize("existing", ({}, {"github:1": {}}))
    def test_etag_without_cached_metadata_uses_unconditional_request(self, existing, block_network) -> None:
        url = "https://github.com/owner/repo"
        discovered = {url: {"id": "github:1", "etag": '"stale"', "branchHashes": {"main": "saved"}}}
        block_network.side_effect = None
        block_network.return_value = httpx2.Response(200, json={"id": 1, "full_name": "owner/repo"})
        bundle_fetch.refresh_repo_metadata(discovered, existing)
        assert "If-None-Match" not in block_network.call_args.args[0].headers
        assert "etag" not in discovered[url]

    def test_disabled_identity_skips_known_urls_and_tracks_unknown_aliases(self) -> None:
        old_url = "https://github.com/owner/old"
        new_url = "https://github.com/owner/new"
        existing = {"github:1": {"repo": "owner/old"}}
        discovered = {
            old_url: {"id": "github:1", "disabled": True, "branchHashes": {"main": "saved"}},
            new_url: {"branchHashes": {"main": "saved"}},
        }
        with patch.object(
            bundle_fetch, "fetch_repo_details", return_value={"id": "github:1", "full_name": "Owner/New"}
        ) as lookup:
            actual, warnings = bundle_fetch.refresh_repo_metadata(discovered, existing)
        lookup.assert_called_once_with(new_url)
        assert discovered[new_url]["id"] == "github:1"
        assert not warnings
        with patch.object(bundle_fetch, "fetch_repo_details") as lookup:
            bundle_fetch.refresh_repo_metadata(discovered, actual)
        lookup.assert_not_called()


def test_run_rotates_groups_and_preserves_other_state(monkeypatch, tmp_path) -> None:
    state_path = tmp_path / "state.json"
    state = {
        "history": {},
        "appHashes": {"github:1": {"app": "hash"}},
        "lastDaily": "2026-12-01",
        "nextRepoGroup": 2,
    }
    save_json(state_path, state)
    monkeypatch.setattr(bundle_fetch, "STATE_PATH", state_path)
    monkeypatch.setattr(bundle_fetch, "REPO_GROUPS", 4)
    with patch.object(bundle_fetch, "fetch_all_repos") as fetch:
        for next_group in (3, 0, 1, 2):
            bundle_fetch.run()
            assert load_json(state_path) == {**state, "nextRepoGroup": next_group}
            assert list(load_json(state_path)) == list(state)
        assert fetch.call_args_list == [call(2), call(3), call(0), call(1)]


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
    "source,host,groups,partitions",
    (
        ("github", "github.com", 2, ((1, 2, 3), (4, 5, 6))),
        ("github", "github.com", 3, ((4,), (2, 3, 5, 6), (1,))),
        ("github", "github.com", 4, ((1, 3), (5,), (2,), (4, 6))),
        ("gitlab", "gitlab.com", 4, ((5,), (1, 3), (4, 6), (2,))),
        ("codeberg", "codeberg.org", 4, ((5,), (1, 3), (4, 6), (2,))),
        ("gitea.com", "gitea.com", 4, ((2,), (4, 6), (1, 3), (5,))),
    ),
)
def test_metadata_groups_keep_cached_repos_and_always_resolve_new_urls(
    source, host, groups, partitions, monkeypatch
) -> None:
    monkeypatch.setattr(bundle_fetch, "REPO_GROUPS", groups)
    existing = {f"{source}:{number}": {"repo": f"owner/repo-{number}", "stars": 1} for number in range(1, 7)}
    registry: dict[str, dict] = {
        f"https://{host}/owner/repo-{number}": {"id": f"{source}:{number}", "branchHashes": {"main": "saved"}}
        for number in range(1, 7)
    }
    registry.update(
        {
            f"https://{host}/owner/new": {"branchHashes": {"main": "saved"}},
            f"https://{host}/owner/invalid": {},
            f"https://{host}/owner/disabled": {
                "id": f"{source}:7",
                "disabled": True,
                "branchHashes": {"main": "saved"},
            },
        }
    )
    for group, partition in [(None, tuple(range(1, 7))), *enumerate(partitions)]:
        discovered = {url: dict(entry) for url, entry in registry.items()}

        def lookup(url):
            return {"id": registry[url].get("id", f"{source}:100"), "full_name": url.split("/", 3)[3], "stars": 10}

        with patch.object(bundle_fetch, "fetch_repo_details", side_effect=lookup) as request:
            actual, warnings = bundle_fetch.refresh_repo_metadata(discovered, existing, group)
        selected_ids = {f"{source}:{number}" for number in partition}
        expected = {url for url, entry in registry.items() if entry.get("id") in selected_ids}
        expected.add(f"https://{host}/owner/new")
        assert {call.args[0] for call in request.call_args_list} == expected
        assert not warnings
        assert set(existing) <= actual.keys()
        for number in range(1, 7):
            assert actual[f"{source}:{number}"]["stars"] == (10 if number in partition else 1)
        assert discovered[f"https://{host}/owner/new"]["id"] == f"{source}:100"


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
    previous = {"github:1": {"repo": "owner/alpha", "image": "old-image", "accentColor": "#dc3c28"}}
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
            bundle_fetch,
            "request",
            side_effect=lambda url, *_args: httpx2.Response(
                200, content=content[url], request=httpx2.Request("GET", url)
            ),
        ),
    ):
        result = bundle_fetch.process_repo_branch(source, repo, "main", None)
    assert result.error_message is None
    assert not result.needs_parse
    assert result.new_sha == hashlib.sha256(content[manifest_url]).hexdigest()
    assert result.bundle_data == manifest
    assert result.patches_content is not None
    assert json.loads(result.patches_content) == patch_list


@pytest.mark.parametrize(
    "api,headers,expected",
    (
        ("github", {"ETag": '"sha"'}, "sha"),
        ("gitlab", {"x-gitlab-content-sha256": "sha"}, "sha"),
    ),
)
def test_self_hosted_image_hash_uses_configured_api_family(monkeypatch, api, headers, expected):
    monkeypatch.setitem(GIT_HOSTS, "git.example.org", {"api": api})
    with patch.object(bundle_fetch, "request", return_value=httpx2.Response(200, headers=headers)):
        assert bundle_fetch.get_remote_file_hash("https://git.example.org/image.png", "git.example.org") == expected
