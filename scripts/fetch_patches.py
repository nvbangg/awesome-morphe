# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed

from common.constants import (
    BUNDLES_JSON_PATH,
    CONCURRENCY,
    CUSTOM_JSON_PATH,
    PATCHES_DIR,
    REPO_GROUPS,
    REPOS_JSON_PATH,
    STATE_PATH,
)
from common.files import load_json, save_json
from common.log import format_elapsed, report_sync_errors, start_timer
from common.models import (
    REPOSITORY_REGISTRY,
    SOURCES,
    UPDATE_STATE,
    BranchState,
    RepositoryRegistry,
    UpdateState,
    load_model,
)
from common.patches import select_repo_branch
from common.repositories import (
    apply_source_config,
    build_repo_url,
    get_disabled_ids,
    get_repo_branches,
    is_in_repo_group,
    parse_repo_url,
)
from fetcher import parser
from fetcher.branch import BranchFetchResult, process_repo_branch, verify_bundle_downloads
from fetcher.mpp import BundleDownloads


def save_branch_files(results: list[BranchFetchResult], registry: RepositoryRegistry) -> None:
    pending = [result for result in results if result.mpp_content is not None or result.patches_content is not None]
    if not pending:
        return
    for result in pending:
        registry["sources"][result.repo_url].setdefault("branches", {})[result.branch] = None
    save_json(REPOS_JSON_PATH, registry)
    for result in pending:
        if result.mpp_content is not None:
            (parser.MPP_DIR / f"{result.target_name}.mpp").write_bytes(result.mpp_content)
            result.mpp_content = None
        if result.patches_content is not None:
            (PATCHES_DIR / f"{result.target_name}.json").write_bytes(result.patches_content)


def _split_fetch_errors(results: Iterable[BranchFetchResult]) -> tuple[list[str], list[str]]:
    ignored: list[str] = []
    issues: list[str] = []
    for result in results:
        if not result.error_message:
            continue
        entry = f"{result.repo_url} ({result.branch}): {result.error_message}"
        (ignored if result.status_changed else issues).append(entry)
    return ignored, issues


def add_download_repositories(
    registry: RepositoryRegistry, results: list[BranchFetchResult], disabled_owners: set[str]
) -> set[str]:
    urls = set()
    for result in results:
        if not result.download_url:
            continue
        source, repo = parse_repo_url(result.download_url)
        url = build_repo_url(source, repo)
        if url and url.lower() != result.repo_url:
            urls.add(url.lower())
    disabled_owner_prefixes = tuple(f"{owner_url}/" for owner_url in disabled_owners)
    for url in sorted(urls):
        entry = registry["sources"].setdefault(url, {})
        if url.startswith(disabled_owner_prefixes):
            entry["disabled"] = True
    return urls


def _result_to_branch_state(result: BranchFetchResult) -> BranchState | None:
    if result.new_sha is None:
        return None
    branch: BranchState = {
        "hash": result.new_sha,
        "name": result.bundle_name or "",
        "updatedAt": result.updated_at,
        "version": result.version,
    }
    if result.signing_key:
        branch["signingKey"] = result.signing_key
    return branch


def _collect_refetch_targets(
    registry: RepositoryRegistry,
    results: list[BranchFetchResult],
    main_patch_names: dict[str, list[str]],
    existing_bundles: dict[str, tuple[str, str, int]],
) -> list[tuple[str, str, str, str]]:
    discovered = registry["sources"]
    repos_data = registry["repositories"]
    disabled_ids = get_disabled_ids(discovered)
    preview_branches: dict[str, dict[str, BranchState | None]] = {
        url: dict(entry.get("branches", {})) for url, entry in discovered.items()
    }
    fetched_keys: set[tuple[str, str]] = set()
    for result in results:
        if result.mpp_content is not None or result.patches_content is not None:
            fetched_keys.add((result.repo_url, result.branch))
        if result.status_changed:
            preview_branches.setdefault(result.repo_url, {})[result.branch] = _result_to_branch_state(result)

    grouped: dict[str, list[tuple[str, dict]]] = {}
    for url, entry in discovered.items():
        repo_id = entry.get("id")
        if repo_id in repos_data and repo_id not in disabled_ids and entry.get("disabled") is not True:
            grouped.setdefault(repo_id, []).append((url, {"branches": preview_branches.get(url, {})}))

    refetch_map: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    for repo_id, entries in grouped.items():
        repo_metadata = repos_data[repo_id]
        source = repo_id.split(":", 1)[0]
        canonical_url = str(build_repo_url(source, repo_metadata["repo"])).lower()
        chosen, main_target = select_repo_branch(canonical_url, repo_metadata.get("defaultBranch"), entries)
        if chosen is None:
            continue

        chosen_sig = (chosen.branch, chosen.metadata["version"], chosen.metadata["updatedAt"])
        existing_sig = existing_bundles.get(repo_id)
        chosen_url = str(build_repo_url(chosen.source, chosen.repo)).lower()
        if existing_sig != chosen_sig and (chosen_url, chosen.branch) not in fetched_keys:
            refetch_map[(chosen_url, chosen.branch)] = (
                chosen.source,
                chosen.repo,
                chosen.branch,
                chosen.metadata["hash"],
            )

        if chosen.branch != "main" and main_target is not None:
            main_url = str(build_repo_url(main_target.source, main_target.repo)).lower()
            has_saved_main = repo_id in main_patch_names or (existing_sig is not None and existing_sig[0] == "main")
            if not has_saved_main and (main_url, "main") not in fetched_keys:
                refetch_map[(main_url, "main")] = (
                    main_target.source,
                    main_target.repo,
                    "main",
                    main_target.metadata["hash"],
                )
    return list(refetch_map.values())


