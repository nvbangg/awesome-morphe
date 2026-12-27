# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from collections import Counter
from collections.abc import Mapping
from functools import partial
from typing import Any

from application import fetch
from application.ports import BranchFetchResult, FetchPorts, RepositoryResult
from common.constants import (
    BUNDLES_JSON_PATH,
    CUSTOM_JSON_PATH,
    DEFAULT_BRANCHES,
    MPP_DIR,
    PATCHES_DIR,
    REPOS_JSON_PATH,
    SOURCES_JSON_PATH,
)
from domain.models import RepositoryMap, SourceMap
from domain.repositories import parse_repo_url
from infrastructure import parser
from infrastructure.files import load_json, load_model, save_json
from infrastructure.images import fetch_icon_colors, has_versioned_avatar_url
from infrastructure.log import append_step_summary, format_elapsed, log_block, log_group
from infrastructure.mpp import BundleDownloads
from infrastructure.patches import prepare_downloads, save_downloads
from infrastructure.repositories.manifests import fetch_branches, verify_bundle_downloads
from infrastructure.repositories.metadata import fetch_bundle_images, load_metadata
from infrastructure.schemas import REPOSITORY_MAP, SOURCE_MAP, SOURCES
from presentation.reports import fetch_error_sections, format_group, format_summary


def _save_branch_files(downloads: BundleDownloads, results: list[BranchFetchResult]) -> None:
    downloads.clear()
    pending = [result for result in results if result.mpp_content is not None or result.patches_content is not None]
    if not pending:
        return
    print(f"[fetch-repos] Processing patch data for {len(pending)} branch targets...")
    save_downloads(pending, PATCHES_DIR, MPP_DIR)


def _parse(targets: list[BranchFetchResult]) -> list[str | None]:
    if not targets:
        return []
    docker_executable = parser.ensure_docker()
    started_at = time.perf_counter()
    with log_block(f"[fetch-repos] Parsing {len(targets)} targets..."):
        errors = parser.run_bundle_parser(targets, docker_executable=docker_executable)
    print(f"[fetch-repos] Parsed {errors.count(None)}/{len(targets)} targets | {format_elapsed(started_at)}")
    return errors


def _load_metadata(targets: list[str]) -> dict[str, RepositoryResult]:
    started_at = time.perf_counter()
    counts = Counter(source for url in targets if (source := parse_repo_url(url)[0]))
    if counts:
        details = ", ".join(f"{source}: {count}" for source, count in sorted(counts.items()))
        print(f"[fetch-repos] Refreshing {sum(counts.values())} repository URLs ({details})...")
    results = load_metadata(targets)
    if counts:
        print(f"[fetch-repos] Refreshed repository metadata | {format_elapsed(started_at)}")
    return results


def _fetch_ports() -> FetchPorts:
    downloads = BundleDownloads()

    return FetchPorts(
        load_metadata=_load_metadata,
        prepare_downloads=partial(prepare_downloads, PATCHES_DIR, MPP_DIR),
        fetch_images=fetch_bundle_images,
        fetch_avatar_colors=fetch_icon_colors,
        has_versioned_avatar=has_versioned_avatar_url,
        fetch_branches=partial(fetch_branches, downloads),
        verify=partial(verify_bundle_downloads, downloads=downloads),
        save_branches=partial(_save_branch_files, downloads),
        parse=_parse,
    )


def _report_fetch(result: fetch.FetchResult) -> str:
    summaries = []
    error_count = 0
    for section, (errors, ignored) in fetch_error_sections(result).items():
        log_group(f"[fetch-repos] {section} errors", errors)
        log_group(f"[fetch-repos] {section} ignored logs", ignored)
        if summary := format_group(errors):
            summaries.append(f"### {section}\n\n{summary}")
        error_count += len(errors)
    return format_summary("🔄 Fetch repos", "\n\n".join(summaries), error_count)


def _cached_branches(existing_bundles: Mapping[str, Any]) -> dict[str, str]:
    return {
        repo_id: bundle.get("branch", "main")
        for repo_id, bundle in existing_bundles.items()
        if isinstance(bundle, Mapping) and bundle.get("patches")
    }


def _refresh_repositories(
    sources: SourceMap,
    repos: RepositoryMap,
    daily: bool,
    cached_branches: Mapping[str, str] | None = None,
) -> None:
    started_at = time.perf_counter()
    custom = load_model(CUSTOM_JSON_PATH, SOURCES)
    result = fetch.run(sources, repos, custom, daily, DEFAULT_BRANCHES, _fetch_ports(), cached_branches=cached_branches)
    save_json(REPOS_JSON_PATH, REPOSITORY_MAP.validate_python(repos))
    save_json(SOURCES_JSON_PATH, sources)

    append_step_summary(_report_fetch(result))
    print(
        f"[fetch-repos] Done: {result.updated_targets} targets and {result.updated_images} images updated "
        f"| {format_elapsed(started_at)}"
    )


def run(
    sources: SourceMap | None = None,
    repos: RepositoryMap | None = None,
    *,
    existing_bundles: Mapping[str, Any] | None = None,
    daily: bool = False,
) -> None:
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    if repos is None:
        repos = load_model(REPOS_JSON_PATH, REPOSITORY_MAP)
    if existing_bundles is None:
        existing_bundles = load_json(BUNDLES_JSON_PATH)
    _refresh_repositories(sources, repos, daily, _cached_branches(existing_bundles))
