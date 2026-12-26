import re
from collections.abc import Mapping

from common.constants import MILLISECONDS_PER_SECOND, PACKAGE_UNIVERSAL
from domain.apps import build_apps_store
from domain.models import (
    AppStore,
    BundleCatalog,
    BundleWorkspace,
    CatalogBundleMetadata,
    OfficialMetadata,
    RepositoryMap,
    RepositoryState,
    SourceConfig,
    SourceMap,
)
from domain.repositories import build_repo_url, get_disabled_rules

_BUNDLE_NAME_SUFFIX_RE = re.compile(
    r"(?i)(?: for use with morphe| for morphe|['\u2019]s morphe patches|['\u2019]s patches| morphe| patches| patch)+$"
)


HOT_RANK_ACTIVE_DAYS = 30
HOT_RANK_ACTIVE_MS = HOT_RANK_ACTIVE_DAYS * 24 * 60 * 60 * MILLISECONDS_PER_SECOND
HTTPS_URL_PREFIX = "https://"


def format_bundle_name(raw_name: str, owner: str) -> str:
    if raw_name:
        raw_name = "" if raw_name.lower() == "morphe patches" else _BUNDLE_NAME_SUFFIX_RE.sub("", raw_name).strip("- ")
    return raw_name or owner


def _parse_hot_rank(value: object) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def prepare_bundle_sources(
    repos_data: RepositoryMap,
    existing_bundles: BundleCatalog,
    discovered: SourceMap,
    custom: Mapping[str, SourceConfig] | None = None,
) -> dict[str, BundleWorkspace]:
    bundle_sources: dict[str, BundleWorkspace] = {}
    _, _, disabled_ids = get_disabled_rules(discovered, custom)
    for repo_id, repo_metadata in repos_data.items():
        if repo_id in disabled_ids or not any((repo_metadata.get("branches") or {}).values()):
            continue
        source = repo_id.split(":", 1)[0]
        repo = repo_metadata["repo"]
        existing = existing_bundles.get(repo_id, {})
        source_entry: BundleWorkspace = {
            "source": source,
            "repo": repo,
            "stars": repo_metadata.get("stars", 0),
        }
        for field in ("appFirstSeen", "appUpdates"):
            if field in existing:
                source_entry[field] = existing[field]
        bundle_sources[repo_id] = source_entry
    for url, config in (custom or {}).items():
        if "revancedStars" in config:
            repo_id = discovered[url.lower()].get("id")
            if repo_id in bundle_sources:
                bundle_sources[repo_id]["stars"] -= config["revancedStars"]
    return bundle_sources


def _resolve_official_metadata(
    official_data: OfficialMetadata | None,
    existing_bundles: BundleCatalog,
    repos_data: RepositoryMap,
    discovered: SourceMap,
) -> tuple[dict[str, int | float | None], dict[str, str]]:
    official_repositories: dict[str, int | float | None] = {}
    official_donates: dict[str, str] = {}
    if official_data is not None:
        official_bundles = {
            repo_url.lower(): bundle
            for bundle in official_data["bundles"]
            if isinstance(bundle, dict)
            and (repo := bundle.get("repo"))
            and (repo_url := build_repo_url(bundle.get("source"), repo))
        }
        official_priorities: dict[str, tuple[bool, int | float]] = {}
        for url, bundle in official_bundles.items():
            repo_id = discovered.get(url, {}).get("id")
            if repo_id is None or repo_id not in repos_data:
                continue
            metadata = repos_data[repo_id]
            rank = _parse_hot_rank(bundle.get("hotRank"))
            current_url = str(build_repo_url(repo_id.split(":", 1)[0], metadata["repo"])).lower()
            priority = (url != current_url, rank if rank is not None else float("inf"))
            if repo_id not in official_priorities or priority < official_priorities[repo_id]:
                official_priorities[repo_id] = priority
                official_repositories[repo_id] = rank
                donate = bundle.get("donate")
                if isinstance(donate, str) and donate.startswith(HTTPS_URL_PREFIX):
                    official_donates[repo_id] = donate
                else:
                    official_donates.pop(repo_id, None)
    else:
        for repo_id, bundle in existing_bundles.items():
            if not bundle.get("isOfficial") or repo_id not in repos_data:
                continue
            official_repositories[repo_id] = _parse_hot_rank(bundle.get("hotRank"))
            donate = bundle.get("donate")
            if isinstance(donate, str) and donate.startswith(HTTPS_URL_PREFIX):
                official_donates[repo_id] = donate
    morphe_id = discovered.get("https://github.com/morpheapp/morphe-patches", {}).get("id")
    if morphe_id is not None and morphe_id in repos_data:
        official_repositories[morphe_id] = -1
    return official_repositories, official_donates


