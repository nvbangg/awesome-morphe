# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from application import discover
from common.constants import SOURCES_JSON_PATH
from domain.models import OfficialMetadata, SourceMap
from infrastructure.discovery import codeberg, github, gitlab, jman, official
from infrastructure.files import load_model, save_json
from infrastructure.log import append_step_summary, format_elapsed, log_group
from infrastructure.schemas import SOURCE_MAP
from presentation.reports import format_group, format_summary

SEARCH_PROVIDERS: dict[str, Callable[[], tuple[list[str], str | None]]] = {
    "jman": jman.discover,
    "github": github.discover,
    "gitlab": gitlab.discover,
    "codeberg": codeberg.discover,
}


def run(sources: SourceMap | None = None) -> OfficialMetadata | None:
    started_at = time.perf_counter()
    print("[discover] Discovering sources...")
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    with ThreadPoolExecutor(max_workers=1 + len(SEARCH_PROVIDERS)) as executor:
        catalog = executor.submit(official.fetch_catalog)
        searches = {name: executor.submit(provider) for name, provider in SEARCH_PROVIDERS.items()}
        official_data, error = catalog.result()
        results = {"official": (official.extract_urls(official_data), error)}
        results.update((name, task.result()) for name, task in searches.items())
    reports = discover.run(sources, results)
    counts = [f"{item.name}: {item.total} (+{item.added})" for item in reports if item.total]
    warnings = [
        f"[{item.name}]: {item.error or 'No sources found'}"
        for item in reports
        if item.error is not None or not item.total
    ]
    save_json(SOURCES_JSON_PATH, sources)
    sorted_warnings = sorted(warnings)
    log_group("[discover] Errors", sorted_warnings)
    summary = format_group(sorted_warnings)
    append_step_summary(format_summary("🔎 Discovery", summary, len(warnings)))
    details = f": {', '.join(counts)}" if counts else ""
    print(f"[discover] Done{details} | {format_elapsed(started_at)}")
    return official_data
