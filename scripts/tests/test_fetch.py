import base64
import hashlib
import io
import json
import threading
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import fetch_patches
import fetch_repos
import main as sync
from common import http, log, repositories
from common.constants import DEFAULT_BRANCHES
from common.files import load_json, save_json
from common.models import BranchState
from common.repositories import build_raw_url
from fetcher import branch as branch_module
from fetcher import mpp, parser

DOWNLOAD_WAIT_TIMEOUT_SECONDS = 5
HTTP_NOT_FOUND = 404


def test_conditional_file_uses_etag_handles_304_and_falls_back_to_content_hash(block_network) -> None:
    url = build_raw_url("github", "owner/alpha", "main", "patches-bundle.json")
    assert url is not None
    content = b'{"download_url": "bundle.mpp"}'
    block_network.side_effect = [
        httpx2.Response(200, headers={"ETag": 'W/"new-hash"'}, content=content),
        httpx2.Response(304),
        httpx2.Response(200, content=content),
    ]
    assert http.get_conditional_file(url, "old-hash") == ("new-hash", content)
    assert block_network.call_args_list[0].args[0].headers["If-None-Match"] == '"old-hash"'
    assert http.get_conditional_file(url, "old-hash") == ("old-hash", None)
    assert http.get_conditional_file(url, None) == (hashlib.sha256(content).hexdigest(), content)
    assert "If-None-Match" not in block_network.call_args_list[2].args[0].headers


