from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from application.ports import (
    BranchFetchResult,
    BranchTask,
    FetchBundleImages,
    FetchColors,
    FetchPorts,
    ImageFetchTarget,
    LoadMetadata,
    ParseBundles,
    RepositoryResult,
)
from application.repository_state import apply_image_snapshot, merge_repositories
from domain.branches import select_repo_branch
from domain.models import BranchState, RepositoryMap, SourceConfig, SourceMap
from domain.repositories import (
    build_repo_url,
    canonical_repo_url,
    get_disabled_rules,
    is_source_disabled,
    parse_repo_url,
    sync_custom_sources,
)


@dataclass
class FetchResult:
    branches: list[BranchFetchResult]
    repository_warnings: list[tuple[str, str, bool]]
    image_issues: list[str]
    updated_targets: int
    updated_images: int


def _replace_sorted(target: dict, items: dict) -> None:
    ordered = sorted(items.items())
    target.clear()
    target.update(ordered)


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
    fetched_keys: set[tuple[str, str]],
    cached_branches: Mapping[str, str] | None = None,
) -> list[BranchTask]:
    changed_branches: dict[str, dict[str, BranchState | None]] = {}
    for result in results:
        if result.status_changed:
            changed_branches.setdefault(result.repo_id, {})[result.branch] = _result_to_branch_state(result)

    refetch_targets: list[BranchTask] = []
    for repo_id, metadata in repos.items():
        repo = metadata.get("repo")
        if not repo or repo_id not in changed_branches:
            continue
        source = repo_id.split(":", 1)[0]
        branches = metadata.get("branches", {})
        chosen, _ = select_repo_branch(source, repo, branches | changed_branches[repo_id])
        if chosen is None or (repo_id, chosen.branch) in fetched_keys:
            continue
        if cached_branches is not None:
            if cached_branches.get(repo_id) == chosen.branch:
                continue
        else:
            previous_chosen, _ = select_repo_branch(source, repo, branches)
            if previous_chosen is not None and previous_chosen.branch == chosen.branch:
                continue
        refetch_targets.append(
            (
                repo_id,
                chosen.source,
                chosen.repo,
                chosen.branch,
                chosen.metadata["hash"],
            )
        )
    return refetch_targets


def _apply_branch_results(repos: RepositoryMap, results: list[BranchFetchResult]) -> int:
    updated_count = 0
    for result in results:
        if result.status_changed and result.repo_id in repos:
            branches = repos[result.repo_id].setdefault("branches", {})
            updated_count += result.new_hash is not None or branches.get(result.branch) is not None
            branches[result.branch] = _result_to_branch_state(result)
    return updated_count


def refresh_bundle_images(
    repos_data: RepositoryMap,
    repo_ids: Iterable[str],
    snapshots: Mapping[str, RepositoryResult],
    fetch_images: FetchBundleImages,
    fetch_avatar_colors: FetchColors,
    has_versioned_avatar: Callable[[str], bool],
    *,
    daily: bool = False,
) -> tuple[list[str], int]:
    updated_count = 0
    errors: list[str] = []
    sorted_ids = sorted(repo_ids)
    targets = [
        ImageFetchTarget(
            repo_id=repo_id,
            source=repo_id.split(":", 1)[0],
            repo=repos_data[repo_id].get("repo", ""),
            current_hash=repos_data[repo_id].get("imageHash"),
            color_known="accentColor" in repos_data[repo_id],
            snapshot=result.image if (result := snapshots.get(repo_id)) else None,
        )
        for repo_id in sorted_ids
    ]
    image_results = fetch_images(targets)
    for repo_id in sorted_ids:
        snapshot, color = image_results[repo_id]
        metadata = repos_data[repo_id]
        if snapshot.error and not snapshot.unavailable:
            errors.append(f"{canonical_repo_url(repo_id, repos_data)} | {snapshot.error}")
            continue
        if apply_image_snapshot(metadata, snapshot, color):
            updated_count += 1

    avatar_targets = {
        repo_id: avatar_url
        for repo_id in sorted_ids
        if not (metadata := repos_data[repo_id]).get("imageHash")
        and (avatar_url := metadata.get("avatarUrl"))
        and ("accentColor" not in metadata or (daily and not has_versioned_avatar(avatar_url)))
    }
    if avatar_targets:
        colors = fetch_avatar_colors(avatar_targets.values())
        for repo_id, url in avatar_targets.items():
            if url not in colors:
                continue
            color = colors[url]
            if "accentColor" not in repos_data[repo_id] or repos_data[repo_id]["accentColor"] != color:
                updated_count += 1
            repos_data[repo_id]["accentColor"] = color
    return errors, updated_count


