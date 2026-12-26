from collections.abc import Iterable, Mapping

from application.ports import ReadPatches
from domain.branches import select_repo_branch
from domain.models import (
    AppStore,
    BranchTarget,
    BundleCatalog,
    BundleWorkspace,
    PatchHistory,
    RepositoryMap,
)
from domain.patches import (
    apply_branch_metadata,
    copy_saved_patches,
    ensure_apps,
    group_patches_by_package,
    is_patch_in_main,
    restore_cached_bundle,
    update_app_timestamps,
    update_patches,
)
from domain.repositories import build_repo_url


def _read_main_patches(target: BranchTarget, read_patches: ReadPatches) -> dict[str, set[str]] | None:
    incoming = read_patches(target)
    return group_patches_by_package(incoming.patches) if incoming.status == "ok" and incoming.patches else None


def _serialize_main_patches(main_patches: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    return {package_name: sorted(names) for package_name, names in sorted(main_patches.items())}


def prepare_patches(
    bundle_sources: dict[str, BundleWorkspace],
    apps_dict: AppStore,
    repos_data: RepositoryMap,
    errors: list[str],
    existing_bundles: BundleCatalog,
    existing_main_patches: PatchHistory,
    read_patches: ReadPatches,
    now_ms: int,
) -> PatchHistory:
    keys_to_remove = []
    all_new_main_patches: PatchHistory = {}

    for repo_id, source_entry in bundle_sources.items():
        source = repo_id.split(":", 1)[0]
        repo = source_entry["repo"]
        owner = repo.split("/", 1)[0]
        repo_metadata = repos_data[repo_id]

        chosen, main_target = select_repo_branch(
            source,
            repo,
            repo_metadata.get("branches", {}),
        )
        if chosen is None:
            keys_to_remove.append(repo_id)
            continue

        existing_bundle = existing_bundles.get(repo_id)
        existing_patches = existing_bundle.get("patches", []) if existing_bundle else []
        apply_branch_metadata(source_entry, owner, chosen, main_target is None)

        incoming = read_patches(chosen)
        patches = incoming.patches
        if incoming.status != "ok" or not patches:
            if existing_bundle is None or not existing_patches:
                keys_to_remove.append(repo_id)
                if incoming.error:
                    errors.append(f"{build_repo_url(source, repo)} ({chosen.branch}) | {incoming.error}")
                continue
            if incoming.status == "missing" and existing_bundle.get("branch", "main") == chosen.branch:
                updated_main_patches = (
                    _read_main_patches(main_target, read_patches)
                    if chosen.branch != "main" and main_target is not None
                    else None
                )
                restored_patches = copy_saved_patches(existing_bundle)
                source_entry["patches"] = restored_patches
                ensure_apps(apps_dict, source_entry)
                if updated_main_patches is not None:
                    for patch in restored_patches:
                        if not is_patch_in_main(patch, updated_main_patches):
                            patch["isPreRelease"] = True
                        else:
                            patch.pop("isPreRelease", None)
                    update_app_timestamps(
                        source_entry,
                        restored_patches,
                        existing_patches,
                        existing_bundle.get("appFirstSeen", {}),
                    )
                    all_new_main_patches[repo_id] = _serialize_main_patches(updated_main_patches)
                    continue
            elif not restore_cached_bundle(source_entry, existing_bundle, apps_dict, repo_metadata, owner):
                keys_to_remove.append(repo_id)
                continue
            if repo_id in existing_main_patches and source_entry["branch"] != "main" and main_target is not None:
                all_new_main_patches[repo_id] = _serialize_main_patches(existing_main_patches[repo_id])
            continue

        main_patches: dict[str, set[str]] | None = None
        if chosen.branch != "main" and main_target is not None:
            main_patches = _read_main_patches(main_target, read_patches)
            if main_patches is None and repo_id in existing_main_patches:
                main_patches = {
                    package_name: set(names) for package_name, names in existing_main_patches[repo_id].items()
                }
            elif (
                main_patches is None and existing_bundle is not None and existing_bundle.get("branch", "main") == "main"
            ):
                main_patches = group_patches_by_package(existing_patches)

        if chosen.branch != "main" and main_patches:
            patches = [
                patch if is_patch_in_main(patch, main_patches) else {**patch, "isPreRelease": True} for patch in patches
            ]
        update_patches(source_entry, apps_dict, patches, incoming.names, existing_bundle, existing_patches, now_ms)
        if chosen.branch != "main" and main_target is not None and main_patches is not None:
            all_new_main_patches[repo_id] = _serialize_main_patches(main_patches)

    for key in keys_to_remove:
        bundle_sources.pop(key, None)

    return all_new_main_patches
