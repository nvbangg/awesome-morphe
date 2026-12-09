from copy import deepcopy
from unittest.mock import patch

import httpx2
import pytest

from common import repositories
from common.models import (
    REPOSITORY_REGISTRY,
    SOURCES,
    RepositoryRegistry,
    RepositorySource,
    SourceConfig,
    SourceObservations,
)

TODAY = "2026-12-09"
EARLIER = "2020-01-01"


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
    cache: RepositorySource = {"id": "gitlab:1", "etag": '"saved"'}
    registry: RepositoryRegistry = {
        "repositories": {},
        "sources": {
            f"{owner_base}/saved": cache.copy(),
            "https://gitlab.com/owner-extra/repo": {},
            "https://gitlab.com/owner/subgroup/nested/repo": {},
            "https://gitlab.com/other/owner/repo": {},
        },
        "excludedRepos": [],
    }
    disabled_owners = repositories.apply_source_config(registry, custom)
    assert disabled_owners == {owner_base}
    assert registry["sources"][f"{owner_base}/saved"] == {**cache, "disabled": True}
    assert registry["sources"][f"{owner_base}/manual"] == {"disabled": True, "revancedStars": 5}
    assert registry["sources"]["https://gitlab.com/owner-extra/repo"] == {}
    assert registry["sources"]["https://gitlab.com/other/owner/repo"] == {}
    assert registry["sources"]["https://gitlab.com/owner/subgroup/nested/repo"] == {"disabled": True}
    if unblock == "remove":
        custom.pop(owner_url)
    else:
        custom[owner_base] = {}
    assert repositories.apply_source_config(registry, custom) == set()
    assert registry["sources"][f"{owner_base}/saved"] == cache
    assert registry["sources"][f"{owner_base}/manual"] == {"revancedStars": 5}
    assert registry["sources"]["https://gitlab.com/owner/subgroup/nested/repo"] == {}
    assert registry["sources"]["https://gitlab.com/other/disabled"]["disabled"] is True


def test_cache_filename_keeps_url_components_inside_one_file() -> None:
    stem = repositories.bundle_file_stem("gitlab", "group/../repo\\outside~name", "main")
    assert "/" not in stem and "\\" not in stem
    assert repositories.bundle_file_stem("gitlab", "group/repo~name", "main") != repositories.bundle_file_stem(
        "gitlab", "group/repo/name", "main"
    )


@pytest.mark.parametrize("code", (404, 451, 503))
def test_repository_errors_distinguish_unavailable_from_temporary_failure(code, http_error) -> None:
    error = http_error("https://example.com", code)
    with patch.object(repositories, "request", side_effect=error):
        details = repositories.fetch_repo_details("https://github.com/owner/alpha")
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
    with patch.object(repositories, "request", **patch_kwargs):
        details = repositories.fetch_repo_details("https://gitlab.com/owner/alpha")
    assert details.get("error")
    assert "id" not in details
    assert not details.get("is_404") and not details.get("is_451")


@pytest.mark.parametrize("archived,project_avatar", ((False, None), (True, "https://gitlab.com/project.png")))
def test_gitlab_metadata_preserves_identity_and_resolves_avatar(archived, project_avatar) -> None:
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
    ):
        details = repositories.fetch_repo_details("https://gitlab.com/group/owner/old")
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
    ):
        details = repositories.fetch_repo_details(f"https://{host}/owner/old")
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
        ("gitea", "dev", "https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev"),
    ),
)
def test_source_links_use_morphe_only_for_configured_platforms(source, branch, target):
    links = repositories.build_source_links(source, "owner/patches", branch)
    assert links["deepLink"] == target
    assert links["repoUrl"] == repositories.build_repo_url(source, "owner/patches")
    if source == "gitea":
        assert "source" not in links and "repo" not in links
        assert repositories.parse_repo_url(target) == (source, "owner/patches")
    else:
        assert links["source"] == source
        assert links["repo"] == "owner/patches"


def test_unused_sources_keep_first_date_and_recover_without_ever_expiring() -> None:
    prefix = "https://github.com/owner/"
    registry: RepositoryRegistry = {
        "repositories": {
            "github:1": {"repo": "owner/published"},
            "github:2": {"repo": "owner/old-unused"},
        },
        "sources": {
            prefix + "missing": {"branchHashes": {"main": None, "dev": None}},
            prefix + "old-unused": {"id": "github:2", "unusedSince": EARLIER},
            prefix + "found": {"unusedSince": EARLIER},
            prefix + "custom": {"unusedSince": EARLIER},
            prefix + "ready": {"unusedSince": EARLIER, "branchHashes": {"main": "hash"}},
            prefix + "published": {"id": "github:1", "unusedSince": EARLIER},
        },
        "excludedRepos": [],
    }
    observations = SourceObservations({prefix + "found"}, set(), set())
    custom: dict[str, SourceConfig] = {prefix + "custom": {}}
    bundles = [{"id": "github:1", "repoUrl": prefix + "published"}]
    changes = repositories.maintain_sources(registry, custom, observations, bundles, TODAY)
    assert registry["sources"][prefix + "missing"]["unusedSince"] == TODAY
    assert registry["sources"][prefix + "old-unused"]["unusedSince"] == EARLIER
    assert len(registry["sources"]) == 6
    assert set(changes["cleared_unused"]) == {prefix + name for name in ("found", "custom", "ready", "published")}
    before = deepcopy(registry)
    repositories.maintain_sources(registry, custom, observations, bundles, "2030-12-09")
    assert registry == before
    REPOSITORY_REGISTRY.validate_python(registry)