def _refresh_repo_metadata(
    sources: SourceMap,
    existing: RepositoryMap,
    load: LoadMetadata,
    branches: tuple[str, ...],
    custom: Mapping[str, SourceConfig] | None = None,
) -> tuple[RepositoryMap, list[tuple[str, str, bool]], dict[str, RepositoryResult]]:
    disabled_urls, disabled_owners, disabled_ids = get_disabled_rules(sources, custom)
    targets = [
        url
        for url, entry in sources.items()
        if not is_source_disabled(url, entry, disabled_urls, disabled_owners, disabled_ids)
    ]
    return merge_repositories(sources, existing, custom, load(targets), branches)


def _parse_bundles(targets: list[BranchFetchResult], parse: ParseBundles) -> None:
    for target, error in zip(targets, parse(targets), strict=True):
        if error is not None:
            target.mark_failed(error, True)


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


def _fetch_patches(
    sources: SourceMap,
    repos: RepositoryMap,
    snapshots: dict[str, RepositoryResult],
    daily: bool,
    branches_to_fetch: tuple[str, ...],
    ports: FetchPorts,
    cached_branches: Mapping[str, str] | None = None,
) -> tuple[list[BranchFetchResult], int]:
    source_ids = {url: repo_id for url, entry in sources.items() if (repo_id := entry.get("id"))}
    tasks: list[BranchTask] = []
    for repo_id, metadata in repos.items():
        repo = metadata.get("repo")
        if not repo:
            continue
        source = repo_id.split(":", 1)[0]
        branches = metadata.get("branches", {})
        chosen, _ = select_repo_branch(source, repo, branches) if cached_branches is not None else (None, None)
        for branch in branches_to_fetch:
            branch_state = branches.get(branch)
            if not daily and branch in branches and branch_state is None:
                continue
            missing_cached_patch = (
                cached_branches is not None
                and chosen is not None
                and chosen.branch == branch
                and cached_branches.get(repo_id) != branch
            )
            manifest_hash = None if missing_cached_patch else (branch_state["hash"] if branch_state else None)
            tasks.append((repo_id, source, repo, branch, manifest_hash))

    results = ports.fetch_branches(tasks, source_ids, snapshots, daily, False)
    _add_download_repositories(sources, results)
    ports.verify(results)
    fetched_keys = {
        (result.repo_id, result.branch)
        for result in results
        if result.mpp_content is not None or result.patches_content is not None
    }
    ports.save_branches(results)
    parse_targets = [result for result in results if result.needs_parse]
    _parse_bundles(parse_targets, ports.parse)
    for target in parse_targets:
        if target.error_message is not None:
            fetched_keys.discard((target.repo_id, target.branch))

    refetch = _collect_refetch_targets(repos, results, fetched_keys, cached_branches)
    if refetch:
        replacements = ports.fetch_branches(refetch, source_ids, snapshots, False, True)
        _add_download_repositories(sources, replacements)
        ports.save_branches(replacements)
        _parse_bundles([result for result in replacements if result.needs_parse], ports.parse)
        refetched = {(item.repo_id, item.branch): item for item in replacements}
        results = [refetched.pop((item.repo_id, item.branch), item) for item in results]
        results.extend(refetched.values())

    results.sort(key=lambda result: (result.repo_url, result.branch))
    return results, _apply_branch_results(repos, results)


def run(
    sources: SourceMap,
    repos: RepositoryMap,
    custom: Mapping[str, SourceConfig],
    daily: bool,
    branches: tuple[str, ...],
    ports: FetchPorts,
    *,
    cached_branches: Mapping[str, str] | None = None,
) -> FetchResult:
    sync_custom_sources(sources, custom)
    if not sources:
        raise ValueError("No discovered repositories; fetch stopped")

    refreshed, warnings, snapshots = _refresh_repo_metadata(sources, repos, ports.load_metadata, branches, custom)
    _replace_sorted(repos, refreshed)
    ports.prepare_downloads()
    results, updated_targets = _fetch_patches(sources, repos, snapshots, daily, branches, ports, cached_branches)
    active_ids = {repo_id for repo_id, metadata in repos.items() if any((metadata.get("branches") or {}).values())}
    image_issues, updated_images = refresh_bundle_images(
        repos,
        active_ids,
        snapshots,
        ports.fetch_images,
        ports.fetch_avatar_colors,
        ports.has_versioned_avatar,
        daily=daily,
    )
    _replace_sorted(sources, sources)
    return FetchResult(results, warnings, image_issues, updated_targets, updated_images)
