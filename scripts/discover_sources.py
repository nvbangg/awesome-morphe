# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from common.constants import SOURCES_JSON_PATH
from common.files import load_model, save_json
from common.log import append_step_summary, format_elapsed, format_summary, report_group
from common.models import SOURCE_MAP, OfficialMetadata, SourceMap
from discovery import codeberg, github, gitlab, jman, official

PROVIDERS: dict[str, Any] = {
    "official": official,
    "jman": jman,
    "github": github,
    "gitlab": gitlab,
    "codeberg": codeberg,
}


def _run_provider(name: str, module: Any) -> tuple[list[str], str | None, OfficialMetadata | None]:
    if name == "official":
        data, error = module.fetch_catalog()
        return official.extract_urls(data), error, data
    discovered, error = module.discover()
    return discovered, error, None


def run(sources: SourceMap | None = None) -> OfficialMetadata | None:
    started_at = time.perf_counter()
    print("[discover] Discovering sources...")
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    warnings = []
    counts = []
    official_data: OfficialMetadata | None = None
    with ThreadPoolExecutor(max_workers=max(1, len(PROVIDERS))) as executor:
        futures = {name: executor.submit(_run_provider, name, module) for name, module in PROVIDERS.items()}
        for name, future in futures.items():
            discovered, error, provider_data = future.result()
            if name == "official":
                official_data = provider_data
            if discovered:
                urls = {url.lower() for url in discovered}
                added_count = len(urls - sources.keys())
                for url in sorted(urls):
                    sources.setdefault(url, {})
                counts.append(f"{name}: {len(urls)} (+{added_count})")
            if error is not None or not discovered:
                warnings.append(f"[{name}]: {error or 'No sources found'}")

    ordered = dict(sorted(sources.items()))
    sources.clear()
    sources.update(ordered)
    save_json(SOURCES_JSON_PATH, sources)
    summary = report_group("discover", "Errors", sorted(warnings))
    append_step_summary(format_summary("🔎 Discovery", summary, len(warnings)))
    details = f": {', '.join(counts)}" if counts else ""
    print(f"[discover] Done{details} | {format_elapsed(started_at)}")
    return official_data
