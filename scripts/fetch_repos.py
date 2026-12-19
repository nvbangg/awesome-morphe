# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed

from common.constants import (
    BUNDLES_JSON_PATH,
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    PATCHES_DIR,
    REPOS_JSON_PATH,
    SOURCES_JSON_PATH,
    STATE_PATH,
)
from common.files import load_json, load_model, save_json
from common.log import append_step_summary, format_elapsed, format_summary, log_group, report_group
from common.models import (
    REPOSITORY_MAP,
    SOURCE_MAP,
    SOURCES,
    UPDATE_STATE,
    BranchFetchResult,
    BranchState,
    FileSnapshot,
    RepositoryMap,
    SourceMap,
    UpdateState,
)
from common.patches import select_repo_branch
from common.repositories import (
    build_repo_url,
    get_repo_branches,
    parse_repo_url,
    sync_custom_sources,
)
from fetcher import parser
from fetcher.branch import process_repo_branch, verify_bundle_downloads
from fetcher.mpp import BundleDownloads
from fetcher.repo import refresh_bundle_images, refresh_repo_metadata


def _replace_sorted(target: dict, items: dict) -> None:
    ordered = dict(sorted(items.items()))
    target.clear()
    target.update(ordered)


def _save_branch_files(results: list[BranchFetchResult], sources: SourceMap, repos: RepositoryMap) -> None:
    pending = [result for result in results if result.mpp_content is not None or result.patches_content is not None]
    if not pending:
        return
    started_at = time.perf_counter()
    print(f"[fetch-repos] Processing patch data for {len(pending)} branch targets...")
    for result in pending:
        repos[result.repo_id].setdefault("branches", {})[result.branch] = None
    _replace_sorted(repos, repos)
    _replace_sorted(sources, sources)
    save_json(REPOS_JSON_PATH, REPOSITORY_MAP.validate_python(repos))
    save_json(SOURCES_JSON_PATH, sources)
    for result in pending:
        if result.mpp_content is not None:
            (parser.MPP_DIR / f"{result.target_name}.mpp").write_bytes(result.mpp_content)
            result.mpp_content = None
        if result.patches_content is not None:
            (PATCHES_DIR / f"{result.target_name}.json").write_bytes(result.patches_content)
    print(f"[fetch-repos] Processed patch data for {len(pending)} branch targets | {format_elapsed(started_at)}")


def _split_fetch_errors(results: Iterable[BranchFetchResult]) -> tuple[list[str], list[str]]:
    ignored: list[str] = []
    issues: list[str] = []
    for result in results:
        if not result.error_message:
            continue
        entry = f"{result.repo_url} ({result.branch}) | {result.error_message}"
        (ignored if result.status_changed else issues).append(entry)
    return ignored, issues


def _report_fetch_errors(sections: Mapping[str, tuple[Sequence[str], Sequence[str]]]) -> None:
    summaries = []
    error_count = 0
    for section, (issues, ignored) in sections.items():
        errors = sorted(set(issues), key=str.lower)
        summary = report_group("fetch-repos", f"{section} errors", errors)
        log_group(f"[fetch-repos] {section} ignored logs", sorted(set(ignored), key=str.lower))
        if summary:
            summaries.append(f"### {section}\n\n{summary}")
        error_count += len(errors)
    append_step_summary(format_summary("🔄 Fetch repos", "\n\n".join(summaries), error_count))


def _add_download_repositories(sources: SourceMap, results: list[BranchFetchResult]) -> None:
    urls: set[str] = set()
    for result in results:
        if not result.download_url:
            continue
        source, repo = parse_repo_url(result.download_url)
        url = build_repo_url(source, repo)
        if url and url.lower() != result.repo_url:
            urls.add(url.lower())
    for url in sorted(urls):
        sources.setdefault(url, {})


def _result_to_branch_state(result: BranchFetchResult) -> BranchState | None:
    if result.new_hash is None:
        return None
    branch: BranchState = {
        "hash": result.new_hash,
        "name": result.bundle_name or "",
        "updatedAt": result.updated_at,
        "version": result.version,
    }
    if result.signing_key:
        branch["signingKey"] = result.signing_key
    return branch


