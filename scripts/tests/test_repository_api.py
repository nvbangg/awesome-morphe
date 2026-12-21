import re
from unittest.mock import patch

import httpx2
import pytest

from common import repository_api as api

MANIFEST = '{"version":"1.0","download_url":"https://example.org/bundle.mpp"}'


def github_repo(name="owner/alpha", identifier=1):
    entry = {
        "type": "blob",
        "object": {"oid": "manifest-oid", "text": MANIFEST, "isTruncated": False, "byteSize": len(MANIFEST)},
    }
    ref = {"target": {"manifest": entry, "image": {"oid": "image-oid", "type": "blob"}}}
    return {
        "fullDatabaseId": str(identifier),
        "nameWithOwner": name,
        "isArchived": False,
        "isDisabled": False,
        "description": None,
        "stargazerCount": 7,
        "owner": {"avatarUrl": "https://example.org/avatar.png"},
        "parent": None,
        "fundingLinks": [],
        "main": ref,
        "dev": None,
    }


def gitlab_repo(name="owner/alpha", identifier=1):
    manifest = {
        "nodes": [
            {"oid": "manifest-oid", "rawTextBlob": MANIFEST, "size": str(len(MANIFEST)), "storedExternally": None}
        ]
    }
    return {
        "id": f"gid://gitlab/Project/{identifier}",
        "fullPath": name,
        "archived": False,
        "description": None,
        "starCount": 8,
        "avatarUrl": None,
        "namespace": None,
        "forkedFrom": None,
        "repository": {
            "main": manifest,
            "dev": {"nodes": []},
            "image": {"nodes": [{"oid": "image-oid"}]},
        },
    }


def github_response(query):
    return {
        f"r{index}": github_repo(f"{owner}/{name}", int(index) + 1)
        for index, owner, name in re.findall(r'r(\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\)', query)
    }


@pytest.mark.parametrize("sync", (False, True))
def test_github_batches_use_only_requested_fields(sync):
    size = api.GITHUB_SYNC_BATCH_SIZE if sync else api.METADATA_BATCH_SIZE
    urls = [f"https://github.com/owner/repo-{index}" for index in range(size + 1)]

    def respond(_url, **kwargs):
        query = kwargs["json"]["query"]
        assert len(re.findall(r"r\d+: repository", query)) <= size
        assert ("patches-bundle.json" in query) is sync
        return httpx2.Response(200, json={"data": github_response(query)})

    with patch.object(api, "request", side_effect=respond) as request:
        results = api.fetch_repositories(urls, sync=sync)
    assert len(results) == len(urls)
    assert request.call_count == 2
    assert all(not result.details.get("error") for result in results.values())
    if sync:
        assert all(result.manifests["main"].content == MANIFEST.encode() for result in results.values())


def test_gitlab_bulk_paths_users_defaults_and_nullable_fields():
    urls = [f"https://gitlab.com/user-{index // 2}/repo-{index}" for index in range(100)]

    def respond(url, **kwargs):
        assert url == api.GITLAB_GRAPHQL_URL
        variables = kwargs["json"]["variables"]
        assert len(variables["paths0"]) == len(variables["paths1"]) == 50
        assert len(variables["owners"]) == len(set(variables["owners"])) == 50
        data = {
            f"g{group}": {
                "nodes": [
                    gitlab_repo(name, index + group * 50 + 1) for index, name in enumerate(variables[f"paths{group}"])
                ]
            }
            for group in range(2)
        }
        data["owners"] = {"nodes": [{"username": owner, "avatarUrl": "/avatar.png"} for owner in variables["owners"]]}
        return httpx2.Response(200, json={"data": data})

    with patch.object(api, "request", side_effect=respond) as request:
        results = api.fetch_repositories(urls, sync=True)
    request.assert_called_once()
    assert len(results) == 100
    for result in results.values():
        assert not result.details.get("error")
        assert result.details["avatar_url"] == "https://gitlab.com/avatar.png"
        assert result.details["description"] is None
        assert result.details["forked_from"] is None
        assert result.manifests["main"].content == MANIFEST.encode()
        assert result.manifests["dev"].unavailable
        assert result.image is not None and result.image.hash == "image-oid"


