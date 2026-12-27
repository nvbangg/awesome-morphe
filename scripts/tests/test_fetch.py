import base64
import hashlib
import io
import json
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import main as sync
from application.fetch import _refresh_repo_metadata
from application.ports import FileSnapshot, RepositoryResult
from cli import fetch as fetch_repos
from common.constants import DEFAULT_BRANCHES
from domain import branches as branches_module
from domain.models import BranchState, RepositoryMap, SourceMap
from domain.repositories import parse_repo_url
from infrastructure import mpp, parser
from infrastructure.files import load_json, save_json
from infrastructure.repositories import manifests as branch_module
from infrastructure.repositories import metadata as repo_module
from infrastructure.repositories.urls import build_raw_url

DOWNLOAD_WAIT_TIMEOUT_SECONDS = 5
HTTP_NOT_FOUND = 404


@pytest.mark.parametrize(
    "manifest,expected_hash,reported",
    (
        (FileSnapshot(unavailable=True), None, False),
        (FileSnapshot(error="Invalid manifest", unavailable=True), None, True),
        (FileSnapshot(error="Timed out"), "saved", True),
    ),
)
def test_missing_manifest_is_silent_without_hiding_invalid_or_temporary_failures(manifest, expected_hash, reported):
    result = branch_module._process_repo_branch("github", "owner/repo", "main", "saved", manifest=manifest)
    assert result.new_hash == expected_hash
    assert result.status_changed is manifest.unavailable
    assert bool(result.error_message) is reported


@pytest.mark.parametrize(
    "status,has_error,unavailable", ((304, False, False), (200, True, False), (503, True, False), (404, False, True))
)
def test_raw_manifest_preserves_cache_on_304_or_temporary_failure(status, has_error, unavailable, block_network):
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(status, content=b"not JSON")
    result = branch_module._process_repo_branch("codeberg", "owner/repo", "main", 'W/"saved"')
    assert result.new_hash == (None if unavailable else 'W/"saved"')
    assert result.status_changed is unavailable
    assert bool(result.error_message) is has_error
    assert block_network.call_count == 1


@pytest.mark.parametrize("failure", (None, httpx2.ConnectError("Download failed")))
def test_concurrent_targets_share_download_without_blocking_other_urls(failure: BaseException | None) -> None:
    shared_url = "https://example.com/shared.mpp"
    other_url = "https://example.com/other.mpp"
    download_started = threading.Event()
    release_download = threading.Event()
    downloads = mpp.BundleDownloads()

    def download(url: str, **_kwargs: object) -> httpx2.Response:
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
def test_download_requires_an_mpp_filename(url, filename, accepted, block_network) -> None:
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else {}
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(200, content=b"bundle", headers=headers)
    if accepted:
        assert mpp.BundleDownloads().download(url) == b"bundle"
    else:
        with pytest.raises(ValueError):
            mpp.BundleDownloads().download(url)


def test_extract_mpp_name_ignores_oversized_manifest() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("META-INF/MANIFEST.MF", "Name: Huge\n" + ("A" * 200))
    with patch.object(mpp, "MAX_MANIFEST_BYTES", 64):
        assert mpp.extract_mpp_name(buffer.getvalue()) is None


