# Temporary legacy catalog export; remove on 2027-01-01.

import json
import time
from typing import Any

from common.constants import (
    APPS_JSON_PATH,
    BUNDLES_JSON_PATH,
    GIT_HOSTS,
    MORPHE_SOURCES,
    PACKAGE_UNIVERSAL,
    REPOS_JSON_PATH,
    ROOT_DIR,
)
from common.files import load_json, load_model
from common.log import format_elapsed
from common.models import REPOSITORY_MAP, RepositoryMap, RepositoryState
from common.repositories import build_raw_url, build_repo_url
from updater.local_data import format_bundle_name

LEGACY_BUNDLES_PATH = ROOT_DIR / "web" / "public" / "bundles.json"


def _build_bundle(repo_id: str, snapshot: dict, metadata: RepositoryState) -> dict:
    source = repo_id.split(":", 1)[0]
    repo = metadata["repo"]
    branch = snapshot.get("branch", "main")
    branch_metadata = metadata.get("branches", {}).get(branch)
    if branch_metadata is None:
        raise ValueError(f"Invalid repository branch: {repo_id}/{branch}")
    api = GIT_HOSTS[source]["api"]
    repo_url = build_repo_url(source, repo)
    assert repo_url is not None
    bundle: dict[str, Any] = {
        "id": repo_id,
        "repoUrl": repo_url,
        "name": format_bundle_name(branch_metadata["name"], repo.split("/", 1)[0]),
        "repoDescription": metadata.get("description") or "",
        "version": branch_metadata["version"],
    }
    if source in MORPHE_SOURCES:
        bundle.update(source=source, repo=repo)
    if branch != "main":
        bundle["branch"] = branch
    link_branch = branch if snapshot.get("isPreRelease") else "main"
    if source in MORPHE_SOURCES:
        branch_path = {"github": "tree", "gitlab": "-/tree", "gitea": "src/branch"}[api]
        target = repo if link_branch == "main" else f"{repo}/{branch_path}/{link_branch}"
        deep_link = f"https://morphe.software/add-source?{source}={target}"
    else:
        deep_link = build_raw_url(source, repo, link_branch, "patches-bundle.json")
    avatar_url = (
        build_raw_url(source, repo, "main", "patches-bundle.png")
        if metadata.get("imageHash")
        else metadata.get("avatarUrl") or ""
    )
    bundle.update(deepLink=deep_link, avatarUrl=avatar_url)
    if avatar_url and (color := metadata.get("accentColor")):
        bundle["accentColor"] = color
    bundle.update(
        releasesUrl=f"{repo_url}/{'-/releases' if api == 'gitlab' else 'releases'}",
        changelogUrl=build_raw_url(source, repo, branch, "CHANGELOG.md"),
    )
    if donate := snapshot.get("donate", metadata.get("donate")):
        bundle["donate"] = donate
    if signing_key := branch_metadata.get("signingKey"):
        bundle["signingKey"] = signing_key
    if snapshot.get("isOfficial"):
        bundle["isOfficial"] = True
    if metadata.get("isArchived"):
        bundle["isArchived"] = True
    if snapshot.get("isPreRelease"):
        bundle["isPreRelease"] = True
    bundle.update(
        stars=snapshot.get("stars", metadata.get("stars", 0)),
        hotRank=snapshot["hotRank"],
        firstSeen=snapshot["firstSeen"],
        updatedAt=branch_metadata["updatedAt"],
        appFirstSeen=snapshot["appFirstSeen"],
        appUpdates=snapshot.get("appUpdates", {}),
        patches=[],
    )
    return bundle


def _build_public_catalog(repos: RepositoryMap, snapshots: dict, apps: dict) -> dict:
    bundles = [_build_bundle(repo_id, snapshot, repos[repo_id]) for repo_id, snapshot in snapshots.items()]
    bundles.sort(key=lambda bundle: (bundle["firstSeen"], bundle["repoUrl"].lower()))
    compatibilities = []
    compatibility_keys: dict[str, int] = {}
    app_prerelease: dict[str, bool] = {}
    app_updates: dict[str, int] = {}
    for bundle in bundles:
        snapshot = snapshots[bundle["id"]]
        for package_name, updated_at in bundle["appUpdates"].items():
            app_updates[package_name] = max(app_updates.get(package_name, 0), updated_at)
        for patch in snapshot["patches"]:
            item = dict(patch)
            key = item.get("compatiblePackagesKey")
            packages = snapshot["compatibilities"][key] if key is not None else []
            is_prerelease = bool(bundle.get("isPreRelease") or item.get("isPreRelease"))
            for package in packages or [{"packageName": PACKAGE_UNIVERSAL}]:
                if package_name := package.get("packageName"):
                    app_prerelease[package_name] = app_prerelease.get(package_name, True) and is_prerelease
            if key is not None:
                identity = json.dumps(packages, sort_keys=True)
                if identity not in compatibility_keys:
                    compatibility_keys[identity] = len(compatibilities)
                    compatibilities.append(packages)
                item["compatiblePackagesKey"] = compatibility_keys[identity]
            bundle["patches"].append(item)
    store = {}
    for package_name, metadata in apps.items():
        if package_name not in app_prerelease:
            continue
        entry = {**metadata, "updatedAt": app_updates.get(package_name, 0)}
        if app_prerelease[package_name]:
            entry["isPreRelease"] = True
        store[package_name] = entry
    if missing := app_prerelease.keys() - store.keys():
        raise ValueError(f"Missing app metadata: {', '.join(sorted(missing))}")
    return {"bundles": bundles, "compatibilities": compatibilities, "store": store}


def run() -> None:
    started_at = time.perf_counter()
    catalog = _build_public_catalog(
        load_model(REPOS_JSON_PATH, REPOSITORY_MAP),
        load_json(BUNDLES_JSON_PATH),
        load_json(APPS_JSON_PATH),
    )
    LEGACY_BUNDLES_PATH.write_text(
        json.dumps(catalog, separators=(",", ":"), ensure_ascii=False), encoding="utf-8", newline="\n"
    )
    print(
        f"[export-bundles] Saved {len(catalog['bundles'])} bundles and {len(catalog['store'])} apps | {format_elapsed(started_at)}"
    )
