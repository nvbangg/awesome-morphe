from typing import Any, Literal

from domain.repositories import get_disabled_rules, is_source_disabled, parse_custom_config


def submit(
    url: str, request_url: str, custom: dict[str, dict[str, Any]], sources: dict[str, dict[str, Any]]
) -> tuple[Literal["disabled", "duplicate", "added"], str]:
    source_configs, owner_configs = parse_custom_config(custom)
    disabled_urls, disabled_owners, disabled_ids = get_disabled_rules(sources, custom)
    lower_url = url.lower()
    source_entry = sources.get(lower_url, {})
    custom_entry = source_configs.get(lower_url)
    if is_source_disabled(lower_url, source_entry, disabled_urls, disabled_owners, disabled_ids):
        owner_entry = next(
            (owner_configs[owner] for owner in disabled_owners if lower_url.startswith(f"{owner}/")), None
        )
        note = (custom_entry or {}).get("note") or (owner_entry or {}).get("note") or source_entry.get("note")
        return "disabled", note.strip() if isinstance(note, str) else ""
    if custom_entry is not None or lower_url in sources:
        return "duplicate", ""
    custom[url] = {"request": request_url}
    return "added", ""
