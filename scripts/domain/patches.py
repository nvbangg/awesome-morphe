from collections.abc import Iterable, Mapping

from common.constants import PACKAGE_EXAMPLE, PACKAGE_UNIVERSAL
from domain.catalog import format_bundle_name
from domain.models import AppStore, BranchTarget, BundleWorkspace, CatalogBundle, ProcessedPatch, RepositoryState


def _patch_packages(patch: ProcessedPatch) -> set[str]:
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
            for package_name in _patch_packages(patch):
                grouped.setdefault(package_name, set()).add(name)
    return grouped


def is_patch_in_main(patch: ProcessedPatch, main_patches: Mapping[str, set[str]]) -> bool:
    name = patch.get("name")
    if not name:
        return False
    return any(name in main_patches.get(package_name, ()) for package_name in _patch_packages(patch))


def apply_patch_rules(
    patches: list[ProcessedPatch],
) -> tuple[list[ProcessedPatch] | None, str | None]:
    if not patches:
        return None, "Invalid data"
    bundle_apps = set()
    for patch in patches:
        bundle_apps.update(_patch_packages(patch))
    if bundle_apps == {PACKAGE_EXAMPLE}:
        return None, "Only contains `com.example.app`"
    return patches, None


def _app_patch_snapshots(
    patches: list[ProcessedPatch],
    app_packages: Iterable[str],
) -> dict[str, list[ProcessedPatch]]:
    app_patches_map: dict[str, list[ProcessedPatch]] = {}
    for patch in patches:
        comparable = patch.copy()
        comparable.pop("firstSeen", None)
        packages = [item["packageName"] for item in patch.get("compatiblePackages") or [] if item.get("packageName")]
        for package_name in packages or [PACKAGE_UNIVERSAL]:
            app_patches_map.setdefault(package_name, []).append(comparable)
    return {
        package_name: sorted(app_patches_map.get(package_name, []), key=lambda patch: patch["name"])
        for package_name in app_packages
    }


def copy_saved_patches(existing_bundle: CatalogBundle | None) -> list[ProcessedPatch]:
    if existing_bundle is None:
        return []
    return [patch.copy() for patch in existing_bundle.get("patches", [])]


def apply_branch_metadata(
    source_entry: BundleWorkspace,
    owner: str,
    chosen: BranchTarget,
    is_prerelease: bool,
) -> None:
    source_entry["isPreRelease"] = is_prerelease
    source_entry["branch"] = chosen.branch
    source_entry["updatedAt"] = chosen.metadata["updatedAt"]
    source_entry["name"] = format_bundle_name(chosen.metadata["name"], owner)


def ensure_apps(apps_dict: AppStore, source_entry: BundleWorkspace) -> None:
    for package_name in source_entry.get("appFirstSeen", {}):
        apps_dict.setdefault(package_name, {})


def restore_cached_bundle(
    source_entry: BundleWorkspace,
    existing_bundle: CatalogBundle,
    apps_dict: AppStore,
    repo_metadata: RepositoryState,
    owner: str,
) -> bool:
    branch = existing_bundle.get("branch", "main")
    metadata = repo_metadata.get("branches", {}).get(branch)
    if metadata is None:
        return False
    apply_branch_metadata(
        source_entry,
        owner,
        BranchTarget(source_entry["source"], source_entry["repo"], branch, metadata),
        bool(existing_bundle.get("isPreRelease")),
    )
    source_entry["patches"] = copy_saved_patches(existing_bundle)
    ensure_apps(apps_dict, source_entry)
    return True


def update_app_timestamps(
    source_entry: BundleWorkspace,
    patches: list[ProcessedPatch],
    previous_patches: list[ProcessedPatch],
    previous_app_packages: Iterable[str],
) -> None:
    bundle_timestamp = source_entry["updatedAt"]
    prev_snapshots = _app_patch_snapshots(previous_patches, previous_app_packages)
    new_snapshots = _app_patch_snapshots(patches, source_entry["appFirstSeen"])
    app_updates_map = dict(source_entry.get("appUpdates", {}))
    for package_name, current_patches in new_snapshots.items():
        previous = prev_snapshots.get(package_name)
        if previous is None:
            app_updates_map.setdefault(package_name, bundle_timestamp)
        elif previous != current_patches:
            app_updates_map[package_name] = bundle_timestamp
    source_entry["appUpdates"] = {
        package_name: app_updates_map[package_name]
        for package_name in source_entry["appFirstSeen"]
        if package_name in app_updates_map
    }


def update_patches(
    source_entry: BundleWorkspace,
    apps_dict: AppStore,
    patches: list[ProcessedPatch],
    discovered_names: dict[str, str],
    existing_bundle: CatalogBundle | None,
    existing_patches: list[ProcessedPatch],
    now_ms: int,
) -> None:
    app_first_seen_map = dict(source_entry.get("appFirstSeen", {}))
    current_apps_in_bundle: set[str] = set()
    bundle_first_seen = (existing_bundle or {}).get("firstSeen", now_ms)
    existing_patch_first_seen: dict[tuple[str, str], int] = {}
    for existing_patch in existing_patches:
        if existing_name := existing_patch.get("name"):
            saved_first_seen = existing_patch.get("firstSeen", bundle_first_seen)
            for package_name in _patch_packages(existing_patch):
                key = (package_name, existing_name)
                if key not in existing_patch_first_seen or saved_first_seen < existing_patch_first_seen[key]:
                    existing_patch_first_seen[key] = saved_first_seen

    final_patches: list[ProcessedPatch] = []
    for patch in patches:
        patch = patch.copy()
        packages_for_patch = _patch_packages(patch)
        compatible_packages = patch.pop("compatiblePackages", None)
        if compatible_packages:
            for compatible_package in compatible_packages:
                package_name = compatible_package.get("packageName")
                if package_name:
                    current_apps_in_bundle.add(package_name)
                    apps_dict.setdefault(package_name, {})
                    if (app_name := discovered_names.get(package_name)) and apps_dict[package_name].get("name") is None:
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

        ordered_patch: ProcessedPatch = {"name": patch_name}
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
    ensure_apps(apps_dict, source_entry)
    update_app_timestamps(
        source_entry,
        final_patches,
        existing_patches,
        (existing_bundle or {}).get("appFirstSeen", {}),
    )
