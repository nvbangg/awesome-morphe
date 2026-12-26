from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from cli import discover as discover_sources
from infrastructure.discovery import codeberg, github, gitlab, jman, official
from infrastructure.files import load_json, save_json


class TestDiscover:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context, block_network, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        self.patch_context = patch_context
        self.root = tmp_path
        self.sources_path = self.root / "sources.json"
        self.saved_sources = {"https://github.com/owner/saved": {}}
        save_json(self.sources_path, self.saved_sources)
        self.patch_context.enter_context(patch.object(discover_sources, "SOURCES_JSON_PATH", self.sources_path))
        self.patch_context.enter_context(patch.object(discover_sources, "append_step_summary"))
        self.open_url = block_network

    @pytest.mark.parametrize(
        "response,has_error",
        (
            (httpx2.ConnectError("DNS lookup failed"), True),
            (httpx2.Response(200, content=b"{broken"), True),
            (httpx2.Response(200, json={"bundles": {}}), True),
            (httpx2.Response(200, json={"bundles": []}), False),
        ),
    )
    def test_official_failure_or_empty_returns_none(self, response, has_error) -> None:
        if isinstance(response, Exception):
            self.open_url.side_effect = response
        else:
            self.open_url.side_effect = None
            self.open_url.return_value = response
        data, error = official.fetch_catalog()
        assert data is None
        assert bool(error) is has_error

    def test_official_success_returns_catalog_and_extracts_urls(self) -> None:
        data = {
            "bundles": [
                {
                    "source": "github",
                    "repo": "owner/new",
                    "hotRank": 2,
                    "donate": "https://ko-fi.com/new",
                    "patches": [{"name": "Ignored"}],
                },
                {"source": "gitlab", "repo": "group/project", "donate": "invalid"},
                {"source": "codeberg", "repo": "owner/patches"},
            ],
            "compatibilities": [],
            "store": {
                "com.test.app": {"name": "Test app", "iconUrl": "", "description": "Desc", "installs": 100},
                "com.empty.app": {"name": "", "installs": 50},
            },
        }
        with patch.object(official, "request", return_value=httpx2.Response(200, json=data)):
            fetched, error = official.fetch_catalog()
        assert error is None
        assert fetched == {"bundles": data["bundles"], "store": data["store"]}
        assert official.extract_urls(fetched) == [
            "https://github.com/owner/new",
            "https://gitlab.com/group/project",
            "https://codeberg.org/owner/patches",
        ]

    def test_official_omits_malformed_bundle_entries_without_crashing(self) -> None:
        data = {
            "bundles": [
                {"source": ["github"], "repo": "owner/bad-source"},
                {"source": "github", "repo": 123},
                {"source": "github", "repo": "../invalid"},
                {"source": "github", "repo": "owner/valid", "hotRank": 1, "donate": "https://ko-fi.com/valid"},
            ],
            "store": {"com.test.app": {"name": "Test app"}},
        }
        with patch.object(official, "request", return_value=httpx2.Response(200, json=data)):
            fetched, error = official.fetch_catalog()
        assert error is None
        assert fetched is not None
        assert fetched["store"] == data["store"]
        assert fetched["bundles"] == [
            {"source": "github", "repo": "../invalid"},
            {"source": "github", "repo": "owner/valid", "hotRank": 1, "donate": "https://ko-fi.com/valid"},
        ]
        assert official.extract_urls(fetched) == ["https://github.com/owner/valid"]

    def test_provider_outage_keeps_saved_sources(self) -> None:
        download_url = "https://github.com/owner/downloaded"
        sources = load_json(self.sources_path)
        sources[download_url] = {"id": "github:9"}
        save_json(self.sources_path, sources)
        self.open_url.side_effect = httpx2.ConnectError("offline")
        discover_sources.run()
        assert load_json(self.sources_path) == {**self.saved_sources, download_url: {"id": "github:9"}}

    def test_changed_provider_results_only_add_urls_and_preserve_existing_entries(self) -> None:
        url = "https://github.com/owner/saved"
        entry = {"id": "github:1", "disabled": True, "note": "Not a patch bundle"}
        sources = load_json(self.sources_path)
        sources[url] = entry
        save_json(self.sources_path, sources)
        with (
            patch.object(discover_sources, "SEARCH_PROVIDERS", {}),
            patch.object(
                official,
                "fetch_catalog",
                side_effect=[
                    (
                        {
                            "bundles": [
                                {"source": "github", "repo": "OWNER/SAVED"},
                                {"source": "github", "repo": "owner/first"},
                            ]
                        },
                        None,
                    ),
                    ({"bundles": [{"source": "github", "repo": "owner/second"}]}, "Rate limited"),
                ],
            ),
        ):
            first_official = discover_sources.run()
            second_official = discover_sources.run()
        assert first_official is not None and len(first_official["bundles"]) == 2
        assert second_official is not None and len(second_official["bundles"]) == 1
        assert load_json(self.sources_path) == {
            url: entry,
            "https://github.com/owner/first": {},
            "https://github.com/owner/second": {},
        }


@pytest.mark.parametrize(
    "module,token_name",
    ((github, "GH_SEARCH_TOKEN"), (gitlab, "GITLAB_TOKEN"), (codeberg, None)),
)
def test_search_filters_results_and_follows_next_pages(module, token_name, monkeypatch) -> None:
    if token_name:
        monkeypatch.setenv(token_name, "test-token")
    if module is github:
        monkeypatch.setattr(github, "SIZE_FILTERS", ("size:<=500",))
        repository = {"html_url": "https://github.com/owner/first"}
        first_page = {
            "total_count": 3,
            "incomplete_results": False,
            "items": [
                {"path": "dropped-patches-bundle.json", "repository": repository},
                {"path": "nested/patches-bundle.json", "repository": repository},
            ],
        }
        last_page = {**first_page, "items": [{"path": "patches-bundle.json", "repository": repository}]}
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
    ):
        assert module.discover() == (expected, None)


