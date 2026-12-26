from collections.abc import Mapping
from dataclasses import dataclass

from domain.models import SourceMap


@dataclass(frozen=True)
class ProviderResult:
    name: str
    total: int
    added: int
    error: str | None


def run(sources: SourceMap, results: Mapping[str, tuple[list[str], str | None]]) -> list[ProviderResult]:
    reports = []
    for name, (discovered, error) in results.items():
        urls = {url.lower() for url in discovered}
        added = len(urls - sources.keys())
        for url in sorted(urls):
            sources.setdefault(url, {})
        reports.append(ProviderResult(name, len(urls), added, error))

    ordered = dict(sorted(sources.items()))
    sources.clear()
    sources.update(ordered)
    return reports
