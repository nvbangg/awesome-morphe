import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest
from PIL import Image

from domain import repositories
from domain.repositories import parse_repo_url
from infrastructure import files, http, images, log

GITLAB_RATE_LIMIT_INTERVAL = http.GITLAB_RATE_LIMITER.interval


def test_request_preserves_etag_and_returns_304_without_changing_response_type(block_network):
    url = "https://example.org/file"
    headers = {"Accept-Encoding": "identity"}
    block_network.side_effect = [
        httpx2.Response(200, headers={"ETag": 'W/"new"'}, content=b"file"),
        httpx2.Response(304),
        httpx2.Response(200, json={"data": {}}),
    ]
    response = http.request(url, headers, current_hash='W/"old"')
    assert isinstance(response, httpx2.Response)
    assert response.headers["ETag"] == 'W/"new"' and response.content == b"file"
    assert block_network.call_args_list[0].args[0].headers["If-None-Match"] == 'W/"old"'
    assert headers == {"Accept-Encoding": "identity"}
    response = http.request(url, current_hash='W/"new"')
    assert isinstance(response, httpx2.Response)
    assert response.status_code == 304 and response.content == b""
    assert block_network.call_args_list[1].args[0].headers["If-None-Match"] == 'W/"new"'
    assert http.request(url).json() == {"data": {}}
    assert "If-None-Match" not in block_network.call_args_list[2].args[0].headers


def test_request_rejects_unexpected_304_without_current_hash(block_network):
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(304)
    with pytest.raises(httpx2.HTTPStatusError):
        http.request("https://example.org/file")


