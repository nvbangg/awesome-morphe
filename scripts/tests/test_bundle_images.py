from io import BytesIO
from unittest.mock import MagicMock, patch

import httpx2
import pytest
from PIL import Image

from application.fetch import refresh_bundle_images
from application.ports import FileSnapshot, ImageFetchTarget, RepositoryResult
from infrastructure.images import fetch_icon_colors, has_versioned_avatar_url
from infrastructure.repositories import metadata as repo


def png(pixel):
    content = BytesIO()
    Image.new("RGB", (8, 8), pixel).save(content, format="PNG")
    return content.getvalue()


def refresh(repos_data, repo_ids, snapshots, *, daily=False, colors=fetch_icon_colors):
    return refresh_bundle_images(
        repos_data,
        repo_ids,
        snapshots,
        repo.fetch_bundle_images,
        colors,
        has_versioned_avatar_url,
        daily=daily,
    )


@pytest.mark.parametrize("pixel,color", (((90, 90, 90), None), ((220, 60, 40), "#dc3c28")))
def test_image_hash_advances_only_after_success_even_without_a_color(pixel, color):
    metadata = {"repo": "owner/repo", "imageHash": "old", "accentColor": "#123456"}
    snapshots = {"github:1": RepositoryResult({}, image=FileSnapshot(hash="new"))}
    with patch.object(repo, "request", return_value=httpx2.Response(200, content=png(pixel))) as request:
        errors, count = refresh({"github:1": metadata}, ["github:1"], snapshots)
        assert errors == [] and count == 1
        assert metadata["imageHash"] == "new"
        assert "accentColor" in metadata and metadata["accentColor"] == color
        refresh({"github:1": metadata}, ["github:1"], snapshots)
    request.assert_called_once()


@pytest.mark.parametrize(
    "failure",
    (
        httpx2.ConnectError("offline"),
        httpx2.HTTPStatusError(
            "404", request=httpx2.Request("GET", "https://example.org"), response=httpx2.Response(404)
        ),
        b"invalid image",
    ),
)
def test_image_failure_keeps_old_hash_and_color_and_retries_next_normal(failure):
    metadata = {"repo": "owner/repo", "imageHash": "old", "accentColor": None}
    snapshots = {"github:1": RepositoryResult({}, image=FileSnapshot(hash="new"))}
    response = httpx2.Response(200, content=failure) if isinstance(failure, bytes) else None
    with patch.object(
        repo, "request", side_effect=failure if response is None else None, return_value=response
    ) as request:
        for _ in range(2):
            errors, count = refresh({"github:1": metadata}, ["github:1"], snapshots)
            assert errors and count == 0
            assert metadata == {"repo": "owner/repo", "imageHash": "old", "accentColor": None}
    assert request.call_count == 2


def test_missing_color_is_unknown_but_null_is_success():
    metadata = {"repo": "owner/repo", "imageHash": "same"}
    snapshots = {"github:1": RepositoryResult({}, image=FileSnapshot(hash="same"))}
    with patch.object(repo, "request", return_value=httpx2.Response(200, content=png((90, 90, 90)))) as request:
        refresh({"github:1": metadata}, ["github:1"], snapshots)
        refresh({"github:1": metadata}, ["github:1"], snapshots)
    request.assert_called_once()
    assert metadata["accentColor"] is None


def test_missing_image_switches_to_avatar_and_is_checked_each_normal():
    metadata = {"repo": "owner/repo", "imageHash": "old", "accentColor": "#123456"}
    snapshots = {"github:1": RepositoryResult({}, image=FileSnapshot(unavailable=True))}
    refresh({"github:1": metadata}, ["github:1"], snapshots)
    assert metadata["imageHash"] is None and "accentColor" not in metadata
    snapshots["github:1"].image = FileSnapshot(hash="returned")
    with patch.object(repo, "request", return_value=httpx2.Response(200, content=png((90, 90, 90)))):
        refresh({"github:1": metadata}, ["github:1"], snapshots)
    assert metadata["imageHash"] == "returned" and metadata["accentColor"] is None


