import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest
from PIL import Image

from common import files, http, images, repositories

RATE_LIMIT_TEST_EPOCH = 1000


@pytest.fixture
def rate_limit_clock(monkeypatch):
    elapsed = [0.0]

    def advance(seconds):
        elapsed[0] += seconds

    monkeypatch.setattr(http.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(http.time, "sleep", advance)
    monkeypatch.setattr(http.time, "time", lambda: RATE_LIMIT_TEST_EPOCH + elapsed[0])
    monkeypatch.setattr(
        http, "GITLAB_RATE_LIMITER", http._RateLimiter(http.RATE_LIMIT_WINDOW_SECONDS / http.GITLAB_REQUESTS_PER_MINUTE)
    )
    monkeypatch.setattr(
        http,
        "GITHUB_SEARCH_RATE_LIMITER",
        http._RateLimiter(http.RATE_LIMIT_WINDOW_SECONDS / http.GITHUB_SEARCH_REQUESTS_PER_MINUTE),
    )
    return elapsed


def test_gitlab_requests_share_pacing_without_delaying_other_hosts(block_network, rate_limit_clock) -> None:
    sent = []

    def respond(request):
        sent.append((request.url.host, rate_limit_clock[0]))
        return httpx2.Response(200)

    block_network.side_effect = respond
    http.request("https://gitlab.com/api/v4/projects?search=morphe")
    http.request("https://api.github.com/repos/owner/repo")
    http.request("https://gitlab.com/api/v4/projects/123/repository/files/image.png/raw", method="HEAD")
    assert sent == [
        ("gitlab.com", 0),
        ("api.github.com", 0),
        ("gitlab.com", http.GITLAB_RATE_LIMITER.interval),
    ]


def test_gitlab_429_cooldown_is_shared_across_requests(block_network, rate_limit_clock) -> None:
    block_network.side_effect = [
        httpx2.Response(429, headers={"Retry-After": "5"}),
        httpx2.Response(200),
        httpx2.Response(200),
        httpx2.Response(200),
    ]
    http.request("https://gitlab.com/api/v4/projects/123")
    assert rate_limit_clock[0] == 5
    http.request("https://api.github.com/repos/owner/repo")
    assert rate_limit_clock[0] == 5
    http.request("https://gitlab.com/api/v4/projects/456")
    assert rate_limit_clock[0] == 5 + http.GITLAB_RATE_LIMITER.interval


@pytest.mark.parametrize(
    "url,status,retry_after,expected_calls,expected_delay",
    (
        ("https://gitlab.com/api/v4/projects/123", 429, "4", 3, 8),
        ("https://gitlab.com/api/v4/projects/123", 429, "invalid", 3, 120),
        ("https://gitlab.com/api/v4/projects/123", 503, "4", 1, 0),
        ("https://api.github.com/repos/owner/repo", 429, "4", 1, 0),
        ("https://api.github.com/search/code", 429, "11", 3, 22),
        ("https://api.github.com/search/code", 429, "invalid", 3, 180),
    ),
)
def test_rate_limit_retries_are_bounded_and_scoped_to_gitlab_and_github_search(
    url, status, retry_after, expected_calls, expected_delay, block_network, rate_limit_clock
) -> None:
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(status, headers={"Retry-After": retry_after} if retry_after else {})
    with pytest.raises(httpx2.HTTPStatusError) as error:
        http.request(url)
    assert error.value.response.status_code == status
    assert block_network.call_count == expected_calls
    assert rate_limit_clock[0] == expected_delay


def test_github_repository_and_code_search_share_pacing_without_delaying_metadata(block_network, rate_limit_clock):
    sent = []

    def respond(request):
        sent.append((request.url.path, rate_limit_clock[0]))
        return httpx2.Response(200)

    block_network.side_effect = respond
    http.request("https://api.github.com/search/repositories?q=morphe")
    http.request("https://api.github.com/repos/owner/repo")
    http.request("https://api.github.com/search/code?q=patches")
    assert sent == [
        ("/search/repositories", 0),
        ("/repos/owner/repo", 0),
        ("/search/code", http.GITHUB_SEARCH_RATE_LIMITER.interval),
    ]


@pytest.mark.parametrize(
    "status,headers,message,expected_delay",
    (
        (429, {"Retry-After": "11"}, "Too many requests", 11),
        (
            429,
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1001"},
            "try again in 10.321875087s",
            11,
        ),
        (429, {"Retry-After": "10.321875087"}, "Too many requests", 11),
        (
            429,
            {"Retry-After": "5", "x-ratelimit-remaining": "0", "x-ratelimit-reset": "1015"},
            "try again in 10.321875087s",
            15,
        ),
        (
            429,
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "999"},
            "Too many requests",
            60,
        ),
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1015"}, "API rate limit exceeded", 15),
        (
            403,
            {"Retry-After": "11", "x-ratelimit-remaining": "0", "x-ratelimit-reset": "1015"},
            "API rate limit exceeded",
            15,
        ),
        (403, {}, "You have exceeded a secondary rate limit", 60),
    ),
)
def test_github_search_rate_limits_wait_before_retrying(
    status, headers, message, expected_delay, block_network, rate_limit_clock
):
    block_network.side_effect = [
        httpx2.Response(status, headers=headers, json={"message": message}),
        httpx2.Response(200),
    ]
    assert http.request("https://api.github.com/search/code?q=patches").status_code == 200
    assert block_network.call_count == 2
    assert rate_limit_clock[0] == expected_delay


