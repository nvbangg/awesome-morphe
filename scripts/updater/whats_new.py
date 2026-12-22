import html
import re
import unicodedata
import urllib.parse
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime

from common.constants import (
    MORPHE_SOURCES,
    PACKAGE_EXAMPLE,
    PACKAGE_UNIVERSAL,
    WHATS_NEW_JSON_PATH,
    WHATS_NEW_PATH,
)
from common.files import load_json, save_json
from common.log import append_step_summary, format_summary
from common.models import AppCompatibility, AppStore, CatalogBundle, CurrentPatchHistory, PatchHistory, RepositoryState
from common.repositories import build_repo_url, parse_repo_url
from updater.local_data import format_bundle_name

WHATS_NEW_MAX_ENTRIES = 14
DISPLAY_ITEM_LIMIT = 2
NEW_ENTRY_LIMIT = 20
EXISTING_ENTRY_LIMIT = 9
EXISTING_ITEM_LIMIT = 4
NEW_APP_THRESHOLD = 10
DEFAULT_BUNDLE_RANK = 9999
WHATS_NEW_URL = "https://awesome-morphe.pages.dev/whats-new"


def _format_app_name(package_name: str, app_metadata: AppStore) -> str:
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


def _should_show_bundle_owner(display_name: str, owner: str) -> bool:
    if not owner:
        return False
    clean_name = re.sub(r"[^a-zA-Z]", "", display_name).lower()
    clean_owner = re.sub(r"[^a-zA-Z]", "", owner).lower()
    if not clean_owner or not clean_name:
        return display_name.lower() != owner.lower()
    return not (clean_owner in clean_name or clean_name in clean_owner)


def _make_url(
    bundle_source: str | None = None,
    bundle_repo: str | None = None,
    app: str | None = None,
    patch: str | None = None,
    bundle_id: str | None = None,
) -> str:
    params = {}
    if bundle_source and bundle_repo:
        params[bundle_source] = bundle_repo
    elif bundle_id:
        params["bundle"] = bundle_id
    if app:
        params["app"] = app
    if patch:
        params["patch"] = patch
    return f"{WHATS_NEW_URL}?{urllib.parse.urlencode(params, safe='/')}" if params else ""


def _sort_packages(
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
            _format_app_name(package_name, app_metadata).lower(),
            package_name.lower(),
        ),
    )


