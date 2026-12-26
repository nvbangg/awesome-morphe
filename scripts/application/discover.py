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
        new_urls = urls - sources.keys()
        for url in new_urls:
            sources[url] = {}
        reports.append(ProviderResult(name, len(urls), len(new_urls), error))

    ordered = sorted(sources.items())
    sources.clear()
    sources.update(ordered)
    return reports
