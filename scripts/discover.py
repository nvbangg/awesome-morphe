# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor

from common.constants import REPOS_JSON_PATH
from common.files import load_json, save_json
from common.log import append_step_summary, format_summary_section, log_group
from common.models import REPOSITORY_REGISTRY
from discovery import codeberg, github, gitlab, official

PROVIDER_MODULES = {
    "official": official,
    "github": github,
    "gitlab": gitlab,
    "codeberg": codeberg,
}


def run() -> None:
    registry = load_json(REPOS_JSON_PATH)
    REPOSITORY_REGISTRY.validate_python(registry)
    sources = registry["sources"]
    warnings = []
    counts = []
    with ThreadPoolExecutor(max_workers=len(PROVIDER_MODULES)) as executor:
        futures = {name: executor.submit(module.discover) for name, module in PROVIDER_MODULES.items()}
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

    registry["sources"] = dict(sorted(sources.items()))
    save_json(REPOS_JSON_PATH, registry)
    details = f"{', '.join(counts)} -> " if counts else ""
    print(f"[discover] {details}{len(sources)} total")
    if warnings:
        sorted_warnings = sorted(warnings)
        log_group("[discover] Issues", sorted_warnings)
        append_step_summary(
            format_summary_section("🔎 Discovery", "\n".join(f"- {warning}" for warning in sorted_warnings))
        )