def test_github_errors_are_scoped_to_repo_or_file_and_do_not_retry():
    healthy = github_repo()
    healthy["main"]["target"]["image"] = None
    payload = {
        "data": {"r0": healthy, "r1": None, "r2": None},
        "errors": [
            {"type": "NOT_FOUND", "path": ["r0", "main", "target", "image"], "message": "Missing image"},
            {"type": "NOT_FOUND", "path": ["r1"], "message": "Missing repo"},
            {"type": "FORBIDDEN", "path": ["r2"], "message": "Missing permission"},
        ],
    }
    urls = [f"https://github.com/owner/{name}" for name in ("alpha", "missing", "restricted")]
    with patch.object(api, "request", return_value=httpx2.Response(200, json=payload)) as request:
        results = api.fetch_repositories(urls, sync=True)
    request.assert_called_once()
    image = results[urls[0]].image
    assert image is not None and image.unavailable and image.error is None
    assert results[urls[0]].manifests["main"].content == MANIFEST.encode()
    assert not results[urls[0]].details.get("error")
    assert results[urls[1]].details["is_404"]
    assert not results[urls[2]].details["is_404"]


@pytest.mark.parametrize("kind", ("null", "missing-stars", "truncated", "binary"))
def test_incomplete_results_do_not_become_not_found(kind):
    raw = github_repo()
    if kind == "null":
        raw = None
    elif kind == "missing-stars":
        del raw["stargazerCount"]
    else:
        blob = raw["main"]["target"]["manifest"]["object"]
        blob.update({"truncated": {"isTruncated": True}, "binary": {"text": None}}[kind])
    with patch.object(api, "request", return_value=httpx2.Response(200, json={"data": {"r0": raw}})):
        result = api.fetch_repositories(["https://github.com/owner/alpha"], sync=True)["https://github.com/owner/alpha"]
    if kind in ("null", "missing-stars"):
        assert result.details.get("error")
        assert not result.details.get("is_404")
    else:
        assert result.manifests["main"].error
        assert result.manifests["main"].unavailable is (kind == "binary")


@pytest.mark.parametrize("source", ("github", "gitlab"))
@pytest.mark.parametrize("invalid", ("metadata", "manifest"))
def test_schema_errors_are_isolated_to_each_repository_or_file(source, invalid):
    if source == "github":
        broken, healthy = github_repo(), github_repo("owner/beta", 2)
        if invalid == "metadata":
            broken["stargazerCount"] = "7"
        else:
            broken["main"]["target"]["manifest"]["object"]["byteSize"] = True
        data = {"r0": broken, "r1": healthy}
    else:
        broken, healthy = gitlab_repo(), gitlab_repo("owner/beta", 2)
        if invalid == "metadata":
            broken["starCount"] = "8"
        else:
            broken["repository"]["main"]["nodes"][0]["size"] = True
        data = {"g0": {"nodes": [broken, healthy]}, "owners": {"nodes": []}}
    urls = [f"https://{source}.com/owner/{name}" for name in ("alpha", "beta")]
    with patch.object(api, "request", return_value=httpx2.Response(200, json={"data": data})):
        results = api.fetch_repositories(urls, sync=True)
    failed, successful = (results[url] for url in urls)
    assert bool(failed.details.get("error")) is (invalid == "metadata")
    assert failed.details["id"] == f"{source}:1"
    assert bool(failed.manifests["main"].error) is (invalid == "manifest")
    assert not failed.manifests["main"].unavailable
    if invalid == "metadata":
        assert failed.manifests["main"].content == MANIFEST.encode()
    assert failed.image is not None and failed.image.hash == "image-oid"
    assert not successful.details.get("error")
    assert successful.manifests["main"].content == MANIFEST.encode()


def test_gitlab_unidentifiable_node_keeps_successful_results_without_marking_missing_repo_unavailable():
    broken = gitlab_repo("owner/beta", 2)
    broken["fullPath"] = None
    data = {"g0": {"nodes": [gitlab_repo(), broken]}}
    urls = ["https://gitlab.com/owner/alpha", "https://gitlab.com/owner/beta"]
    with patch.object(api, "request", return_value=httpx2.Response(200, json={"data": data})):
        results = api.fetch_repositories(urls)
    assert not results[urls[0]].details.get("error")
    assert results[urls[1]].details.get("error") and not results[urls[1]].details.get("is_404")


@pytest.mark.parametrize("source", ("github", "gitlab"))
def test_audit_validation_only_requires_identity_fields(source):
    raw = (
        {"fullDatabaseId": "1", "nameWithOwner": "owner/alpha", "isArchived": False, "isDisabled": False}
        if source == "github"
        else {"id": "gid://gitlab/Project/1", "fullPath": "owner/alpha", "archived": False}
    )
    data = {"r0": raw} if source == "github" else {"g0": {"nodes": [raw]}}
    url = f"https://{source}.com/owner/alpha"
    with patch.object(api, "request", return_value=httpx2.Response(200, json={"data": data})):
        result = api.fetch_repositories([url])[url]
    assert result.details == {"id": f"{source}:1", "full_name": "owner/alpha", "is_archived": False}
    assert result.manifests == {} and result.image is None