def collect_patch_history(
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


def _build_json_diff(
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
        apps_dict = {}
        for package_name in _sort_packages(patches_dict, app_metadata, app_patch_counts):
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


def _html_text(text: str) -> str:
    return html.escape(" ".join(text.splitlines()))


def _html_link(label: str, url: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{_html_text(label)}</a>'


def _render_patches(
    package_name: str,
    patches: Iterable[str],
    limit: int = DISPLAY_ITEM_LIMIT,
) -> list[str]:
    sorted_patches = sorted(patches)
    total_patches = len(sorted_patches)
    lines = []
    display_count = total_patches if total_patches <= limit + 1 else limit

    for patch_name in sorted_patches[:display_count]:
        patch_url = _make_url(app=package_name, patch=patch_name)
        lines.append(f"    + 🧩 {_html_link(patch_name, patch_url)}")

    if total_patches > display_count:
        remaining_count = total_patches - display_count
        lines.append(f"    + <i>...and {remaining_count} more patches</i>")

    return lines


def _generate_html(
    json_diff: dict,
    old_history: PatchHistory,
    app_metadata: AppStore,
    bundle_names: dict[str, str],
    app_patch_counts: dict[str, int],
    bundle_urls: dict[str, str],
) -> str:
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

    if not new_bundle_ids and not new_apps_map and not existing_apps_new_patches_map:
        return ""

    html_sections = [f'✨ <a href="{html.escape(WHATS_NEW_URL, quote=True)}"><i>View full changelog</i></a>']

    if new_bundle_ids:
        bundle_lines = []
        for repo_id in new_bundle_ids:
            source, repo_path = parse_repo_url(bundle_urls[repo_id])
            if not source or not repo_path:
                continue
            display_name = bundle_names.get(repo_id) or repo_path.split("/")[-1]
            owner = repo_path.split("/")[0]
            owner_suffix = f" (by {owner})" if _should_show_bundle_owner(display_name, owner) else ""
            morphe_source = source if source in MORPHE_SOURCES else None
            bundle_url = _make_url(morphe_source, repo_path, bundle_id=repo_id)
            bundle_lines.append(f"+ 📦 (✨New) {_html_link(display_name, bundle_url)}{_html_text(owner_suffix)}")
        remaining_count = len(bundle_lines) - NEW_ENTRY_LIMIT
        if remaining_count > 0:
            bundle_lines = bundle_lines[:NEW_ENTRY_LIMIT]
            bundle_label = "bundle" if remaining_count == 1 else "bundles"
            bundle_lines.append(f"- <i>...and {remaining_count} more {bundle_label}</i>")
        html_sections.append("\n".join(bundle_lines))

    if new_apps_map:
        app_lines = []
        is_compact = len(new_apps_map) > NEW_APP_THRESHOLD
        sorted_new_packages = _sort_packages(new_apps_map, app_metadata, app_patch_counts)
        for package_name in sorted_new_packages[:NEW_ENTRY_LIMIT]:
            app_name = _format_app_name(package_name, app_metadata)
            app_url = _make_url(app=package_name)
            app_lines.append(f"+ 📱 (✨New) {_html_link(app_name, app_url)}")
            if not is_compact:
                app_lines.extend(_render_patches(package_name, new_apps_map[package_name].values()))
        remaining_count = len(sorted_new_packages) - NEW_ENTRY_LIMIT
        if remaining_count > 0:
            app_label = "app" if remaining_count == 1 else "apps"
            app_lines.append(f"- <i>...and {remaining_count} more {app_label}</i>")
        html_sections.append("\n".join(app_lines))

    if existing_apps_new_patches_map:
        app_lines = []
        sorted_packages = _sort_packages(existing_apps_new_patches_map, app_metadata, app_patch_counts)
        total_apps = len(sorted_packages)
        display_count = total_apps if total_apps <= EXISTING_ENTRY_LIMIT + 1 else EXISTING_ENTRY_LIMIT

        for package_name in sorted_packages[:display_count]:
            app_name = _format_app_name(package_name, app_metadata)
            app_lines.append(f"- 📱 {_html_text(app_name)}")
            app_lines.extend(
                _render_patches(
                    package_name,
                    existing_apps_new_patches_map[package_name].values(),
                    EXISTING_ITEM_LIMIT,
                )
            )

        if total_apps > display_count:
            remaining_count = total_apps - display_count
            app_lines.append(f"- <i>...and {remaining_count} more apps</i>")

        html_sections.append("\n".join(app_lines))

    return "\n\n".join(html_sections)


def _report_status(message: str) -> None:
    print(f"[whats-new] {message}")
    append_step_summary(format_summary("🆕 What's New:", f"- {message}"))


def generate(
    current_bundles: CurrentPatchHistory,
    old_history: PatchHistory,
    bundles: Mapping[str, CatalogBundle],
    app_metadata: AppStore,
    repos: Mapping[str, RepositoryState],
) -> PatchHistory:
    WHATS_NEW_PATH.unlink(missing_ok=True)
    whats_new_data = load_json(WHATS_NEW_JSON_PATH, [])
    bundle_names: dict[str, str] = {}
    bundle_order: dict[str, int] = {}
    bundle_urls: dict[str, str] = {}
    for repo_id, bundle in bundles.items():
        repo = repos[repo_id]
        branch = repo["branches"][bundle.get("branch", "main")]
        assert branch is not None
        repo_url = build_repo_url(repo_id.split(":", 1)[0], repo["repo"])
        assert repo_url is not None
        bundle_urls[repo_id] = repo_url
        bundle_names[repo_id] = format_bundle_name(branch["name"], repo["repo"].split("/", 1)[0])
        bundle_order[repo_id] = bundle["hotRank"]

    current_time = datetime.now(UTC)
    today_str = current_time.strftime(f"%B {current_time.day}, %Y")

    new_bundles = {
        repo_id: {package_name: sorted(patches) for package_name, patches in sorted(bundle_apps.items())}
        for repo_id, bundle_apps in current_bundles.items()
    }
    app_patch_counts: Counter[str] = Counter()
    for bundle_apps in new_bundles.values():
        for package_name, patches in bundle_apps.items():
            app_patch_counts[package_name] += len(patches)
    json_diff = _build_json_diff(
        old_history,
        new_bundles,
        app_metadata,
        bundle_order,
        app_patch_counts,
    )

    if not json_diff:
        info_message = "No changes detected in patch bundles. Skipping What's New generation."
        _report_status(info_message)
        return old_history

    latest_entry = whats_new_data[0] if whats_new_data else {}
    if latest_entry.get("date") == today_str:
        warning_message = (
            f"Date '{today_str}' already exists in `{WHATS_NEW_JSON_PATH.name}`. Skipping What's New generation."
        )
        _report_status(warning_message)
        return old_history

    generated_notification = False
    if html_str := _generate_html(
        json_diff,
        old_history,
        app_metadata,
        bundle_names,
        app_patch_counts,
        bundle_urls,
    ):
        WHATS_NEW_PATH.parent.mkdir(parents=True, exist_ok=True)
        WHATS_NEW_PATH.write_text(html_str + "\n", encoding="utf-8")
        generated_notification = True
    else:
        info_message = f"No new patches or apps to announce. Skipped `{WHATS_NEW_PATH.name}` generation."
        _report_status(info_message)

    whats_new_data.insert(
        0,
        {
            "date": today_str,
            "bundles": {repo_id: {"repoUrl": bundle_urls[repo_id], **diff} for repo_id, diff in json_diff.items()},
        },
    )
    save_json(WHATS_NEW_JSON_PATH, whats_new_data[:WHATS_NEW_MAX_ENTRIES], compact_items=True)
    suffix = f", generated {WHATS_NEW_PATH.name}" if generated_notification else " (no new announcements)"
    print(f"[whats-new] Updated {WHATS_NEW_JSON_PATH.name}{suffix}")

    return {**old_history, **new_bundles}