@pytest.mark.parametrize("failure", (None, httpx2.ConnectError("Download failed")))
def test_concurrent_targets_share_download_without_blocking_other_urls(failure: BaseException | None) -> None:
    shared_url = "https://example.com/shared.mpp"
    other_url = "https://example.com/other.mpp"
    download_started = threading.Event()
    release_download = threading.Event()
    downloads = mpp.BundleDownloads()

    def download(url: str) -> httpx2.Response:
        if url == shared_url:
            download_started.set()
            assert release_download.wait(timeout=DOWNLOAD_WAIT_TIMEOUT_SECONDS)
            if failure is not None:
                raise failure
        return httpx2.Response(200, content=url.encode(), request=httpx2.Request("GET", url))

    with (
        patch.object(mpp, "request", side_effect=download) as request,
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
def test_download_requires_an_mpp_filename(url, filename, accepted) -> None:
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else {}
    response = httpx2.Response(200, content=b"bundle", headers=headers, request=httpx2.Request("GET", url))
    with patch.object(mpp, "request", return_value=response):
        if accepted:
            assert mpp.BundleDownloads().download(url) == b"bundle"
        else:
            with pytest.raises(ValueError):
                mpp.BundleDownloads().download(url)


class TestBundleFetch:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context, http_error) -> None:
        self.patch_context = patch_context
        self.repo_group = zlib.crc32(b"https://github.com/owner/alpha") % fetch_patches.REPO_GROUPS
        self.http_error = http_error
        self.root = tmp_path
        self.parser_dir = self.root / "bundle-parser"
        self.parser_dir.mkdir()
        self.patches_dir = self.root / "patches"
        self.mpp_dir = self.parser_dir / "mpp"
        self.repos_path = self.root / "repos.json"
        self.custom_path = self.root / "custom.json"
        self.public_path = self.root / "bundles.json"
        save_json(self.custom_path, {})
        save_json(
            self.public_path,
            {"bundles": [{"id": "github:1", "branch": "main", "version": "1.0.0", "updatedAt": 1_700_000_000_000}]},
        )
        self.main_patch_names: dict[str, list[str]] = {}
        self.updated_path = self.parser_dir / "updated_files.txt"
        self.parsed_path = self.parser_dir / "parsed_files.txt"
        self.initial_repos: dict[str, dict] = {
            "github:1": {
                "repo": "owner/alpha",
                "stars": 1,
                "description": "",
                "avatarUrl": "",
                "image": "image-old",
            }
        }
        self.patch_context.enter_context(
            patch.object(
                fetch_repos,
                "fetch_repo_details",
                side_effect=lambda url, _etag=None: {
                    "id": "github:1" if url.endswith("owner/alpha") else "github:2",
                    "full_name": "owner/alpha",
                    "stars": 1,
                },
            )
        )
        self.download_url = "https://github.com/owner/alpha/releases/download/latest/bundle.mpp"
        self.bundle_data = {
            "version": "1.0.0",
            "created_at": 1_700_000_000_000,
            "download_url": self.download_url,
        }
        save_json(
            self.repos_path,
            {
                "excludedRepos": [],
                "repositories": self.initial_repos,
                "sources": {
                    "https://github.com/owner/alpha": {
                        "id": "github:1",
                        "branches": {
                            "main": self.branch_state("main-old"),
                            "dev": self.branch_state("dev-old"),
                        },
                    }
                },
            },
        )
        self.patches_data = {"version": "1.0.0", "patches": [{"name": "Valid patch"}]}
        mpp_buffer = io.BytesIO()
        with zipfile.ZipFile(mpp_buffer, "w") as archive:
            archive.writestr("META-INF/MANIFEST.MF", "Name: Alpha new\n")
        self.mpp_bytes = mpp_buffer.getvalue()
        self.responses: dict[str, bytes | Exception] = {self.download_url: self.mpp_bytes}
        for branch in DEFAULT_BRANCHES:
            self.responses[self.url(branch, "patches-bundle.json")] = json.dumps(self.bundle_data).encode()
            self.responses[self.url(branch, "patches-list.json")] = json.dumps(self.patches_data).encode()
        self.patch_context.enter_context(
            patch.multiple(
                fetch_patches,
                PATCHES_DIR=self.patches_dir,
                REPOS_JSON_PATH=self.repos_path,
                CUSTOM_JSON_PATH=self.custom_path,
                BUNDLES_JSON_PATH=self.public_path,
            )
        )
        self.patch_context.enter_context(
            patch.multiple(
                parser,
                BUNDLE_PARSER_DIR=self.parser_dir,
                PATCHES_DIR=self.patches_dir,
                MPP_DIR=self.mpp_dir,
                UPDATED_FILES_PATH=self.updated_path,
                PARSED_FILES_PATH=self.parsed_path,
            )
        )
        self.patch_context.enter_context(patch.object(repositories, "DEFAULT_BRANCHES", ("main",)))
        self.patch_context.enter_context(
            patch.multiple(fetch_repos, REPOS_JSON_PATH=self.repos_path, CUSTOM_JSON_PATH=self.custom_path)
        )
        self.fetch_request = MagicMock(side_effect=self.download)
        self.patch_context.enter_context(patch.object(branch_module, "request", self.fetch_request))
        self.patch_context.enter_context(patch.object(mpp, "request", self.fetch_request))
        self.fetch_hash = MagicMock(return_value="main-new")
        self.image_hash = MagicMock(return_value="image-old")
        self.head_request = MagicMock(return_value=httpx2.Response(200))

        def file_hash(url: str, source: str) -> str:
            if url.endswith("patches-bundle.png"):
                return self.image_hash(url, source)
            return self.fetch_hash(url, source)

        self.patch_context.enter_context(patch.object(fetch_repos, "get_remote_file_hash", side_effect=file_hash))
        self.github_metadata_request = self.patch_context.enter_context(
            patch.object(branch_module, "get_conditional_file", side_effect=self.github_metadata)
        )
        self.patch_context.enter_context(patch.object(log, "append_step_summary"))
        self.run_process = self.patch_context.enter_context(patch.object(parser.subprocess, "run"))

    def branch_state(
        self,
        sha: str = "main-old",
        name: str = "Cached name",
        updated_at: int = 1_700_000_000_000,
        version: str = "1.0.0",
    ) -> BranchState:
        return {
            "hash": sha,
            "name": name,
            "updatedAt": updated_at,
            "version": version,
        }

    def fetch_and_refresh(self, group: int) -> None:
        fetch_patches.fetch_branches(load_json(self.repos_path), group, self.main_patch_names)
        fetch_repos.refresh_repositories(load_json(self.repos_path), group)

    def test_full_sync_and_separate_commands_save_the_same_data(self, monkeypatch) -> None:
        repo_url = "https://github.com/owner/alpha"
        state_path = self.root / "state.json"
        catalog_path = self.root / "catalog.json"
        official_path = self.root / "official.json"
        initial_registry = load_json(self.repos_path)
        initial_state = {"mainPatchNames": {}, "appHashes": {}, "history": {}}
        official_payload = {
            "bundles": [{"source": "github", "repo": "owner/alpha", "hotRank": 0}],
            "store": {},
        }

        def fake_official_discover() -> tuple[list[str], str | None]:
            save_json(official_path, official_payload)
            return [repo_url], None

        for module in (sync, sync.discover_sources, sync.update_bundles):
            monkeypatch.setattr(module, "REPOS_JSON_PATH", self.repos_path)
        for module in (sync, fetch_patches, fetch_repos, sync.update_bundles):
            monkeypatch.setattr(module, "STATE_PATH", state_path)
        monkeypatch.setattr(fetch_patches, "BUNDLES_JSON_PATH", catalog_path)
        monkeypatch.setattr(
            sync.discover_sources,
            "PROVIDERS",
            {"official": SimpleNamespace(discover=fake_official_discover)},
        )
        monkeypatch.setattr(sync.update_bundles, "CUSTOM_JSON_PATH", self.custom_path)
        monkeypatch.setattr(sync.update_bundles, "BUNDLES_JSON_PATH", catalog_path)
        monkeypatch.setattr(sync.update_bundles.catalog, "OFFICIAL_BUNDLES_PATH", official_path)
        monkeypatch.setattr(sync.update_bundles.local_data, "PATCHES_DIR", self.patches_dir)
        monkeypatch.setattr(sync.update_bundles, "fetch_icon_colors", lambda _targets: {})
        monkeypatch.setattr(sync.http, "HTTP_CLIENT", MagicMock())
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        clock = SimpleNamespace(time=lambda: 1_800_000_000)
        monkeypatch.setattr(sync.update_bundles.catalog, "time", clock)
        monkeypatch.setattr(sync.update_bundles.local_data, "time", clock)

        save_json(state_path, initial_state)
        sync.main(["--normal"])
        outputs = (self.repos_path, state_path, catalog_path)
        expected = [path.read_bytes() for path in outputs]
        assert load_json(catalog_path)["bundles"][0]["isOfficial"]

        save_json(self.repos_path, initial_registry)
        save_json(state_path, initial_state)
        catalog_path.unlink()
        official_path.unlink()
        for command in ("discover-sources", "fetch-patches", "fetch-repos", "update-bundles"):
            sync.main([command])
        assert [path.read_bytes() for path in outputs] == expected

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
            self.mpp_dir / "github~owner~alpha~main.mpp": b"old mpp",
        }
        for path, content in old_contents.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return old_contents

    def test_fetches_branches_deduplicates_mpp_and_reads_bundle_name(self) -> None:
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-new"
        self.updated_path.write_text("mpp/stale.mpp", encoding="utf-8")
        with patch.object(repositories, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.repo_group)
        for branch in DEFAULT_BRANCHES:
            file_prefix = f"github~owner~alpha~{branch}"
            assert load_json(self.patches_dir / f"{file_prefix}.json") == self.patches_data
            assert not (self.mpp_dir / f"{file_prefix}.mpp").exists()
        updated_repo = load_json(self.repos_path)["repositories"]["github:1"]
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert "name" not in updated_repo
        for branch in DEFAULT_BRANCHES:
            assert updated_source["branches"][branch] == self.branch_state(f"{branch}-new", "Alpha new")
        assert not self.updated_path.exists()
        self.run_process.assert_not_called()
        assert self.fetch_request.call_args_list.count(call(self.download_url)) == 1

    @pytest.mark.parametrize(
        "content",
        (
            HTTP_NOT_FOUND,
            503,
            httpx2.ConnectError("Patch list unavailable"),
            b"invalid json",
            b'{"patches": [{"name": "Valid patch"}]}',
            b'{"version": "1.0.0", "patches": []}',
            b'{"version": "1.0.0", "patches": [{"name": "Template", "compatiblePackages": [{"packageName": "com.example.app"}]}]}',
        ),
    )
    def test_unusable_patch_list_queues_downloaded_mpp(self, content) -> None:
        url = self.url("main", "patches-list.json")
        self.responses[url] = self.http_error(url, content) if isinstance(content, int) else content
        result = fetch_patches.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert result.needs_parse
        assert result.new_sha == "main-new"
        assert result.mpp_content == self.mpp_bytes

    @pytest.mark.parametrize(
        "bundle_version,patches_version,needs_parse",
        (
            (" v1.0.0 ", "1.0.0", False),
            ("1.0.0-dev.1", " v1.0.0-dev.1 ", False),
            ("1.54.0", "4.3.0", True),
            ("vv1.0.0", "1.0.0", True),
            (None, "1.0.0", True),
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
        result = fetch_patches.process_repo_branch("github", "owner/alpha", "main", "main-old")
        assert result.needs_parse is needs_parse
        assert (result.patches_content is None) is needs_parse

    def test_refetches_unchanged_main_when_dev_becomes_unavailable(self) -> None:
        registry = load_json(self.repos_path)
        registry["sources"]["https://github.com/owner/alpha"]["branches"]["dev"] = self.branch_state(
            "dev-old", version="1.1.0-dev.1"
        )
        save_json(self.repos_path, registry)
        save_json(
            self.public_path,
            {
                "bundles": [
                    {"id": "github:1", "branch": "dev", "version": "1.1.0-dev.1", "updatedAt": 1_700_000_000_000}
                ]
            },
        )
        self.main_patch_names = {"github:1": ["Valid patch"]}
        self.fetch_hash.side_effect = lambda url, _source: (
            self.http_error(url, HTTP_NOT_FOUND) if "/dev/" in url else "main-old"
        )
        self.responses[self.url("dev", "patches-bundle.json")] = self.http_error(
            self.url("dev", "patches-bundle.json"), HTTP_NOT_FOUND
        )
        with patch.object(repositories, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.repo_group)
        assert load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branches"]["dev"] is None
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == self.patches_data

    def test_unchanged_target_verifies_mpp_without_redownloading(self) -> None:
        self.fetch_hash.return_value = "main-old"
        fetch_patches.fetch_branches(load_json(self.repos_path), self.repo_group)
        assert self.fetch_request.call_args_list == [
            call(self.url("main", "patches-bundle.json")),
            call(self.download_url, method="HEAD"),
        ]
        self.run_process.assert_not_called()

    def test_unsupported_head_falls_back_to_download(self) -> None:
        self.seed_target()
        self.fetch_hash.return_value = "main-old"
        self.head_request.side_effect = self.http_error(self.download_url, 405)
        self.fetch_and_refresh(self.repo_group)
        assert (
            load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branches"]["main"]["hash"]
            == "main-old"
        )
        assert self.fetch_request.call_args_list == [
            call(self.url("main", "patches-bundle.json")),
            call(self.download_url, method="HEAD"),
            call(self.download_url),
        ]

    @pytest.mark.parametrize("changed_branch", (None, "main", "dev"))
    @pytest.mark.parametrize("status_code", (None, HTTP_NOT_FOUND))
    def test_shared_mpp_is_checked_once_and_preserves_branch_state(self, changed_branch, status_code) -> None:
        for branch in DEFAULT_BRANCHES:
            save_json(self.patches_dir / f"github~owner~alpha~{branch}.json", self.patches_data)
        self.fetch_hash.side_effect = lambda url, _source: next(
            f"{branch}-{'new' if branch == changed_branch else 'old'}"
            for branch in DEFAULT_BRANCHES
            if f"/{branch}/" in url
        )
        if status_code is not None:
            self.head_request.side_effect = self.http_error(self.download_url, status_code)
        with patch.object(repositories, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.repo_group)
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        for branch in DEFAULT_BRANCHES:
            expected_sha = f"{branch}-{'new' if branch == changed_branch else 'old'}"
            assert updated_source["branches"][branch] == (
                None
                if changed_branch is None and status_code
                else self.branch_state(expected_sha, "Alpha new" if branch == changed_branch else "Cached name")
            )
        assert self.head_request.call_count == (changed_branch is None)
        assert self.fetch_request.call_args_list.count(call(self.download_url)) == (changed_branch is not None)

    @pytest.mark.parametrize(
        "stage,failure",
        (
            ("hash", TimeoutError("Timed out")),
            ("metadata", 503),
            ("mpp", httpx2.ConnectError("DNS failure")),
            ("verify", TimeoutError("Check failed")),
        ),
    )
    def test_temporary_request_failure_preserves_saved_target(self, stage, failure) -> None:
        old_contents = self.seed_target()
        if stage == "hash":
            self.fetch_hash.side_effect = failure
        elif stage == "verify":
            self.fetch_hash.return_value = "main-old"
            self.head_request.side_effect = failure
        else:
            url = self.url("main", "patches-bundle.json") if stage == "metadata" else self.download_url
            self.responses[url] = self.http_error(url, failure) if isinstance(failure, int) else failure
        self.fetch_and_refresh(self.repo_group)
        assert (
            load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branches"]["main"]["hash"]
            == "main-old"
        )
        for path, content in old_contents.items():
            assert path.read_bytes() == content
        self.run_process.assert_not_called()

    @pytest.mark.parametrize("stage,value", (("metadata", 404), ("metadata", b"{}"), ("mpp", 451)))
    def test_unavailable_or_invalid_target_clears_sha_without_deleting_files(self, stage, value) -> None:
        old_contents = self.seed_target()
        url = self.url("main", "patches-bundle.json") if stage == "metadata" else self.download_url
        self.responses[url] = self.http_error(url, value) if isinstance(value, int) else value
        self.fetch_and_refresh(self.repo_group)
        assert load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branches"]["main"] is None
        for path, content in old_contents.items():
            assert path.read_bytes() == content

    def test_split_fetch_errors_separates_expected_from_summary_issues(self) -> None:
        results = [
            fetch_patches.BranchFetchResult("github", "owner/alpha", "main", "main-sha"),
            fetch_patches.BranchFetchResult(
                "github",
                "owner/alpha",
                "dev",
                None,
                status_changed=True,
                error_message="404",
            ),
            fetch_patches.BranchFetchResult(
                "github",
                "owner/beta",
                "main",
                None,
                status_changed=True,
                error_message="bad sig",
            ),
            fetch_patches.BranchFetchResult("github", "owner/gamma", "dev", "dev-sha", error_message="503"),
            fetch_patches.BranchFetchResult(
                "github",
                "owner/delta",
                "main",
                None,
                status_changed=True,
                error_message="parser failed",
            ),
        ]
        ignored, issues = fetch_patches._split_fetch_errors(results)
        assert ignored == [
            "https://github.com/owner/alpha (dev): 404",
            "https://github.com/owner/beta (main): bad sig",
            "https://github.com/owner/delta (main): parser failed",
        ]
        assert issues == ["https://github.com/owner/gamma (dev): 503"]

    @pytest.mark.parametrize("status,is_ignored", ((404, True), (451, True), (503, False)))
    def test_repository_metadata_errors_use_the_correct_log_group(self, status, is_ignored) -> None:
        message = f"HTTP Error {status}"
        details = {"error": message, f"is_{status}": True}
        with (
            patch.object(fetch_repos, "fetch_repo_details", return_value=details),
            patch.object(log, "log_group") as ignored_logs,
            patch.object(log, "report_group", return_value="") as errors,
        ):
            self.fetch_and_refresh(self.repo_group)
        line = f"https://github.com/owner/alpha: {message}"
        assert (line in ignored_logs.call_args.args[1]) is is_ignored
        assert (line in errors.call_args.args[2]) is not is_ignored

    def test_partial_parser_batch_publishes_only_successful_target(self) -> None:
        for branch in DEFAULT_BRANCHES:
            patch_url = self.url(branch, "patches-list.json")
            self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.responses[self.url("main", "patches-list.json")] = json.dumps(
            {**self.patches_data, "version": "4.3.0"}
        ).encode()
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-new"
        parsed_data = {**self.patches_data, "version": "2.0.0"}

        def run_parser(*_args: object, **_kwargs: object) -> parser.subprocess.CompletedProcess:
            assert not self.parsed_path.exists()
            save_json(self.patches_dir / "github~owner~alpha~main.json", parsed_data)
            self.parsed_path.write_text("github~owner~alpha~main.json", encoding="utf-8")
            return parser.subprocess.CompletedProcess([], 0)

        self.run_process.side_effect = run_parser
        with patch.object(repositories, "DEFAULT_BRANCHES", DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.repo_group)
        updated_source = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert updated_source["branches"]["main"]["hash"] == "main-new"
        assert updated_source["branches"]["dev"] is None
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == parsed_data
        self.run_process.assert_called_once()

    def test_parser_failure_clears_pending_branch_before_raising(self) -> None:
        self.seed_target()
        patch_url = self.url("main", "patches-list.json")
        self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.run_process.side_effect = OSError("Cannot launch parser")
        with pytest.raises(OSError):
            self.fetch_and_refresh(self.repo_group)
        assert load_json(self.repos_path)["repositories"] == self.initial_repos
        assert load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branches"]["main"] is None

    def test_custom_repository_is_fetched_without_discovery(self) -> None:
        registry = load_json(self.repos_path)
        registry["sources"] = {}
        save_json(self.repos_path, registry)
        save_json(self.custom_path, {"https://github.com/owner/alpha": {}})
        self.fetch_and_refresh(self.repo_group)
        entry = load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]
        assert entry["id"] == "github:1"
        assert entry["branches"]["main"]["hash"] == "main-new"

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
            for branch in DEFAULT_BRANCHES:
                save_json(self.patches_dir / f"github~owner~alpha~{branch}.json", self.patches_data)
        self.fetch_hash.side_effect = lambda url, _source: next(
            f"{branch}-{'old' if unchanged else 'new'}" for branch in DEFAULT_BRANCHES if f"/{branch}/" in url
        )
        with (
            patch.object(repositories, "DEFAULT_BRANCHES", DEFAULT_BRANCHES),
            patch.object(
                fetch_repos, "fetch_repo_details", return_value={"id": "github:1", "full_name": "Owner/Renamed"}
            ),
        ):
            self.fetch_and_refresh(self.repo_group)
        registry = load_json(self.repos_path)
        assert registry["sources"]["https://github.com/owner/alpha"]["branches"] == {
            branch: None for branch in DEFAULT_BRANCHES
        }
        assert registry["sources"][target_url]["id"] == "github:1"
        assert registry["repositories"]["github:1"]["repo"] == "Owner/Renamed"
        assert self.fetch_request.call_args_list.count(call(download_url)) == 1

    @pytest.mark.parametrize("failure", (404, "disabled", "excluded", "cycle"))
    def test_download_targets_resolve_metadata_unless_disabled(self, failure) -> None:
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
        with patch.object(
            fetch_repos, "fetch_repo_details", return_value={"error": "404 Not Found", "is_404": True}
        ) as lookup:
            self.fetch_and_refresh(1)
        if failure in ("disabled", "excluded"):
            lookup.assert_not_called()
        else:
            lookup.assert_called_once_with(target_url, None)
        assert call(download_url) not in self.fetch_request.call_args_list
        assert "id" not in load_json(self.repos_path)["sources"][target_url]

    @pytest.mark.parametrize("known_repo", (False, True))
    def test_new_default_branch_is_fetched_on_the_next_run_outside_its_group(self, known_repo) -> None:
        custom_url = "https://github.com/owner/custom"
        dead_url = "https://github.com/owner/dead"
        save_json(
            self.repos_path,
            {
                "sources": {
                    custom_url: {"id": "github:55", "branches": {"main": self.branch_state("old")}}
                    if known_repo
                    else {},
                    dead_url: {},
                },
                "excludedRepos": [],
                "repositories": {"github:55": {"repo": "owner/custom"}} if known_repo else {},
            },
        )
        custom_manifest = {
            **self.bundle_data,
            "download_url": "https://github.com/owner/custom/releases/download/v1/bundle.mpp",
        }
        self.responses = {
            self.url("main", "patches-bundle.json", "owner/custom"): self.http_error(
                self.url("main", "patches-bundle.json", "owner/custom"), 404
            ),
            self.url("rvx-latest", "patches-bundle.json", "owner/custom"): json.dumps(custom_manifest).encode(),
            self.url("rvx-latest", "patches-list.json", "owner/custom"): json.dumps(self.patches_data).encode(),
            custom_manifest["download_url"]: self.mpp_bytes,
            self.url("main", "patches-bundle.json", "owner/dead"): self.http_error(
                self.url("main", "patches-bundle.json", "owner/dead"), 404
            ),
        }

        def lookup(url: str, _etag=None) -> dict:
            if url == custom_url:
                return {"id": "github:55", "full_name": "owner/custom", "default_branch": "rvx-latest", "stars": 10}
            return {"error": "404 Not Found", "is_404": True}

        with patch.object(fetch_repos, "fetch_repo_details", side_effect=lookup) as mock_lookup:
            self.fetch_and_refresh(zlib.crc32(custom_url.encode()) % fetch_patches.REPO_GROUPS)
            assert {c.args[0] for c in mock_lookup.call_args_list} == {custom_url, dead_url}
            assert "rvx-latest" not in load_json(self.repos_path)["sources"][custom_url]["branches"]
            assert call(custom_manifest["download_url"]) not in self.fetch_request.call_args_list
            mock_lookup.reset_mock()
            next_group = (zlib.crc32(custom_url.encode()) + 1) % fetch_patches.REPO_GROUPS
            self.fetch_and_refresh(next_group)
            mock_lookup.assert_called_once_with(dead_url, None)

        registry = load_json(self.repos_path)
        assert registry["repositories"]["github:55"]["defaultBranch"] == "rvx-latest"
        assert registry["sources"][custom_url]["branches"]["rvx-latest"]["hash"] == "main-new"
        assert "branches" in registry["sources"][dead_url]

    @pytest.mark.parametrize(
        "source,repo,download_url,accepted",
        (
            ("github", "owner/alpha", "https://github.com/OWNER/ALPHA/releases/download/v1/bundle.mpp", True),
            ("github", "owner/alpha", "https://github.com/owner/other/releases/download/v1/bundle.mpp", False),
            ("codeberg", "owner/alpha", "https://github.com/owner/alpha/releases/download/v1/bundle.mpp", False),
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
            ("gitea", "owner/alpha", "https://gitea.com/owner/alpha/releases/download/v1/bundle.mpp", True),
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
        result = fetch_patches.process_repo_branch(source, repo, "main", "saved")
        assert (result.patches_content is not None) is accepted
        assert result.mpp_content is None
        if not accepted:
            assert result.new_sha is None
            assert call(download_url) not in self.fetch_request.call_args_list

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
        with patch.object(fetch_repos, "fetch_repo_details") as metadata:
            self.fetch_and_refresh(self.repo_group)
        metadata.assert_not_called()
        self.github_metadata_request.assert_not_called()
        self.fetch_request.assert_not_called()
        self.image_hash.assert_not_called()

    def test_image_check_skips_unavailable_repo_and_preserves_hash_on_failure(self) -> None:
        self.repo_group = zlib.crc32(b"github:1") % fetch_patches.REPO_GROUPS
        registry = load_json(self.repos_path)
        del registry["sources"]["https://github.com/owner/alpha"]["branches"]["dev"]
        save_json(self.repos_path, registry)
        self.fetch_hash.side_effect = self.http_error(self.url("main", "patches-bundle.json"), HTTP_NOT_FOUND)
        self.fetch_and_refresh(self.repo_group)
        self.image_hash.assert_not_called()

        save_json(self.repos_path, registry)
        self.seed_target()
        self.fetch_hash.side_effect = None
        self.fetch_hash.return_value = "main-old"
        self.image_hash.side_effect = TimeoutError("Image check failed")
        self.fetch_and_refresh(self.repo_group)
        self.image_hash.assert_called_once()
        assert load_json(self.repos_path)["repositories"]["github:1"]["image"] == "image-old"

        registry = load_json(self.repos_path)
        registry["repositories"]["github:1"]["accentColor"] = "#518cfc"
        save_json(self.repos_path, registry)
        self.image_hash.side_effect = None
        self.image_hash.return_value = "image-new"
        self.fetch_and_refresh(self.repo_group)
        updated = load_json(self.repos_path)["repositories"]["github:1"]
        assert updated["image"] == "image-new"
        assert "accentColor" not in updated

    def test_missing_image_is_cached_and_rechecked_in_its_group(self) -> None:
        repo_id = "github:1"
        image_group = zlib.crc32(repo_id.encode()) % fetch_repos.REPO_GROUPS
        other_group = (image_group + 1) % fetch_repos.REPO_GROUPS
        metadata = {"repo": "owner/alpha", "accentColor": "#518cfc"}
        repos = {repo_id: metadata}
        image_url = self.url("main", "patches-bundle.png")
        self.image_hash.side_effect = [TimeoutError("Image check failed"), self.http_error(image_url, HTTP_NOT_FOUND)]
        fetch_repos.refresh_bundle_images(repos, (repo_id,), other_group, repos)
        assert "image" not in metadata

        fetch_repos.refresh_bundle_images(repos, (repo_id,), other_group, repos)
        assert metadata["image"] is None
        assert metadata["accentColor"] == "#518cfc"
        self.image_hash.reset_mock(side_effect=True)
        fetch_repos.refresh_bundle_images(repos, (repo_id,), other_group, repos)
        self.image_hash.assert_not_called()
        self.image_hash.return_value = "image-new"
        fetch_repos.refresh_bundle_images(repos, (repo_id,), image_group, repos)
        assert metadata["image"] == "image-new"

    def test_inactive_sources_rotate_by_group_while_new_and_active_always_fetch(self) -> None:
        active_url = "https://github.com/owner/alpha"
        new_url = "https://github.com/owner/new"
        inactive_urls = [f"https://github.com/owner/dead-{index}" for index in range(1, 9)]
        registry = {
            "excludedRepos": [],
            "repositories": self.initial_repos,
            "sources": {
                active_url: {"id": "github:1", "branches": {"main": self.branch_state("main-old")}},
                new_url: {},
                **{url: {"branches": {"main": None}} for url in inactive_urls},
            },
        }
        seen_inactive: list[str] = []
        requested: set[str] = set()

        def record(source: str, repo: str, branch: str, sha: str | None, **_kwargs: object):
            requested.add(f"https://github.com/{repo}")
            return fetch_patches.BranchFetchResult(source, repo, branch, sha)

        for group in range(fetch_patches.REPO_GROUPS):
            save_json(self.repos_path, registry)
            requested.clear()
            with patch.object(fetch_patches, "process_repo_branch", side_effect=record):
                self.fetch_and_refresh(group)
            assert {active_url, new_url} <= requested
            seen_inactive.extend(requested & set(inactive_urls))
        assert len(seen_inactive) == len(inactive_urls)
        assert set(seen_inactive) == set(inactive_urls)


class TestRepositoryMetadataRefresh:
    def test_conditional_metadata_reuses_cache_and_detects_reused_url(self, block_network, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        url = "https://github.com/owner/repo"
        group = zlib.crc32(url.encode()) % fetch_patches.REPO_GROUPS
        discovered = {url: {"branches": {"main": {"hash": "saved", "name": "Cached name"}}}}
        block_network.side_effect = [
            httpx2.Response(
                200, headers={"ETag": 'W/"first"'}, json={"id": 1, "full_name": "Owner/Repo", "stargazers_count": 8}
            ),
            httpx2.Response(304),
            httpx2.Response(200, json={"id": 2, "full_name": "owner/repo", "stargazers_count": 3}),
        ]
        current, warnings = fetch_repos.refresh_repo_metadata(discovered, {}, group)
        assert discovered[url] == {
            "branches": {"main": {"hash": "saved", "name": "Cached name"}},
            "id": "github:1",
            "etag": 'W/"first"',
        }
        assert current["github:1"]["stars"] == 8
        cached, warnings = fetch_repos.refresh_repo_metadata(discovered, current, group)
        assert cached == current
        replaced, warnings = fetch_repos.refresh_repo_metadata(discovered, cached, group)
        assert discovered[url] == {"branches": {"main": {"hash": "saved", "name": "Cached name"}}, "id": "github:2"}
        assert set(replaced) == {"github:2"}
        assert not warnings

    @pytest.mark.parametrize("alias_status", (200, 404, "timeout"))
    def test_cached_alias_does_not_override_fresh_metadata_or_clear_other_url_hash(
        self, alias_status, block_network
    ) -> None:
        old_url = "https://github.com/owner/old"
        new_url = "https://github.com/owner/new"
        discovered: dict[str, dict] = {
            url: {"id": "github:1", "branches": {"main": {"hash": "saved", "name": "Cached name"}}, "etag": '"old"'}
            for url in (old_url, new_url)
        }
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
        group = zlib.crc32(new_url.encode()) % fetch_patches.REPO_GROUPS
        actual, warnings = fetch_repos.refresh_repo_metadata(discovered, existing, group)
        assert discovered[old_url]["branches"]["main"]["hash"] == "saved"
        assert discovered[new_url]["branches"]["main"] == (
            None if alias_status == 404 else {"hash": "saved", "name": "Cached name"}
        )
        if alias_status == 200:
            assert actual["github:1"]["stars"] == 10
            assert "isArchived" not in actual["github:1"]
            assert not warnings
        else:
            assert actual == existing
            assert warnings

    def test_disabled_identity_skips_known_urls_and_resolves_unknown_aliases(self) -> None:
        old_url = "https://github.com/owner/old"
        new_url = "https://github.com/owner/new"
        group = zlib.crc32(new_url.encode()) % fetch_patches.REPO_GROUPS
        existing = {"github:1": {"repo": "owner/old"}}
        discovered = {
            old_url: {
                "id": "github:1",
                "disabled": True,
                "branches": {"main": {"hash": "saved", "name": "Cached name"}},
            },
            new_url: {"branches": {"main": {"hash": "saved", "name": "Cached name"}}},
        }
        with patch.object(
            fetch_repos, "fetch_repo_details", return_value={"id": "github:1", "full_name": "Owner/New"}
        ) as lookup:
            actual, warnings = fetch_repos.refresh_repo_metadata(discovered, existing, group)
        lookup.assert_called_once_with(new_url, None)
        assert discovered[new_url]["id"] == "github:1"
        assert not warnings
        with patch.object(fetch_repos, "fetch_repo_details") as lookup:
            fetch_repos.refresh_repo_metadata(discovered, actual, group)
        lookup.assert_not_called()


@pytest.mark.parametrize(
    "module,worker,key",
    ((fetch_patches, "fetch_branches", "nextBundleGroup"), (fetch_repos, "refresh_repositories", "nextRepoGroup")),
)
def test_run_rotates_groups_and_preserves_other_state(module, worker, key, monkeypatch, tmp_path) -> None:
    state_path = tmp_path / "state.json"
    state = {
        "history": {},
        "mainPatchNames": {},
        "appHashes": {"github:1": {"app": "hash"}},
        "lastDaily": "2026-12-01",
        key: 2,
    }
    save_json(state_path, state)
    monkeypatch.setattr(module, "STATE_PATH", state_path)
    monkeypatch.setattr(module, "REPO_GROUPS", 4)
    registry = {"sources": {}, "repositories": {}, "excludedRepos": []}
    with patch.object(module, worker) as fetch:
        for next_group in (3, 0, 1, 2):
            module.run(registry)
            assert load_json(state_path) == {**state, key: next_group}
        expected_calls = (
            [call(registry, group, {}) for group in (2, 3, 0, 1)]
            if module is fetch_patches
            else [call(registry, group) for group in (2, 3, 0, 1)]
        )
        assert fetch.call_args_list == expected_calls


@pytest.mark.parametrize("source,host", (("github", "github.com"), ("gitlab", "gitlab.com"), ("gitea", "gitea.com")))
def test_metadata_groups_partition_cached_repos_and_always_resolve_new_urls(source, host, monkeypatch) -> None:
    groups = 4
    monkeypatch.setattr(repositories, "REPO_GROUPS", groups)
    existing = {f"{source}:{number}": {"repo": f"owner/repo-{number}", "stars": 1} for number in range(1, 10)}
    cached_urls = {f"https://{host}/owner/repo-{number}" for number in range(1, 9)}
    new_url = f"https://{host}/owner/new"
    registry: dict[str, dict] = {
        f"https://{host}/owner/repo-{number}": {"id": f"{source}:{number}", "branches": {"main": None}}
        for number in range(1, 10)
    }
    registry[f"https://{host}/owner/repo-9"]["disabled"] = True
    registry.update(
        {
            new_url: {"branches": {"main": {"hash": "saved", "name": "Cached name"}}},
            f"https://{host}/owner/invalid": {},
        }
    )
    seen_cached: list[str] = []
    for group in range(groups):
        discovered = {url: dict(entry) for url, entry in registry.items()}

        def lookup(url, _etag=None):
            return {"id": registry[url].get("id", f"{source}:100"), "full_name": url.split("/", 3)[3], "stars": 10}

        with patch.object(fetch_repos, "fetch_repo_details", side_effect=lookup) as request:
            actual, warnings = fetch_repos.refresh_repo_metadata(discovered, existing, group)
        requested = {call.args[0] for call in request.call_args_list}
        assert requested == {new_url, f"https://{host}/owner/invalid"} | {
            url for url in cached_urls if zlib.crc32(url.encode()) % groups == group
        }
        assert not warnings
        assert set(existing) <= actual.keys()
        assert discovered[new_url]["id"] == f"{source}:100"
        seen_cached.extend(requested & cached_urls)
    assert len(seen_cached) == len(cached_urls)
    assert set(seen_cached) == cached_urls


@pytest.mark.parametrize("status,expected", ((200, "new-hash"), (304, "old-hash"), (404, None), (503, "old-hash")))
def test_codeberg_images_use_conditional_get_without_head(status, expected, block_network) -> None:
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(status, headers={"ETag": '"new-hash"'}, content=b"image")
    image, error = fetch_repos.process_image("codeberg", "owner/alpha", "old-hash")
    assert image == expected
    assert bool(error) == (status == 503)
    assert block_network.call_args.args[0].method == "GET"


def test_gitea_branch_downloads_and_publishes_validated_patch_list(tmp_path) -> None:
    source = "gitea"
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

    def respond(url, *_args):
        return httpx2.Response(200, content=content[url], request=httpx2.Request("GET", url))

    with (
        patch.object(http, "request", side_effect=respond),
        patch.object(branch_module, "request", side_effect=respond),
        patch.object(mpp, "request", side_effect=respond),
    ):
        result = branch_module.process_repo_branch(source, repo, "main", None)
    assert result.error_message is None
    assert not result.needs_parse
    assert result.new_sha == hashlib.sha256(content[manifest_url]).hexdigest()
    assert result.patches_content is not None
    assert json.loads(result.patches_content) == patch_list


def test_refresh_github_funding_links_updates_normalizes_and_preserves_on_failure(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    repos_data = {
        "github:1": {"repo": "owner/sponsor"},
        "github:2": {"repo": "owner/removed", "donate": "https://ko-fi.com/old"},
        "github:3": {"repo": "owner/missing", "donate": "https://ko-fi.com/keep"},
        "gitlab:4": {"repo": "group/project", "donate": "https://ko-fi.com/gitlab"},
    }
    response = httpx2.Response(
        200,
        json={
            "data": {
                "r0": {"fundingLinks": [{"platform": "GITHUB", "url": "https://github.com/owner"}]},
                "r1": {"fundingLinks": []},
                "r2": None,
            }
        },
    )
    with patch.object(fetch_repos, "request", return_value=response):
        updated = fetch_repos.refresh_github_funding_links(repos_data, repos_data.keys(), 0)
    assert updated == 2
    assert repos_data["github:1"]["donate"] == "https://github.com/sponsors/owner"
    assert "donate" not in repos_data["github:2"]
    assert repos_data["github:3"]["donate"] == "https://ko-fi.com/keep"
    assert repos_data["gitlab:4"]["donate"] == "https://ko-fi.com/gitlab"

    existing = {
        repo_id: {"repo": metadata["repo"]} for repo_id, metadata in repos_data.items() if repo_id != "github:1"
    }
    target_group = zlib.crc32(b"github:2") % fetch_patches.REPO_GROUPS
    group_response = httpx2.Response(
        200,
        json={
            "data": {
                "r0": {"fundingLinks": [{"platform": "KO_FI", "url": "https://ko-fi.com/new"}]},
                "r1": {"fundingLinks": [{"platform": "KO_FI", "url": "https://ko-fi.com/grouped"}]},
            }
        },
    )
    with patch.object(fetch_repos, "request", return_value=group_response) as mock_request:
        updated = fetch_repos.refresh_github_funding_links(repos_data, repos_data.keys(), target_group, existing)
    assert updated == 2
    assert "owner/missing" not in mock_request.call_args.kwargs["json"]["query"]
    assert repos_data["github:1"]["donate"] == "https://ko-fi.com/new"
    assert repos_data["github:2"]["donate"] == "https://ko-fi.com/grouped"
    assert repos_data["github:3"]["donate"] == "https://ko-fi.com/keep"


def test_verify_mpp_signature_handles_unsigned_valid_tampered_and_mismatched_key() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("META-INF/MANIFEST.MF", "Name: Signed Bundle\n")
    unsigned_zip = buffer.getvalue()

    private_key = Ed25519PrivateKey.generate()
    public_bytes = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    public_key_b64 = base64.b64encode(public_bytes).decode("ascii")
    digest = hashlib.sha256(unsigned_zip).digest()
    signature_b64 = base64.b64encode(private_key.sign(mpp.MORPHE_SIGNATURE_MAGIC + digest)).decode("ascii")
    comment = f"MorpheSig1 {public_key_b64} {signature_b64}".encode("ascii")
    signed_zip = unsigned_zip[:-2] + len(comment).to_bytes(2, "little") + comment
    expected_hex = hashlib.sha256(public_bytes).hexdigest()[:16]
    expected_fingerprint = " ".join(expected_hex[i : i + 4] for i in range(0, 16, 4))

    assert mpp.verify_mpp_signature(unsigned_zip) is None
    assert mpp.verify_mpp_signature(signed_zip) == expected_fingerprint
    assert mpp.verify_mpp_signature(signed_zip, public_key_b64) == expected_fingerprint
    with pytest.raises(ValueError):
        mpp.verify_mpp_signature(unsigned_zip, public_key_b64)
    with pytest.raises(ValueError):
        mpp.verify_mpp_signature(signed_zip, base64.b64encode(b"\x00" * 32).decode("ascii"))
    tampered = bytearray(signed_zip)
    tampered[0] ^= 1
    with pytest.raises(ValueError):
        mpp.verify_mpp_signature(bytes(tampered), public_key_b64)
