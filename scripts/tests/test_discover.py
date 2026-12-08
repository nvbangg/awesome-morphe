from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest

import discover
from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.files import load_json, save_json
from discovery import codeberg, gitlab, jman, morphe_archive, official


class TestDiscover:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context, block_network, http_error) -> None:
        self.patch_context = patch_context
        self.http_error = http_error
        self.root = tmp_path
        self.repos_path = self.root / "repos.json"
        self.official_path = self.root / "official-bundles.json"
        self.saved_sources = {"https://github.com/owner/saved": {}}
        save_json(self.official_path, {"bundles": [], "store": {"saved": {}}})
        save_json(
            self.repos_path,
            {
                "sources": self.saved_sources,
                "excludedRepos": [],
                "repositories": {},
            },
        )
        for patcher in (
            patch.object(discover, "REPOS_JSON_PATH", self.repos_path),
            patch.object(official, "OFFICIAL_BUNDLES_PATH", self.official_path),
        ):
            self.patch_context.enter_context(patcher)
        self.patch_context.enter_context(patch.object(discover, "append_step_summary"))
        self.open_url = block_network

    @pytest.mark.parametrize(
        "module,failure_kind",
        ((official, "http"), (jman, "network"), (morphe_archive, "timeout")),
    )
    def test_provider_failure_preserves_saved_sources(self, module, failure_kind) -> None:
        snapshot = self.official_path.read_bytes()
        if failure_kind == "http":
            error = self.http_error("https://example.com", 503)
        elif failure_kind == "network":
            error = httpx2.ConnectError("DNS lookup failed")
        else:
            error = httpx2.ReadTimeout("timed out")
        self.open_url.side_effect = error
        assert module.discover() == ([], str(error))
        assert self.official_path.read_bytes() == snapshot

    @pytest.mark.parametrize("module", (official, jman))
    def test_unreadable_json_preserves_saved_sources(self, module) -> None:
        snapshot = self.official_path.read_bytes()
        self.open_url.side_effect = None
        self.open_url.return_value = httpx2.Response(200, content=b"{broken")
        assert module.discover() == ([], "Invalid provider data")
        assert self.official_path.read_bytes() == snapshot

    @pytest.mark.parametrize(
        "module,data",
        (
            (official, {"bundles": {}}),
            (jman, []),
            (jman, {"valid": {"patches": "https://github.com/owner/new"}, "invalid": {"patches": None}}),
        ),
    )
    def test_invalid_provider_structure_preserves_saved_sources(self, module, data) -> None:
        snapshot = self.official_path.read_bytes()
        with patch.object(
            module,
            "request",
            return_value=httpx2.Response(200, json=data),
        ):
            assert module.discover() == ([], "Invalid provider data")
        assert self.official_path.read_bytes() == snapshot

    @pytest.mark.parametrize(
        "module,data",
        (
            (official, {"bundles": []}),
            (jman, {}),
            (morphe_archive, "README without source links"),
        ),
    )
    def test_empty_results_preserve_saved_sources_and_official_snapshot(self, module, data) -> None:
        snapshot = self.official_path.read_bytes()
        with patch.object(
            module,
            "request",
            return_value=(
                httpx2.Response(200, text=data) if module is morphe_archive else httpx2.Response(200, json=data)
            ),
        ):
            assert module.discover() == ([], None)
        assert self.official_path.read_bytes() == snapshot

    def test_official_success_updates_sources_and_complete_snapshot(self) -> None:
        data = {
            "bundles": [
                {"source": "github", "repo": "owner/new"},
                {"source": "gitlab", "repo": "group/project"},
                {"source": "codeberg", "repo": "owner/patches"},
            ],
            "store": {"com.test.app": {"name": "Test app"}},
        }
        with patch.object(official, "request", return_value=httpx2.Response(200, json=data)):
            sources, error = official.discover()
        assert error is None
        assert load_json(self.official_path) == data
        assert sources == [
            "https://github.com/owner/new",
            "https://gitlab.com/group/project",
            "https://codeberg.org/owner/patches",
        ]

    def test_jman_reads_patch_sources_and_skips_disabled_or_unsupported_repositories(self) -> None:
        data = {
            "github": {"patches": "https://github.com/owner/new.git", "disabled": False},
            "gitlab": {"patches": "https://gitlab.com/group/subgroup/project"},
            "codeberg": {"patches": "https://codeberg.org/owner/patches"},
            "disabled": {"patches": "https://github.com/owner/disabled", "disabled": True},
            "unsupported": {"patches": "https://example.com/unrelated"},
        }
        with patch.object(jman, "request", return_value=httpx2.Response(200, json=data)) as request:
            result, error = jman.discover()
        request.assert_called_once_with(jman.SOURCES_URL)
        assert error is None
        assert result == [
            "https://github.com/owner/new",
            "https://gitlab.com/group/subgroup/project",
            "https://codeberg.org/owner/patches",
        ]

    def test_archive_extracts_and_deduplicates_source_links(self) -> None:
        content = (
            "[GitHub](https://morphe.software/add-source?github=owner/new)\n"
            "[Duplicate](https://morphe.software/add-source?github=owner/new)\n"
            "[Case variant](https://morphe.software/add-source?github=owner/New)\n"
            "[GitLab](https://morphe.software/add-source?gitlab=group/project)"
        )
        with (
            patch.object(discover, "PROVIDER_MODULES", {"morphe-archive": morphe_archive}),
            patch.object(morphe_archive, "request", return_value=httpx2.Response(200, text=content)) as request,
        ):
            discover.run()
            saved_repos = self.repos_path.read_bytes()
            request.return_value = httpx2.Response(200, text="\n".join(reversed(content.splitlines())))
            discover.run()
        assert load_json(self.repos_path)["sources"] == {
            **self.saved_sources,
            "https://github.com/owner/new": {},
            "https://gitlab.com/group/project": {},
        }
        assert self.repos_path.read_bytes() == saved_repos

    def test_provider_outage_keeps_saved_repositories(
        self,
    ) -> None:
        download_url = "https://github.com/owner/downloaded"
        registry = load_json(self.repos_path)
        registry["sources"][download_url] = {"id": "github:9"}
        registry["repositories"] = {"github:9": {"repo": "owner/downloaded", "stars": 7}}
        save_json(self.repos_path, registry)
        self.open_url.side_effect = httpx2.ConnectError("offline")
        discover.run()
        saved = load_json(self.repos_path)
        assert saved["sources"] == {**self.saved_sources, download_url: {"id": "github:9"}}
        assert saved["repositories"] == registry["repositories"]

    def test_changed_provider_results_only_add_urls_and_preserve_existing_entries(self) -> None:
        url = "https://github.com/owner/saved"
        entry = {
            "id": "github:1",
            "etag": '"saved"',
            "branchHashes": {"main": "saved", "dev": None},
            "disabled": True,
            "revancedStars": 5,
        }
        registry = load_json(self.repos_path)
        registry["sources"][url] = entry
        save_json(self.repos_path, registry)
        with (
            patch.object(discover, "PROVIDER_MODULES", {"official": official}),
            patch.object(
                official,
                "discover",
                side_effect=[
                    ([url.upper(), "https://github.com/owner/first"], None),
                    (["https://github.com/owner/second"], None),
                ],
            ),
        ):
            discover.run()
            discover.run()
        assert load_json(self.repos_path)["sources"] == {
            url: entry,
            "https://github.com/owner/first": {},
            "https://github.com/owner/second": {},
        }

    def test_snapshot_and_registry_write_failures_propagate(self) -> None:
        snapshot = self.official_path.read_bytes()
        sources = self.repos_path.read_bytes()
        with (
            patch.object(
                official,
                "request",
                return_value=httpx2.Response(200, json={"bundles": [{"source": "github", "repo": "owner/new"}]}),
            ),
            patch.object(official, "save_json", side_effect=OSError("disk full")),
            pytest.raises(OSError, match="disk full"),
        ):
            official.discover()
        assert self.official_path.read_bytes() == snapshot
        assert self.repos_path.read_bytes() == sources
        with (
            patch.object(self.open_url, "side_effect", httpx2.ConnectError("offline")),
            patch.object(discover, "save_json", side_effect=OSError("disk full")),
            pytest.raises(OSError, match="disk full"),
        ):
            discover.run()

    def test_unexpected_provider_errors_stop_discovery_without_rewriting_repos(
        self,
    ) -> None:
        snapshot = self.repos_path.read_bytes()
        with (
            patch.object(official, "request", side_effect=RuntimeError("Unexpected failure")),
            patch.object(jman, "request", return_value=httpx2.Response(200, json={})),
            patch.object(morphe_archive, "request", return_value=httpx2.Response(200, text="")),
            pytest.raises(RuntimeError, match="Unexpected failure"),
        ):
            discover.run()
        assert self.repos_path.read_bytes() == snapshot

    def test_empty_sources_do_not_stop_discovery(self) -> None:
        save_json(self.repos_path, {"excludedRepos": [], "sources": {}, "repositories": {}})
        before = self.repos_path.read_bytes()
        self.open_url.side_effect = httpx2.ConnectError("offline")
        discover.run()
        assert self.repos_path.read_bytes() == before


