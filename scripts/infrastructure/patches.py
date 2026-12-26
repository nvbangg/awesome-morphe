import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from application.ports import BranchFetchResult, PatchInput
from common.constants import PATCHES_DIR
from domain.models import AppCompatibility, BranchTarget, PatchOption, PatchTarget, ProcessedPatch
from domain.patches import apply_patch_rules
from infrastructure.files import load_json
from infrastructure.repositories.urls import target_name
from infrastructure.schemas import PATCH_LIST, Patch, PatchVersion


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


def parse_patches_list(
    raw_patches_data: Any,
    discovered_names: dict[str, str],
) -> tuple[list[ProcessedPatch] | None, str | None]:
    try:
        raw_list = PATCH_LIST.validate_python(raw_patches_data)["patches"]
    except ValidationError:
        return None, "Invalid data"
    if not raw_patches_data["patches"]:
        return None, "No patches found"

    patches = [_strip_patch(patch, discovered_names) for patch in raw_list]
    return apply_patch_rules(patches)


def read_patches(target: BranchTarget) -> PatchInput:
    list_file = PATCHES_DIR / f"{target_name(target)}.json"
    if not list_file.is_file():
        return PatchInput(status="missing", error="Missing `patches-list.json`")
    try:
        raw = load_json(list_file)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return PatchInput(status="missing", error="Invalid data")
    if not isinstance(raw, dict):
        return PatchInput(status="missing", error="Invalid data")
    names: dict[str, str] = {}
    patches, error = parse_patches_list(raw, names)
    if not patches:
        return PatchInput(status="invalid", names=names, error=error)
    return PatchInput(status="ok", patches=patches, names=names, error=error)


def prepare_downloads(patches_dir: Path, mpp_dir: Path) -> None:
    patches_dir.mkdir(parents=True, exist_ok=True)
    for stale_file in patches_dir.glob("*.json"):
        stale_file.unlink()
    mpp_dir.mkdir(parents=True, exist_ok=True)
    for stale_file in mpp_dir.glob("*.mpp"):
        stale_file.unlink()


def save_downloads(pending: list[BranchFetchResult], patches_dir: Path, mpp_dir: Path) -> None:
    for result in pending:
        if result.mpp_content is not None:
            (mpp_dir / f"{target_name(result)}.mpp").write_bytes(result.mpp_content)
            result.mpp_content = None
        if result.patches_content is not None:
            (patches_dir / f"{target_name(result)}.json").write_bytes(result.patches_content)
            result.patches_content = None
