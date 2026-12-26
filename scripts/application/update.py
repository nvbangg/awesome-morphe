from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from application.bundles import prepare_patches
from application.ports import FetchColors, UpdatePorts
from domain import apps, catalog
from domain.catalog import format_bundle_name
from domain.models import (
    AppStore,
    BundleCatalog,
    OfficialMetadata,
    PatchHistory,
    RepositoryMap,
    SourceConfig,
    SourceMap,
    UpdateState,
)
from domain.patch_history import changes
from domain.repositories import build_repo_url, get_disabled_rules, sync_custom_sources


@dataclass
class Changelog:
    history: PatchHistory
    diff: dict
    counts: dict[str, int]
    names: dict[str, str]
    urls: dict[str, str]
    repos: dict[str, tuple[str, str]]

    def decision(self, today: str, last_date: str | None) -> Literal["unchanged", "duplicate", "publish"]:
        if not self.diff:
            return "unchanged"
        if last_date == today:
            return "duplicate"
        return "publish"


@dataclass
class UpdateResult:
    bundles: BundleCatalog
    apps: AppStore
    active: set[str]
    app_count: int
    errors: list[str]
    ignored: list[str]
    history: PatchHistory
    main_patches: PatchHistory
    changelog: Changelog | None


def _changelog(
    old_history: PatchHistory, bundles: BundleCatalog, app_metadata: AppStore, repos: RepositoryMap
) -> Changelog:
    bundle_names: dict[str, str] = {}
    bundle_urls: dict[str, str] = {}
    bundle_repos: dict[str, tuple[str, str]] = {}
    for repo_id, bundle in bundles.items():
        repo = repos[repo_id]
        branch = repo["branches"][bundle.get("branch", "main")]
        assert branch is not None
        source = repo_id.split(":", 1)[0]
        repo_url = build_repo_url(source, repo["repo"])
        assert repo_url is not None
        bundle_urls[repo_id] = repo_url
        bundle_repos[repo_id] = (source, repo["repo"])
        bundle_names[repo_id] = format_bundle_name(branch["name"], repo["repo"].split("/", 1)[0])

    new_bundles, diff, counts = changes(bundles, old_history, app_metadata)
    return Changelog({**old_history, **new_bundles}, diff, counts, bundle_names, bundle_urls, bundle_repos)


def _refresh_metadata(metadata: AppStore, official: AppStore, daily: bool, ports: UpdatePorts) -> list[str]:
    targets = apps.refresh_targets(metadata, daily)
    errors = []
    for package, (details, not_found, error) in zip(targets, ports.fetch_apps(targets), strict=True):
        apps.merge_details(metadata[package], details, not_found)
        if error:
            errors.append(f"`{package}`: {error}")
    apps.apply_official_metadata(metadata, official)
    for item in metadata.values():
        if icon := item.get("iconUrl"):
            item["iconUrl"] = ports.normalize_icon(icon)
    return errors


def _prune_history(
    history: PatchHistory,
    sources: SourceMap,
) -> PatchHistory:
    _, _, source_disabled_ids = get_disabled_rules(sources)
    retained_ids = {
        repo_id for entry in sources.values() if (repo_id := entry.get("id")) and repo_id not in source_disabled_ids
    }
    return {repo_id: patches for repo_id, patches in history.items() if repo_id in retained_ids}


def _refresh_app_colors(
    apps: AppStore, previous_icons: Mapping[str, str | None], daily: bool, fetch_icon_colors: FetchColors
) -> None:
    targets: dict[str, str] = {}
    for package_name, metadata in apps.items():
        icon_url = metadata.get("iconUrl")
        if icon_url != previous_icons.get(package_name):
            metadata.pop("accentColor", None)
            if icon_url:
                targets[package_name] = icon_url
        elif daily and icon_url and not metadata.get("accentColor"):
            targets[package_name] = icon_url
    colors = fetch_icon_colors(targets.values())
    for package_name, url in targets.items():
        if url not in colors:
            continue
        if color := colors[url]:
            apps[package_name]["accentColor"] = color
        else:
            apps[package_name].pop("accentColor", None)


def run(
    daily: bool,
    discovered: SourceMap,
    repos_data: RepositoryMap,
    state: UpdateState,
    custom: Mapping[str, SourceConfig],
    existing_bundles: BundleCatalog,
    apps_dict: AppStore,
    official_data: OfficialMetadata | None,
    ports: UpdatePorts,
) -> UpdateResult:
    sync_custom_sources(discovered, custom)
    existing_main_patches = state["mainPatches"]
    update_errors: list[str] = []
    if official_data is None:
        if not existing_bundles:
            raise ValueError("Official bundle catalog is unavailable")
        update_errors.append("Official bundle catalog is unavailable; preserving saved official metadata")
    official_store = official_data.get("store") if official_data is not None else None
    previous_icons = {package_name: metadata.get("iconUrl") for package_name, metadata in apps_dict.items()}
    bundle_sources = catalog.prepare_bundle_sources(repos_data, existing_bundles, discovered, custom)

    patch_list_errors: list[str] = []
    main_patches = prepare_patches(
        bundle_sources,
        apps_dict,
        repos_data,
        patch_list_errors,
        existing_bundles,
        existing_main_patches,
        ports.read_patches,
        ports.now_ms(),
    )
    active_apps = {package_name for bundle in bundle_sources.values() for package_name in bundle["appFirstSeen"]}
    active_metadata = {
        package_name: app_data for package_name, app_data in apps_dict.items() if package_name in active_apps
    }

    update_errors.extend(
        _refresh_metadata(active_metadata, official_store if isinstance(official_store, dict) else {}, daily, ports)
    )
    _refresh_app_colors(active_metadata, previous_icons, daily, ports.fetch_colors)
    bundles_data, apps_data, catalog_apps = catalog.build_catalog(
        bundle_sources, apps_dict, existing_bundles, official_data, repos_data, discovered, ports.now_ms()
    )
    history = _prune_history(state["history"], discovered)
    changelog = _changelog(history, bundles_data, apps_data, repos_data) if daily else None
    return UpdateResult(
        bundles_data,
        apps_data,
        catalog_apps,
        len(active_metadata),
        update_errors,
        patch_list_errors,
        history,
        main_patches,
        changelog,
    )
