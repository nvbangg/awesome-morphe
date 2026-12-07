# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import contextlib
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from common.constants import (
    BUNDLES_DIR,
    DEFAULT_BRANCHES,
    PACKAGE_EXAMPLE,
    PACKAGE_UNIVERSAL,
    PATCHES_DIR,
)
from common.files import load_json
from common.models import BUNDLE_MANIFEST, PATCH_LIST, Patch, PatchVersion
from common.repositories import build_raw_url, build_repo_url, bundle_file_stem, download_repository_id, parse_repo_url

_BUNDLE_NAME_SUFFIX_RE = re.compile(
    r"(?i)(?: for use with morphe| for morphe|['\u2019]s morphe patches|['\u2019]s patches| morphe| patches| patch)+$"
)


def parse_timestamp(timestamp: Any) -> int:
    if not timestamp:
        return 0
    with contextlib.suppress(ValueError, OverflowError, OSError):
        if isinstance(timestamp, (int, float)):
            return int(timestamp)
        if isinstance(timestamp, str) and timestamp.isdigit():
            return int(timestamp)
        parsed_datetime = datetime.fromisoformat(str(timestamp))
        tz_aware = parsed_datetime if parsed_datetime.tzinfo else parsed_datetime.replace(tzinfo=UTC)
        return int(tz_aware.timestamp() * 1000)
    return 0


