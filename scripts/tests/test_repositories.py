from unittest.mock import patch

import httpx2
import pytest

from common import repositories
from common.models import SOURCES, RepositoryRegistry, RepositorySource


def test_source_config_preserves_cache_and_last_case_variant_wins() -> None:
    saved = "https://github.com/owner/saved"
    cache: RepositorySource = {"id": "github:1", "etag": '"saved"', "branchHashes": {"main": "hash", "dev": None}}
    registry: RepositoryRegistry = {
        "repositories": {},
        "sources": {
            saved: {**cache, "disabled": True, "revancedStars": 99},
            "https://github.com/owner/old": {"id": "github:2", "disabled": True, "revancedStars": 20},
        },
        "excludedRepos": [],
    }
    custom = SOURCES.validate_python(
        {
            saved: {"disabled": True, "revancedStars": 5, "note": "Private"},
            saved.upper(): {"revancedStars": 8, "request": "Private"},
            "https://gitlab.com/owner/new": {"disabled": True},
        }
    )
    repositories.apply_source_config(registry, custom)
    assert registry["sources"] == {
        saved: {**cache, "revancedStars": 8},
        "https://github.com/owner/old": {"id": "github:2"},
        "https://gitlab.com/owner/new": {"disabled": True},
    }


def test_excluded_repositories_preserve_identity_and_can_be_restored() -> None:
    url = "https://github.com/owner/saved"
    cache: RepositorySource = {"id": "github:1", "branchHashes": {"main": "hash"}}
    registry: RepositoryRegistry = {"repositories": {}, "sources": {url: cache.copy()}, "excludedRepos": [url.upper()]}
    repositories.apply_source_config(registry, {url: {"disabled": False}})
    assert registry["sources"][url] == {**cache, "disabled": True}
    registry["excludedRepos"] = []
    repositories.apply_source_config(registry, {})
    assert registry["sources"][url] == cache


@pytest.mark.parametrize("unblock", ("remove", "override"))
@pytest.mark.parametrize("source", ("github", "gitlab", "codeberg"))
def test_owner_rule_disables_exact_owner_and_can_be_cleared(unblock, source) -> None:
    host = "codeberg.org" if source == "codeberg" else f"{source}.com"
    owner_url = f"https://{host}/OWNER/"
    owner_base = f"https://{host}/owner"
    custom = SOURCES.validate_python(
        {
            owner_url: {"disabled": True},
            f"{owner_base}/manual": {"disabled": False, "revancedStars": 5},
            f"https://{host}/other/disabled": {"disabled": True},
        }
    )
    cache: RepositorySource = {"id": f"{source}:1", "etag": '"saved"'}
    registry: RepositoryRegistry = {
        "repositories": {},
        "sources": {
            f"{owner_base}/saved": cache.copy(),
            f"https://{host}/owner-extra/repo": {},
            "https://gitlab.com/owner/subgroup/nested/repo": {},
            "https://gitlab.com/other/owner/repo": {},
        },
        "excludedRepos": [],
    }
    disabled_owners = repositories.apply_source_config(registry, custom)
    assert disabled_owners == {owner_base}
    assert registry["sources"][f"{owner_base}/saved"] == {**cache, "disabled": True}
    assert registry["sources"][f"{owner_base}/manual"] == {"disabled": True, "revancedStars": 5}
    assert registry["sources"][f"https://{host}/owner-extra/repo"] == {}
    assert registry["sources"]["https://gitlab.com/other/owner/repo"] == {}
    assert registry["sources"]["https://gitlab.com/owner/subgroup/nested/repo"] == (
        {"disabled": True} if source == "gitlab" else {}
    )
    if unblock == "remove":
        custom.pop(owner_url)
    else:
        custom[owner_base] = {}
    assert repositories.apply_source_config(registry, custom) == set()
    assert registry["sources"][f"{owner_base}/saved"] == cache
    assert registry["sources"][f"{owner_base}/manual"] == {"revancedStars": 5}
    assert registry["sources"]["https://gitlab.com/owner/subgroup/nested/repo"] == {}
    assert registry["sources"][f"https://{host}/other/disabled"]["disabled"] is True


def test_cache_filename_keeps_url_components_inside_one_file() -> None:
    stem = repositories.bundle_file_stem("gitlab", "group/../repo\\outside~name", "main")
    assert "/" not in stem and "\\" not in stem
    assert repositories.bundle_file_stem("gitlab", "group/repo~name", "main") != repositories.bundle_file_stem(
        "gitlab", "group/repo/name", "main"
    )


