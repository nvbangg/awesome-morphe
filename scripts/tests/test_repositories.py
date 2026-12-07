from unittest.mock import patch

import httpx2
import pytest

from common import repositories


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
