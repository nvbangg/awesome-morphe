import re
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import ValidationError

from common.constants import DEFAULT_BRANCHES, PACKAGE_EXAMPLE, PACKAGE_UNIVERSAL
from common.models import (
    PATCH_LIST,
    AppCompatibility,
    BranchState,
    BranchTarget,
    Patch,
    PatchOption,
    PatchTarget,
    PatchVersion,
    ProcessedPatch,
)

_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def _parse_semver(version: str) -> tuple[tuple[int, ...], int, tuple[tuple[int, int, str], ...]] | None:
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


def _is_newer_branch(candidate: BranchState, current: BranchState) -> bool:
    candidate_version = _parse_semver(candidate["version"])
    current_version = _parse_semver(current["version"])
    if candidate_version is not None and current_version is not None:
        return candidate_version > current_version
    return candidate["updatedAt"] > current["updatedAt"]


def select_repo_branch(
    source: str,
    repo: str,
    branches: Mapping[str, BranchState | None],
) -> tuple[BranchTarget | None, BranchTarget | None]:
    branch_targets: dict[str, BranchTarget] = {}
    for branch in DEFAULT_BRANCHES:
        metadata = branches.get(branch)
        if metadata:
            branch_targets[branch] = BranchTarget(source, repo, branch, metadata)
    main_target = branch_targets.get("main")
    chosen = main_target
    for branch in DEFAULT_BRANCHES[1:]:
        candidate = branch_targets.get(branch)
        if candidate and (chosen is None or _is_newer_branch(candidate.metadata, chosen.metadata)):
            chosen = candidate
    return chosen, main_target


def _iter_compatible_packages(patch: Patch) -> list[tuple[str, list[str | PatchVersion] | None, str | None]]:
    compatible_packages = patch.get("compatiblePackages")
    if isinstance(compatible_packages, dict):
        return [(package_name, versions, None) for package_name, versions in compatible_packages.items()]
    if isinstance(compatible_packages, list):
        return [
            (entry["packageName"], entry.get("targets", []), entry.get("name"))
            for entry in compatible_packages
            if entry["packageName"]
        ]
    return []


def _strip_patch(patch: Patch, discovered_names: dict[str, str]) -> ProcessedPatch:
    output: ProcessedPatch = {"name": patch["name"]}
    if desc := patch.get("description"):
        output["description"] = desc
    if category := patch.get("category"):
        output["category"] = category
    if patch.get("isPreRelease"):
        output["isPreRelease"] = True
    if patch.get("default", patch.get("use", True)) is not False:
        output["default"] = True

    if options := patch.get("options"):
        options_list: list[PatchOption] = []
        for opt in options:
            opt_entry: PatchOption = {"key": opt["key"]}
            if opt.get("title"):
                opt_entry["title"] = opt["title"]
            if opt.get("description"):
                opt_entry["description"] = opt["description"]
            options_list.append(opt_entry)
        output["options"] = options_list

    compatibility_targets: list[AppCompatibility] = []
    for package_name, versions, app_name in _iter_compatible_packages(patch):
        if app_name:
            discovered_names[package_name] = app_name
        targets: list[PatchTarget] = []
        for version_item in versions or []:
            if isinstance(version_item, str):
                targets.append({"version": version_item})
            else:
                target: PatchTarget = {"version": version_item["version"]}
                if version_item.get("isExperimental") or version_item.get("experimental"):
                    target["isExperimental"] = True
                targets.append(target)
        target_entry: AppCompatibility = {"packageName": package_name}
        if targets:
            target_entry["targets"] = targets
        compatibility_targets.append(target_entry)

    if compatibility_targets:
        output["compatiblePackages"] = compatibility_targets
    return output


def patch_packages(patch: ProcessedPatch) -> set[str]:
    packages = {
        package_name
        for item in patch.get("compatiblePackages") or []
        if isinstance(item, Mapping) and (package_name := item.get("packageName"))
    }
    return packages or {PACKAGE_UNIVERSAL}


def group_patches_by_package(patches: Iterable[ProcessedPatch]) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for patch in patches:
        if name := patch.get("name"):
            for package_name in patch_packages(patch):
                grouped.setdefault(package_name, set()).add(name)
    return grouped


def is_patch_in_main(patch: ProcessedPatch, main_patches: Mapping[str, set[str]]) -> bool:
    name = patch.get("name")
    if not name:
        return False
    return any(name in main_patches.get(package_name, ()) for package_name in patch_packages(patch))


def parse_patches_list(
    raw_patches_data: Any,
    discovered_names: dict[str, str],
    is_dev_branch: bool = False,
    main_patches: Mapping[str, set[str]] | None = None,
) -> tuple[list[ProcessedPatch] | None, str | None]:
    try:
        raw_list = PATCH_LIST.validate_python(raw_patches_data)["patches"]
    except ValidationError:
        return None, "Invalid data"
    if not raw_patches_data["patches"]:
        return None, "No patches found"

    valid_patches: list[ProcessedPatch] = []
    bundle_apps = set()
    for patch in raw_list:
        patch_dict = _strip_patch(patch, discovered_names)
        if is_dev_branch and main_patches and not is_patch_in_main(patch_dict, main_patches):
            patch_dict["isPreRelease"] = True
        bundle_apps.update(patch_packages(patch_dict))
        valid_patches.append(patch_dict)

    if not valid_patches:
        return None, "Invalid data"
    if bundle_apps == {PACKAGE_EXAMPLE}:
        return None, "Only contains `com.example.app`"

    return valid_patches, None
