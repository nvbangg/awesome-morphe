# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from datetime import UTC, datetime
from typing import Any

from application import update
from application.ports import UpdatePorts
from common.constants import (
    APPS_JSON_PATH,
    BUNDLES_JSON_PATH,
    CUSTOM_JSON_PATH,
    MILLISECONDS_PER_SECOND,
    REPOS_JSON_PATH,
    SOURCES_JSON_PATH,
    STATE_PATH,
)
from domain.models import AppStore, BundleCatalog, OfficialMetadata, PatchHistory, RepositoryMap, SourceMap, UpdateState
from infrastructure import changelog, google_play, patches
from infrastructure.compatibility import restore_catalog, store_catalog
from infrastructure.discovery import official
from infrastructure.files import load_json, load_model, save_json
from infrastructure.images import fetch_icon_colors, normalize_image_url
from infrastructure.log import append_step_summary, format_elapsed, log_group
from infrastructure.schemas import REPOSITORY_MAP, SOURCE_MAP, SOURCES, UPDATE_STATE
from presentation.reports import format_group, format_summary, incomplete_apps_report
from presentation.whats_new import render_notification

_UNSET: Any = object()


def _update_ports() -> UpdatePorts:
    return UpdatePorts(
        patches.read_patches,
        google_play.fetch_apps,
        normalize_image_url,
        fetch_icon_colors,
        lambda: int(time.time() * MILLISECONDS_PER_SECOND),
    )


def _report_status(message: str) -> None:
    print(f"[whats-new] {message}")
    append_step_summary(format_summary("🆕 What's New:", f"- {message}"))


def _daily_output(result: update.UpdateResult) -> tuple[list[dict], str, PatchHistory]:
    change = result.changelog
    assert change is not None
    changelog.clear_notification()
    entries = changelog.read_history()
    now = datetime.now(UTC)
    today = now.strftime(f"%B {now.day}, %Y")
    decision = change.decision(today, entries[0].get("date") if entries else None)
    if decision == "unchanged":
        _report_status("No changes detected in patch bundles. Skipping What's New generation.")
        return [], "", result.history
    if decision == "duplicate":
        _report_status(
            f"Date '{today}' already exists in `{changelog.WHATS_NEW_JSON_PATH.name}`. Skipping What's New generation."
        )
        return [], "", result.history
    html = render_notification(
        change.diff,
        result.history,
        result.apps,
        change.names,
        change.counts,
        change.repos,
    )
    if not html:
        _report_status(f"No new patches or apps to announce. Skipped `{changelog.WHATS_NEW_PATH.name}` generation.")
    entries.insert(
        0, {"date": today, "bundles": {key: {"repoUrl": change.urls[key], **diff} for key, diff in change.diff.items()}}
    )
    return entries, html, change.history


def run(
    daily: bool = False,
    sources: SourceMap | None = None,
    repos: RepositoryMap | None = None,
    state: UpdateState | None = None,
    *,
    official_data: OfficialMetadata | None = _UNSET,
    existing_bundles: dict[str, Any] | None = None,
) -> None:
    started_at = time.perf_counter()
    mode_suffix = " (daily)" if daily else ""
    print(f"[update] Updating catalog{mode_suffix}...")
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    if repos is None:
        repos = load_model(REPOS_JSON_PATH, REPOSITORY_MAP)
    custom = load_model(CUSTOM_JSON_PATH, SOURCES)
    if state is None:
        state = load_model(STATE_PATH, UPDATE_STATE)
    raw_bundles = load_json(BUNDLES_JSON_PATH) if existing_bundles is None else existing_bundles
    restored_bundles: BundleCatalog = restore_catalog(raw_bundles)
    apps_dict: AppStore = load_json(APPS_JSON_PATH)
    if official_data is _UNSET:
        official_data, _ = official.fetch_catalog()

    result = update.run(
        daily, sources, repos, state, custom, restored_bundles, apps_dict, official_data, _update_ports()
    )
    bundles_data = store_catalog(result.bundles)
    save_json(BUNDLES_JSON_PATH, bundles_data)
    save_json(APPS_JSON_PATH, result.apps)
    sorted_errors = sorted(result.errors, key=str.lower)
    app_issues = incomplete_apps_report(result.apps, result.active)
    log_group("[update] Errors", sorted_errors)
    log_group("[update] Incomplete Apps", app_issues)
    log_group("[update] Ignored logs", sorted(result.ignored, key=str.lower))
    errors_summary = format_group(sorted_errors)
    apps_summary = format_group(app_issues, "Incomplete Apps")
    summary_body = "\n\n".join(filter(None, (errors_summary, apps_summary)))
    append_step_summary(format_summary("🔄 Update", summary_body, len(result.errors)))

    history_data = result.history
    if daily:
        entries, html, history_data = _daily_output(result)
        changelog.write_history(entries, html)
        if entries:
            suffix = f", generated {changelog.WHATS_NEW_PATH.name}" if html else " (no new announcements)"
            print(f"[whats-new] Updated {changelog.WHATS_NEW_JSON_PATH.name}{suffix}")
    state["history"] = dict(sorted(history_data.items()))
    state["mainPatches"] = dict(sorted(result.main_patches.items()))
    save_json(STATE_PATH, state)
    print(
        f"[update] Done: {len(bundles_data)} bundles and {len(result.active)} apps saved | {format_elapsed(started_at)}"
    )
