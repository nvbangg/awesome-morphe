# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from common.constants import PACKAGE_EXAMPLE, PACKAGE_UNIVERSAL
from common.models import PATCH_LIST, BranchState, Patch
from common.repositories import bundle_file_stem, get_repo_branches, parse_repo_url

_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


@dataclass(frozen=True)
class BranchTarget:
    source: str
    repo: str
    branch: str
    metadata: BranchState

    @property
    def file_stem(self) -> str:
        return bundle_file_stem(self.source, self.repo, self.branch)


def parse_semver(version: str) -> tuple[tuple[int, ...], int, tuple[tuple[int, int, str], ...]] | None:
    match = _SEMVER_RE.match(version.strip())
    if not match:
        return None
    core = [int(part) for part in match.group(1).split(".")]
    while len(core) > 1 and core[-1] == 0:
        core.pop()
    prerelease = match.group(2)
    if not prerelease:
        return (tuple(core), 1, ())
    identifiers = tuple(
        (0, int(identifier), "") if identifier.isdigit() else (1, 0, identifier.lower())
        for identifier in prerelease.split(".")
    )
    return (tuple(core), 0, identifiers)


def is_newer_branch(candidate: BranchState, current: BranchState) -> bool:
    candidate_version = parse_semver(candidate["version"])
    current_version = parse_semver(current["version"])
    if candidate_version is not None and current_version is not None:
        return candidate_version > current_version
    return candidate["updatedAt"] > current["updatedAt"]


def select_repo_branch(
    canonical_url: str,
    default_branch: str | None,
    entries: list[tuple[str, dict]],
) -> tuple[BranchTarget | None, BranchTarget | None]:
    sorted_entries = sorted(entries, key=lambda item: (item[0] != canonical_url, item[0]))
    branches = get_repo_branches(default_branch)
    branch_targets: dict[str, BranchTarget] = {}
    for branch in branches:
        for url, entry in sorted_entries:
            metadata = entry.get("branches", {}).get(branch)
            if not metadata:
                continue
            source, repo = parse_repo_url(url)
            if source is not None and repo is not None:
                branch_targets[branch] = BranchTarget(source, repo, branch, metadata)
                break
    main_target = branch_targets.get("main")
    chosen = main_target
    for branch in branches[1:]:
        candidate = branch_targets.get(branch)
        if candidate and (chosen is None or is_newer_branch(candidate.metadata, chosen.metadata)):
            chosen = candidate
    return chosen, main_target


def iter_compatible_packages(compatible_packages: Any) -> list[tuple[str, list[Any] | None, str | None]]:
    if isinstance(compatible_packages, dict):
        return [(package_name, versions, None) for package_name, versions in compatible_packages.items()]
    if isinstance(compatible_packages, list):
        return [
            (entry["packageName"], entry.get("targets", []), entry.get("name"))
            for entry in compatible_packages
            if entry["packageName"]
        ]
    return []


def strip_patch(patch: Patch, discovered_names: dict[str, str]) -> dict:
    output: dict = {"name": patch["name"]}
    if desc := patch.get("description"):
        output["description"] = desc
    if category := patch.get("category"):
        output["category"] = category
    if patch.get("isPreRelease"):
        output["isPreRelease"] = True
    if patch.get("default", patch.get("use", True)) is not False:
        output["default"] = True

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

    compatibility_targets = []
    for package_name, versions, app_name in iter_compatible_packages(patch.get("compatiblePackages")):
        if app_name:
            discovered_names[package_name] = app_name
        targets = []
        for version_item in versions or []:
            if isinstance(version_item, str):
                targets.append({"version": version_item})
            else:
                target = {"version": version_item["version"]}
                if version_item.get("isExperimental") or version_item.get("experimental"):
                    target["isExperimental"] = True
                targets.append(target)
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

    return valid_patches, None
