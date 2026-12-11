# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import html
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from common.constants import (
    CUSTOM_JSON_PATH,
    OFFICIAL_BUNDLES_PATH,
    PACKAGE_EXAMPLE,
    PACKAGE_UNIVERSAL,
    PUBLIC_DIR,
    REPOS_JSON_PATH,
    STATE_PATH,
)
from common.files import load_json, save_json
from common.images import fetch_icon_colors
from common.log import append_step_summary, format_summary_section, log_group
from common.models import REPOSITORY_REGISTRY, SOURCES, UPDATE_STATE, RepositoryState
from common.repositories import (
    apply_source_config,
    build_raw_url,
    build_repo_url,
    build_source_links,
    get_disabled_ids,
)
from updater import gplay_scrape, local_data, whats_new

BUNDLES_JSON_PATH = PUBLIC_DIR / "bundles.json"

HOT_RANK_ACTIVE_DAYS = 30
HOT_RANK_ACTIVE_MS = HOT_RANK_ACTIVE_DAYS * 24 * 60 * 60 * 1000
PARALLEL_UPDATE_TASKS = 2


def prepare_bundle_sources(
    repos_data: dict[str, RepositoryState], existing_bundles: dict, discovered: dict
) -> dict[str, dict[str, Any]]:
    bundle_sources: dict[str, dict[str, Any]] = {}
    disabled_ids = get_disabled_ids(discovered)
    grouped: dict[str, list[tuple[str, dict]]] = {}
    for url, entry in discovered.items():
        if entry.get("id") in repos_data:
            grouped.setdefault(entry["id"], []).append((url, entry))
    for repo_id, repo_metadata in repos_data.items():
        entries = grouped.get(repo_id, [])
        if repo_id in disabled_ids or not any(entry.get("branchHashes", {}).values() for _, entry in entries):
            continue
        source = repo_id.split(":", 1)[0]
        repo = repo_metadata["repo"]
        existing = existing_bundles.get(repo_id, {})
        source_entry: dict[str, Any] = {"source": source, "repo": repo, "urls": entries}
        for field in ("appFirstSeen", "appUpdates"):
            if field in existing:
                source_entry[field] = existing[field]
        source_entry["stars"] = repo_metadata.get("stars", 0) - max(
            (entry.get("revancedStars", 0) for _, entry in entries), default=0
        )
        source_entry["repoDescription"] = repo_metadata.get("description") or ""
        source_entry["avatarUrl"] = (
            build_raw_url(source, repo, "main", "patches-bundle.png")
            if repo_metadata.get("image")
            else repo_metadata.get("avatarUrl") or ""
        )
        if source_entry["avatarUrl"] and (color := repo_metadata.get("accentColor")):
            source_entry["accentColor"] = color
        if donate := repo_metadata.get("donate"):
            source_entry["donate"] = donate
        if signing_key := repo_metadata.get("signingKey"):
            source_entry["signingKey"] = signing_key
        if repo_metadata.get("isArchived"):
            source_entry["isArchived"] = True
        bundle_sources[repo_id] = source_entry
    return bundle_sources