class TestBundleFetch:
    metadata_lookup: MagicMock

    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context, http_error) -> None:
        self.patch_context = patch_context
        self.daily = True
        self.http_error = http_error
        self.root = tmp_path
        self.patches_dir = self.root / "patches"
        self.mpp_dir = self.root / "mpp"
        self.sources_path = self.root / "sources.json"
        self.repos_path = self.root / "repos.json"
        self.custom_path = self.root / "custom.json"
        save_json(self.custom_path, {})
        self.initial_repos: dict[str, dict] = {
            "github:1": {
                "repo": "owner/alpha",
                "stars": 1,
                "description": "",
                "avatarUrl": "",
                "imageHash": "image-old",
                "accentColor": None,
                "branches": {
                    "main": self.branch_state("main-old"),
                    "dev": self.branch_state("dev-old"),
                },
            }
        }
        self.initial_sources: dict[str, dict] = {"https://github.com/owner/alpha": {"id": "github:1"}}
        self.patch_context.enter_context(
            patch.object(
                self,
                "metadata_lookup",
                create=True,
                side_effect=lambda url: {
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
        save_json(self.sources_path, self.initial_sources)
        save_json(self.repos_path, self.initial_repos)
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
                fetch_repos,
                MPP_DIR=self.mpp_dir,
                PATCHES_DIR=self.patches_dir,
                SOURCES_JSON_PATH=self.sources_path,
                REPOS_JSON_PATH=self.repos_path,
                CUSTOM_JSON_PATH=self.custom_path,
            )
        )
        self.patch_context.enter_context(
            patch.multiple(
                parser,
                MPP_DIR=self.mpp_dir,
                PATCHES_DIR=self.patches_dir,
            )
        )
        self.patch_context.enter_context(self.use_branches(("main",)))
        self.fetch_request = MagicMock(side_effect=self.download)
        self.patch_context.enter_context(patch.object(branch_module, "request", self.fetch_request))
        self.patch_context.enter_context(patch.object(mpp, "request", self.fetch_request))
        self.fetch_hash = MagicMock(return_value="main-new")
        self.image_hash = MagicMock(return_value="image-old")
        self.head_request = MagicMock(return_value=httpx2.Response(200))

        image_buffer = io.BytesIO()
        from PIL import Image

        Image.new("RGB", (8, 8), (90, 90, 90)).save(image_buffer, format="PNG")
        self.image_request = self.patch_context.enter_context(
            patch.object(repo_module, "request", return_value=httpx2.Response(200, content=image_buffer.getvalue()))
        )
        self.api_fetch = self.patch_context.enter_context(
            patch.object(repo_module, "fetch_repositories", side_effect=self.fetch_api)
        )
        self.patch_context.enter_context(patch.object(fetch_repos, "append_step_summary"))
        self.patch_context.enter_context(patch.object(parser.shutil, "which", return_value="docker"))
        self.run_process = self.patch_context.enter_context(
            patch.object(parser.subprocess, "run", return_value=parser.subprocess.CompletedProcess([], 0))
        )
        self.popen_process = self.patch_context.enter_context(patch.object(parser.subprocess, "Popen"))

    def manifest_for(self, source: str, repo: str, branch: str) -> FileSnapshot:
        url = build_raw_url(source, repo, branch, "patches-bundle.json")
        assert url is not None
        try:
            fingerprint = self.fetch_hash(url, source)
            content = self.responses[url]
            if isinstance(content, Exception):
                raise content
            return FileSnapshot(hash=fingerprint, content=content)
        except (OSError, httpx2.HTTPError) as error:
            unavailable = isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in (404, 451)
            missing = isinstance(error, httpx2.HTTPStatusError) and error.response.status_code == HTTP_NOT_FOUND
            return FileSnapshot(error=None if missing else str(error), unavailable=unavailable)

    def use_branches(self, branches: tuple[str, ...]) -> ExitStack:
        stack = ExitStack()
        for module in (fetch_repos, branches_module):
            stack.enter_context(patch.object(module, "DEFAULT_BRANCHES", branches))
        return stack

    def fetch_api(self, urls, *, sync=False):
        results = {}
        for url in urls:
            details = self.metadata_lookup(url)
            source = parse_repo_url(url)[0]
            assert source is not None
            repo = details.get("full_name")
            if not repo or details.get("error"):
                results[url] = RepositoryResult(details)
                continue
            manifests = {branch: self.manifest_for(source, repo, branch) for branch in fetch_repos.DEFAULT_BRANCHES}
            try:
                image = FileSnapshot(
                    hash=self.image_hash(build_raw_url(source, repo, "main", "patches-bundle.png"), source)
                )
            except (OSError, httpx2.HTTPError) as error:
                image = FileSnapshot(
                    error=str(error),
                    unavailable=isinstance(error, httpx2.HTTPStatusError) and error.response.status_code in (404, 451),
                )
            results[url] = RepositoryResult(details, manifests, image)
        return results

    def process_branch(self, source, repo, branch, current_hash, **kwargs):
        return branch_module._process_repo_branch(
            source,
            repo,
            branch,
            current_hash,
            manifest=self.manifest_for(source, repo, branch) if source in ("github", "gitlab") else None,
            **kwargs,
        )

    def branch_state(
        self,
        manifest_hash: str = "main-old",
        name: str = "Cached name",
        updated_at: int = 1_700_000_000_000,
        version: str = "1.0.0",
    ) -> BranchState:
        return {
            "hash": manifest_hash,
            "name": name,
            "updatedAt": updated_at,
            "version": version,
        }

    def fetch_and_refresh(self, daily: bool) -> None:
        fetch_repos._refresh_repositories(
            load_json(self.sources_path),
            load_json(self.repos_path),
            daily,
        )

    def test_full_sync_and_separate_commands_save_the_same_data(self, monkeypatch) -> None:
        state_path = self.root / "state.json"
        catalog_path = self.root / "bundles.json"
        apps_path = self.root / "apps.json"
        initial_sources = load_json(self.sources_path)
        initial_repos = load_json(self.repos_path)
        initial_state = {"mainPatches": {}, "history": {}}
        official_payload = {
            "bundles": [{"source": "github", "repo": "owner/alpha", "hotRank": 0}],
            "store": {},
        }

        def fake_official_fetch() -> tuple[dict, str | None]:
            return official_payload, None

        for module in (sync, sync.discover_sources, sync.update_bundles):
            monkeypatch.setattr(module, "SOURCES_JSON_PATH", self.sources_path)
        for module in (sync, sync.update_bundles):
            monkeypatch.setattr(module, "REPOS_JSON_PATH", self.repos_path)
        for module in (sync, sync.update_bundles):
            monkeypatch.setattr(module, "STATE_PATH", state_path)
        monkeypatch.setattr(
            sync.discover_sources,
            "SEARCH_PROVIDERS",
            {},
        )
        monkeypatch.setattr(sync.update_bundles.official, "fetch_catalog", fake_official_fetch)
        monkeypatch.setattr(sync.update_bundles, "CUSTOM_JSON_PATH", self.custom_path)
        for module in (sync, sync.fetch_repos, sync.update_bundles):
            monkeypatch.setattr(module, "BUNDLES_JSON_PATH", catalog_path)
        monkeypatch.setattr(sync.update_bundles, "APPS_JSON_PATH", apps_path)
        monkeypatch.setattr(sync.update_bundles.patches, "PATCHES_DIR", self.patches_dir)
        monkeypatch.setattr(sync.update_bundles, "fetch_icon_colors", lambda _targets: {})
        monkeypatch.setattr(sync.http, "HTTP_CLIENT", MagicMock())
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        clock = SimpleNamespace(time=lambda: 1_800_000_000)
        monkeypatch.setattr(sync.update_bundles.time, "time", clock.time)

        save_json(state_path, initial_state)
        sync.main(["--normal"])
        outputs = (self.sources_path, self.repos_path, state_path, catalog_path, apps_path)
        expected = [path.read_bytes() for path in outputs]
        assert load_json(catalog_path)["github:1"]["isOfficial"]

        save_json(self.sources_path, initial_sources)
        save_json(self.repos_path, initial_repos)
        save_json(state_path, initial_state)
        catalog_path.unlink()
        apps_path.unlink()
        for command in ("discover-sources", "fetch-repos", "update-bundles"):
            sync.main([command])
        assert [path.read_bytes() for path in outputs] == expected

    def url(self, branch: str, filename: str, repo: str = "owner/alpha") -> str:
        url = build_raw_url("github", repo, branch, filename)
        assert url is not None
        return url

    def download(
        self,
        url: str,
        headers=None,
        method: str = "GET",
        *,
        current_hash=None,
        auth: bool = False,
        max_bytes: int | None = None,
        validate_response=None,
    ) -> httpx2.Response:
        if method == "HEAD":
            response = self.head_request(url)
            response.request = httpx2.Request(method, url)
            return response
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        if "patches-bundle.json" in url:
            fingerprint = self.fetch_hash(url, parse_repo_url(url)[0])
            if current_hash and current_hash == fingerprint:
                return httpx2.Response(304, request=httpx2.Request(method, url))
            built = httpx2.Response(
                200, headers={"ETag": fingerprint}, content=response, request=httpx2.Request(method, url)
            )
        else:
            built = httpx2.Response(200, content=response, request=httpx2.Request(method, url))
        if validate_response is not None:
            validate_response(built)
        return built

    def count_downloads(self, url: str) -> int:
        return sum(
            1
            for call_args in self.fetch_request.call_args_list
            if call_args.args == (url,) and call_args.kwargs.get("method", "GET") == "GET"
        )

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
        stale_mpp = self.mpp_dir / "stale.mpp"
        stale_mpp.parent.mkdir(parents=True, exist_ok=True)
        stale_mpp.write_bytes(b"stale")
        with self.use_branches(DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.daily)
        for branch in DEFAULT_BRANCHES:
            file_prefix = f"github~owner~alpha~{branch}"
            assert load_json(self.patches_dir / f"{file_prefix}.json") == self.patches_data
            assert not (self.mpp_dir / f"{file_prefix}.mpp").exists()
        updated_repo = load_json(self.repos_path)["github:1"]
        assert "name" not in updated_repo
        for branch in DEFAULT_BRANCHES:
            assert updated_repo["branches"][branch] == self.branch_state(f"{branch}-new", "Alpha new")
        assert not stale_mpp.exists()
        self.run_process.assert_not_called()
        assert self.count_downloads(self.download_url) == 1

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
        result = self.process_branch("github", "owner/alpha", "main", "main-old")
        assert result.needs_parse
        assert result.new_hash == "main-new"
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
        result = self.process_branch("github", "owner/alpha", "main", "main-old")
        assert result.needs_parse is needs_parse
        assert (result.patches_content is None) is needs_parse

    def test_refetches_unchanged_main_when_dev_becomes_unavailable(self) -> None:
        repos = load_json(self.repos_path)
        repos["github:1"]["branches"]["dev"] = self.branch_state("dev-old", version="1.1.0-dev.1")
        save_json(self.repos_path, repos)
        self.fetch_hash.side_effect = lambda url, _source: (
            self.http_error(url, HTTP_NOT_FOUND) if "/dev/" in url else "main-old"
        )
        self.responses[self.url("dev", "patches-bundle.json")] = self.http_error(
            self.url("dev", "patches-bundle.json"), HTTP_NOT_FOUND
        )
        with self.use_branches(DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.daily)
        assert load_json(self.repos_path)["github:1"]["branches"]["dev"] is None
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == self.patches_data
        self.api_fetch.assert_called_once()
        assert all("patches-bundle.json" not in request.args[0] for request in self.fetch_request.call_args_list)

    def test_refetches_unchanged_main_when_dev_parser_fails(self) -> None:
        repos = load_json(self.repos_path)
        repos["github:1"]["branches"]["dev"] = self.branch_state("dev-old", version="1.1.0-dev.1")
        save_json(self.repos_path, repos)
        dev_bundle = {**self.bundle_data, "version": "1.2.0-dev.1"}
        self.responses[self.url("dev", "patches-bundle.json")] = json.dumps(dev_bundle).encode()
        self.responses[self.url("dev", "patches-list.json")] = self.http_error(
            self.url("dev", "patches-list.json"), HTTP_NOT_FOUND
        )
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-old"
        self.popen_process.return_value = SimpleNamespace(
            stdout=io.BytesIO(b""),
            stderr=io.BytesIO(b"parser failed\n"),
            returncode=1,
            poll=lambda: 1,
            wait=lambda **_wait_kwargs: 1,
            kill=lambda: None,
        )
        with self.use_branches(DEFAULT_BRANCHES):
            fetch_repos._refresh_repositories(
                load_json(self.sources_path),
                load_json(self.repos_path),
                False,
                cached_branches={"github:1": "dev"},
            )
        saved_branches = load_json(self.repos_path)["github:1"]["branches"]
        assert saved_branches["dev"] is None
        assert saved_branches["main"]["hash"] == "main-old"
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == self.patches_data

    def test_recovers_missing_catalog_bundle_when_main_hash_is_unchanged(self) -> None:
        repos = load_json(self.repos_path)
        repos["github:1"]["branches"]["dev"] = None
        save_json(self.repos_path, repos)
        self.fetch_hash.return_value = "main-old"
        with self.use_branches(DEFAULT_BRANCHES):
            fetch_repos._refresh_repositories(
                load_json(self.sources_path),
                load_json(self.repos_path),
                False,
                cached_branches={},
            )
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == self.patches_data

    @pytest.mark.parametrize("known_invalid,daily", ((True, False), (True, True), (False, False)))
    def test_invalid_branches_wait_for_daily_while_new_branches_are_checked(self, known_invalid, daily) -> None:
        repos = load_json(self.repos_path)
        repos["github:1"]["branches"] = {"main": None} if known_invalid else {}
        save_json(self.repos_path, repos)
        with patch.object(branch_module, "_process_repo_branch", wraps=branch_module._process_repo_branch) as process:
            self.fetch_and_refresh(daily)
        branch = load_json(self.repos_path)["github:1"]["branches"]["main"]
        if known_invalid and not daily:
            assert branch is None
            process.assert_not_called()
            self.fetch_request.assert_not_called()
            self.run_process.assert_not_called()
        else:
            assert branch["hash"] == "main-new"
            process.assert_called_once()
        self.api_fetch.assert_called_once()

    @pytest.mark.parametrize("daily", (False, True))
    def test_unchanged_target_verifies_mpp_only_daily(self, daily) -> None:
        self.fetch_hash.return_value = "main-old"
        self.fetch_and_refresh(daily)
        assert self.head_request.call_count == int(daily)
        assert self.count_downloads(self.download_url) == 0
        self.run_process.assert_not_called()

    def test_unsupported_head_falls_back_to_download(self) -> None:
        self.seed_target()
        self.fetch_hash.return_value = "main-old"
        self.head_request.side_effect = self.http_error(self.download_url, 405)
        self.fetch_and_refresh(self.daily)
        assert load_json(self.repos_path)["github:1"]["branches"]["main"]["hash"] == "main-old"
        assert [
            (call_item.args, call_item.kwargs.get("method", "GET")) for call_item in self.fetch_request.call_args_list
        ] == [
            ((self.download_url,), "HEAD"),
            ((self.download_url,), "GET"),
        ]

    @pytest.mark.parametrize("changed_branch,status_code", ((None, None), (None, HTTP_NOT_FOUND), ("main", None)))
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
        with self.use_branches(DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.daily)
        updated_repo = load_json(self.repos_path)["github:1"]
        for branch in DEFAULT_BRANCHES:
            expected_hash = f"{branch}-{'new' if branch == changed_branch else 'old'}"
            assert updated_repo["branches"][branch] == (
                None
                if changed_branch is None and status_code
                else self.branch_state(expected_hash, "Alpha new" if branch == changed_branch else "Cached name")
            )
        assert self.head_request.call_count == (changed_branch is None)
        assert self.count_downloads(self.download_url) == int(changed_branch is not None)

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
        if stage == "hash":
            self.fetch_hash.side_effect = failure
        elif stage == "verify":
            self.fetch_hash.return_value = "main-old"
            self.head_request.side_effect = failure
        else:
            url = self.url("main", "patches-bundle.json") if stage == "metadata" else self.download_url
            self.responses[url] = self.http_error(url, failure) if isinstance(failure, int) else failure
        self.fetch_and_refresh(self.daily)
        assert load_json(self.repos_path)["github:1"]["branches"]["main"]["hash"] == "main-old"
        self.run_process.assert_not_called()

    @pytest.mark.parametrize("stage,value", (("metadata", 404), ("metadata", b"{}"), ("mpp", 451)))
    def test_unavailable_or_invalid_target_clears_sha(self, stage, value) -> None:
        url = self.url("main", "patches-bundle.json") if stage == "metadata" else self.download_url
        self.responses[url] = self.http_error(url, value) if isinstance(value, int) else value
        self.fetch_and_refresh(self.daily)
        assert load_json(self.repos_path)["github:1"]["branches"]["main"] is None

    def test_partial_parser_batch_publishes_only_successful_target(self) -> None:
        for branch in DEFAULT_BRANCHES:
            patch_url = self.url(branch, "patches-list.json")
            self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.responses[self.url("main", "patches-list.json")] = json.dumps(
            {**self.patches_data, "version": "4.3.0"}
        ).encode()
        self.fetch_hash.side_effect = lambda url, _source: "dev-new" if "/dev/" in url else "main-new"
        parsed_data = {**self.patches_data, "version": "2.0.0"}

        def launch_docker(command: list[str], *_args: object, **_kwargs: object) -> SimpleNamespace:
            if any("github~owner~alpha~main.mpp" in part for part in command):
                return SimpleNamespace(
                    stdout=io.BytesIO(json.dumps(parsed_data).encode("utf-8")),
                    stderr=io.BytesIO(b""),
                    returncode=0,
                    poll=lambda: 0,
                    wait=lambda **_wait_kwargs: 0,
                    kill=lambda: None,
                )
            return SimpleNamespace(
                stdout=io.BytesIO(b""),
                stderr=io.BytesIO(b"Failed to parse\n"),
                returncode=1,
                poll=lambda: 1,
                wait=lambda **_wait_kwargs: 1,
                kill=lambda: None,
            )

        self.popen_process.side_effect = launch_docker
        with self.use_branches(DEFAULT_BRANCHES):
            self.fetch_and_refresh(self.daily)
        updated_repo = load_json(self.repos_path)["github:1"]
        assert updated_repo["branches"]["main"]["hash"] == "main-new"
        assert updated_repo["branches"]["dev"] is None
        assert load_json(self.patches_dir / "github~owner~alpha~main.json") == parsed_data
        assert self.run_process.call_count == 1
        assert self.popen_process.call_count == 2

    def test_parser_failure_preserves_saved_repos_before_raising(self) -> None:
        self.seed_target()
        patch_url = self.url("main", "patches-list.json")
        self.responses[patch_url] = self.http_error(patch_url, HTTP_NOT_FOUND)
        self.run_process.side_effect = OSError("Cannot launch parser")
        with pytest.raises(OSError):
            self.fetch_and_refresh(self.daily)
        assert load_json(self.repos_path) == self.initial_repos

    def test_custom_repository_is_fetched_with_image_and_funding_in_first_run(self) -> None:
        save_json(self.sources_path, {})
        save_json(self.repos_path, {})
        save_json(self.custom_path, {"https://github.com/owner/alpha": {}})
        self.metadata_lookup.return_value = {
            "id": "github:1",
            "full_name": "owner/alpha",
            "stars": 1,
            "donate": "https://github.com/sponsors/owner",
        }
        self.metadata_lookup.side_effect = None
        self.image_hash.return_value = "image-first"
        self.fetch_and_refresh(False)
        repo = load_json(self.repos_path)["github:1"]
        assert repo["branches"]["main"]["hash"] == "main-new"
        assert repo["imageHash"] == "image-first"
        assert repo["accentColor"] is None
        assert repo["donate"] == "https://github.com/sponsors/owner"

    def test_renamed_repo_accepts_download_url_matching_same_id(self) -> None:
        old_url = "https://github.com/owner/alpha"
        renamed_url = "https://github.com/owner/renamed"
        save_json(self.sources_path, {old_url: {"id": "github:1"}, renamed_url: {"id": "github:1"}})
        repos = load_json(self.repos_path)
        repos["github:1"]["repo"] = "Owner/Renamed"
        save_json(self.repos_path, repos)
        manifest = {**self.bundle_data, "download_url": self.download_url}
        self.responses[self.url("main", "patches-bundle.json", "Owner/Renamed")] = json.dumps(manifest).encode()
        self.responses[self.url("main", "patches-list.json", "Owner/Renamed")] = json.dumps(self.patches_data).encode()
        with patch.object(self, "metadata_lookup", return_value={"id": "github:1", "full_name": "Owner/Renamed"}):
            self.fetch_and_refresh(self.daily)
        saved_repo = load_json(self.repos_path)["github:1"]
        assert saved_repo["repo"] == "Owner/Renamed"
        assert saved_repo["branches"]["main"]["hash"] == "main-new"
        assert self.count_downloads(self.download_url) == 1

    def test_cross_repo_download_url_is_recorded_in_sources_for_next_run(self) -> None:
        target_url = "https://github.com/other/target"
        download_url = f"{target_url}/releases/download/latest/bundle.mpp"
        self.responses[self.url("main", "patches-bundle.json")] = json.dumps(
            {**self.bundle_data, "download_url": download_url}
        ).encode()
        self.responses[download_url] = self.mpp_bytes
        with patch.object(
            self, "metadata_lookup", return_value={"id": "github:1", "full_name": "owner/alpha"}
        ) as lookup:
            self.fetch_and_refresh(self.daily)
        assert call(target_url, None) not in lookup.call_args_list
        assert self.count_downloads(download_url) == 0
        assert load_json(self.repos_path)["github:1"]["branches"]["main"] is None
        assert load_json(self.sources_path)[target_url] == {}

    @pytest.mark.parametrize("known_repo", (False, True))
    def test_new_dev_branch_is_fetched_in_the_same_run_and_dead_url_records_null_id(self, known_repo) -> None:
        custom_url = "https://github.com/owner/custom"
        dead_url = "https://github.com/owner/dead"
        save_json(
            self.sources_path,
            {
                custom_url: {"id": "github:55"} if known_repo else {},
                dead_url: {},
            },
        )
        save_json(
            self.repos_path,
            {"github:55": {"repo": "owner/custom", "branches": {"main": self.branch_state("old")}}}
            if known_repo
            else {},
        )
        custom_manifest = {
            **self.bundle_data,
            "download_url": "https://github.com/owner/custom/releases/download/v1/bundle.mpp",
        }
        self.responses = {
            self.url("main", "patches-bundle.json", "owner/custom"): self.http_error(
                self.url("main", "patches-bundle.json", "owner/custom"), 404
            ),
            self.url("dev", "patches-bundle.json", "owner/custom"): json.dumps(custom_manifest).encode(),
            self.url("dev", "patches-list.json", "owner/custom"): json.dumps(self.patches_data).encode(),
            custom_manifest["download_url"]: self.mpp_bytes,
        }

        def lookup(url: str) -> dict:
            if url == custom_url:
                return {"id": "github:55", "full_name": "owner/custom", "stars": 10}
            return {"error": "404 Not Found", "is_404": True}

        with (
            self.use_branches(DEFAULT_BRANCHES),
            patch.object(self, "metadata_lookup", side_effect=lookup) as mock_lookup,
        ):
            self.fetch_and_refresh(False)
            assert {call_item.args[0] for call_item in mock_lookup.call_args_list} == {custom_url, dead_url}
        repos = load_json(self.repos_path)
        sources = load_json(self.sources_path)
        assert "defaultBranch" not in repos["github:55"]
        assert repos["github:55"]["branches"]["dev"]["hash"] == "main-new"
        assert sources[dead_url] == {"id": None}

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
            ("github", "owner/alpha", "http://example.org/bundle.mpp", False),
        ),
    )
    def test_download_repository_is_checked_before_download(self, source, repo, download_url, accepted) -> None:
        manifest_url = build_raw_url(source, repo, "main", "patches-bundle.json")
        patches_url = build_raw_url(source, repo, "main", "patches-list.json")
        assert manifest_url is not None and patches_url is not None
        self.responses[manifest_url] = json.dumps({**self.bundle_data, "download_url": download_url}).encode()
        self.responses[patches_url] = json.dumps(self.patches_data).encode()
        self.responses[download_url] = self.mpp_bytes
        result = self.process_branch(source, repo, "main", "saved")
        assert (result.patches_content is not None) is accepted
        assert result.mpp_content is None
        if not accepted:
            assert result.new_hash is None
            assert call(download_url) not in self.fetch_request.call_args_list

    @pytest.mark.parametrize("rule", ("source", "custom"))
    def test_disabled_repository_skips_requests_and_removes_entry_from_repos(self, rule) -> None:
        alpha_entry = {"id": "github:1", "disabled": True} if rule == "source" else {"id": "github:1"}
        if rule == "custom":
            save_json(self.custom_path, {"https://github.com/OWNER/ALPHA": {"disabled": True}})
        save_json(
            self.sources_path,
            {
                "https://github.com/owner/alpha": alpha_entry,
                "https://github.com/owner/alias": {"id": "github:1"},
            },
        )
        save_json(self.repos_path, self.initial_repos)
        with patch.object(self, "metadata_lookup") as metadata:
            self.fetch_and_refresh(self.daily)
        metadata.assert_not_called()
        self.fetch_request.assert_not_called()
        self.image_hash.assert_not_called()
        assert load_json(self.repos_path) == {}

    def test_image_check_skips_unavailable_repo_and_preserves_hash_on_failure(self) -> None:
        repos = load_json(self.repos_path)
        del repos["github:1"]["branches"]["dev"]
        save_json(self.repos_path, repos)
        self.fetch_hash.side_effect = self.http_error(self.url("main", "patches-bundle.json"), HTTP_NOT_FOUND)
        self.fetch_and_refresh(self.daily)
        self.image_request.assert_not_called()

        save_json(self.repos_path, repos)
        self.seed_target()
        self.fetch_hash.side_effect = None
        self.fetch_hash.return_value = "main-old"
        self.image_hash.side_effect = TimeoutError("Image check failed")
        self.fetch_and_refresh(self.daily)
        assert load_json(self.repos_path)["github:1"]["imageHash"] == "image-old"

        repos = load_json(self.repos_path)
        repos["github:1"]["accentColor"] = "#518cfc"
        save_json(self.repos_path, repos)
        self.image_hash.side_effect = None
        self.image_hash.return_value = "image-new"
        self.fetch_and_refresh(self.daily)
        updated = load_json(self.repos_path)["github:1"]
        assert updated["imageHash"] == "image-new"
        assert updated["accentColor"] is None

    @pytest.mark.parametrize("patches_failure", (ValueError("Response exceeds size limit"), b"[" * 5000 + b"]" * 5000))
    def test_oversized_or_deeply_nested_patches_list_falls_back_to_parser(self, patches_failure) -> None:
        self.responses[self.url("main", "patches-list.json")] = patches_failure
        result = self.process_branch("github", "owner/alpha", "main", None)
        assert result.error_message is None
        assert result.needs_parse is True
        assert result.patches_content is None
        assert result.mpp_content == self.mpp_bytes


