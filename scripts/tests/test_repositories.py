import pytest

from domain import repositories
from domain.models import RepositorySource
from infrastructure.repositories.urls import _bundle_file_stem
from infrastructure.schemas import SOURCES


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
    stem = _bundle_file_stem("gitlab", "group/../repo\\outside~name", "main")
    assert "/" not in stem and "\\" not in stem
    assert _bundle_file_stem("gitlab", "group/repo~name", "main") != _bundle_file_stem(
        "gitlab", "group/repo/name", "main"
    )
