import html
import json
import time
from collections.abc import Mapping
from typing import Any

from common.constants import (
    GIT_HOSTS,
    MORPHE_SOURCES,
    OFFICIAL_BUNDLES_PATH,
    PACKAGE_EXAMPLE,
    PACKAGE_UNIVERSAL,
)
from common.files import load_json
from common.models import RepositoryState
from common.repositories import (
    build_raw_url,
    build_repo_url,
    get_disabled_rules,
)
from updater import whats_new

HOT_RANK_ACTIVE_DAYS = 30
HOT_RANK_ACTIVE_MS = HOT_RANK_ACTIVE_DAYS * 24 * 60 * 60 * 1000
HTTP_URL_PREFIXES = ("http://", "https://")


def _build_source_links(source: str, repo: str, branch: str) -> dict[str, str]:
    if source not in GIT_HOSTS:
        raise ValueError(f"Unsupported repository host: {source}")
    host = GIT_HOSTS[source]["host"]
    api = GIT_HOSTS[source]["api"]
    repo_url = f"https://{host}/{repo}"
    links = {"repoUrl": repo_url}
    if source in MORPHE_SOURCES:
        links.update(source=source, repo=repo)
        branch_path = {"github": "tree", "gitlab": "-/tree", "gitea": "src/branch"}[api]
        target = repo if branch == "main" else f"{repo}/{branch_path}/{branch}"
        links["deepLink"] = f"https://morphe.software/add-source?{source}={target}"
    else:
        manifest_url = build_raw_url(source, repo, branch, "patches-bundle.json")
        assert manifest_url is not None
        links["deepLink"] = manifest_url
    links["releasesUrl"] = f"{repo_url}/{'-/releases' if api == 'gitlab' else 'releases'}"
    return links


def load_official_data() -> dict | None:
    try:
        data = load_json(OFFICIAL_BUNDLES_PATH)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return None
    if isinstance(data, dict) and isinstance(data.get("bundles"), list) and data["bundles"]:
        return data
    return None


def _parse_hot_rank(value: Any) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def prepare_bundle_sources(
    repos_data: dict[str, RepositoryState],
    existing_bundles: dict,
    discovered: dict,
    custom: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    bundle_sources: dict[str, dict[str, Any]] = {}
    _, _, disabled_ids = get_disabled_rules(discovered, custom)
    for repo_id, repo_metadata in repos_data.items():
        if repo_id in disabled_ids or not any((repo_metadata.get("branches") or {}).values()):
            continue
        source = repo_id.split(":", 1)[0]
        repo = repo_metadata["repo"]
        existing = existing_bundles.get(repo_id, {})
        source_entry: dict[str, Any] = {"source": source, "repo": repo}
        for field in ("appFirstSeen", "appUpdates"):
            if field in existing:
                source_entry[field] = existing[field]
        source_entry["stars"] = repo_metadata.get("stars", 0)
        source_entry["repoDescription"] = repo_metadata.get("description") or ""
        source_entry["avatarUrl"] = (
            build_raw_url(source, repo, "main", "patches-bundle.png")
            if repo_metadata.get("imageHash")
            else repo_metadata.get("avatarUrl") or ""
        )
        if source_entry["avatarUrl"] and (color := repo_metadata.get("accentColor")):
            source_entry["accentColor"] = color
        if donate := repo_metadata.get("donate"):
            source_entry["donate"] = donate
        if repo_metadata.get("isArchived"):
            source_entry["isArchived"] = True
        bundle_sources[repo_id] = source_entry
    for url, config in (custom or {}).items():
        if "revancedStars" in config:
            repo_id = discovered[url.lower()].get("id")
            if repo_id in bundle_sources:
                bundle_sources[repo_id]["stars"] -= config["revancedStars"]
    return bundle_sources


def _resolve_official_metadata(
    official_data: dict | None,
    existing_bundles: dict,
    repos_data: dict[str, RepositoryState],
    discovered: dict,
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
        official_priorities = {}
        for url, bundle in official_bundles.items():
            repo_id = discovered.get(url, {}).get("id")
            if repo_id not in repos_data:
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
    if (morphe_id := discovered.get("https://github.com/morpheapp/morphe-patches", {}).get("id")) in repos_data:
        official_repositories[morphe_id] = -1
    return official_repositories, official_donates


def _build_bundle_entries(
    bundle_sources: dict,
    existing_bundles: dict,
    official_repositories: dict[str, int | float | None],
    official_donates: dict[str, str],
    now_ms: int,
) -> list[dict[str, Any]]:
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
        links = _build_source_links(key.split(":", 1)[0], bundle["repo"], link_branch)
        ordered_bundle: dict[str, Any] = {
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
    return final_bundles


def _build_apps_store(
    apps_dict: dict,
    app_prerelease: dict[str, bool],
    app_latest_updates: dict[str, int],
    now_ms: int,
) -> tuple[dict[str, Any], list[tuple[bool, str]]]:
    apps_store: dict[str, Any] = {}
    incomplete_apps: list[tuple[bool, str]] = []
    for package_name, app_data in apps_dict.items():
        if package_name not in app_prerelease:
            continue
        app_data.setdefault("firstSeen", now_ms)
        name = app_data.get("name")
        icon_url = app_data.get("iconUrl")
        app_entry: dict[str, Any] = {}
        if "name" in app_data:
            app_entry["name"] = name
        if "iconUrl" in app_data:
            app_entry["iconUrl"] = icon_url
        if color := app_data.get("accentColor"):
            app_entry["accentColor"] = color
        if "description" in app_data:
            description = app_data["description"]
            app_entry["description"] = html.unescape(description) if isinstance(description, str) else None
        if "installs" in app_data:
            app_entry["installs"] = app_data["installs"]
        if "category" in app_data:
            app_entry["category"] = app_data["category"]
        app_entry["updatedAt"] = app_latest_updates.get(package_name, 0)
        app_entry["firstSeen"] = app_data["firstSeen"]
        if app_prerelease.get(package_name):
            app_entry["isPreRelease"] = True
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
    bundle_sources: dict,
    apps_dict: dict,
    existing_bundles: dict,
    official_data: dict | None,
    repos_data: dict[str, RepositoryState],
    discovered: dict,
    daily: bool,
) -> tuple[dict, dict, list[tuple[bool, str]]]:
    official_repositories, official_donates = _resolve_official_metadata(
        official_data, existing_bundles, repos_data, discovered
    )
    now_ms = int(time.time() * 1000)
    final_bundles = _build_bundle_entries(
        bundle_sources, existing_bundles, official_repositories, official_donates, now_ms
    )

    app_prerelease: dict[str, bool] = {}
    app_latest_updates: dict[str, int] = {}
    compatibilities = []
    compatibility_map = {}
    current_history: dict[str, dict[str, set[str]]] = {}
    for bundle in final_bundles:
        bundle_apps: dict[str, set[str]] = {}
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

    apps_store, incomplete_apps = _build_apps_store(apps_dict, app_prerelease, app_latest_updates, now_ms)
    return (
        {"bundles": final_bundles, "compatibilities": compatibilities, "store": apps_store},
        current_history,
        incomplete_apps,
    )