@pytest.mark.parametrize("module", (github, gitlab, codeberg))
def test_search_keeps_partial_results_on_later_page_failure(module, http_error, monkeypatch) -> None:
    if module is github:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        expected = ["https://github.com/owner/new"]
        first_page = {
            "total_count": 2,
            "incomplete_results": False,
            "items": [
                {
                    "path": "patches-bundle.json",
                    "repository": {"html_url": expected[0]},
                }
            ],
        }
    elif module is gitlab:
        monkeypatch.setenv("GITLAB_TOKEN", "test-token")
        expected = ["https://gitlab.com/owner/new"]
        first_page = [{"web_url": expected[0]}]
    else:
        expected = ["https://codeberg.org/owner/new"]
        first_page = {"ok": True, "data": [{"html_url": expected[0], "fork": False}]}
    next_url = f"{module.SEARCH_URL}?page=2"
    with patch.object(
        module,
        "request",
        side_effect=[
            httpx2.Response(200, json=first_page, headers={"Link": f'<{next_url}>; rel="next"'}),
            http_error(next_url, 429),
        ],
    ):
        sources, error = module.discover()
    assert sources == expected
    assert error


@pytest.mark.parametrize("module", (github, gitlab))
def test_search_without_required_token_does_not_request(module) -> None:
    with patch.object(module, "request") as request:
        sources, error = module.discover()
    assert sources == []
    assert error
    request.assert_not_called()


def test_github_search_queries_size_ranges_and_waits_for_rate_limit_reset(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    responses = [
        httpx2.Response(
            200,
            json={
                "total_count": 200,
                "incomplete_results": False,
                "items": [{"path": "patches-bundle.json", "repository": {"html_url": "https://github.com/owner/a"}}],
            },
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1015"},
        ),
        httpx2.Response(
            200,
            json={
                "total_count": 200,
                "incomplete_results": False,
                "items": [{"path": "patches-bundle.json", "repository": {"html_url": "https://github.com/owner/a"}}],
            },
            headers={"x-ratelimit-remaining": "9", "x-ratelimit-reset": "1060"},
        ),
        httpx2.Response(
            200,
            json={
                "total_count": 150,
                "incomplete_results": False,
                "items": [{"path": "patches-bundle.json", "repository": {"html_url": "https://github.com/owner/b"}}],
            },
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1060"},
        ),
    ]
    seen_urls: list[str] = []
    request_times: list[float] = []
    current_time = 1000.0

    def advance_clock(delay: float) -> None:
        nonlocal current_time
        current_time += delay

    def fake_request(url: str, **_kwargs) -> httpx2.Response:
        seen_urls.append(url)
        request_times.append(current_time)
        return responses.pop(0)

    with (
        patch.object(github, "request", side_effect=fake_request),
        patch.object(github.time, "time", side_effect=lambda: current_time),
        patch.object(github.time, "sleep", side_effect=advance_clock) as sleep,
    ):
        sources, error = github.discover()
    assert sources == ["https://github.com/owner/a", "https://github.com/owner/b"]
    assert error is None
    assert len(seen_urls) == 3
    queries = [parse_qs(urlsplit(url).query)["q"][0] for url in seen_urls]
    assert queries == [f"{github.SEARCH_QUERY} {size_filter}" for size_filter in github.SIZE_FILTERS]
    sleep.assert_called_once()
    assert request_times[1] >= 1015.0


@pytest.mark.parametrize("total_count,incomplete", ((1, True), (1001, False)))
def test_github_search_keeps_results_and_warns_on_incomplete_or_truncated_results(
    total_count, incomplete, monkeypatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    with (
        patch.object(
            github,
            "request",
            return_value=httpx2.Response(
                200,
                json={
                    "total_count": total_count,
                    "incomplete_results": incomplete,
                    "items": [
                        {"path": "patches-bundle.json", "repository": {"html_url": "https://github.com/owner/new"}}
                    ],
                },
            ),
        ),
    ):
        sources, error = github.discover()
    assert sources == ["https://github.com/owner/new"]
    assert error


def test_jman_discovers_enabled_supported_repositories() -> None:
    payload = {
        "enabled-github": {"patches": "https://github.com/Owner/Patches.git", "disabled": False},
        "enabled-gitlab": {"patches": "https://gitlab.com/group/sub/patches"},
        "enabled-codeberg": {"patches": "https://codeberg.org/owner/patches"},
        "disabled-entry": {"patches": "https://github.com/owner/disabled", "disabled": True},
        "unsupported-host": {"patches": "https://git.reseam.app/reseam/patches"},
    }
    with patch.object(jman, "request", return_value=httpx2.Response(200, json=payload)):
        sources, error = jman.discover()
    assert error is None
    assert sources == [
        "https://github.com/Owner/Patches",
        "https://gitlab.com/group/sub/patches",
        "https://codeberg.org/owner/patches",
    ]


@pytest.mark.parametrize(
    "response",
    (
        httpx2.ConnectError("DNS lookup failed"),
        httpx2.Response(200, content=b"{broken"),
        httpx2.Response(200, json={"bad": {"patches": ""}}),
    ),
)
def test_jman_returns_error_on_failure_or_invalid_data(response) -> None:
    if isinstance(response, Exception):
        patcher = patch.object(jman, "request", side_effect=response)
    else:
        patcher = patch.object(jman, "request", return_value=response)
    with patcher:
        sources, error = jman.discover()
    assert sources == []
    assert error
