import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping

from common.constants import PACKAGE_EXAMPLE, PACKAGE_UNIVERSAL
from domain.models import AppCompatibility, AppStore, CatalogBundle, PatchHistory

DEFAULT_BUNDLE_RANK = 9999


def format_app_name(package_name: str, app_metadata: AppStore) -> str:
    return app_metadata.get(package_name, {}).get("name") or package_name


def _normalize_patch_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).lower()
    text = re.sub(r"['\"\u2018\u2019\u201c\u201d`\u300c\u300d\u300e\u300f]", "", text)
    text = re.sub(
        r"[-_\u2010-\u2015:\(\)\[\]\{\}\u3010\u3011\u3008-\u300f,;!/|\\~?。、]",
        " ",
        text,
    )
    return " ".join(text.split())


def sort_packages(
    packages: Iterable[str],
    app_metadata: AppStore,
    app_patch_counts: dict[str, int],
) -> list[str]:
    return sorted(
        packages,
        key=lambda package_name: (
            1 if package_name == PACKAGE_UNIVERSAL else 0,
            -(app_metadata.get(package_name, {}).get("installs") or 0),
            -app_patch_counts[package_name],
            format_app_name(package_name, app_metadata).lower(),
            package_name.lower(),
        ),
    )


def _collect_patch_history(
    bundle_apps: dict[str, set[str]],
    patch_name: str,
    compatibility: list[AppCompatibility] | None,
) -> None:
    package_names = {
        package_name
        for item in compatibility or []
        if (package_name := item.get("packageName"))
        and (
            package_name == PACKAGE_UNIVERSAL
            or ("." in package_name and " " not in package_name and package_name != PACKAGE_EXAMPLE)
        )
    }
    for package_name in package_names or {PACKAGE_UNIVERSAL}:
        bundle_apps.setdefault(package_name, set()).add(patch_name)


def _diff(
    old_bundles: PatchHistory,
    new_bundles: PatchHistory,
    app_metadata: AppStore,
    bundle_order: dict[str, int],
    app_patch_counts: dict[str, int],
) -> dict:
    json_diff: dict = {}

    for repo_id, patches_dict in sorted(
        new_bundles.items(),
        key=lambda item: bundle_order.get(item[0], DEFAULT_BUNDLE_RANK),
    ):
        old_patches_dict = old_bundles.get(repo_id, {})
        if old_patches_dict == patches_dict:
            continue
        apps_dict = {}
        for package_name in sort_packages(patches_dict, app_metadata, app_patch_counts):
            if package_name not in old_patches_dict:
                apps_dict[package_name] = {
                    "patches": patches_dict[package_name],
                    "isNew": True,
                }
            elif added_patches := set(patches_dict[package_name]) - set(old_patches_dict[package_name]):
                apps_dict[package_name] = {"patches": sorted(added_patches)}

        if apps_dict:
            json_diff[repo_id] = {"apps": apps_dict}
            if repo_id not in old_bundles:
                json_diff[repo_id]["isNew"] = True
    return json_diff


def announcements(
    json_diff: dict, old_history: PatchHistory
) -> tuple[list[str], dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    changed_apps = {package_name for bundle_data in json_diff.values() for package_name in bundle_data.get("apps", {})}
    known_patches_by_app: dict[str, set[str]] = {}
    for bundle in old_history.values():
        for package_name, patches in bundle.items():
            if package_name in changed_apps:
                known_patches_by_app.setdefault(package_name, set()).update(
                    _normalize_patch_name(patch_name) for patch_name in patches
                )

    new_bundle_ids = [repo_id for repo_id, data in json_diff.items() if data.get("isNew", False)]

    new_apps_map: dict[str, dict[str, str]] = {}
    existing_apps_new_patches_map: dict[str, dict[str, str]] = {}

    for bundle_data in json_diff.values():
        is_new_bundle = bundle_data.get("isNew", False)
        apps_data = bundle_data.get("apps", {})
        for package_name, app_data in apps_data.items():
            patches = app_data.get("patches", [])
            is_new_app_in_bundle = app_data.get("isNew", False)

            if (
                not is_new_bundle
                and is_new_app_in_bundle
                and package_name in known_patches_by_app
                and package_name != PACKAGE_UNIVERSAL
            ):
                continue

            if not patches:
                continue

            if package_name not in known_patches_by_app:
                target_map = new_apps_map.setdefault(package_name, {})
                for patch_name in patches:
                    target_map.setdefault(_normalize_patch_name(patch_name), patch_name)
            else:
                known_set = known_patches_by_app[package_name]
                for patch_name in patches:
                    normalized_name = _normalize_patch_name(patch_name)
                    if normalized_name not in known_set:
                        target_map = existing_apps_new_patches_map.setdefault(package_name, {})
                        target_map.setdefault(normalized_name, patch_name)

    return new_bundle_ids, new_apps_map, existing_apps_new_patches_map


def changes(
    bundles: Mapping[str, CatalogBundle], old_history: PatchHistory, app_metadata: AppStore
) -> tuple[PatchHistory, dict, dict[str, int]]:
    bundle_order = {key: bundle["hotRank"] for key, bundle in bundles.items()}
    new_bundles: PatchHistory = {}
    for repo_id, bundle in bundles.items():
        apps: dict[str, set[str]] = {}
        for patch in bundle["patches"]:
            _collect_patch_history(apps, patch["name"], patch.get("compatiblePackages"))
        if apps:
            new_bundles[repo_id] = {package: sorted(names) for package, names in sorted(apps.items())}
    app_patch_counts: Counter[str] = Counter()
    for bundle_apps in new_bundles.values():
        for package_name, patches in bundle_apps.items():
            app_patch_counts[package_name] += len(patches)
    json_diff = _diff(
        old_history,
        new_bundles,
        app_metadata,
        bundle_order,
        app_patch_counts,
    )

    return new_bundles, json_diff, app_patch_counts