@pytest.mark.parametrize("module", (gitlab, codeberg))
def test_search_skips_forks_and_follows_next_on_short_pages(module, monkeypatch) -> None:
    if module is gitlab:
        monkeypatch.setenv("GITLAB_TOKEN", "test-token")
        first_page = [
            {"web_url": "https://gitlab.com/owner/fork", "forked_from_project": {"id": 1}},
            {"web_url": "https://gitlab.com/owner/hidden-upstream", "mr_default_target_self": False},
        ]
        last_page = [
            {"web_url": "https://gitlab.com/group/subgroup/first"},
            {"web_url": "https://gitlab.com/group/second", "forked_from_project": None},
        ]
        expected = [project["web_url"] for project in last_page]
        next_url = f"{module.SEARCH_URL}?pagination=keyset&id_after=123"
    else:
        first_page = {"ok": True, "data": [{"html_url": "https://codeberg.org/owner/fork", "fork": True}]}
        last_page = {
            "ok": True,
            "data": [
                {"html_url": "https://codeberg.org/owner/first", "fork": False},
                {"html_url": "https://codeberg.org/owner/mirror", "fork": False, "mirror": True},
            ],
        }
        expected = [repository["html_url"] for repository in last_page["data"]]
        next_url = f"{module.SEARCH_URL}?page=2"
    with patch.object(
        module,
        "request",
        side_effect=[
            httpx2.Response(200, json=first_page, headers={"Link": f'<{next_url}>; rel="next"'}),
            httpx2.Response(200, json=last_page),
        ],
    ) as request:
        assert module.discover() == (expected, None)
    assert request.call_args_list[1].args == (next_url,)
    assert all(call.kwargs["timeout"] == BUNDLE_SEARCH_TIMEOUT_SECONDS for call in request.call_args_list)
    params = httpx2.URL(request.call_args_list[0].args[0]).params
    if module is gitlab:
        assert "simple" not in params
    else:
        assert params["private"] == "false"