@pytest.fixture
def rate_limit_clock(monkeypatch):
    elapsed = [0.0]

    def advance(seconds):
        elapsed[0] += seconds

    limiter = http._RateLimiter()
    limiter.interval = GITLAB_RATE_LIMIT_INTERVAL
    monkeypatch.setattr(http.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(http.time, "sleep", advance)
    monkeypatch.setattr(http, "GITLAB_RATE_LIMITER", limiter)
    return elapsed


def test_gitlab_requests_share_pacing_without_delaying_other_hosts(block_network, rate_limit_clock) -> None:
    sent = []

    def respond(request):
        sent.append((request.url.host, rate_limit_clock[0]))
        return httpx2.Response(200)

    block_network.side_effect = respond
    http.request("https://gitlab.com/api/v4/projects?search=morphe")
    http.request("https://api.github.com/repos/owner/repo")
    http.request("https://api.github.com/search/code?q=patches")
    http.request("https://gitlab.com/api/v4/projects/123/repository/files/image.png/raw", method="HEAD")
    assert sent == [
        ("gitlab.com", 0),
        ("api.github.com", 0),
        ("api.github.com", 0),
        ("gitlab.com", http.GITLAB_RATE_LIMITER.interval),
    ]


@pytest.mark.parametrize(
    "url,status",
    (
        ("https://gitlab.com/api/v4/projects/123", 429),
        ("https://api.github.com/search/code?q=patches", 403),
    ),
)
def test_rate_limit_responses_raise_immediately_without_retry(url, status, block_network, rate_limit_clock) -> None:
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(status, headers={"Retry-After": "11"})
    with pytest.raises(httpx2.HTTPStatusError) as error:
        http.request(url)
    assert error.value.response.status_code == status
    assert block_network.call_count == 1
    assert rate_limit_clock[0] == 0


@pytest.mark.parametrize(
    "pixel,expected", (((220, 60, 40, 255), "#dc3c28"), ((220, 60, 40, 0), None), ((90, 90, 90, 255), None))
)
def test_accent_color_ignores_transparent_and_neutral_pixels(pixel, expected) -> None:
    image = Image.new("RGBA", (16, 16), pixel)
    content = BytesIO()
    image.save(content, format="PNG")
    assert images.extract_accent_color(content.getvalue()) == (expected, True)


@pytest.mark.parametrize("result", ("unreadable", "neutral", "unavailable"))
def test_icon_colors_distinguish_image_failures_and_download_each_url_once(result, block_network) -> None:
    content = BytesIO()
    Image.new("RGBA", (16, 16), (90, 90, 90, 255)).save(content, format="PNG")
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(
        503 if result == "unavailable" else 200,
        content=content.getvalue() if result == "neutral" else b"<svg/>",
    )
    url = "https://example.org/icon.png"
    expected = {url: None} if result == "neutral" else {}
    assert images.fetch_icon_colors([url, url, ""]) == expected
    block_network.assert_called_once()


def test_json_read_defaults_only_when_missing(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    assert files.load_json(path) == {}
    assert files.load_json(path, []) == []
    path.write_bytes(b"{broken")
    with pytest.raises(json.JSONDecodeError):
        files.load_json(path)


@pytest.mark.parametrize("failure_stage", ("serialization", "replace"))
def test_json_write_failure_preserves_original_and_removes_temporary_file(tmp_path: Path, failure_stage: str) -> None:
    path = tmp_path / "history.json"
    files.save_json(path, {"saved": "Dữ liệu cũ"})
    original = path.read_bytes()
    if failure_stage == "serialization":
        with pytest.raises(TypeError):
            files.save_json(path, {"new": [1, object()]})
    else:
        with (
            patch.object(Path, "replace", side_effect=PermissionError("Denied")),
            pytest.raises(PermissionError),
        ):
            files.save_json(path, {"new": [1, 2]})
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "url,expected",
    (
        ("https://github.com/owner/repo.git", ("github", "owner/repo")),
        ("https://raw.githubusercontent.com/owner/repo/main/patches.json", ("github", "owner/repo")),
        ("https://api.github.com/repos/owner/repo/releases/assets/123", ("github", "owner/repo")),
        ("https://api.github.com/users/owner", (None, None)),
        ("https://codeberg.org/owner/repo/releases/download/v1/file.mpp", ("codeberg", "owner/repo")),
        ("https://codeberg.org/api/v1/repos/owner/repo/raw/file.json?ref=main", ("codeberg", "owner/repo")),
        ("https://codeberg.org/attachments/file.mpp", (None, None)),
        ("https://gitlab.com/group/owner/repo/-/releases/v1", ("gitlab", "group/owner/repo")),
        (
            "https://gitlab.com/api/v4/projects/group%2Fowner%2Frepo/packages/generic/file.mpp",
            ("gitlab", "group/owner/repo"),
        ),
        ("https://gitlab.com/api/v4/projects/123/packages/generic/file.mpp", (None, None)),
        ("https://github.com.evil.example/owner/repo/file.mpp", (None, None)),
        ("https://notgithub.com/owner/repo/file.mpp", (None, None)),
        ("file:///github.com/owner/repo", (None, None)),
        ("https://gitlab.com/api/v4/projects/a%2Fb%0Ainjected=1", (None, None)),
        ("https://gitlab.com/api/v4/projects/a%2Fb%20closes%20%231", (None, None)),
        ("https://codeberg.org/../users", (None, None)),
        ("https://github.com/./repo", (None, None)),
        ("http://github.com/owner/repo", (None, None)),
    ),
)
def test_repository_identity_uses_host_and_path(url, expected) -> None:
    assert parse_repo_url(url) == expected


@pytest.mark.parametrize(
    "url,header,expected",
    (
        ("https://api.github.com/repos/owner/repo", "Authorization", "Bearer core-token"),
        ("https://api.github.com/graphql", "Authorization", "Bearer core-token"),
        ("https://api.github.com/search/code?q=patches", "Authorization", "Bearer search-token"),
        ("https://raw.githubusercontent.com/owner/repo/main/file.json", "Authorization", None),
        ("https://github.com/owner/repo", "Authorization", None),
        ("https://api.github.com.evil.example/repos/owner/repo", "Authorization", None),
        ("https://gitlab.com/api/v4/projects/owner%2Frepo", "Authorization", "Bearer gitlab-token"),
        ("https://gitlab.com/api/graphql", "Authorization", "Bearer gitlab-token"),
        ("https://gitlab.com.evil.example/api/graphql", "Authorization", None),
        ("https://gitlab.com/api/graphql-extra", "Authorization", None),
        ("https://gitlab.com/owner/repo/-/releases/v1/downloads/file.mpp", "Authorization", None),
        ("https://gitlab.com.evil.example/api/v4/projects/123", "Authorization", None),
        ("https://codeberg.org/api/v1/repos/search?q=morphe", "Authorization", "token codeberg-token"),
        ("https://codeberg.org/owner/repo/raw/branch/main/file.json", "Authorization", None),
        ("https://codeberg.org.evil.example/api/v1/repos/search", "Authorization", None),
    ),
)
def test_auth_tokens_are_only_attached_to_matching_https_apis(url, header, expected, block_network) -> None:
    env = {
        "GITHUB_TOKEN": "core-token",
        "GH_SEARCH_TOKEN": "search-token",
        "GITLAB_TOKEN": "gitlab-token",
        "CODEBERG_TOKEN": "codeberg-token",
    }
    with patch.dict(os.environ, env):
        block_network.side_effect = None
        http.request(url, auth=True)
        assert block_network.call_args.args[0].headers.get(header) == expected
        http.request(url)
        assert block_network.call_args.args[0].headers.get(header) is None


def test_request_rejects_oversized_response_by_content_length_and_stream(block_network) -> None:
    block_network.side_effect = [
        httpx2.Response(200, headers={"Content-Length": "100"}, content=b"x" * 100),
        httpx2.Response(200, content=b"x" * 64),
    ]
    with pytest.raises(ValueError, match="exceeds size limit"):
        http.request("https://example.org/big", max_bytes=32)
    with pytest.raises(ValueError, match="exceeds size limit"):
        http.request("https://example.org/stream", max_bytes=32)


def test_gitlab_credentials_are_dropped_on_cross_host_redirect(block_network, monkeypatch) -> None:
    monkeypatch.setenv("GITLAB_TOKEN", "gitlab-token")
    block_network.side_effect = [
        httpx2.Response(302, headers={"Location": "https://example.org/file"}),
        httpx2.Response(200),
    ]
    http.request("https://gitlab.com/api/v4/projects/owner%2Frepo", auth=True)
    initial, redirected = (call.args[0] for call in block_network.call_args_list)
    assert redirected.url.host != initial.url.host
    assert {"authorization", "private-token"}.isdisjoint(redirected.headers)


def test_requests_require_https_and_block_http_redirect_downgrades(block_network) -> None:
    block_network.side_effect = [
        httpx2.Response(302, headers={"Location": "https://cdn.example.org/bundle.mpp"}),
        httpx2.Response(200, content=b"ok"),
    ]
    response = http.request("https://example.org/download")
    assert response.content == b"ok"
    assert [call.args[0].url for call in block_network.call_args_list] == [
        httpx2.URL("https://example.org/download"),
        httpx2.URL("https://cdn.example.org/bundle.mpp"),
    ]

    block_network.reset_mock()
    block_network.side_effect = [
        httpx2.Response(302, headers={"Location": "http://insecure.example.org/bundle.mpp"}),
        httpx2.Response(200, content=b"should-not-fetch"),
    ]
    with pytest.raises(ValueError, match="HTTPS"):
        http.request("https://example.org/downgrade")
    assert block_network.call_count == 1

    block_network.reset_mock()
    with pytest.raises(ValueError, match="HTTPS"):
        http.request("http://insecure.example.org/bundle.mpp")
    assert block_network.call_count == 0


def test_error_response_body_is_truncated_to_limit(block_network, monkeypatch) -> None:
    monkeypatch.setattr(http, "MAX_ERROR_BODY_BYTES", 16)
    block_network.side_effect = [httpx2.Response(500, content=b"e" * 64)]
    with pytest.raises(httpx2.HTTPStatusError) as error_info:
        http.request("https://example.org/fail")
    assert len(error_info.value.response.content) == 16


def test_fetch_icon_colors_rejects_non_https_urls(block_network) -> None:
    assert images.fetch_icon_colors(["http://example.org/icon.png", "file:///etc/passwd"]) == {}
    block_network.assert_not_called()


def test_log_group_neutralizes_github_actions_commands(monkeypatch, capsys) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    log.log_group("Title\n::endgroup::", ["::error::injected", "  ::add-mask::secret\nnext"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "::group::Title ::endgroup:: (2)"
    assert lines[-1] == "::endgroup::"
    for body_line in lines[1:-1]:
        assert not body_line.lstrip().startswith("::")


def test_build_repo_url_rejects_invalid_types_and_paths() -> None:
    assert repositories.build_repo_url(["github"], "owner/repo") is None
    assert repositories.build_repo_url("github", 123) is None
    assert repositories.build_repo_url("github", "only-owner") is None
    assert repositories.build_repo_url("github", "../evil") is None
    assert repositories.build_repo_url("github", "owner/repo") == "https://github.com/owner/repo"
