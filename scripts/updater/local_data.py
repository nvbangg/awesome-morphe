import hashlib
import json
import re
import time
from collections.abc import Iterable, Mapping

from common.constants import PACKAGE_UNIVERSAL, PATCHES_DIR
from common.files import load_json
from common.models import BranchTarget
from common.patches import (
    group_patches_by_package,
    is_patch_in_main,
    parse_patches_list,
    patch_packages,
    select_repo_branch,
)
from common.repositories import build_raw_url, build_repo_url

_BUNDLE_NAME_SUFFIX_RE = re.compile(
    r"(?i)(?: for use with morphe| for morphe|['\u2019]s morphe patches|['\u2019]s patches| morphe| patches| patch)+$"
)
APP_HASH_LENGTH = 16


def _compute_app_hashes(patches: list[dict], app_packages: Iterable[str]) -> dict[str, str]:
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


def _load_temp_main_patches(target: BranchTarget) -> dict[str, set[str]] | None:
    raw, _ = _load_temp_patches_file(target)
    if raw is None:
        return None
    patches, _ = parse_patches_list(raw, {})
    if not patches:
        return None
    return group_patches_by_package(patches)


def _serialize_main_patches(main_patches: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    return {package_name: sorted(names) for package_name, names in sorted(main_patches.items())}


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


def _ensure_apps(apps_dict: dict, source_entry: dict) -> None:
    for package_name in source_entry.get("appFirstSeen", {}):
        apps_dict.setdefault(package_name, {})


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
    _ensure_apps(apps_dict, source_entry)
    return restored_patches


def _update_app_updates(
    source_entry: dict,
    patches: list[dict],
    prev_repo_hashes: dict[str, str],
) -> dict[str, str]:
    bundle_timestamp = source_entry["updatedAt"]
    new_repo_hashes = _compute_app_hashes(patches, source_entry["appFirstSeen"])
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
    existing_main_patches: dict[str, dict[str, list[str]]],
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, list[str]]]]:
    keys_to_remove = []
    now_ms = int(time.time() * 1000)
    all_new_hashes: dict[str, dict[str, str]] = {}
    all_new_main_patches: dict[str, dict[str, list[str]]] = {}

    def keep_cached_state(repo_id: str, source_entry: dict, main_target: BranchTarget | None) -> None:
        all_new_hashes[repo_id] = dict(existing_hashes.get(repo_id, {}))
        if repo_id in existing_main_patches and source_entry["branch"] != "main" and main_target is not None:
            all_new_main_patches[repo_id] = _serialize_main_patches(existing_main_patches[repo_id])

    for repo_id, source_entry in bundle_sources.items():
        source = repo_id.split(":", 1)[0]
        repo = source_entry["repo"]
        repo_url = build_repo_url(source, repo)
        owner = repo.split("/", 1)[0]
        repo_metadata = repos_data[repo_id]

        chosen, main_target = select_repo_branch(
            source,
            repo,
            repo_metadata.get("defaultBranch"),
            repo_metadata.get("branches", {}),
        )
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
                    errors.append(f"{repo_url} ({chosen.branch}) | {reason}")
                continue
            assert existing_bundle is not None
            same_branch = existing_bundle.get("branch", "main") == chosen.branch
            if same_branch and chosen.branch != "main" and main_target is not None:
                updated_main_patches = _load_temp_main_patches(main_target)
                if updated_main_patches is not None:
                    restored_patches = _restore_existing_patches(existing_bundle, existing_compatibilities)
                    for patch in restored_patches:
                        if not is_patch_in_main(patch, updated_main_patches):
                            patch["isPreRelease"] = True
                        else:
                            patch.pop("isPreRelease", None)
                    source_entry["patches"] = restored_patches
                    _ensure_apps(apps_dict, source_entry)
                    all_new_hashes[repo_id] = _update_app_updates(
                        source_entry, restored_patches, existing_hashes.get(repo_id, {})
                    )
                    all_new_main_patches[repo_id] = _serialize_main_patches(updated_main_patches)
                    continue
            if same_branch:
                source_entry["patches"] = _restore_existing_patches(existing_bundle, existing_compatibilities)
                _ensure_apps(apps_dict, source_entry)
            else:
                _restore_cached_bundle(
                    source_entry, existing_bundle, existing_compatibilities, apps_dict, source, repo, owner
                )
            keep_cached_state(repo_id, source_entry, main_target)
            continue

        main_patches: dict[str, set[str]] | None = None
        if chosen.branch != "main" and main_target is not None:
            main_patches = _load_temp_main_patches(main_target)
            if main_patches is None and repo_id in existing_main_patches:
                main_patches = {
                    package_name: set(names) for package_name, names in existing_main_patches[repo_id].items()
                }
            elif (
                main_patches is None and existing_bundle is not None and existing_bundle.get("branch", "main") == "main"
            ):
                restored_main = _restore_existing_patches(existing_bundle, existing_compatibilities)
                main_patches = group_patches_by_package(restored_main)

        discovered_names: dict[str, str] = {}
        patches, reason = parse_patches_list(raw, discovered_names, chosen.branch != "main", main_patches)
        if not patches:
            if has_cached_bundle:
                assert existing_bundle is not None
                _restore_cached_bundle(
                    source_entry, existing_bundle, existing_compatibilities, apps_dict, source, repo, owner
                )
                keep_cached_state(repo_id, source_entry, main_target)
                continue
            keys_to_remove.append(repo_id)
            if reason:
                errors.append(f"{repo_url} ({chosen.branch}) | {reason}")
            continue

        app_first_seen_map = dict(source_entry.get("appFirstSeen", {}))
        current_apps_in_bundle: set[str] = set()
        bundle_first_seen = (existing_bundle or {}).get("firstSeen", now_ms)
        existing_patch_first_seen: dict[tuple[str, str], int] = {}
        for existing_patch in _restore_existing_patches(existing_bundle or {}, existing_compatibilities):
            if existing_name := existing_patch.get("name"):
                saved_first_seen = existing_patch.get("firstSeen", bundle_first_seen)
                for package_name in patch_packages(existing_patch):
                    key = (package_name, existing_name)
                    if key not in existing_patch_first_seen or saved_first_seen < existing_patch_first_seen[key]:
                        existing_patch_first_seen[key] = saved_first_seen

        final_patches = []
        for patch in patches:
            packages_for_patch = patch_packages(patch)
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
            patch_first_seen = min(
                (
                    existing_patch_first_seen[(package_name, patch_name)]
                    for package_name in packages_for_patch
                    if (package_name, patch_name) in existing_patch_first_seen
                ),
                default=now_ms,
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
        if chosen.branch != "main" and main_target is not None and main_patches is not None:
            all_new_main_patches[repo_id] = _serialize_main_patches(main_patches)

    for key in keys_to_remove:
        bundle_sources.pop(key, None)

    return all_new_hashes, all_new_main_patches