@pytest.mark.parametrize("failure", (httpx2.ConnectError("offline"), 503))
def test_transport_failure_retries_once_without_marking_repo_unavailable(failure, http_error):
    error = http_error(api.GITHUB_GRAPHQL_URL, failure) if isinstance(failure, int) else failure
    with (
        patch.object(api, "request", side_effect=error) as request,
        patch.object(api.time, "sleep") as mock_sleep,
    ):
        result = api.fetch_repositories(["https://github.com/owner/alpha"], sync=True)
    assert request.call_count == api.GRAPHQL_MAX_ATTEMPTS
    mock_sleep.assert_called_once_with(api.GRAPHQL_RETRY_DELAY_SECONDS)
    assert request.call_args.args[0] == api.GITHUB_GRAPHQL_URL
    assert result["https://github.com/owner/alpha"].details.get("error")
    assert not result["https://github.com/owner/alpha"].details.get("is_404")


def test_graphql_request_error_does_not_retry_or_mark_repo_unavailable():
    with patch.object(
        api, "request", return_value=httpx2.Response(200, json={"errors": [{"message": "Invalid token"}]})
    ) as request:
        result = api.fetch_repositories(["https://github.com/owner/alpha"])
    request.assert_called_once()
    details = result["https://github.com/owner/alpha"].details
    assert details.get("error") and not details.get("is_404")


def test_gitlab_avatar_failure_only_affects_projects_needing_that_fallback():
    direct = gitlab_repo("owner/direct")
    direct["avatarUrl"] = "/direct.png"
    fallback = gitlab_repo("owner/fallback", 2)
    payload = {
        "data": {"g0": {"nodes": [direct, fallback]}, "owners": None},
        "errors": [{"path": ["owners"], "message": "Avatar lookup failed"}],
    }
    urls = ["https://gitlab.com/owner/direct", "https://gitlab.com/owner/fallback"]
    with patch.object(api, "request", return_value=httpx2.Response(200, json=payload)) as request:
        results = api.fetch_repositories(urls, sync=True)
    request.assert_called_once()
    assert results[urls[0]].details["avatar_url"] == "https://gitlab.com/direct.png"
    assert not results[urls[0]].details.get("error")
    assert results[urls[1]].details.get("error")
    assert results[urls[1]].manifests["main"].content == MANIFEST.encode()


@pytest.mark.parametrize(
    "links,expected",
    (
        ([], None),
        ([{"platform": "GITHUB", "url": "https://github.com/owner"}], "https://github.com/sponsors/owner"),
    ),
)
def test_funding_is_normalized_in_the_metadata_request(links, expected):
    raw = github_repo()
    raw["fundingLinks"] = links
    with patch.object(api, "request", return_value=httpx2.Response(200, json={"data": {"r0": raw}})) as request:
        result = api.fetch_repositories(["https://github.com/owner/alpha"], sync=True)
    request.assert_called_once()
    assert result["https://github.com/owner/alpha"].details["donate"] == expected


@pytest.mark.parametrize("code", (404, 451, 503))
def test_repository_errors_distinguish_unavailable_from_temporary_failure(code, http_error) -> None:
    error = http_error("https://example.com", code)
    with patch.object(api, "request", side_effect=error):
        details = api.fetch_repository("https://codeberg.org/owner/alpha")
    assert details.get("error")
    assert details.get("is_404", False) == (code == 404)
    assert details.get("is_451", False) == (code == 451)


@pytest.mark.parametrize(
    "response",
    (
        httpx2.ConnectError("DNS lookup failed"),
        httpx2.Response(200, content=b"{broken"),
        httpx2.Response(200, json={"path_with_namespace": "owner/alpha"}),
    ),
)
def test_invalid_or_failed_metadata_returns_error_without_unavailable_flags(response) -> None:
    patch_kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
    with patch.object(api, "request", **patch_kwargs):
        details = api.fetch_repository("https://codeberg.org/owner/alpha")
    assert details.get("error")
    assert "id" not in details
    assert not details.get("is_404") and not details.get("is_451")


@pytest.mark.parametrize(
    "namespace,host,avatar",
    (
        ("codeberg", "codeberg.org", ""),
        ("gitea", "gitea.com", "https://example.org/project.png"),
        ("gitdab", "gitdab.com", ""),
    ),
)
def test_gitea_metadata_preserves_identity_and_uses_public_api(avatar, namespace, host) -> None:
    with patch.object(
        api,
        "request",
        return_value=httpx2.Response(
            200,
            json={
                "id": 123,
                "full_name": "owner/new",
                "stars_count": 5,
                "description": "Bundle",
                "archived": True,
                "avatar_url": avatar,
                "owner": {"avatar_url": "https://codeberg.org/owner.png"},
            },
        ),
    ) as request:
        details = api.fetch_repository(f"https://{host}/owner/old")
    request.assert_called_once_with(f"https://{host}/api/v1/repos/owner/old", current_hash=None)
    assert details == {
        "id": f"{namespace}:123",
        "full_name": "owner/new",
        "stars": 5,
        "description": "Bundle",
        "is_archived": True,
        "avatar_url": avatar or "https://codeberg.org/owner.png",
    }