def test_gitea_branch_downloads_and_publishes_validated_patch_list() -> None:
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

    def respond(url, *_args, **_kwargs):
        return httpx2.Response(
            200,
            content=content[url],
            headers={"ETag": '"manifest"'} if url == manifest_url else None,
            request=httpx2.Request("GET", url),
        )

    with (
        patch.object(branch_module, "request", side_effect=respond),
        patch.object(mpp, "request", side_effect=respond),
    ):
        result = branch_module._process_repo_branch(source, repo, "main", None)
    assert result.error_message is None
    assert not result.needs_parse
    assert result.new_hash == '"manifest"'
    assert result.patches_content is not None
    assert json.loads(result.patches_content) == patch_list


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


@pytest.mark.parametrize("outcome", ("missing", "network", "new-id"))
def test_refresh_identity_cache_and_aliases(outcome):
    old_url, canonical = "https://github.com/owner/old", "https://github.com/owner/new"
    sources: SourceMap = {old_url: {"id": "github:1"}, canonical: {"id": "github:1"}}
    branch: BranchState = {"hash": "saved", "name": "name", "version": "1", "updatedAt": 0}
    existing: RepositoryMap = {"github:1": {"repo": "owner/new", "branches": {"main": branch}}}
    changed = (
        RepositoryResult({"id": "github:2", "full_name": "owner/old", "stars": 3})
        if outcome == "new-id"
        else RepositoryResult({"error": outcome, "is_404": outcome == "missing"})
    )
    replies = {
        old_url: changed,
        canonical: RepositoryResult({"id": "github:1", "full_name": "owner/new", "stars": 7}),
    }
    with patch.object(repo_module, "fetch_repositories", return_value=replies):
        current, _, _ = _refresh_repo_metadata(sources, existing, repo_module.load_metadata, DEFAULT_BRANCHES)
    assert current["github:1"]["branches"]["main"] == branch
    assert existing["github:1"]["branches"]["main"] == branch
    if outcome == "new-id":
        assert sources[old_url]["id"] == "github:2"
        assert current["github:2"]["repo"] == "owner/old"
    else:
        assert sources[old_url]["id"] == (None if outcome == "missing" else "github:1")