def build_catalog(
    bundle_sources: dict,
    apps_dict: dict,
    existing_bundles: dict,
    official_data: dict,
    repos_data: dict[str, RepositoryState],
    discovered: dict,
    daily: bool,
) -> tuple[dict, dict, list[tuple[bool, str]]]:
    official_bundles = {
        repo_url.lower(): bundle
        for bundle in official_data.get("bundles", [])
        if (repo := bundle.get("repo")) and (repo_url := build_repo_url(bundle.get("source"), repo))
    }
    official_bundles["https://github.com/morpheapp/morphe-patches"] = {
        **official_bundles.get("https://github.com/morpheapp/morphe-patches", {}),
        "hotRank": -1,
    }
    official_repositories = {}
    official_donates: dict[str, str] = {}
    official_priorities = {}
    for url, bundle in official_bundles.items():
        repo_id = discovered.get(url, {}).get("id")
        if repo_id not in repos_data:
            continue
        metadata = repos_data[repo_id]
        rank = bundle.get("hotRank")
        current_url = str(build_repo_url(repo_id.split(":", 1)[0], metadata["repo"])).lower()
        priority = (url != current_url, rank if rank is not None else float("inf"))
        if repo_id not in official_priorities or priority < official_priorities[repo_id]:
            official_priorities[repo_id] = priority
            official_repositories[repo_id] = rank
            donate = bundle.get("donate")
            if isinstance(donate, str) and donate.startswith(("http://", "https://")):
                official_donates[repo_id] = donate
            else:
                official_donates.pop(repo_id, None)
    now_ms = int(time.time() * 1000)

    def get_bundle_sort_key(repo_key: str) -> tuple:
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

    sorted_keys = sorted(
        bundle_sources,
        key=lambda sort_key: (
            existing_bundles.get(sort_key, {}).get("firstSeen", now_ms),
            str(build_repo_url(bundle_sources[sort_key]["source"], bundle_sources[sort_key]["repo"])).lower(),
        ),
    )
    final_bundles: list[dict[str, Any]] = []
    for key in sorted_keys:
        bundle = bundle_sources[key]
        link_branch = bundle["branch"] if bundle.get("isPreRelease") else "main"
        links = build_source_links(key.split(":", 1)[0], bundle["repo"], link_branch)
        ordered_bundle = {
            "id": key,
            "repoUrl": links["repoUrl"],
            "name": bundle["name"],
            "repoDescription": html.unescape(bundle["repoDescription"]),
            "version": bundle["version"],
        }
        if "source" in links:
            ordered_bundle.update(source=links["source"], repo=links["repo"])
        if (branch := bundle.get("branch")) and branch != "main":
            ordered_bundle["branch"] = branch
        ordered_bundle.update(
            deepLink=links["deepLink"],
            avatarUrl=bundle["avatarUrl"],
        )
        if color := bundle.get("accentColor"):
            ordered_bundle["accentColor"] = color
        ordered_bundle.update(releasesUrl=links["releasesUrl"], changelogUrl=bundle["changelogUrl"])
        if donate := bundle.get("donate") or official_donates.get(key):
            ordered_bundle["donate"] = donate
        if signing_key := bundle.get("signingKey"):
            ordered_bundle["signingKey"] = signing_key
        if key in official_repositories:
            ordered_bundle["isOfficial"] = True
        if bundle.get("isArchived"):
            ordered_bundle["isArchived"] = True
        if bundle.get("isPreRelease"):
            ordered_bundle["isPreRelease"] = True
        ordered_bundle.update(
            stars=bundle["stars"],
            hotRank=bundle_hot_ranks[key],
            firstSeen=existing_bundles.get(key, {}).get("firstSeen", now_ms),
            updatedAt=bundle["updatedAt"],
            appFirstSeen=bundle["appFirstSeen"],
            appUpdates=bundle["appUpdates"],
            patches=bundle["patches"],
        )
        final_bundles.append(ordered_bundle)

    app_prerelease: dict[str, bool] = {}
    app_latest_updates: dict[str, int] = {}
    compatibilities = []
    compatibility_map = {}
    current_history: dict[str, dict[str, set[str]]] = {}
    for bundle in final_bundles:
        bundle_apps = {}
        for package_name, update_time in bundle["appUpdates"].items():
            if update_time and update_time > app_latest_updates.get(package_name, 0):
                app_latest_updates[package_name] = update_time

        is_bundle_prerelease = bool(bundle.get("isPreRelease"))
        for patch in bundle["patches"]:
            is_patch_prerelease = is_bundle_prerelease or bool(patch.get("isPreRelease"))
            compatibility_data = patch.pop("compatiblePackages", None)
            if daily:
                whats_new.collect_patch_history(bundle_apps, patch["name"], compatibility_data)
            if compatibility_data:
                compatibility_json = json.dumps(compatibility_data, sort_keys=True)
                if compatibility_json not in compatibility_map:
                    compatibility_map[compatibility_json] = len(compatibilities)
                    compatibilities.append(compatibility_data)
                patch["compatiblePackagesKey"] = compatibility_map[compatibility_json]
                for compatibility_entry in compatibility_data:
                    package_name = compatibility_entry.get("packageName")
                    if package_name:
                        app_prerelease[package_name] = app_prerelease.get(package_name, True) and is_patch_prerelease
            else:
                app_prerelease[PACKAGE_UNIVERSAL] = app_prerelease.get(PACKAGE_UNIVERSAL, True) and is_patch_prerelease
        if bundle_apps:
            current_history[bundle["id"]] = bundle_apps

    apps_store = {}
    incomplete_apps = []
    for package_name, app_data in apps_dict.items():
        if package_name not in app_prerelease:
            apps_store[package_name] = app_data
            continue
        app_data.setdefault("firstSeen", now_ms)
        name = app_data.get("name")
        icon_url = app_data.get("iconUrl")
        app_entry = {
            "name": name,
            "iconUrl": icon_url,
        }
        if color := app_data.get("accentColor"):
            app_entry["accentColor"] = color
        app_entry.update(
            description=html.unescape(app_data.get("description") or ""),
            installs=app_data.get("installs"),
            category=app_data.get("category"),
            updatedAt=app_latest_updates.get(package_name, 0),
            firstSeen=app_data["firstSeen"],
        )
        if app_prerelease.get(package_name):
            app_entry["isPreRelease"] = True
        apps_store[package_name] = app_entry
        if package_name not in (PACKAGE_UNIVERSAL, PACKAGE_EXAMPLE):
            issues = []
            if not icon_url:
                issues.append("missing icon")
            if not name:
                issues.append("missing name")
            if issues:
                display_name = f" ({name})" if name else ""
                incomplete_apps.append(
                    (
                        bool(name),
                        f"- `{package_name}`{display_name}: {', '.join(issues)}",
                    )
                )
    return (
        {"bundles": final_bundles, "compatibilities": compatibilities, "store": apps_store},
        current_history,
        incomplete_apps,
    )