def test_github_search_permission_error_preserves_api_message_without_retry(block_network, rate_limit_clock):
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(403, json={"message": "Resource not accessible by integration"})
    with pytest.raises(httpx2.HTTPStatusError, match="Resource not accessible by integration"):
        http.request("https://api.github.com/search/code?q=patches")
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
    assert images.fetch_icon_colors([url]) == expected
    block_network.assert_called_once()


@pytest.mark.parametrize(
    "content,error_type",
    ((b"{broken", json.JSONDecodeError), (b"\xff", UnicodeDecodeError)),
)
def test_json_read_defaults_only_when_missing(tmp_path: Path, content, error_type) -> None:
    path = tmp_path / "history.json"
    assert files.load_json(path) == {}
    assert files.load_json(path, []) == []
    path.write_bytes(content)
    with pytest.raises(error_type):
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
    files.save_json(path, {"new": "Dữ liệu mới"})
    assert files.load_json(path) == {"new": "Dữ liệu mới"}
    assert path.read_bytes().endswith(b"\n")


@pytest.mark.parametrize(
    "url,expected",
    (
        ("https://github.com/owner/repo.git", ("github", "owner/repo")),
        (
            "https://github.com/owner/repo/releases/download/v1/file.mpp",
            ("github", "owner/repo"),
        ),
        (
            "https://raw.githubusercontent.com/owner/repo/main/patches.json",
            ("github", "owner/repo"),
        ),
        (
            "https://api.github.com/repos/owner/repo/releases/assets/123",
            ("github", "owner/repo"),
        ),
        ("https://api.github.com/users/owner", (None, None)),
        ("https://codeberg.org/owner/repo.git", ("codeberg", "owner/repo")),
        ("https://codeberg.org/owner/repo/raw/branch/main/file.json", ("codeberg", "owner/repo")),
        ("https://codeberg.org/owner/repo/releases/download/v1/file.mpp", ("codeberg", "owner/repo")),
        ("https://codeberg.org/api/v1/repos/owner/repo/raw/file.json?ref=main", ("codeberg", "owner/repo")),
        ("https://codeberg.org/api/v1/users/owner", (None, None)),
        ("https://codeberg.org/attachments/file.mpp", (None, None)),
        ("https://codeberg.org.evil.example/owner/repo", (None, None)),
        ("https://gitlab.com/owner/repo", ("gitlab", "owner/repo")),
        (
            "https://gitlab.com/group/owner/repo/-/releases/v1",
            ("gitlab", "group/owner/repo"),
        ),
        (
            "https://gitlab.com/api/v4/projects/group%2Fowner%2Frepo/packages/generic/file.mpp",
            ("gitlab", "group/owner/repo"),
        ),
        (
            "https://gitlab.com/api/v4/projects/123/packages/generic/file.mpp",
            (None, None),
        ),
        ("https://notgithub.com/owner/repo/file.mpp", (None, None)),
        ("https://github.com.evil.example/owner/repo/file.mpp", (None, None)),
        ("https://example.com/github.com/owner/repo/file.mpp", (None, None)),
        ("https://example.com/?repo=https://github.com/owner/repo", (None, None)),
        ("file:///github.com/owner/repo", (None, None)),
        ("https://[invalid", (None, None)),
    ),
)
def test_repository_identity_uses_host_and_path(url, expected) -> None:
    assert repositories.parse_repo_url(url) == expected