def test_not_found_clears_branches_but_network_preserves_cache_and_all_urls_are_rechecked():
    url = "https://github.com/owner/repo"
    branch: BranchState = {"hash": "saved", "name": "name", "version": "1", "updatedAt": 0}
    existing: RepositoryMap = {"github:1": {"repo": "owner/repo", "branches": {"main": branch}}}
    for missing in (False, True):
        replies = {url: RepositoryResult({"error": "failed", "is_404": missing})}
        with patch.object(repo_module, "fetch_repositories", return_value=replies) as fetch:
            current, _, _ = _refresh_repo_metadata(
                {url: {"id": "github:1"}}, existing, repo_module.load_metadata, DEFAULT_BRANCHES
            )
        fetch.assert_called_once_with([url], sync=True)
        assert current["github:1"]["branches"]["main"] == (None if missing else branch)
    revived = RepositoryResult({"id": "github:2", "full_name": "owner/repo", "stars": 2})
    with patch.object(repo_module, "fetch_repositories", return_value={url: revived}):
        current, _, _ = _refresh_repo_metadata({url: {"id": None}}, {}, repo_module.load_metadata, DEFAULT_BRANCHES)
    assert current["github:2"]["stars"] == 2


def test_disabled_identity_is_filtered_before_requests_and_after_unknown_alias_resolution():
    old_url, new_url = "https://github.com/owner/old", "https://github.com/owner/new"
    sources: SourceMap = {old_url: {"id": "github:1", "disabled": True}, new_url: {}}
    with patch.object(
        repo_module,
        "fetch_repositories",
        return_value={new_url: RepositoryResult({"id": "github:1", "full_name": "owner/new"})},
    ) as fetch:
        current, warnings, _ = _refresh_repo_metadata(
            sources, {"github:1": {"repo": "owner/old"}}, repo_module.load_metadata, DEFAULT_BRANCHES
        )
    fetch.assert_called_once_with([new_url], sync=True)
    assert current == {}
    assert warnings == []