def write_summary(
    patch_list_errors: list[str],
    gplay_errors: list[str],
    incomplete_apps: list[tuple[bool, str]],
    bundle_count: int,
    app_count: int,
) -> None:
    log_group("[update] Ignored patch list errors", sorted(patch_list_errors, key=str.lower))
    sorted_gplay_errors = sorted(gplay_errors, key=str.lower)
    log_group("[update] Google Play errors", sorted_gplay_errors)
    sorted_incomplete_apps = [app_issue for _has_name, app_issue in sorted(incomplete_apps)]
    log_group("[update] Incomplete Apps", [line.removeprefix("- ") for line in sorted_incomplete_apps])

    summary_sections = []
    if sorted_gplay_errors:
        summary_sections.append(
            format_summary_section(
                "Google Play",
                "\n".join(f"- {error}" for error in sorted_gplay_errors),
                len(sorted_gplay_errors),
                heading_level=None,
                details=True,
            )
        )
    if sorted_incomplete_apps:
        summary_sections.append(
            format_summary_section(
                "Incomplete Apps",
                "\n".join(sorted_incomplete_apps),
                len(sorted_incomplete_apps),
                heading_level=None,
                details=True,
            )
        )
    if summary_sections:
        append_step_summary(
            format_summary_section(
                "🔄 Update",
                "\n\n".join([f"{bundle_count} bundles, {app_count} apps", *summary_sections]),
            )
        )


def refresh_app_colors(apps: dict, previous_icons: dict, daily: bool) -> None:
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


def refresh_bundle_colors(bundle_sources: dict, repos_data: dict, existing_bundles: dict, daily: bool) -> bool:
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


def run(daily: bool = False) -> None:
    registry = load_json(REPOS_JSON_PATH)
    REPOSITORY_REGISTRY.validate_python(registry)
    custom = SOURCES.validate_python(load_json(CUSTOM_JSON_PATH))
    apply_source_config(registry, custom)
    repos_data = registry["repositories"]
    discovered = registry["sources"]
    update_state = load_json(STATE_PATH)
    UPDATE_STATE.validate_python(update_state)
    existing_hashes = update_state["appHashes"]
    existing_history = update_state["history"]
    existing_bundles_data = load_json(BUNDLES_JSON_PATH)
    existing_bundles = {bundle["id"]: bundle for bundle in existing_bundles_data.get("bundles", [])}
    apps_dict = existing_bundles_data.get("store", {})
    previous_icons = {package_name: metadata.get("iconUrl") for package_name, metadata in apps_dict.items()}
    bundle_sources = prepare_bundle_sources(repos_data, existing_bundles, discovered)

    patch_list_errors: list[str] = []
    local_hashes = local_data.process(
        bundle_sources,
        apps_dict,
        repos_data,
        existing_hashes,
        patch_list_errors,
        existing_bundles,
    )
    active_apps = {package_name for bundle in bundle_sources.values() for package_name in bundle["appFirstSeen"]}
    active_metadata = {
        package_name: app_data for package_name, app_data in apps_dict.items() if package_name in active_apps
    }
    official_data = load_json(OFFICIAL_BUNDLES_PATH)
    gplay_errors: list[str] = []
    with ThreadPoolExecutor(max_workers=PARALLEL_UPDATE_TASKS) as executor:
        colors_future = executor.submit(refresh_bundle_colors, bundle_sources, repos_data, existing_bundles, daily)
        gplay_future = executor.submit(
            gplay_scrape.process, active_metadata, official_data.get("store", {}), daily, gplay_errors
        )
        gplay_future.result()
        if colors_future.result():
            save_json(REPOS_JSON_PATH, registry)
    refresh_app_colors(active_metadata, previous_icons, daily)
    catalog, current_history, incomplete_apps = build_catalog(
        bundle_sources, apps_dict, existing_bundles, official_data, repos_data, discovered, daily
    )
    save_json(BUNDLES_JSON_PATH, catalog)
    local_data.cleanup_orphan_files(discovered)
    app_count = len(active_metadata)
    print(f"[update] Saved {len(catalog['bundles'])} bundles and {app_count} apps")
    write_summary(patch_list_errors, gplay_errors, incomplete_apps, len(catalog["bundles"]), app_count)
    if daily:
        history_data = whats_new.generate(current_history, existing_history, catalog["bundles"], catalog["store"])
        if history_data != existing_history:
            update_state["history"] = dict(sorted(history_data.items()))
    update_state["appHashes"] = dict(sorted(local_hashes.items()))
    save_json(STATE_PATH, update_state)
