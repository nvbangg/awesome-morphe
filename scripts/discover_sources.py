# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor

from common.constants import REPOS_JSON_PATH
from common.files import load_json, save_json
from common.log import append_step_summary, format_elapsed, format_summary, report_group, start_timer
from common.models import REPOSITORY_REGISTRY, RepositoryRegistry
from discovery import codeberg, github, gitlab, official

SEARCH_PROVIDERS = {
    "github": github,
    "gitlab": gitlab,
    "codeberg": codeberg,
}


def run(registry: RepositoryRegistry | None = None) -> dict:
    started_at = start_timer()
    print("[discover] Discovering sources...")
    if registry is None:
        registry = load_json(REPOS_JSON_PATH)
        REPOSITORY_REGISTRY.validate_python(registry)
    sources = registry["sources"]
    warnings = []
    counts = []
    official_data: dict = {}
    with ThreadPoolExecutor(max_workers=len(SEARCH_PROVIDERS) + 1) as executor:
        official_future = executor.submit(official.discover)
        search_futures = {name: executor.submit(module.discover) for name, module in SEARCH_PROVIDERS.items()}
        official_discovered, official_data, official_error = official_future.result()
        provider_results = [
            ("official", official_discovered, official_error),
            *((name, *future.result()) for name, future in search_futures.items()),
        ]
        for name, discovered, error in provider_results:
            if discovered:
                urls = {url.lower() for url in discovered}
                added_count = len(urls - sources.keys())
                for url in sorted(urls):
                    sources.setdefault(url, {})
                counts.append(f"{name}: {len(urls)} (+{added_count})")
            if error is not None or not discovered:
                warnings.append(f"[{name}]: {error or 'No sources found'}")

    registry["sources"] = dict(sorted(sources.items()))
    save_json(REPOS_JSON_PATH, registry)
    summary = report_group("discover", "Errors", sorted(warnings))
    append_step_summary(format_summary("🔎 Discovery", summary, len(warnings)))
    details = f"{', '.join(counts)} -> " if counts else ""
    print(f"[discover] Done: {details}{len(sources)} total ({format_elapsed(started_at)})")
    return official_data
