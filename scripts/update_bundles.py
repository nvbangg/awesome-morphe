# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from collections.abc import Mapping
from typing import Any

from common.constants import (
    APPS_JSON_PATH,
    BUNDLES_JSON_PATH,
    CUSTOM_JSON_PATH,
    REPOS_JSON_PATH,
    SOURCES_JSON_PATH,
    STATE_PATH,
)
from common.files import load_json, load_model, save_json
from common.images import fetch_icon_colors
from common.log import append_step_summary, format_elapsed, format_summary, log_group, report_group
from common.models import (
    REPOSITORY_MAP,
    SOURCE_MAP,
    SOURCES,
    UPDATE_STATE,
    AppStore,
    BundleCatalog,
    OfficialMetadata,
    PatchHistory,
    RepositoryMap,
    SourceMap,
    UpdateState,
)
from common.repositories import get_disabled_rules, sync_custom_sources
from discovery import official
from updater import catalog, gplay_scrape, local_data, whats_new

_UNSET: Any = object()


def _prune_history(
    history: PatchHistory,
    sources: SourceMap,
) -> PatchHistory:
    _, _, source_disabled_ids = get_disabled_rules(sources)
    retained_ids = {
        repo_id for entry in sources.values() if (repo_id := entry.get("id")) and repo_id not in source_disabled_ids
    }
    return {repo_id: patches for repo_id, patches in history.items() if repo_id in retained_ids}


def _refresh_app_colors(apps: AppStore, previous_icons: Mapping[str, str | None], daily: bool) -> None:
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
    daily: bool = False,
    sources: SourceMap | None = None,
    repos: RepositoryMap | None = None,
    state: UpdateState | None = None,
    *,
    official_data: OfficialMetadata | None = _UNSET,
) -> None:
    started_at = time.perf_counter()
    mode_suffix = " (daily)" if daily else ""
    print(f"[update] Updating catalog{mode_suffix}...")
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    if repos is None:
        repos = load_model(REPOS_JSON_PATH, REPOSITORY_MAP)
    custom = load_model(CUSTOM_JSON_PATH, SOURCES)
    sync_custom_sources(sources, custom)
    repos_data = repos
    discovered = sources
    if state is None:
        state = load_model(STATE_PATH, UPDATE_STATE)
    existing_history = state["history"]
    existing_main_patches = state["mainPatches"]
    existing_bundles: BundleCatalog = load_json(BUNDLES_JSON_PATH)
    apps_dict: AppStore = load_json(APPS_JSON_PATH)
    if official_data is _UNSET:
        official_data, _ = official.fetch_catalog()
    update_errors: list[str] = []
    if official_data is None:
        if not existing_bundles:
            raise ValueError("Official bundle catalog is unavailable")
        update_errors.append("Official bundle catalog is unavailable; preserving saved official metadata")
    official_store = official_data.get("store") if official_data is not None else None
    previous_icons = {package_name: metadata.get("iconUrl") for package_name, metadata in apps_dict.items()}
    bundle_sources = catalog.prepare_bundle_sources(repos_data, existing_bundles, discovered, custom)

    patch_list_errors: list[str] = []
    main_patches = local_data.process(
        bundle_sources,
        apps_dict,
        repos_data,
        patch_list_errors,
        existing_bundles,
        existing_main_patches,
    )
    active_apps = {package_name for bundle in bundle_sources.values() for package_name in bundle["appFirstSeen"]}
    active_metadata = {
        package_name: app_data for package_name, app_data in apps_dict.items() if package_name in active_apps
    }
    gplay_scrape.process(
        active_metadata,
        official_store if isinstance(official_store, dict) else {},
        daily,
        update_errors,
    )
    _refresh_app_colors(active_metadata, previous_icons, daily)
    bundles_data, apps_data, current_history, incomplete_apps = catalog.build_catalog(
        bundle_sources, apps_dict, existing_bundles, official_data, repos_data, discovered, daily
    )
    save_json(BUNDLES_JSON_PATH, bundles_data)
    save_json(APPS_JSON_PATH, apps_data)
    app_count = len(active_metadata)
    errors_summary = report_group("update", "Errors", sorted(update_errors, key=str.lower))
    app_issues = [app_issue for _has_name, app_issue in sorted(incomplete_apps)]
    apps_summary = report_group("update", "Incomplete Apps", app_issues, details=True)
    log_group("[update] Ignored logs", sorted(patch_list_errors, key=str.lower))
    summary_body = "\n\n".join(filter(None, (errors_summary, apps_summary)))
    append_step_summary(format_summary("🔄 Update", summary_body, len(update_errors)))
    history_data = _prune_history(existing_history, discovered)
    if daily:
        history_data = whats_new.generate(current_history, history_data, bundles_data, apps_data, repos_data)
    state["history"] = dict(sorted(history_data.items()))
    state["mainPatches"] = dict(sorted(main_patches.items()))
    save_json(STATE_PATH, state)
    print(f"[update] Done: {len(bundles_data)} bundles and {app_count} apps saved | {format_elapsed(started_at)}")
