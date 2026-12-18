from unittest.mock import patch

import httpx2
import pytest

from common import http, repositories
from common.models import SOURCES, RepositorySource


def test_custom_config_merges_in_memory_without_mutating_sources() -> None:
    saved = "https://github.com/owner/saved"
    manual_disabled = "https://github.com/owner/noise"
    cache: RepositorySource = {"id": "github:1"}
    sources: dict[str, RepositorySource] = {
        saved: cache.copy(),
        manual_disabled: {"id": "github:2", "disabled": True},
    }
    custom = SOURCES.validate_python(
        {
            saved: {"disabled": True, "revancedStars": 5, "note": "Private"},
            saved.upper(): {"revancedStars": 8, "request": "Private"},
            "https://gitlab.com/owner/new": {"disabled": True},
        }
    )
    repositories.sync_custom_sources(sources, custom)
    assert sources == {
        saved: cache,
        manual_disabled: {"id": "github:2", "disabled": True},
        "https://gitlab.com/owner/new": {},
    }
    disabled_urls, disabled_owners, disabled_ids = repositories.get_disabled_rules(sources, custom)
    assert disabled_urls == {manual_disabled, "https://gitlab.com/owner/new"}
    assert disabled_owners == set()
    assert disabled_ids == {"github:2"}
    assert not repositories.is_source_disabled(saved, sources[saved], disabled_urls, disabled_owners, disabled_ids)
    assert repositories.get_revanced_stars_by_id(sources, custom) == {"github:1": 8}


def test_source_disabled_identity_disables_all_aliases_and_can_be_restored() -> None:
    url = "https://github.com/owner/saved"
    alias_url = "https://github.com/owner/old-name"
    cache: RepositorySource = {"id": "github:1"}
    sources: dict[str, RepositorySource] = {
        url: cache.copy(),
        alias_url: {"id": "github:1", "disabled": True},
    }
    disabled_urls, disabled_owners, disabled_ids = repositories.get_disabled_rules(sources, {url: {"disabled": False}})
    assert disabled_ids == {"github:1"}
    assert repositories.is_source_disabled(url, sources[url], disabled_urls, disabled_owners, disabled_ids)
    del sources[alias_url]["disabled"]
    disabled_urls, disabled_owners, disabled_ids = repositories.get_disabled_rules(sources, {})
    assert disabled_ids == set()
    assert not repositories.is_source_disabled(url, sources[url], disabled_urls, disabled_owners, disabled_ids)


@pytest.mark.parametrize("unblock", ("remove", "override"))
def test_owner_rule_disables_exact_owner_and_can_be_cleared(unblock) -> None:
    owner_url = "https://gitlab.com/OWNER/"
    owner_base = "https://gitlab.com/owner"
    custom = SOURCES.validate_python(
        {
            owner_url: {"disabled": True},
            f"{owner_base}/manual": {"disabled": False, "revancedStars": 5},
            "https://gitlab.com/other/disabled": {"disabled": True},
        }
    )
    cache: RepositorySource = {"id": "gitlab:1"}
    sources: dict[str, RepositorySource] = {
        f"{owner_base}/saved": cache.copy(),
        "https://gitlab.com/owner-extra/repo": {},
        "https://gitlab.com/owner/subgroup/nested/repo": {},
        "https://gitlab.com/other/owner/repo": {},
        "https://gitlab.com/noise/repo": {"disabled": True},
    }
    repositories.sync_custom_sources(sources, custom)
    disabled_urls, disabled_owners, disabled_ids = repositories.get_disabled_rules(sources, custom)
    assert disabled_owners == {owner_base}
    assert disabled_ids == {"gitlab:1"}
    assert repositories.is_source_disabled(
        f"{owner_base}/saved", sources[f"{owner_base}/saved"], disabled_urls, disabled_owners, disabled_ids
    )
    assert repositories.is_source_disabled(
        f"{owner_base}/manual", sources[f"{owner_base}/manual"], disabled_urls, disabled_owners, disabled_ids
    )
    assert not repositories.is_source_disabled(
        "https://gitlab.com/owner-extra/repo",
        sources["https://gitlab.com/owner-extra/repo"],
        disabled_urls,
        disabled_owners,
        disabled_ids,
    )
    assert not repositories.is_source_disabled(
        "https://gitlab.com/other/owner/repo",
        sources["https://gitlab.com/other/owner/repo"],
        disabled_urls,
        disabled_owners,
        disabled_ids,
    )
    assert repositories.is_source_disabled(
        "https://gitlab.com/owner/subgroup/nested/repo",
        sources["https://gitlab.com/owner/subgroup/nested/repo"],
        disabled_urls,
        disabled_owners,
        disabled_ids,
    )
    assert sources[f"{owner_base}/saved"] == cache
    assert sources[f"{owner_base}/manual"] == {}
    if unblock == "remove":
        custom.pop(owner_url)
    else:
        custom[owner_base] = {}
    disabled_urls, disabled_owners, disabled_ids = repositories.get_disabled_rules(sources, custom)
    assert disabled_owners == set()
    assert disabled_ids == set()
    assert not repositories.is_source_disabled(
        f"{owner_base}/saved", sources[f"{owner_base}/saved"], disabled_urls, disabled_owners, disabled_ids
    )
    assert not repositories.is_source_disabled(
        f"{owner_base}/manual", sources[f"{owner_base}/manual"], disabled_urls, disabled_owners, disabled_ids
    )
    assert not repositories.is_source_disabled(
        "https://gitlab.com/owner/subgroup/nested/repo",
        sources["https://gitlab.com/owner/subgroup/nested/repo"],
        disabled_urls,
        disabled_owners,
        disabled_ids,
    )
    assert repositories.is_source_disabled(
        "https://gitlab.com/other/disabled",
        sources["https://gitlab.com/other/disabled"],
        disabled_urls,
        disabled_owners,
        disabled_ids,
    )
    assert repositories.is_source_disabled(
        "https://gitlab.com/noise/repo",
        sources["https://gitlab.com/noise/repo"],
        disabled_urls,
        disabled_owners,
        disabled_ids,
    )