def _collect_refetch_targets(
    repos: RepositoryMap,
    results: list[BranchFetchResult],
    main_patch_names: dict[str, list[str]],
    existing_bundles: dict[str, tuple[str, str, int]],
) -> list[tuple[str, str, str, str, str]]:
    preview_branches: dict[str, dict[str, BranchState | None]] = {
        repo_id: dict(metadata.get("branches", {})) for repo_id, metadata in repos.items()
    }
    fetched_keys: set[tuple[str, str]] = set()
    for result in results:
        if result.mpp_content is not None or result.patches_content is not None:
            fetched_keys.add((result.repo_id, result.branch))
        if result.status_changed and result.repo_id in preview_branches:
            preview_branches[result.repo_id][result.branch] = _result_to_branch_state(result)

    refetch_map: dict[tuple[str, str], tuple[str, str, str, str, str]] = {}
    for repo_id, metadata in repos.items():
        repo = metadata.get("repo")
        if not repo:
            continue
        source = repo_id.split(":", 1)[0]
        chosen, main_target = select_repo_branch(
            source,
            repo,
            metadata.get("defaultBranch"),
            preview_branches.get(repo_id, {}),
        )
        if chosen is None:
            continue

        chosen_sig = (chosen.branch, chosen.metadata["version"], chosen.metadata["updatedAt"])
        existing_sig = existing_bundles.get(repo_id)
        if existing_sig != chosen_sig and (repo_id, chosen.branch) not in fetched_keys:
            refetch_map[(repo_id, chosen.branch)] = (
                repo_id,
                chosen.source,
                chosen.repo,
                chosen.branch,
                chosen.metadata["hash"],
            )

        if chosen.branch != "main" and main_target is not None:
            has_saved_main = repo_id in main_patch_names or (existing_sig is not None and existing_sig[0] == "main")
            if not has_saved_main and (repo_id, "main") not in fetched_keys:
                refetch_map[(repo_id, "main")] = (
                    repo_id,
                    main_target.source,
                    main_target.repo,
                    "main",
                    main_target.metadata["hash"],
                )
    return list(refetch_map.values())