def apply_branch_results(discovered: dict, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed:
            branches = discovered[result.repo_url].setdefault("branches", {})
            updated_count += result.new_sha is not None or branches.get(result.branch) is not None
            branches[result.branch] = _result_to_branch_state(result)
    return updated_count


def fetch_branches(
    registry: RepositoryRegistry,
    repo_group: int,
    main_patch_names: dict[str, list[str]] | None = None,
) -> None:
    started_at = start_timer()
    discovered = registry["sources"]
    disabled_owners = apply_source_config(registry, load_model(CUSTOM_JSON_PATH, SOURCES))
    if not discovered:
        raise ValueError("No discovered repositories; fetch stopped")
    initial_repos = registry["repositories"]
    disabled_ids = get_disabled_ids(discovered)
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    for stale_file in PATCHES_DIR.glob("*.json"):
        stale_file.unlink()
    parser.MPP_DIR.mkdir(parents=True, exist_ok=True)
    pending = list(discovered)
    processed = set()
    results = []
    downloads = BundleDownloads()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        while pending:
            tasks: list[tuple[str, str, str, str | None, bool]] = []
            for url in pending:
                processed.add(url)
                entry = discovered[url]
                if entry.get("disabled") is True or entry.get("id") in disabled_ids:
                    continue
                default_branch = initial_repos.get(entry.get("id"), {}).get("defaultBranch")
                in_group = is_in_repo_group(url, repo_group)
                if (
                    "branches" in entry
                    and not any(entry["branches"].values())
                    and (not default_branch or default_branch in entry["branches"])
                    and not in_group
                ):
                    continue
                source, repo = parse_repo_url(url)
                if source is None or repo is None:
                    continue
                for branch in get_repo_branches(default_branch):
                    branch_state = entry.get("branches", {}).get(branch)
                    tasks.append((source, repo, branch, branch_state["hash"] if branch_state else None, in_group))
            if not tasks:
                break
            print(f"[fetch-patches] Checking {len(tasks)} branch targets...")
            futures = (
                executor.submit(
                    process_repo_branch, source, repo, branch, sha, bundle_downloads=downloads, verify=verify
                )
                for source, repo, branch, sha, verify in tasks
            )
            batch = [future.result() for future in as_completed(futures)]
            results.extend(batch)
            download_urls = add_download_repositories(registry, batch, disabled_owners)
            pending = sorted(download_urls - processed)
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
            registry,
            results,
            main_patch_names if main_patch_names is not None else {},
            existing_bundles,
        )
        if refetch_targets:
            print(f"[fetch-patches] Refetching {len(refetch_targets)} branch targets for catalog sync...")
            refetch_futures = (
                executor.submit(process_repo_branch, source, repo, branch, sha, bundle_downloads=downloads, force=True)
                for source, repo, branch, sha in refetch_targets
            )
            refetched = {
                (res.repo_url, res.branch): res for res in (future.result() for future in as_completed(refetch_futures))
            }
            results = [refetched.pop((res.repo_url, res.branch), res) for res in results]
            results.extend(refetched.values())
    del downloads
    results.sort(key=lambda result: (result.repo_url, result.branch))
    save_branch_files(results, registry)
    parser.run_bundle_parser([result for result in results if result.needs_parse])
    updated_count = apply_branch_results(discovered, results)
    save_json(REPOS_JSON_PATH, registry)
    ignored, issues = _split_fetch_errors(results)
    report_sync_errors("fetch-patches", "📥 Fetch patches", issues, ignored)
    print(f"[fetch-patches] Done: {updated_count} targets updated ({format_elapsed(started_at)})")


def run(registry: RepositoryRegistry | None = None, state: UpdateState | None = None) -> None:
    if registry is None:
        registry = load_model(REPOS_JSON_PATH, REPOSITORY_REGISTRY)
    if state is None:
        state = load_model(STATE_PATH, UPDATE_STATE)
    repo_group = state.get("nextBundleGroup", 0) % REPO_GROUPS
    fetch_branches(registry, repo_group, state["mainPatchNames"])
    state["nextBundleGroup"] = (repo_group + 1) % REPO_GROUPS
    save_json(STATE_PATH, state)