def test_cache_filename_keeps_url_components_inside_one_file() -> None:
    stem = repositories.bundle_file_stem("gitlab", "group/../repo\\outside~name", "main")
    assert "/" not in stem and "\\" not in stem
    assert repositories.bundle_file_stem("gitlab", "group/repo~name", "main") != repositories.bundle_file_stem(
        "gitlab", "group/repo/name", "main"
    )


@pytest.mark.parametrize("code", (404, 451, 503))
def test_repository_errors_distinguish_unavailable_from_temporary_failure(code, http_error) -> None:
    error = http_error("https://example.com", code)
    with patch.object(http, "request", side_effect=error):
        details = http.fetch_repo_details("https://github.com/owner/alpha")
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
    with patch.object(http, "request", **patch_kwargs):
        details = http.fetch_repo_details("https://gitlab.com/owner/alpha")
    assert details.get("error")
    assert "id" not in details
    assert not details.get("is_404") and not details.get("is_451")


@pytest.mark.parametrize("archived,project_avatar", ((False, None), (True, "https://gitlab.com/project.png")))
def test_gitlab_metadata_preserves_identity_and_resolves_avatar(archived, project_avatar) -> None:
    with patch.object(
        http,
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
    ):
        details = http.fetch_repo_details("https://gitlab.com/group/owner/old")
    assert details == {
        "id": "gitlab:123",
        "full_name": "group/owner/new",
        "stars": 5,
        "description": "Example bundle",
        "avatar_url": project_avatar or "https://gitlab.com/uploads/group.png",
        "is_archived": archived,
    }


@pytest.mark.parametrize(
    "namespace,host,avatar",
    (("codeberg", "codeberg.org", ""), ("gitea", "gitea.com", "https://example.org/project.png")),
)
def test_gitea_metadata_preserves_identity_and_uses_public_api(avatar, namespace, host) -> None:
    with patch.object(
        http,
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
    ):
        details = http.fetch_repo_details(f"https://{host}/owner/old")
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
        ("github", "rvx-latest", "https://morphe.software/add-source?github=owner/patches/tree/rvx-latest"),
        ("github", "fix/v1", "https://morphe.software/add-source?github=owner/patches/tree/fix/v1"),
        ("gitlab", "dev", "https://morphe.software/add-source?gitlab=owner/patches/-/tree/dev"),
        ("gitlab", "fix/v1", "https://morphe.software/add-source?gitlab=owner/patches/-/tree/fix/v1"),
        ("codeberg", "dev", "https://morphe.software/add-source?codeberg=owner/patches/src/branch/dev"),
        ("codeberg", "fix/v1", "https://morphe.software/add-source?codeberg=owner/patches/src/branch/fix/v1"),
        ("gitea", "dev", "https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev"),
        ("gitea", "fix/v1", "https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=fix%2Fv1"),
        ("gitdab", "dev", "https://gitdab.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev"),
        ("gitdab", "fix/v1", "https://gitdab.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=fix%2Fv1"),
    ),
)
def test_source_links_use_morphe_only_for_configured_platforms(source, branch, target):
    links = repositories.build_source_links(source, "owner/patches", branch)
    assert links["deepLink"] == target
    assert links["repoUrl"] == repositories.build_repo_url(source, "owner/patches")
    if source in ("gitea", "gitdab"):
        assert "source" not in links and "repo" not in links
        assert repositories.parse_repo_url(target) == (source, "owner/patches")
    else:
        assert links["source"] == source
        assert links["repo"] == "owner/patches"
