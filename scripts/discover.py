# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor

from common.constants import GIT_HOSTS, REPOS_JSON_PATH
from common.files import load_json, save_json
from common.models import REPOSITORY_REGISTRY, RepositorySource
from common.repositories import get_repository_host
from common.summary import append_step_summary, format_summary_section
from discovery import codeberg, github, gitlab, official

PROVIDER_MODULES = {
    "official": official,
    "github": github,
    "gitlab": gitlab,
    "codeberg": codeberg,
}


def _run_providers(sources: dict[str, RepositorySource]) -> tuple[list[str], set[str], set[str]]:
    warnings = []
    observed_urls = set()
    failed_hosts = set()
    with ThreadPoolExecutor(max_workers=len(PROVIDER_MODULES)) as executor:
        futures = {name: executor.submit(module.discover) for name, module in PROVIDER_MODULES.items()}
        for name, future in futures.items():
            discovered, error = future.result()
            if discovered and error is None:
                urls = {url.lower() for url in discovered}
                observed_urls.update(urls)
                added_count = len(urls - sources.keys())
                for url in sorted(urls):
                    sources.setdefault(url, {})
                print(f"[{name}] Found {len(urls)} sources; added {added_count} new sources")
            else:
                warning_message = f"[{name}]: {error or 'No sources found'}"
                print(f"[warning] {warning_message}")
                warnings.append(warning_message)
                host = get_repository_host(name)
                failed_hosts.update({host} if host else (config["host"] for config in GIT_HOSTS.values()))
    return warnings, observed_urls, failed_hosts


def run() -> tuple[set[str], set[str]]:
    registry = load_json(REPOS_JSON_PATH)
    REPOSITORY_REGISTRY.validate_python(registry)
    sources = registry["sources"]
    warnings, observed_urls, failed_hosts = _run_providers(sources)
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
    return observed_urls, failed_hosts
