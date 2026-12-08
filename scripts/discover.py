# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor

from common.constants import CUSTOM_JSON_PATH, REPOS_JSON_PATH
from common.files import load_json, save_json
from common.models import REPOSITORY_REGISTRY, SOURCES
from common.repositories import GIT_HOSTS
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


def _run_providers(providers: dict[str, list[str]]) -> list[str]:
    warnings = []
    with ThreadPoolExecutor(max_workers=len(PROVIDER_MODULES)) as executor:
        futures = {name: executor.submit(module.discover) for name, module in PROVIDER_MODULES.items()}
        for name, future in futures.items():
            discovered, error = future.result()
            if discovered:
                providers[name] = sorted(set(discovered))
                print(f"[{name}] Discovered {len(providers[name])} sources")
            else:
                saved = "kept saved sources" if providers.get(name) else "no saved sources available"
                warning_message = f"[{name}]: {error or 'No sources found'}; {saved}"
                print(f"[warning] {warning_message}")
                warnings.append(warning_message)
    return warnings


def run() -> None:
    registry = load_json(REPOS_JSON_PATH)
    REPOSITORY_REGISTRY.validate_python(registry)
    custom = SOURCES.validate_python(load_json(CUSTOM_JSON_PATH))
    warnings = _run_providers(registry["providers"])
    print()
    sources = {url.lower(): {} for urls in registry["providers"].values() for url in urls}
    excluded_repos = {url.lower() for url in registry["excludedRepos"]}
    sources.update({url: {} for url in excluded_repos})
    owner_rules = {}
    for url, config in custom.items():
        url = url.lower()
        owner_url = url.rstrip("/")
        owner_base, _, owner = owner_url.rpartition("/")
        if owner_base.removeprefix("https://") in GIT_HOSTS and owner:
            owner_rules[owner_url] = config.get("disabled") is True
            continue
        sources[url] = {
            field: value
            for field, value in config.items()
            if field == "revancedStars" or (field == "disabled" and value is True)
        }
    if not sources:
        message = "No usable provider files found; discovery stopped"
        print(message)
        warnings.append(message)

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

    if not sources:
        append_step_summary("\n\n".join(summary_sections))
        raise ValueError(message)

    for url, config in sources.items():
        if url in excluded_repos or any(
            disabled and url.startswith(f"{owner_url}/") for owner_url, disabled in owner_rules.items()
        ):
            config["disabled"] = True
        previous = registry["sources"].get(url, {})
        for field in ("id", "etag", "branchHashes"):
            if field in previous:
                config[field] = previous[field]
    registry["sources"] = dict(sorted(sources.items()))
    save_json(REPOS_JSON_PATH, registry)
    print(f"Discovery completed: {len(sources)} repositories.")
    if len(summary_sections) > 1:
        append_step_summary("\n\n".join(summary_sections))