@pytest.mark.parametrize(
    "source,repo,api_url,payload,avatar",
    (
        (
            "github",
            "owner/old",
            "https://api.github.com/repos/owner/old",
            {
                "full_name": "owner/new",
                "stargazers_count": 5,
                "owner": {"avatar_url": "https://example.org/owner.png"},
                "parent": {"full_name": "upstream/original"},
            },
            "https://example.org/owner.png",
        ),
        (
            "gitlab",
            "owner/subgroup/old",
            "https://gitlab.com/api/v4/projects/owner%2Fsubgroup%2Fold",
            {
                "path_with_namespace": "owner/new",
                "star_count": 5,
                "avatar_url": None,
                "namespace": {"avatar_url": "/uploads/owner.png"},
                "forked_from_project": {"path_with_namespace": "upstream/original"},
            },
            "https://gitlab.com/uploads/owner.png",
        ),
    ),
)
def test_rest_metadata_normalizes_github_and_gitlab(source, repo, api_url, payload, avatar):
    with patch.object(
        api,
        "request",
        return_value=httpx2.Response(
            200,
            json={"id": 123, "description": "Bundle", "archived": True, **payload},
        ),
    ) as request:
        details = api.fetch_repository(f"https://{source}.com/{repo}")
    request.assert_called_once_with(api_url, current_hash=None)
    assert details == {
        "id": f"{source}:123",
        "full_name": "owner/new",
        "stars": 5,
        "description": "Bundle",
        "avatar_url": avatar,
        "is_archived": True,
        "forked_from": "upstream/original",
    }


def test_rest_etag_preserves_validator_and_handles_empty_304(block_network):
    previous_etag = 'W/"previous"'
    current_etag = 'W/"current"'
    next_etag = '"next"'
    block_network.side_effect = [
        httpx2.Response(200, json={"id": 123, "full_name": "owner/new"}, headers={"ETag": current_etag}),
        httpx2.Response(304),
        httpx2.Response(304, headers={"ETag": next_etag}),
    ]
    url = "https://github.com/owner/old"
    details = api.fetch_repository(url, previous_etag)
    assert details["id"] == "github:123" and details["full_name"] == "owner/new"
    assert details["etag"] == current_etag
    assert api.fetch_repository(url, details["etag"]) == {"not_modified": True, "etag": current_etag}
    assert api.fetch_repository(url, details["etag"]) == {"not_modified": True, "etag": next_etag}
    assert [call.args[0].headers["If-None-Match"] for call in block_network.call_args_list] == [
        previous_etag,
        current_etag,
        current_etag,
    ]


@pytest.mark.parametrize("status_code", (502, 503, 504))
def test_graphql_retries_once_on_transient_gateway_errors(status_code):
    url = "https://github.com/owner/alpha"
    gateway_error = httpx2.HTTPStatusError(
        f"HTTP Error {status_code}",
        request=httpx2.Request("POST", api.GITHUB_GRAPHQL_URL),
        response=httpx2.Response(status_code),
    )
    with (
        patch.object(
            api,
            "request",
            side_effect=[gateway_error, httpx2.Response(200, json={"data": {"r0": github_repo()}})],
        ) as mock_request,
        patch.object(api.time, "sleep") as mock_sleep,
    ):
        results = api.fetch_repositories([url], sync=True)
    assert mock_request.call_count == 2
    mock_sleep.assert_called_once_with(api.GRAPHQL_RETRY_DELAY_SECONDS)
    assert results[url].details["id"] == "github:1"


def test_graphql_does_not_retry_client_errors():
    url = "https://github.com/owner/alpha"
    forbidden_error = httpx2.HTTPStatusError(
        "HTTP Error 403",
        request=httpx2.Request("POST", api.GITHUB_GRAPHQL_URL),
        response=httpx2.Response(403),
    )
    with (
        patch.object(api, "request", side_effect=forbidden_error) as mock_request,
        patch.object(api.time, "sleep") as mock_sleep,
    ):
        results = api.fetch_repositories([url], sync=True)
    mock_request.assert_called_once()
    mock_sleep.assert_not_called()
    assert "403" in results[url].details["error"]
