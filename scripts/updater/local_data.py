# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import hashlib
import json
import re
import time
from collections.abc import Iterable

from common.constants import PACKAGE_UNIVERSAL, PATCHES_DIR
from common.files import load_json
from common.patches import BranchTarget, parse_patches_list, select_repo_branch
from common.repositories import build_raw_url, build_repo_url

_BUNDLE_NAME_SUFFIX_RE = re.compile(
    r"(?i)(?: for use with morphe| for morphe|['\u2019]s morphe patches|['\u2019]s patches| morphe| patches| patch)+$"
)
APP_HASH_LENGTH = 16


def compute_app_hashes(patches: list[dict], app_packages: Iterable[str]) -> dict[str, str]:
    app_patches_map: dict[str, list[dict]] = {}
    for patch in patches:
        hashable = {key: value for key, value in patch.items() if key != "firstSeen"}
        packages = [item["packageName"] for item in patch.get("compatiblePackages") or [] if item.get("packageName")]
        for package_name in packages or [PACKAGE_UNIVERSAL]:
            app_patches_map.setdefault(package_name, []).append(hashable)
    hashes: dict[str, str] = {}
    for package_name in app_packages:
        sorted_patches = sorted(app_patches_map.get(package_name, []), key=lambda patch: patch["name"])
        content = json.dumps(sorted_patches, sort_keys=True, ensure_ascii=False).encode("utf-8")
        hashes[package_name] = hashlib.md5(content).hexdigest()[:APP_HASH_LENGTH]
    return hashes


def _restore_existing_patches(existing_bundle: dict, existing_compatibilities: list) -> list[dict]:
    restored = []
    for patch in existing_bundle.get("patches", []):
        item = dict(patch)
        compat_key = item.pop("compatiblePackagesKey", None)
        if compat_key is not None and 0 <= compat_key < len(existing_compatibilities):
            item["compatiblePackages"] = existing_compatibilities[compat_key]
        restored.append(item)
    return restored


def _load_temp_patches_file(target: BranchTarget) -> tuple[dict | None, str | None]:
    list_file = PATCHES_DIR / f"{target.file_stem}.json"
    if not list_file.is_file():
        return None, "Missing `patches-list.json`"
    try:
        raw = load_json(list_file)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "Invalid data"
    if not isinstance(raw, dict):
        return None, "Invalid data"
    return raw, None


def _load_temp_patch_names(target: BranchTarget) -> set[str] | None:
    raw, _ = _load_temp_patches_file(target)
    if raw is None:
        return None
    patches, _ = parse_patches_list(raw, {})
    if not patches:
        return None
    return {patch["name"] for patch in patches}


def _apply_branch_metadata(
    source_entry: dict,
    source: str,
    repo: str,
    owner: str,
    chosen: BranchTarget,
    is_prerelease: bool,
) -> None:
    source_entry["isPreRelease"] = is_prerelease
    source_entry["branch"] = chosen.branch
    source_entry["updatedAt"] = chosen.metadata["updatedAt"]
    source_entry["version"] = chosen.metadata["version"]
    source_entry["changelogUrl"] = build_raw_url(source, repo, chosen.branch, "CHANGELOG.md")
    raw_name = chosen.metadata["name"]
    if raw_name:
        raw_name = "" if raw_name.lower() == "morphe patches" else _BUNDLE_NAME_SUFFIX_RE.sub("", raw_name).strip("- ")
    source_entry["name"] = raw_name or owner
    if signing_key := chosen.metadata.get("signingKey"):
        source_entry["signingKey"] = signing_key


def _restore_cached_bundle(
    source_entry: dict,
    existing_bundle: dict,
    existing_compatibilities: list,
    apps_dict: dict,
    source: str,
    repo: str,
    owner: str,
) -> list[dict]:
    restored_patches = _restore_existing_patches(existing_bundle, existing_compatibilities)
    branch = existing_bundle.get("branch", "main")
    source_entry["isPreRelease"] = bool(existing_bundle.get("isPreRelease"))
    source_entry["branch"] = branch
    source_entry["updatedAt"] = existing_bundle.get("updatedAt", 0)
    source_entry["version"] = existing_bundle.get("version", "")
    source_entry["changelogUrl"] = build_raw_url(source, repo, branch, "CHANGELOG.md")
    source_entry["name"] = existing_bundle.get("name") or owner
    if signing_key := existing_bundle.get("signingKey"):
        source_entry["signingKey"] = signing_key
    else:
        source_entry.pop("signingKey", None)
    source_entry["patches"] = restored_patches
    for package_name in source_entry.get("appFirstSeen", {}):
        apps_dict.setdefault(package_name, {})
    return restored_patches