def _apply_branch_results(repos: RepositoryMap, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed and result.repo_id in repos:
            branches = repos[result.repo_id].setdefault("branches", {})
            updated_count += result.new_hash is not None or branches.get(result.branch) is not None
            branches[result.branch] = _result_to_branch_state(result)
    return updated_count


def _refresh_repositories(
    sources: SourceMap,
    repos: RepositoryMap,
    daily: bool,
    main_patch_names: dict[str, list[str]] | None = None,
) -> None:
    started_at = time.perf_counter()
    custom = load_model(CUSTOM_JSON_PATH, SOURCES)
    sync_custom_sources(sources, custom)
    if not sources:
        raise ValueError("No discovered repositories; fetch stopped")

    refreshed_repos, repository_warnings, snapshots = refresh_repo_metadata(sources, repos, custom)
    _replace_sorted(repos, refreshed_repos)
    _replace_sorted(sources, sources)

    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    for stale_file in PATCHES_DIR.glob("*.json"):
        stale_file.unlink()
    parser.MPP_DIR.mkdir(parents=True, exist_ok=True)

    source_ids = {url: repo_id for url, entry in sources.items() if (repo_id := entry.get("id"))}
    tasks: list[tuple[str, str, str, str, str | None]] = []
    manifests: dict[tuple[str, str], FileSnapshot] = {}
    for repo_id, metadata in repos.items():
        repo = metadata.get("repo")
        if not repo:
            continue
        source = repo_id.split(":", 1)[0]
        default_branch = metadata.get("defaultBranch")
        branches = metadata.get("branches", {})
        snapshot = snapshots.get(repo_id)
        for branch in get_repo_branches(default_branch):
            branch_state = branches.get(branch)
            if not daily and branch in branches and branch_state is None:
                continue
            tasks.append((repo_id, source, repo, branch, branch_state["hash"] if branch_state else None))
            if source in ("github", "gitlab"):
                manifest = snapshot.manifests.get(branch) if snapshot else None
                manifests[repo_id, branch] = manifest or FileSnapshot(
                    error=(snapshot.details.get("error") if snapshot else None) or "Missing GraphQL manifest result"
                )

    results: list[BranchFetchResult] = []
    downloads = BundleDownloads()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        if tasks:
            futures = (
                executor.submit(
                    process_repo_branch,
                    source,
                    repo,
                    branch,
                    manifest_hash,
                    bundle_downloads=downloads,
                    repo_id=repo_id,
                    source_ids=source_ids,
                    verify=daily,
                    manifest=manifests.get((repo_id, branch)),
                )
                for repo_id, source, repo, branch, manifest_hash in tasks
            )
            results.extend(future.result() for future in as_completed(futures))
            _add_download_repositories(sources, results)
        verify_bundle_downloads(results, downloads)
        existing_bundles = {
            bundle["id"]: (
                bundle.get("branch", "main"),
                bundle.get("version", ""),
                bundle.get("updatedAt", 0),
            )
            for bundle in load_json(BUNDLES_JSON_PATH).get("bundles", [])
            if isinstance(bundle, dict) and bundle.get("id")
        }
        refetch_targets = _collect_refetch_targets(
            repos,
            results,
            main_patch_names if main_patch_names is not None else {},
            existing_bundles,
        )
        if refetch_targets:
            refetch_futures = (
                executor.submit(
                    process_repo_branch,
                    source,
                    repo,
                    branch,
                    manifest_hash,
                    bundle_downloads=downloads,
                    repo_id=repo_id,
                    source_ids=source_ids,
                    force=True,
                    manifest=manifests.get((repo_id, branch)),
                )
                for repo_id, source, repo, branch, manifest_hash in refetch_targets
            )
            refetched = {
                (res.repo_id, res.branch): res for res in (future.result() for future in as_completed(refetch_futures))
            }
            results = [refetched.pop((res.repo_id, res.branch), res) for res in results]
            results.extend(refetched.values())
    del downloads

    results.sort(key=lambda result: (result.repo_url, result.branch))
    _save_branch_files(results, sources, repos)
    parser.run_bundle_parser([result for result in results if result.needs_parse])
    updated_targets = _apply_branch_results(repos, results)

    active_ids = {repo_id for repo_id, metadata in repos.items() if any((metadata.get("branches") or {}).values())}
    image_issues, updated_images = refresh_bundle_images(repos, active_ids, snapshots)

    _replace_sorted(repos, repos)
    _replace_sorted(sources, sources)
    save_json(REPOS_JSON_PATH, REPOSITORY_MAP.validate_python(repos))
    save_json(SOURCES_JSON_PATH, sources)

    patch_ignored, patch_issues = _split_fetch_errors(results)
    repository_issues = []
    repository_ignored = []
    for url, message, is_ignored in repository_warnings:
        (repository_ignored if is_ignored else repository_issues).append(f"{url} | {message}")
    _report_fetch_errors(
        {
            "Metadata": (repository_issues, repository_ignored),
            "Patches": (patch_issues, patch_ignored),
            "Images": (image_issues, ()),
        },
    )
    print(
        f"[fetch-repos] Done: {updated_targets} targets and {updated_images} images updated | {format_elapsed(started_at)}"
    )


def run(
    sources: SourceMap | None = None,
    repos: RepositoryMap | None = None,
    state: UpdateState | None = None,
    *,
    daily: bool = False,
) -> None:
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    if repos is None:
        repos = load_model(REPOS_JSON_PATH, REPOSITORY_MAP)
    if state is None:
        state = load_model(STATE_PATH, UPDATE_STATE)
    _refresh_repositories(sources, repos, daily, state["mainPatchNames"])
