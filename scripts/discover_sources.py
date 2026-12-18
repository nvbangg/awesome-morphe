# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from concurrent.futures import ThreadPoolExecutor

from common.constants import SOURCES_JSON_PATH
from common.files import save_json
from common.log import append_step_summary, format_elapsed, format_summary, report_group
from common.models import SOURCE_MAP, SourceMap, load_model
from discovery import codeberg, github, gitlab, jman, official

PROVIDERS = {
    "official": official,
    "jman": jman,
    "github": github,
    "gitlab": gitlab,
    "codeberg": codeberg,
}


def run(sources: SourceMap | None = None) -> None:
    started_at = time.perf_counter()
    print("[discover] Discovering sources...")
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    warnings = []
    counts = []
    with ThreadPoolExecutor(max_workers=len(PROVIDERS)) as executor:
        futures = {name: executor.submit(module.discover) for name, module in PROVIDERS.items()}
        for name, future in futures.items():
            discovered, error = future.result()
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
    details = f"{', '.join(counts)} -> " if counts else ""
    print(f"[discover] Done: {details}{len(sources)} total ({format_elapsed(started_at)})")
