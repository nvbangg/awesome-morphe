import json
import time
from collections.abc import Mapping

from common.constants import (
    OFFICIAL_BUNDLES_PATH,
    PACKAGE_EXAMPLE,
    PACKAGE_UNIVERSAL,
)
from common.files import load_json
from common.models import (
    AppMetadata,
    AppStore,
    BundleCatalog,
    BundleWorkspace,
    CatalogBundleMetadata,
    CurrentPatchHistory,
    OfficialMetadata,
    RepositoryMap,
    RepositoryState,
    SourceConfig,
    SourceMap,
)
from common.repositories import (
    build_repo_url,
    get_disabled_rules,
)
from updater import whats_new

HOT_RANK_ACTIVE_DAYS = 30
HOT_RANK_ACTIVE_MS = HOT_RANK_ACTIVE_DAYS * 24 * 60 * 60 * 1000
HTTP_URL_PREFIXES = ("http://", "https://")


def load_official_data() -> OfficialMetadata | None:
    try:
        data = load_json(OFFICIAL_BUNDLES_PATH)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return None
    if isinstance(data, dict) and isinstance(data.get("bundles"), list) and data["bundles"]:
        return data
    return None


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
            "avatarUrl": repo_metadata.get("avatarUrl") or "",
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
                if isinstance(donate, str) and donate.startswith(HTTP_URL_PREFIXES):
                    official_donates[repo_id] = donate
                else:
                    official_donates.pop(repo_id, None)
    else:
        for repo_id, bundle in existing_bundles.items():
            if not bundle.get("isOfficial") or repo_id not in repos_data:
                continue
            official_repositories[repo_id] = _parse_hot_rank(bundle.get("hotRank"))
            donate = bundle.get("donate")
            if isinstance(donate, str) and donate.startswith(HTTP_URL_PREFIXES):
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
            "compatibilities": [],
        }
    return final_bundles


def _build_apps_store(
    apps_dict: AppStore,
    active_apps: set[str],
    now_ms: int,
) -> tuple[AppStore, list[tuple[bool, str]]]:
    apps_store: AppStore = {}
    incomplete_apps: list[tuple[bool, str]] = []
    for package_name, app_data in sorted(apps_dict.items()):
        if package_name not in active_apps:
            apps_store[package_name] = app_data.copy()
            continue
        app_data.setdefault("firstSeen", now_ms)
        name = app_data.get("name")
        icon_url = app_data.get("iconUrl")
        app_entry: AppMetadata = {}
        if "name" in app_data:
            app_entry["name"] = name
        if "iconUrl" in app_data:
            app_entry["iconUrl"] = icon_url
        if color := app_data.get("accentColor"):
            app_entry["accentColor"] = color
        if "description" in app_data:
            app_entry["description"] = app_data["description"]
        if "installs" in app_data:
            app_entry["installs"] = app_data["installs"]
        if "category" in app_data:
            app_entry["category"] = app_data["category"]
        app_entry["firstSeen"] = app_data["firstSeen"]
        apps_store[package_name] = app_entry
        if package_name not in (PACKAGE_UNIVERSAL, PACKAGE_EXAMPLE):
            issues = []
            if icon_url is None:
                issues.append("missing icon")
            if name is None:
                issues.append("missing name")
            if issues:
                display_name = f" ({name})" if name else ""
                incomplete_apps.append(
                    (
                        bool(name),
                        f"`{package_name}`{display_name}: {', '.join(issues)}",
                    )
                )
    return apps_store, incomplete_apps


def build_catalog(
    bundle_sources: dict[str, BundleWorkspace],
    apps_dict: AppStore,
    existing_bundles: BundleCatalog,
    official_data: OfficialMetadata | None,
    repos_data: RepositoryMap,
    discovered: SourceMap,
    daily: bool,
) -> tuple[BundleCatalog, AppStore, CurrentPatchHistory, list[tuple[bool, str]]]:
    official_repositories, official_donates = _resolve_official_metadata(
        official_data, existing_bundles, repos_data, discovered
    )
    now_ms = int(time.time() * 1000)
    final_bundles = _build_bundle_entries(
        bundle_sources, existing_bundles, official_repositories, official_donates, now_ms, repos_data
    )

    active_apps: set[str] = set()
    current_history: CurrentPatchHistory = {}
    for repo_id, bundle in final_bundles.items():
        bundle_apps: dict[str, set[str]] = {}
        compatibility_map: dict[str, int] = {}
        for patch in bundle["patches"]:
            compatibility_data = patch.pop("compatiblePackages", None)
            if daily:
                whats_new.collect_patch_history(bundle_apps, patch["name"], compatibility_data)
            if compatibility_data:
                compatibility_json = json.dumps(compatibility_data, sort_keys=True)
                if compatibility_json not in compatibility_map:
                    compatibility_map[compatibility_json] = len(bundle["compatibilities"])
                    bundle["compatibilities"].append(compatibility_data)
                patch["compatiblePackagesKey"] = compatibility_map[compatibility_json]
                active_apps.update(item["packageName"] for item in compatibility_data if item.get("packageName"))
            else:
                active_apps.add(PACKAGE_UNIVERSAL)
        if bundle_apps:
            current_history[repo_id] = bundle_apps

    apps_store, incomplete_apps = _build_apps_store(apps_dict, active_apps, now_ms)
    return final_bundles, apps_store, current_history, incomplete_apps
