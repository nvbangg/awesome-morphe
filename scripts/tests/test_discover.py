from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest

import discover
from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.files import load_json, save_json
from discovery import codeberg, github, gitlab, official


class TestDiscover:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context, block_network, http_error, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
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
        ((official, "http"), (github, "network"), (codeberg, "timeout")),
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

    @pytest.mark.parametrize("module", (official, github))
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
            (github, {"total_count": 1, "incomplete_results": False, "items": [{}]}),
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
            (github, {"total_count": 0, "incomplete_results": False, "items": []}),
        ),
    )
    def test_empty_results_preserve_saved_sources_and_official_snapshot(self, module, data) -> None:
        snapshot = self.official_path.read_bytes()
        with patch.object(
            module,
            "request",
            return_value=httpx2.Response(200, json=data),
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

    def test_provider_outage_keeps_saved_repositories(
        self,
    ) -> None:
        download_url = "https://github.com/owner/downloaded"
        registry = load_json(self.repos_path)
        registry["sources"][download_url] = {"id": "github:9"}
        registry["repositories"] = {"github:9": {"repo": "owner/downloaded", "stars": 7}}
        save_json(self.repos_path, registry)
        self.open_url.side_effect = httpx2.ConnectError("offline")
        observed, failed_hosts = discover.run()
        assert observed == set()
        assert failed_hosts == {config["host"] for config in discover.GIT_HOSTS.values()}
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
            patch.object(discover, "PROVIDER_MODULES", {"official": official}),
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

    def test_search_failure_only_protects_its_host(self) -> None:
        with (
            patch.object(discover, "PROVIDER_MODULES", {"github": github, "gitlab": gitlab}),
            patch.object(github, "discover", return_value=([], "Rate limited")),
            patch.object(gitlab, "discover", return_value=(["https://gitlab.com/owner/found"], None)),
        ):
            observed, failed_hosts = discover.run()
        assert observed == {"https://gitlab.com/owner/found"}
        assert failed_hosts == {"github.com"}


@pytest.mark.parametrize(
    "module,token_name",
    ((github, "GITHUB_TOKEN"), (github, "GH_SEARCH_TOKEN"), (gitlab, "GITLAB_TOKEN"), (codeberg, None)),
)
def test_search_skips_forks_and_follows_next_on_short_pages(module, token_name, monkeypatch) -> None:
    if token_name:
        monkeypatch.setenv(token_name, "test-token")
    if module is github:
        repository = {"html_url": "https://github.com/owner/first", "fork": False}
        first_page = {
            "total_count": 4,
            "incomplete_results": False,
            "items": [
                {"path": "patches-bundle.json", "repository": {**repository, "fork": True}},
                {"path": "dropped-patches-bundle.json", "repository": repository},
                {"path": "nested/patches-bundle.json", "repository": repository},
            ],
        }
        last_page = {
            **first_page,
            "items": [{"path": "patches-bundle.json", "repository": repository}],
        }
        expected = [repository["html_url"]]
        next_url = f"{module.SEARCH_URL}?page=2"
    elif module is gitlab:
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
    if module is github:
        assert params["q"] == "filename:patches-bundle.json path:/"
    elif module is gitlab:
        assert "simple" not in params
    else:
        assert params["private"] == "false"


@pytest.mark.parametrize("module", (github, gitlab, codeberg))
@pytest.mark.parametrize("failure", ("rate_limit", "json"))
def test_search_discards_partial_results_on_later_page_failure(module, failure, http_error, monkeypatch) -> None:
    if module is github:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        first_page = {
            "total_count": 2,
            "incomplete_results": False,
            "items": [
                {
                    "path": "patches-bundle.json",
                    "repository": {"html_url": "https://github.com/owner/new", "fork": False},
                },
            ],
        }
    elif module is gitlab:
        monkeypatch.setenv("GITLAB_TOKEN", "test-token")
        first_page = [{"web_url": "https://gitlab.com/owner/new"}]
    else:
        first_page = {"ok": True, "data": [{"html_url": "https://codeberg.org/owner/new", "fork": False}]}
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


@pytest.mark.parametrize("module", (github, gitlab))
def test_search_without_required_token_does_not_request(module) -> None:
    with patch.object(module, "request") as request:
        sources, error = module.discover()
    assert sources == []
    assert error
    request.assert_not_called()


@pytest.mark.parametrize("total_count,incomplete", ((1, True), (1001, False)))
def test_github_search_rejects_incomplete_or_truncated_results(total_count, incomplete, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    with patch.object(
        github,
        "request",
        return_value=httpx2.Response(
            200,
            json={"total_count": total_count, "incomplete_results": incomplete, "items": []},
        ),
    ):
        sources, error = github.discover()
    assert sources == []
    assert error