@pytest.mark.parametrize("module", (gitlab, codeberg))
@pytest.mark.parametrize("failure", ("rate_limit", "json"))
def test_search_discards_partial_results_on_later_page_failure(module, failure, http_error, monkeypatch) -> None:
    if module is gitlab:
        monkeypatch.setenv("GITLAB_TOKEN", "test-token")
    first_page = (
        [{"web_url": "https://gitlab.com/owner/new"}]
        if module is gitlab
        else {"ok": True, "data": [{"html_url": "https://codeberg.org/owner/new", "fork": False}]}
    )
    next_url = f"{module.SEARCH_URL}?page=2"
    last_page = {
        "rate_limit": http_error(next_url, 429),
        "json": httpx2.Response(200, content=b"{broken"),
    }[failure]
    with patch.object(
        module,
        "request",
        side_effect=[
            httpx2.Response(200, json=first_page, headers={"Link": f'<{next_url}>; rel="next"'}),
            last_page,
        ],
    ):
        sources, error = module.discover()
    assert sources == []
    assert error


def test_gitlab_search_without_token_does_not_fetch_unidentifiable_forks() -> None:
    with patch.object(gitlab, "request") as request:
        sources, error = gitlab.discover()
    assert sources == []
    assert error
    request.assert_not_called()