def _build_bundle_entries(
    bundle_sources: dict[str, BundleWorkspace],
    existing_bundles: BundleCatalog,
    official_repositories: dict[str, int | float | None],
    official_donates: dict[str, str],
    now_ms: int,
    repos_data: Mapping[str, RepositoryState],
) -> BundleCatalog:
    def get_bundle_sort_key(repo_key: str) -> tuple[int, int | float, int, int, str, str]:
        bundle_entry = bundle_sources[repo_key]
        repo_url = build_repo_url(bundle_entry["source"], bundle_entry["repo"])
        assert repo_url is not None
        hot_rank = official_repositories.get(repo_key)
        name = (bundle_entry.get("name") or repo_url).lower()
        repo_lower = repo_url.lower()

        if hot_rank is not None:
            return (0, hot_rank, 0, 0, name, repo_lower)

        updated_at = bundle_entry["updatedAt"]
        stars = bundle_entry["stars"]

        if (now_ms - updated_at) <= HOT_RANK_ACTIVE_MS:
            return (1, 0, -stars, -updated_at, name, repo_lower)
        return (2, 0, -updated_at, -stars, name, repo_lower)

    hot_ranked_keys = sorted(bundle_sources, key=get_bundle_sort_key)
    bundle_hot_ranks = {key: rank_index for rank_index, key in enumerate(hot_ranked_keys)}

    final_bundles: BundleCatalog = {}
    for key in sorted(bundle_sources):
        bundle = bundle_sources[key]
        repo = repos_data[key]
        entry: CatalogBundleMetadata = {}
        if bundle["branch"] != "main":
            entry["branch"] = bundle["branch"]
        if not repo.get("donate") and (donate := official_donates.get(key)):
            entry["donate"] = donate
        if bundle["stars"] != repo.get("stars", 0):
            entry["stars"] = bundle["stars"]
        if key in official_repositories:
            entry["isOfficial"] = True
        if bundle.get("isPreRelease"):
            entry["isPreRelease"] = True
        final_bundles[key] = {
            **entry,
            "hotRank": bundle_hot_ranks[key],
            "firstSeen": existing_bundles.get(key, {}).get("firstSeen", now_ms),
            "appFirstSeen": bundle["appFirstSeen"],
            "appUpdates": bundle["appUpdates"],
            "patches": bundle["patches"],
        }
    return final_bundles


def build_catalog(
    bundle_sources: dict[str, BundleWorkspace],
    apps_dict: AppStore,
    existing_bundles: BundleCatalog,
    official_data: OfficialMetadata | None,
    repos_data: RepositoryMap,
    discovered: SourceMap,
    now_ms: int,
) -> tuple[BundleCatalog, AppStore, set[str]]:
    official_repositories, official_donates = _resolve_official_metadata(
        official_data, existing_bundles, repos_data, discovered
    )
    final_bundles = _build_bundle_entries(
        bundle_sources, existing_bundles, official_repositories, official_donates, now_ms, repos_data
    )

    active_apps: set[str] = set()
    for bundle in final_bundles.values():
        for patch in bundle["patches"]:
            if packages := patch.get("compatiblePackages"):
                active_apps.update(item["packageName"] for item in packages if item.get("packageName"))
            else:
                active_apps.add(PACKAGE_UNIVERSAL)
    return final_bundles, build_apps_store(apps_dict, active_apps, now_ms), active_apps