def test_alias_cleanup_preserves_branch_data_and_all_references() -> None:
    prefix = "https://github.com/owner/"
    registry: RepositoryRegistry = {
        "repositories": {
            "github:1": {"repo": "owner/new"},
            "github:2": {"repo": "owner/new-mismatch"},
            "github:3": {"repo": "owner/no-longer-referenced"},
        },
        "sources": {
            prefix + "new": {"id": "github:1", "branchHashes": {"main": "hash"}},
            prefix + "old": {"id": "github:1", "branchHashes": {"main": None}},
            prefix + "needed-dev": {"id": "github:1", "branchHashes": {"dev": "hash"}},
            prefix + "custom": {"id": "github:1"},
            prefix + "download": {"id": "github:1"},
            prefix + "excluded": {"id": "github:1", "disabled": True},
            prefix + "old-mismatch": {"id": "github:2"},
            prefix + "new-mismatch": {"id": "github:1"},
        },
        "excludedRepos": [prefix + "excluded"],
    }
    changes = repositories.maintain_sources(
        registry,
        {prefix + "custom": {}},
        SourceObservations({prefix + "download", prefix + "new-mismatch"}, set(), set()),
        [{"id": "github:1", "repoUrl": prefix + "new"}],
        TODAY,
    )
    assert changes["removed_aliases"] == [prefix + "old"]
    assert changes["removed_metadata"] == ["github:3"]
    assert prefix + "needed-dev" in registry["sources"]
    assert registry["sources"][prefix + "old-mismatch"]["unusedSince"] == TODAY
    assert registry["excludedRepos"] == [prefix + "excluded"]
    assert not changes["unreferenced_exclusions"]


def test_provider_and_fetch_failures_preserve_unseen_sources_and_dates() -> None:
    prefix = "https://github.com/owner/"
    registry: RepositoryRegistry = {
        "repositories": {"github:1": {"repo": "owner/new"}},
        "sources": {
            prefix + "new": {"id": "github:1"},
            prefix + "old": {"id": "github:1", "unusedSince": EARLIER},
            "https://gitlab.com/owner/timeout": {"unusedSince": EARLIER},
            "https://gitlab.com/owner/unavailable": {},
        },
        "excludedRepos": [],
    }
    changes = repositories.maintain_sources(
        registry,
        {},
        SourceObservations(set(), {"github.com"}, {"https://gitlab.com/owner/timeout"}),
        [],
        TODAY,
    )
    assert changes["removed_aliases"] == []
    assert registry["sources"][prefix + "old"]["unusedSince"] == EARLIER
    assert "unusedSince" not in registry["sources"][prefix + "new"]
    assert registry["sources"]["https://gitlab.com/owner/timeout"]["unusedSince"] == EARLIER
    assert changes["marked_unused"] == ["https://gitlab.com/owner/unavailable"]


def test_exclusions_are_only_reported_and_custom_owner_rules_are_preserved() -> None:
    prefix = "https://github.com/owner/"
    excluded = [prefix + "obsolete", prefix + "old-name"]
    registry: RepositoryRegistry = {
        "repositories": {"github:1": {"repo": "owner/new-name"}},
        "sources": {
            prefix + "obsolete": {"disabled": True},
            prefix + "old-name": {"disabled": True, "id": "github:1"},
            prefix + "new-name": {"id": "github:1"},
            "https://gitlab.com/blocked/old-name": {},
        },
        "excludedRepos": excluded.copy(),
    }
    custom: dict[str, SourceConfig] = {
        "https://gitlab.com/blocked/": {"disabled": True},
        prefix + "new-name": {},
    }
    original_custom = deepcopy(custom)
    changes = repositories.maintain_sources(registry, custom, SourceObservations(set(), set(), set()), [], TODAY)
    assert changes["unreferenced_exclusions"] == [prefix + "obsolete"]
    assert registry["excludedRepos"] == excluded
    assert registry["sources"]["https://gitlab.com/blocked/old-name"] == {}
    assert custom == original_custom