@pytest.mark.parametrize("status,etag", ((200, '"new"'), (200, None), (304, None), (404, None), (503, None)))
def test_forge_images_keep_conditional_raw_transport_and_reuse_body(status, etag, block_network):
    block_network.side_effect = None
    block_network.return_value = httpx2.Response(
        status, headers={"ETag": etag} if etag else None, content=png((220, 60, 40)) if status == 200 else b""
    )
    target = ImageFetchTarget("codeberg:1", "codeberg", "owner/repo", '"old"', True, None)
    snapshot, color = repo.fetch_bundle_images([target])[target.repo_id]
    assert block_network.call_count == 1
    sent = block_network.call_args.args[0]
    assert sent.method == "GET" and sent.headers["If-None-Match"] == '"old"'
    if status == 200 and etag:
        assert snapshot.hash == '"new"' and color == "#dc3c28"
    elif status == 304:
        assert snapshot.hash == '"old"' and not snapshot.error
    elif status == 404:
        assert snapshot.unavailable
    else:
        assert snapshot.error and not snapshot.unavailable


@pytest.mark.parametrize("daily", (False, True))
def test_avatar_fallback_colors_refresh_when_missing_and_daily(daily):
    neutral_avatar_url = "https://avatars.githubusercontent.com/u/1?u=avatar-hash&v=4"
    repos_data = {
        "github:1": {
            "repo": "owner/alpha",
            "imageHash": "image-hash",
            "avatarUrl": "https://example.org/owner.png",
            "accentColor": "#dc3c28",
        },
        "github:2": {
            "repo": "owner/beta",
            "avatarUrl": "https://example.org/beta.png",
            "accentColor": "#518cfc",
        },
        "github:3": {
            "repo": "owner/removed",
            "avatarUrl": neutral_avatar_url,
        },
    }
    snapshots = {
        "github:1": RepositoryResult({}, image=FileSnapshot(hash="image-hash")),
        "github:2": RepositoryResult({}, image=FileSnapshot(unavailable=True)),
        "github:3": RepositoryResult({}, image=FileSnapshot(unavailable=True)),
    }
    requested = []

    def colors(urls):
        urls = list(urls)
        requested.extend(urls)
        return {url: None for url in urls}

    refresh(repos_data, repos_data.keys(), snapshots, daily=daily, colors=colors)
    expected_urls = ["https://example.org/beta.png", neutral_avatar_url] if daily else [neutral_avatar_url]
    assert requested == expected_urls
    assert repos_data["github:1"]["accentColor"] == "#dc3c28"
    assert repos_data["github:2"]["accentColor"] == (None if daily else "#518cfc")
    assert repos_data["github:3"]["accentColor"] is None


def test_avatar_color_download_failure_keeps_saved_color():
    repos_data = {
        "github:1": {"repo": "owner/a", "avatarUrl": "https://example.org/avatar.png", "accentColor": "#518cfc"},
        "github:2": {
            "repo": "owner/b",
            "imageHash": "unchanged-hash",
            "avatarUrl": "https://example.org/bundle.png",
            "accentColor": "#dc3c28",
        },
    }
    snapshots = {
        "github:1": RepositoryResult({}, image=FileSnapshot(unavailable=True)),
        "github:2": RepositoryResult({}, image=FileSnapshot(hash="unchanged-hash")),
    }
    colors = MagicMock(return_value={})
    errors, count = refresh(repos_data, repos_data.keys(), snapshots, daily=True, colors=colors)
    assert errors == [] and count == 0
    assert list(colors.call_args.args[0]) == ["https://example.org/avatar.png"]
    assert repos_data["github:1"]["accentColor"] == "#518cfc"
    assert repos_data["github:2"]["accentColor"] == "#dc3c28"


@pytest.mark.parametrize(
    "url,versioned",
    (
        ("https://avatars.githubusercontent.com/u/1?u=avatar-hash&v=4", True),
        ("https://avatars.githubusercontent.com/u/1?v=4", False),
        ("https://gitlab.com/uploads/-/system/user/avatar/1/avatar.png?v=123", True),
        ("https://gitlab.com/uploads/-/system/user/avatar/1/avatar.png", False),
        ("https://secure.gravatar.com/avatar/email-hash?s=128", False),
    ),
)
def test_daily_avatar_refresh_uses_url_version(url, versioned):
    repos_data = {"github:1": {"repo": "owner/repo", "avatarUrl": url, "accentColor": None}}
    snapshots = {"github:1": RepositoryResult({}, image=FileSnapshot(unavailable=True))}
    colors = MagicMock(return_value={url: None})
    refresh(repos_data, repos_data.keys(), snapshots, daily=True, colors=colors)
    if versioned:
        colors.assert_not_called()
    else:
        assert list(colors.call_args.args[0]) == [url]
    assert repos_data["github:1"]["accentColor"] is None