def compute_app_hash(raw_patches: list[dict]) -> str:
    sorted_patches = sorted(raw_patches, key=lambda patch: patch["name"])
    content = json.dumps(sorted_patches, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.md5(content).hexdigest()[:16]


def parse_version_item(item: str | PatchVersion) -> dict:
    if isinstance(item, str):
        return {"version": item}
    entry = {"version": item["version"]}
    if item.get("isExperimental") or item.get("experimental"):
        entry["isExperimental"] = True
    return entry


def strip_patch(patch: Patch, discovered_names: dict[str, str]) -> dict:
    output: dict = {"name": patch["name"]}
    if desc := patch.get("description"):
        output["description"] = desc
    if patch.get("isPreRelease"):
        output["isPreRelease"] = True
    if patch.get("default", patch.get("use", True)) is False:
        output["default"] = False

    if options := patch.get("options"):
        options_list = []
        for opt in options:
            opt_entry = {"key": opt["key"]}
            if opt.get("title"):
                opt_entry["title"] = opt["title"]
            if opt.get("description"):
                opt_entry["description"] = opt["description"]
            options_list.append(opt_entry)
        output["options"] = options_list

    compatible_packages = patch.get("compatiblePackages")
    package_entries = (
        [(package_name, versions, None) for package_name, versions in compatible_packages.items()]
        if isinstance(compatible_packages, dict)
        else [
            (
                entry["packageName"],
                entry.get("targets", []),
                entry.get("name"),
            )
            for entry in compatible_packages
            if entry["packageName"]
        ]
        if isinstance(compatible_packages, list)
        else []
    )

    compatibility_targets = []
    for package_name, versions, app_name in package_entries:
        if app_name:
            discovered_names[package_name] = app_name
        targets = [parse_version_item(version_item) for version_item in versions or []]
        target_entry = {"packageName": package_name}
        if targets:
            target_entry["targets"] = targets
        compatibility_targets.append(target_entry)

    if compatibility_targets:
        output["compatiblePackages"] = compatibility_targets
    return output


def parse_patches_list(
    raw_patches_data: Any,
    discovered_names: dict[str, str],
    is_dev_branch: bool = False,
    main_patch_names: set[str] | None = None,
) -> tuple[list[dict] | None, str | None]:
    try:
        raw_list = PATCH_LIST.validate_python(raw_patches_data)["patches"]
    except ValidationError:
        return None, "Invalid data"
    if not raw_patches_data["patches"]:
        return None, "No patches found"

    valid_patches = []
    bundle_apps = set()
    for patch in raw_list:
        if is_dev_branch and main_patch_names and patch["name"] not in main_patch_names:
            patch["isPreRelease"] = True
        patch_dict = strip_patch(patch, discovered_names)
        compat_packages = patch_dict.get("compatiblePackages")
        if compat_packages:
            for item in compat_packages:
                if package_name := item.get("packageName"):
                    bundle_apps.add(package_name)
        else:
            bundle_apps.add(PACKAGE_UNIVERSAL)
        valid_patches.append(patch_dict)

    if not valid_patches:
        return None, "Invalid data"
    if bundle_apps == {PACKAGE_EXAMPLE}:
        return None, "Only contains `com.example.app`"

    raw_patches_data["patches"] = raw_list
    return valid_patches, None


def load_branch_data(
    file_stems: list[str],
    branch: str,
    discovered_names: dict[str, str],
    repo_id: str,
    known_urls: dict[str, str],
    tracked_ids: set[str],
    main_patch_names: set[str] | None = None,
) -> tuple[dict | None, list[dict] | None, list[dict] | None, str | None]:
    reasons = []
    for file_stem in file_stems:
        bundle_file = BUNDLES_DIR / f"{file_stem}.json"
        if not bundle_file.is_file():
            reasons.append("Missing `patches-bundle.json`")
            continue
        try:
            bundle = load_json(bundle_file)
            BUNDLE_MANIFEST.validate_python(bundle)
        except (ValidationError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        list_file = PATCHES_DIR / f"{file_stem}.json"
        if not list_file.is_file():
            reasons.append("Missing `patches-list.json`")
            continue
        try:
            raw = load_json(list_file)
        except (json.JSONDecodeError, UnicodeDecodeError):
            reasons.append("Invalid data")
            continue
        candidate_names: dict[str, str] = {}
        patches, reason = parse_patches_list(raw, candidate_names, branch == "dev", main_patch_names)
        if not patches:
            if reason:
                reasons.append(reason)
            continue
        download_id = download_repository_id(bundle["download_url"], known_urls)
        if download_id != repo_id and download_id in tracked_ids:
            reasons.append(f"Download belongs to another tracked repository ({download_id})")
            continue
        discovered_names.update(candidate_names)
        return bundle, patches, raw["patches"], None
    return None, None, None, "; ".join(dict.fromkeys(reasons)) or None


def process(
    bundle_sources: dict,
    apps_dict: dict,
    repos_data: dict,
    existing_hashes: dict,
    errors: list[str],
    existing_bundles: dict,
    discovered: dict,
) -> dict[str, dict[str, str]]:
    keys_to_remove = []
    now_ms = int(time.time() * 1000)
    all_new_hashes: dict[str, dict[str, str]] = {}
    known_urls = {url: entry["id"] for url, entry in discovered.items() if entry.get("id")}
    tracked_ids = set(known_urls.values())
    for repo_id, metadata in repos_data.items():
        if repo_id in tracked_ids and (url := build_repo_url(repo_id.split(":", 1)[0], metadata.get("repo"))):
            known_urls.setdefault(url.lower(), repo_id)

    print(f"\nParsing local patches and bundles for {len(bundle_sources)} sources...")
    for repo_id, source_entry in bundle_sources.items():
        source = repo_id.split(":", 1)[0]
        repo = source_entry["repo"]
        repo_url = build_repo_url(source, repo)
        owner = repo.split("/", 1)[0]
        repo_metadata = repos_data[repo_id]
        canonical_url = str(repo_url).lower()
        entries = sorted(source_entry.pop("urls"), key=lambda item: (item[0] != canonical_url, item[0]))

        targets: dict[str, list[str]] = {branch: [] for branch in DEFAULT_BRANCHES}
        for url, entry in entries:
            url_source, url_repo = parse_repo_url(url)
            if url_source is None or url_repo is None:
                continue
            for branch in DEFAULT_BRANCHES:
                if entry.get("branchHashes", {}).get(branch):
                    targets[branch].append(bundle_file_stem(url_source, url_repo, branch))
        main_names: dict[str, str] = {}
        dev_names: dict[str, str] = {}
        main_bundle, main_patches, main_raw, main_reason = load_branch_data(
            targets["main"], "main", main_names, repo_id, known_urls, tracked_ids
        )
        main_patch_names = {patch["name"] for patch in main_patches or []}
        dev_bundle, dev_patches, dev_raw, dev_reason = load_branch_data(
            targets["dev"], "dev", dev_names, repo_id, known_urls, tracked_ids, main_patch_names
        )
        branch_errors = [(branch, reason) for branch, reason in (("main", main_reason), ("dev", dev_reason)) if reason]
        if not (main_patches or dev_patches):
            keys_to_remove.append(repo_id)
            if branch_errors:
                reason = (
                    main_reason
                    if main_reason and main_reason == dev_reason
                    else "; ".join(f"({branch}) {reason}" for branch, reason in branch_errors)
                )
                errors.append(f"{repo_url}: {reason}")
            continue
        main_timestamp = parse_timestamp(main_bundle.get("created_at")) if main_bundle else 0
        dev_timestamp = parse_timestamp(dev_bundle.get("created_at")) if dev_bundle else 0
        use_dev = bool(dev_patches and (not main_patches or dev_timestamp > main_timestamp))
        source_entry["isPreRelease"] = not bool(main_patches)
        source_entry["updatedAt"] = dev_timestamp if use_dev else main_timestamp
        chosen_bundle = (dev_bundle if use_dev else main_bundle) or {}
        version = chosen_bundle.get("version")
        source_entry["version"] = version if isinstance(version, str) else ""
        source_entry["changelogUrl"] = build_raw_url(source, repo, "dev" if use_dev else "main", "CHANGELOG.md")
        chosen_patches = (dev_patches if use_dev else main_patches) or []
        chosen_raw_patches = dev_raw if use_dev else main_raw
        discovered_names = dev_names if use_dev else main_names

        raw_name = repo_metadata.get("name") or ""
        if raw_name:
            raw_name = (
                "" if raw_name.lower() == "morphe patches" else _BUNDLE_NAME_SUFFIX_RE.sub("", raw_name).strip("- ")
            )
        source_entry["name"] = raw_name or owner

        raw_app_patches_map: dict[str, list[dict]] = {}
        for raw_patch in chosen_raw_patches or []:
            compat = raw_patch.get("compatiblePackages")
            packages = (
                compat
                if isinstance(compat, dict)
                else [item["packageName"] for item in compat if item["packageName"]]
                if isinstance(compat, list)
                else []
            ) or [PACKAGE_UNIVERSAL]
            for package_name in packages:
                raw_app_patches_map.setdefault(package_name, []).append(raw_patch)

        app_first_seen_map = (
            source_entry.get("appFirstSeen") if isinstance(source_entry.get("appFirstSeen"), dict) else {}
        )
        current_apps_in_bundle: set[str] = set()

        existing_bundle = existing_bundles.get(repo_id, {})
        existing_patches = {
            patch["name"]: patch
            for patch in existing_bundle.get("patches", [])
            if isinstance(patch, dict) and patch.get("name")
        }
        bundle_first_seen = existing_bundle.get("firstSeen", now_ms)

        final_patches = []
        for patch in chosen_patches:
            compatible_packages = patch.pop("compatiblePackages", None)
            if compatible_packages:
                for compatible_package in compatible_packages:
                    package_name = compatible_package.get("packageName")
                    if package_name and package_name != PACKAGE_UNIVERSAL:
                        current_apps_in_bundle.add(package_name)
                        apps_dict.setdefault(package_name, {})
                        if (app_name := discovered_names.get(package_name)) and not apps_dict[package_name].get("name"):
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

        bundle_timestamp = source_entry["updatedAt"]
        repo_hashes = existing_hashes.get(repo_id, {})
        new_repo_hashes = {}
        app_updates_map = (
            dict(source_entry.get("appUpdates")) if isinstance(source_entry.get("appUpdates"), dict) else {}
        )

        for package_name in source_entry["appFirstSeen"]:
            raw_app_patches = raw_app_patches_map.get(package_name, [])
            cur_hash = compute_app_hash(raw_app_patches)
            new_repo_hashes[package_name] = cur_hash
            prev_hash = repo_hashes.get(package_name)

            if prev_hash is None:
                app_updates_map.setdefault(package_name, bundle_timestamp)
            elif prev_hash != cur_hash:
                app_updates_map[package_name] = bundle_timestamp

        source_entry["appUpdates"] = {
            package_name: app_updates_map[package_name]
            for package_name in source_entry["appFirstSeen"]
            if package_name in app_updates_map
        }
        all_new_hashes[repo_id] = new_repo_hashes

    for key in keys_to_remove:
        bundle_sources.pop(key, None)

    return all_new_hashes


def cleanup_orphan_files(discovered: dict) -> None:
    target_files = set()
    for url in discovered:
        source, repo = parse_repo_url(url)
        if source is not None and repo is not None:
            target_files.update(f"{bundle_file_stem(source, repo, branch)}.json" for branch in DEFAULT_BRANCHES)
    for directory in (BUNDLES_DIR, PATCHES_DIR):
        for filepath in directory.glob("*.json"):
            if filepath.name not in target_files:
                filepath.unlink()