class TestRepositoryMetadata:
    @pytest.fixture(autouse=True)
    def prepare(self, http_error) -> None:
        self.http_error = http_error

    @pytest.mark.parametrize(
        "source,code",
        (("github", 404), ("gitlab", 451), ("github", 503), ("codeberg", 404), ("codeberg", 451), ("codeberg", 503)),
    )
    def test_repository_errors_distinguish_unavailable_from_temporary_failure(self, source, code) -> None:
        error = self.http_error("https://example.com", code)
        repo_url = repositories.build_repo_url(source, "owner/alpha")
        assert repo_url is not None
        with patch.object(repositories, "request", side_effect=error):
            details = repositories.fetch_repo_details(repo_url)
        assert details["error"] == str(error)
        assert details.get("is_404", False) == (code == 404)
        assert details.get("is_451", False) == (code == 451)

    @pytest.mark.parametrize(
        "error",
        (httpx2.ConnectError("DNS lookup failed"), ValueError("Invalid JSON")),
    )
    def test_request_failure_does_not_mark_repository_unavailable(self, error) -> None:
        with patch.object(repositories, "request", side_effect=error):
            assert repositories.fetch_repo_details("https://github.com/owner/alpha") == {"error": str(error)}

    @pytest.mark.parametrize(
        "archived,project_avatar",
        ((False, None), (True, "https://gitlab.com/project.png")),
    )
    def test_gitlab_metadata_preserves_identity_and_resolves_avatar(self, archived, project_avatar) -> None:
        with patch.object(
            repositories,
            "request",
            return_value=httpx2.Response(
                200,
                json={
                    "id": 123,
                    "path_with_namespace": "group/owner/new",
                    "star_count": 5,
                    "description": "Example bundle",
                    "archived": archived,
                    "avatar_url": project_avatar,
                    "namespace": {"avatar_url": "/uploads/group.png"},
                },
            ),
        ) as request:
            details = repositories.fetch_repo_details("https://gitlab.com/group/owner/old")
        request.assert_called_once_with("https://gitlab.com/api/v4/projects/group%2Fowner%2Fold")
        assert details == {
            "id": "gitlab:123",
            "full_name": "group/owner/new",
            "stars": 5,
            "description": "Example bundle",
            "avatar_url": project_avatar or "https://gitlab.com/uploads/group.png",
            "is_archived": archived,
        }

    @pytest.mark.parametrize(
        "response",
        (
            {"path_with_namespace": "owner/alpha"},
            {"archived": False},
        ),
    )
    def test_gitlab_incomplete_metadata_is_rejected(self, response) -> None:
        with patch.object(repositories, "request", return_value=httpx2.Response(200, json=response)):
            assert repositories.fetch_repo_details("https://gitlab.com/owner/alpha") == {
                "error": "Invalid repository data"
            }


@pytest.mark.parametrize(
    "namespace,host,avatar",
    (("codeberg", "codeberg.org", ""), ("gitea.com", "gitea.com", "https://example.org/project.png")),
)
def test_gitea_metadata_preserves_identity_and_uses_public_api(avatar, namespace, host) -> None:
    with patch.object(
        repositories,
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
        details = repositories.fetch_repo_details(f"https://{host}/owner/old")
    request.assert_called_once_with(f"https://{host}/api/v1/repos/owner/old")
    assert details == {
        "id": f"{namespace}:123",
        "full_name": "owner/new",
        "stars": 5,
        "description": "Bundle",
        "is_archived": True,
        "avatar_url": avatar or "https://codeberg.org/owner.png",
    }


@pytest.mark.parametrize(
    "source,branch,target",
    (
        ("github", "main", "https://morphe.software/add-source?github=owner/patches"),
        ("gitlab", "dev", "https://morphe.software/add-source?gitlab=owner/patches/-/tree/dev"),
        ("codeberg", "dev", "https://morphe.software/add-source?codeberg=owner/patches/src/branch/dev"),
        ("gitea.com", "dev", "https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev"),
    ),
)
def test_source_links_use_morphe_only_for_configured_platforms(source, branch, target):
    links = repositories.build_source_links(source, "owner/patches", branch)
    assert links["deepLink"] == target
    assert links["repoUrl"] == repositories.build_repo_url(source, "owner/patches")
    if source == "gitea.com":
        assert "source" not in links and "repo" not in links
        assert repositories.parse_repo_url(target) == (source, "owner/patches")
    else:
        assert links["source"] == source
        assert links["repo"] == "owner/patches"
