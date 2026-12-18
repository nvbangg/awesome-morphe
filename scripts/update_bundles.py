# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from concurrent.futures import ThreadPoolExecutor

from common.constants import (
    BUNDLES_JSON_PATH,
    CUSTOM_JSON_PATH,
    REPOS_JSON_PATH,
    SOURCES_JSON_PATH,
    STATE_PATH,
)
from common.files import load_json, save_json
from common.images import fetch_icon_colors
from common.log import append_step_summary, format_elapsed, format_summary, log_group, report_group
from common.models import (
    REPOSITORY_MAP,
    SOURCE_MAP,
    SOURCES,
    UPDATE_STATE,
    RepositoryMap,
    SourceMap,
    UpdateState,
    load_model,
)
from common.repositories import get_disabled_rules, sync_custom_sources
from updater import catalog, gplay_scrape, local_data, whats_new

PARALLEL_UPDATE_TASKS = 2


def _prune_history(
    history: dict[str, dict[str, list[str]]],
    sources: SourceMap,
) -> dict[str, dict[str, list[str]]]:
    _, _, source_disabled_ids = get_disabled_rules(sources)
    retained_ids = {
        repo_id for entry in sources.values() if (repo_id := entry.get("id")) and repo_id not in source_disabled_ids
    }
    return {repo_id: patches for repo_id, patches in history.items() if repo_id in retained_ids}


def _refresh_app_colors(apps: dict, previous_icons: dict, daily: bool) -> None:
    targets = {}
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


def _refresh_bundle_colors(bundle_sources: dict, repos_data: dict, existing_bundles: dict, daily: bool) -> bool:
    targets = {
        repo_id: bundle["avatarUrl"]
        for repo_id, bundle in bundle_sources.items()
        if bundle.get("avatarUrl")
        and (
            daily
            or repo_id not in existing_bundles
            or bundle["avatarUrl"] != existing_bundles[repo_id].get("avatarUrl")
            or (not bundle.get("accentColor") and bool(existing_bundles[repo_id].get("accentColor")))
        )
    }
    colors = fetch_icon_colors(targets.values())
    changed = False
    for repo_id, url in targets.items():
        if url not in colors:
            continue
        color = colors[url]
        changed |= repos_data[repo_id].get("accentColor") != color
        for metadata in (bundle_sources[repo_id], repos_data[repo_id]):
            if color:
                metadata["accentColor"] = color
            else:
                metadata.pop("accentColor", None)
    return changed


def run(
    daily: bool = False,
    sources: SourceMap | None = None,
    repos: RepositoryMap | None = None,
    state: UpdateState | None = None,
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
    existing_hashes = state["appHashes"]
    existing_history = state["history"]
    existing_main_patch_names = state["mainPatchNames"]
    existing_bundles_data = load_json(BUNDLES_JSON_PATH)
    existing_bundles = {bundle["id"]: bundle for bundle in existing_bundles_data.get("bundles", [])}
    existing_compatibilities = existing_bundles_data.get("compatibilities", [])
    apps_dict = existing_bundles_data.get("store", {})
    official_data = catalog.load_official_data()
    update_errors: list[str] = []
    if official_data is None:
        if not existing_bundles:
            raise ValueError("Official bundle catalog is unavailable; run `discover-sources` first")
        update_errors.append("Official bundle catalog is unavailable; preserving saved official metadata")
    official_store = official_data.get("store") if official_data is not None else None
    previous_icons = {package_name: metadata.get("iconUrl") for package_name, metadata in apps_dict.items()}
    bundle_sources = catalog.prepare_bundle_sources(repos_data, existing_bundles, discovered, custom)

    patch_list_errors: list[str] = []
    local_hashes, main_patch_names = local_data.process(
        bundle_sources,
        apps_dict,
        repos_data,
        existing_hashes,
        patch_list_errors,
        existing_bundles,
        existing_compatibilities,
        existing_main_patch_names,
    )
    active_apps = {package_name for bundle in bundle_sources.values() for package_name in bundle["appFirstSeen"]}
    active_metadata = {
        package_name: app_data for package_name, app_data in apps_dict.items() if package_name in active_apps
    }
    with ThreadPoolExecutor(max_workers=PARALLEL_UPDATE_TASKS) as executor:
        colors_future = executor.submit(_refresh_bundle_colors, bundle_sources, repos_data, existing_bundles, daily)
        gplay_future = executor.submit(
            gplay_scrape.process,
            active_metadata,
            official_store if isinstance(official_store, dict) else {},
            daily,
            update_errors,
        )
        gplay_future.result()
        if colors_future.result():
            save_json(REPOS_JSON_PATH, repos_data)
    _refresh_app_colors(active_metadata, previous_icons, daily)
    catalog_data, current_history, incomplete_apps = catalog.build_catalog(
        bundle_sources, apps_dict, existing_bundles, official_data, repos_data, discovered, daily
    )
    save_json(BUNDLES_JSON_PATH, catalog_data)
    app_count = len(active_metadata)
    errors_summary = report_group("update", "Errors", sorted(update_errors, key=str.lower))
    app_issues = [app_issue for _has_name, app_issue in sorted(incomplete_apps)]
    apps_summary = report_group("update", "Incomplete Apps", app_issues, details=True)
    log_group("[update] Ignored logs", sorted(patch_list_errors, key=str.lower))
    summary_body = "\n\n".join(filter(None, (errors_summary, apps_summary)))
    append_step_summary(format_summary("🔄 Update", summary_body, len(update_errors)))
    history_data = _prune_history(existing_history, discovered)
    if daily:
        history_data = whats_new.generate(current_history, history_data, catalog_data["bundles"], catalog_data["store"])
    state["history"] = dict(sorted(history_data.items()))
    state["mainPatchNames"] = dict(sorted(main_patch_names.items()))
    state["appHashes"] = dict(sorted(local_hashes.items()))
    save_json(STATE_PATH, state)
    print(
        f"[update] Done: {len(catalog_data['bundles'])} bundles and {app_count} apps saved ({format_elapsed(started_at)})"
    )
