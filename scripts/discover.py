# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor

from common.constants import REPOS_JSON_PATH
from common.files import load_json, save_json
from common.models import REPOSITORY_REGISTRY, RepositorySource
from common.summary import append_step_summary, format_summary_section
from discovery import (
    codeberg,
    gitlab,
    jman,
    morphe_archive,
    official,
)

PROVIDER_MODULES = {
    "official": official,
    "morphe-archive": morphe_archive,
    "jman": jman,
    "gitlab": gitlab,
    "codeberg": codeberg,
}


def _run_providers(sources: dict[str, RepositorySource]) -> list[str]:
    warnings = []
    with ThreadPoolExecutor(max_workers=len(PROVIDER_MODULES)) as executor:
        futures = {name: executor.submit(module.discover) for name, module in PROVIDER_MODULES.items()}
        for name, future in futures.items():
            discovered, error = future.result()
            if discovered:
                urls = {url.lower() for url in discovered}
                added_count = len(urls - sources.keys())
                for url in sorted(urls):
                    sources.setdefault(url, {})
                print(f"[{name}] Found {len(urls)} sources; added {added_count} new sources")
            else:
                warning_message = f"[{name}]: {error or 'No sources found'}"
                print(f"[warning] {warning_message}")
                warnings.append(warning_message)
    return warnings


def run() -> None:
    registry = load_json(REPOS_JSON_PATH)
    REPOSITORY_REGISTRY.validate_python(registry)
    sources = registry["sources"]
    warnings = _run_providers(sources)
    print()

    summary_sections = ["## 🔎 Discovery:"]
    if warnings:
        summary_sections.append(
            format_summary_section(
                "Bundle sources",
                "\n".join(f"- {warning}" for warning in sorted(warnings)),
                len(warnings),
                display="details-open",
            )
        )

    registry["sources"] = dict(sorted(sources.items()))
    save_json(REPOS_JSON_PATH, registry)
    print(f"Discovery completed: {len(sources)} repositories.")
    if len(summary_sections) > 1:
        append_step_summary("\n\n".join(summary_sections))
