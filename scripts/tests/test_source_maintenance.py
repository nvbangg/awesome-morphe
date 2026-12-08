from copy import deepcopy

from common.models import REPOSITORY_REGISTRY, RepositoryRegistry, SourceConfig, SourceObservations
from common.repositories import maintain_sources

TODAY = "2026-12-09"
EARLIER = "2020-01-01"


def test_unused_sources_keep_first_date_and_recover_without_ever_expiring():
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
    changes = maintain_sources(registry, custom, observations, bundles, TODAY)
    assert registry["sources"][prefix + "missing"]["unusedSince"] == TODAY
    assert registry["sources"][prefix + "old-unused"]["unusedSince"] == EARLIER
    assert len(registry["sources"]) == 6
    assert set(changes["cleared_unused"]) == {prefix + name for name in ("found", "custom", "ready", "published")}
    before = deepcopy(registry)
    maintain_sources(registry, custom, observations, bundles, "2030-12-09")
    assert registry == before
    REPOSITORY_REGISTRY.validate_python(registry)


def test_alias_cleanup_preserves_branch_data_and_all_references():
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
    changes = maintain_sources(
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


def test_provider_and_fetch_failures_preserve_unseen_sources_and_dates():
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
    changes = maintain_sources(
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


def test_exclusions_are_only_reported_and_custom_owner_rules_are_preserved():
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
    changes = maintain_sources(registry, custom, SourceObservations(set(), set(), set()), [], TODAY)
    assert changes["unreferenced_exclusions"] == [prefix + "obsolete"]
    assert registry["excludedRepos"] == excluded
    assert registry["sources"]["https://gitlab.com/blocked/old-name"] == {}
    assert custom == original_custom