def _update_app_updates(
    source_entry: dict,
    patches: list[dict],
    prev_repo_hashes: dict[str, str],
) -> dict[str, str]:
    bundle_timestamp = source_entry["updatedAt"]
    new_repo_hashes = compute_app_hashes(patches, source_entry["appFirstSeen"])
    app_updates_map = dict(source_entry.get("appUpdates", {}))
    for package_name, cur_hash in new_repo_hashes.items():
        prev_hash = prev_repo_hashes.get(package_name)
        if prev_hash is None:
            app_updates_map.setdefault(package_name, bundle_timestamp)
        elif prev_hash != cur_hash:
            app_updates_map[package_name] = bundle_timestamp
    source_entry["appUpdates"] = {
        package_name: app_updates_map[package_name]
        for package_name in source_entry["appFirstSeen"]
        if package_name in app_updates_map
    }
    return new_repo_hashes


def process(
    bundle_sources: dict,
    apps_dict: dict,
    repos_data: dict,
    existing_hashes: dict,
    errors: list[str],
    existing_bundles: dict,
    existing_compatibilities: list,
    existing_main_patch_names: dict[str, list[str]],
) -> tuple[dict[str, dict[str, str]], dict[str, list[str]]]:
    keys_to_remove = []
    now_ms = int(time.time() * 1000)
    all_new_hashes: dict[str, dict[str, str]] = {}
    all_new_main_patch_names: dict[str, list[str]] = {}

    for repo_id, source_entry in bundle_sources.items():
        source = repo_id.split(":", 1)[0]
        repo = source_entry["repo"]
        repo_url = build_repo_url(source, repo)
        owner = repo.split("/", 1)[0]
        repo_metadata = repos_data[repo_id]
        canonical_url = str(repo_url).lower()
        entries = source_entry.pop("urls")

        chosen, main_target = select_repo_branch(canonical_url, repo_metadata.get("defaultBranch"), entries)
        if chosen is None:
            keys_to_remove.append(repo_id)
            continue

        existing_bundle = existing_bundles.get(repo_id)
        has_cached_bundle = existing_bundle is not None and bool(existing_bundle.get("patches"))
        _apply_branch_metadata(source_entry, source, repo, owner, chosen, main_target is None)

        raw, reason = _load_temp_patches_file(chosen)
        if raw is None:
            if not has_cached_bundle:
                keys_to_remove.append(repo_id)
                if reason:
                    errors.append(f"{repo_url}: ({chosen.branch}) {reason}")
                continue
            assert existing_bundle is not None
            same_branch = existing_bundle.get("branch", "main") == chosen.branch
            if same_branch and chosen.branch != "main" and main_target is not None:
                updated_main_names = _load_temp_patch_names(main_target)
                if updated_main_names is not None:
                    restored_patches = _restore_existing_patches(existing_bundle, existing_compatibilities)
                    for patch in restored_patches:
                        if patch["name"] not in updated_main_names:
                            patch["isPreRelease"] = True
                        else:
                            patch.pop("isPreRelease", None)
                    source_entry["patches"] = restored_patches
                    for package_name in source_entry.get("appFirstSeen", {}):
                        apps_dict.setdefault(package_name, {})
                    all_new_hashes[repo_id] = _update_app_updates(
                        source_entry, restored_patches, existing_hashes.get(repo_id, {})
                    )
                    all_new_main_patch_names[repo_id] = sorted(updated_main_names)
                    continue
            if same_branch:
                source_entry["patches"] = _restore_existing_patches(existing_bundle, existing_compatibilities)
                for package_name in source_entry.get("appFirstSeen", {}):
                    apps_dict.setdefault(package_name, {})
            else:
                _restore_cached_bundle(
                    source_entry, existing_bundle, existing_compatibilities, apps_dict, source, repo, owner
                )
            all_new_hashes[repo_id] = dict(existing_hashes.get(repo_id, {}))
            if repo_id in existing_main_patch_names and source_entry["branch"] != "main" and main_target is not None:
                all_new_main_patch_names[repo_id] = list(existing_main_patch_names[repo_id])
            continue

        main_patch_names: set[str] | None = None
        if chosen.branch != "main" and main_target is not None:
            main_patch_names = _load_temp_patch_names(main_target)
            if main_patch_names is None and repo_id in existing_main_patch_names:
                main_patch_names = set(existing_main_patch_names[repo_id])
            elif (
                main_patch_names is None
                and existing_bundle is not None
                and existing_bundle.get("branch", "main") == "main"
            ):
                main_patch_names = {
                    patch["name"]
                    for patch in existing_bundle.get("patches", [])
                    if isinstance(patch, dict) and patch.get("name")
                }

        discovered_names: dict[str, str] = {}
        patches, reason = parse_patches_list(raw, discovered_names, chosen.branch != "main", main_patch_names)
        if not patches:
            if has_cached_bundle:
                assert existing_bundle is not None
                _restore_cached_bundle(
                    source_entry, existing_bundle, existing_compatibilities, apps_dict, source, repo, owner
                )
                all_new_hashes[repo_id] = dict(existing_hashes.get(repo_id, {}))
                if (
                    repo_id in existing_main_patch_names
                    and source_entry["branch"] != "main"
                    and main_target is not None
                ):
                    all_new_main_patch_names[repo_id] = list(existing_main_patch_names[repo_id])
                continue
            keys_to_remove.append(repo_id)
            if reason:
                errors.append(f"{repo_url}: ({chosen.branch}) {reason}")
            continue

        app_first_seen_map = dict(source_entry.get("appFirstSeen", {}))
        current_apps_in_bundle: set[str] = set()
        existing_patches = {
            patch["name"]: patch
            for patch in (existing_bundle or {}).get("patches", [])
            if isinstance(patch, dict) and patch.get("name")
        }
        bundle_first_seen = (existing_bundle or {}).get("firstSeen", now_ms)

        final_patches = []
        for patch in patches:
            compatible_packages = patch.pop("compatiblePackages", None)
            if compatible_packages:
                for compatible_package in compatible_packages:
                    package_name = compatible_package.get("packageName")
                    if package_name:
                        current_apps_in_bundle.add(package_name)
                        apps_dict.setdefault(package_name, {})
                        if (app_name := discovered_names.get(package_name)) and apps_dict[package_name].get(
                            "name"
                        ) is None:
                            apps_dict[package_name]["name"] = app_name
                        app_first_seen_map.setdefault(package_name, now_ms)
            else:
                current_apps_in_bundle.add(PACKAGE_UNIVERSAL)

            patch_name = patch["name"]
            patch_first_seen = (
                existing_patches[patch_name].get("firstSeen", bundle_first_seen)
                if patch_name in existing_patches
                else now_ms
            )

            ordered_patch = {"name": patch_name}
            if desc := patch.get("description"):
                ordered_patch["description"] = desc
            ordered_patch["firstSeen"] = patch_first_seen
            ordered_patch.update(patch)
            if compatible_packages:
                ordered_patch["compatiblePackages"] = compatible_packages
            final_patches.append(ordered_patch)

        if PACKAGE_UNIVERSAL in current_apps_in_bundle:
            app_first_seen_map.setdefault(PACKAGE_UNIVERSAL, now_ms)

        source_entry["patches"] = final_patches
        source_entry["appFirstSeen"] = {
            package_name: app_first_seen_map[package_name] for package_name in sorted(current_apps_in_bundle)
        }
        all_new_hashes[repo_id] = _update_app_updates(source_entry, final_patches, existing_hashes.get(repo_id, {}))
        if chosen.branch != "main" and main_target is not None and main_patch_names is not None:
            all_new_main_patch_names[repo_id] = sorted(main_patch_names)

    for key in keys_to_remove:
        bundle_sources.pop(key, None)

    return all_new_hashes, all_new_main_patch_names