@pytest.mark.parametrize(
    "url,authenticated",
    (
        ("https://api.github.com/search/code?q=patches", True),
        ("https://api.github.com/repos/owner/repo", True),
        ("https://codeberg.org/api/v1/repos/owner/repo", False),
        ("https://raw.githubusercontent.com/owner/repo/main/file.json", False),
        ("https://github.com/owner/repo", False),
        ("https://github.com/owner/repo/releases/download/v1/file.mpp", False),
        ("https://objects.githubusercontent.com/file", False),
        ("http://api.github.com/repos/owner/repo", False),
        ("https://notgithub.com/owner/repo/file", False),
        ("https://github.com.evil.example/owner/repo/file", False),
        ("https://notgithubusercontent.com/file", False),
    ),
)
def test_github_token_is_only_attached_to_https_api(url, authenticated, block_network) -> None:
    with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}):
        block_network.side_effect = None
        http.request(url)
    headers = block_network.call_args.args[0].headers
    assert ("Authorization" in headers) == authenticated


@pytest.mark.parametrize(
    "url,expected_token",
    (
        ("https://api.github.com/search/code?q=patches", "search-token"),
        ("https://api.github.com/search/repositories?q=morphe", "search-token"),
        ("https://api.github.com/repos/owner/repo", "core-token"),
        ("https://raw.githubusercontent.com/owner/repo/main/file.json", None),
        ("http://api.github.com/search/code", None),
        ("https://api.github.com.evil.example/search/code", None),
    ),
)
def test_search_token_is_only_used_for_https_github_search(url, expected_token, block_network, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "core-token")
    monkeypatch.setenv("GH_SEARCH_TOKEN", "search-token")
    block_network.side_effect = None
    http.request(url)
    authorization = block_network.call_args.args[0].headers.get("Authorization")
    assert authorization == (f"Bearer {expected_token}" if expected_token else None)


@pytest.mark.parametrize(
    "url,authenticated",
    (
        ("https://gitlab.com/api/v4/projects/owner%2Frepo", True),
        ("https://codeberg.org/api/v1/repos/owner/repo", False),
        (
            "https://gitlab.com/api/v4/projects/123/repository/files/file/raw?ref=main",
            True,
        ),
        (
            "https://gitlab.com/api/v4/projects/123/packages/generic/bundle/1/file.mpp",
            True,
        ),
        ("https://gitlab.com/owner/repo/-/releases/v1/downloads/file.mpp", False),
        ("http://gitlab.com/api/v4/projects/123", False),
        ("https://gitlab.com.evil.example/api/v4/projects/123", False),
        ("https://api.github.com/repos/owner/repo", False),
    ),
)
def test_gitlab_token_is_only_attached_to_gitlab_api(url, authenticated, block_network) -> None:
    with patch.dict(os.environ, {"GITLAB_TOKEN": "test-token"}):
        block_network.side_effect = None
        http.request(url)
    headers = block_network.call_args.args[0].headers
    assert headers.get("PRIVATE-TOKEN") == ("test-token" if authenticated else None)


@pytest.mark.parametrize(
    "url,authenticated",
    (
        ("https://codeberg.org/api/v1/repos/search?q=morphe", True),
        ("https://codeberg.org/owner/repo/raw/branch/main/file.json", False),
        ("http://codeberg.org/api/v1/repos/search", False),
        ("https://codeberg.org.evil.example/api/v1/repos/search", False),
    ),
)
def test_codeberg_token_is_only_attached_to_https_api(url, authenticated, block_network) -> None:
    with patch.dict(os.environ, {"CODEBERG_TOKEN": "test-token"}):
        block_network.side_effect = None
        http.request(url)
    headers = block_network.call_args.args[0].headers
    assert headers.get("Authorization") == ("token test-token" if authenticated else None)
