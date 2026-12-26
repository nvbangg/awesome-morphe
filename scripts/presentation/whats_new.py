import html
import re
import urllib.parse
from collections.abc import Iterable, Mapping

from common.constants import MORPHE_SOURCES
from domain.models import AppStore, PatchHistory
from domain.patch_history import announcements, format_app_name, sort_packages

DISPLAY_ITEM_LIMIT = 2
NEW_ENTRY_LIMIT = 20
EXISTING_ENTRY_LIMIT = 9
EXISTING_ITEM_LIMIT = 4
NEW_APP_THRESHOLD = 10
WHATS_NEW_URL = "https://awesome-morphe.pages.dev/whats-new"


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


def render_notification(
    json_diff: dict,
    old_history: PatchHistory,
    app_metadata: AppStore,
    bundle_names: dict[str, str],
    app_patch_counts: dict[str, int],
    bundle_targets: Mapping[str, tuple[str, str]],
) -> str:
    new_bundle_ids, new_apps_map, existing_apps_new_patches_map = announcements(json_diff, old_history)
    if not new_bundle_ids and not new_apps_map and not existing_apps_new_patches_map:
        return ""

    html_sections = [f'✨ <a href="{html.escape(WHATS_NEW_URL, quote=True)}"><i>View full changelog</i></a>']

    if new_bundle_ids:
        bundle_lines = []
        for repo_id in new_bundle_ids:
            source, repo_path = bundle_targets[repo_id]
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
        sorted_new_packages = sort_packages(new_apps_map, app_metadata, app_patch_counts)
        for package_name in sorted_new_packages[:NEW_ENTRY_LIMIT]:
            app_name = format_app_name(package_name, app_metadata)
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
        sorted_packages = sort_packages(existing_apps_new_patches_map, app_metadata, app_patch_counts)
        total_apps = len(sorted_packages)
        display_count = total_apps if total_apps <= EXISTING_ENTRY_LIMIT + 1 else EXISTING_ENTRY_LIMIT

        for package_name in sorted_packages[:display_count]:
            app_name = format_app_name(package_name, app_metadata)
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


def format_message(title: str, content: str) -> str:
    return f"<b>{html.escape(title)}</b>\n\n{content}"
