from collections.abc import Mapping

from application.ports import FileSnapshot, RepositoryResult
from domain.models import RepositoryMap, RepositoryState, SourceConfig, SourceMap
from domain.repositories import build_repo_url, canonical_repo_url, get_disabled_rules

ARCHIVED_REPOSITORY_MESSAGE = "Repository is archived"


def _clone_repo_state(metadata: RepositoryState) -> RepositoryState:
    cloned = metadata.copy()
    if "branches" in cloned:
        cloned["branches"] = dict(cloned["branches"])
    return cloned


def merge_repositories(
    sources: SourceMap,
    existing: RepositoryMap,
    custom: Mapping[str, SourceConfig] | None,
    results: dict[str, RepositoryResult],
    branches: tuple[str, ...],
) -> tuple[RepositoryMap, list[tuple[str, str, bool]], dict[str, RepositoryResult]]:
    repositories: RepositoryMap = {
        repo_id: _clone_repo_state(metadata) for repo_id, metadata in existing.items() if metadata.get("repo")
    }
    resolved_ids = {
        result.details["id"]
        for result in results.values()
        if result.details.get("id") and not (result.details.get("is_404") or result.details.get("is_451"))
    }
    snapshots: dict[str, RepositoryResult] = {}
    warnings: list[tuple[str, str, bool]] = []

    def canonical_result(url: str) -> bool:
        details = results[url].details
        canonical = build_repo_url(details.get("id", ":").split(":", 1)[0], details.get("full_name"))
        return bool(canonical and url.lower() == canonical.lower())

    for url in sorted(results, key=canonical_result):
        result = results[url]
        details = result.details
        entry = sources[url]
        previous_id = entry.get("id")
        unavailable = bool(details.get("is_404") or details.get("is_451"))
        if details.get("error") or not details.get("id"):
            warnings.append((url, details.get("error") or "Invalid repository data", unavailable))
            if unavailable:
                if (
                    previous_id
                    and previous_id.split(":", 1)[0] in ("github", "gitlab")
                    and previous_id not in resolved_ids
                    and previous_id in repositories
                ):
                    metadata = repositories[previous_id]
                    metadata["branches"] = {branch: None for branch in branches}
                    snapshots[previous_id] = RepositoryResult(
                        details,
                        {branch: FileSnapshot(unavailable=True) for branch in branches},
                        FileSnapshot(unavailable=True),
                    )
                if url != canonical_repo_url(previous_id, existing):
                    entry["id"] = None
            elif (
                previous_id
                and details.get("id") == previous_id
                and details.get("full_name", "").lower() == existing.get(previous_id, {}).get("repo", "").lower()
                and previous_id not in snapshots
            ):
                snapshots[previous_id] = result
            continue
        repo_id = details["id"]
        entry["id"] = repo_id
        full_name = details["full_name"]
        canonical_url = build_repo_url(repo_id.split(":", 1)[0], full_name)
        if canonical_url:
            sources.setdefault(canonical_url.lower(), {})["id"] = repo_id
        snapshots[repo_id] = result
        if repo_id not in repositories:
            repositories[repo_id] = _clone_repo_state(existing.get(repo_id, {}))
        metadata = repositories[repo_id]
        avatar_url = details.get("avatar_url") or ""
        if not metadata.get("imageHash") and avatar_url != metadata.get("avatarUrl"):
            metadata.pop("accentColor", None)
        metadata["repo"] = full_name
        metadata["description"] = details.get("description") or ""
        metadata["avatarUrl"] = avatar_url
        metadata["stars"] = details.get("stars", 0)
        if details.get("is_archived"):
            metadata["isArchived"] = True
        else:
            metadata.pop("isArchived", None)
        if forked_from := details.get("forked_from"):
            metadata["forkedFrom"] = forked_from
        else:
            metadata.pop("forkedFrom", None)
        if "donate" in details:
            if details["donate"]:
                metadata["donate"] = details["donate"]
            else:
                metadata.pop("donate", None)
        if metadata.get("isArchived"):
            warnings.append((url, ARCHIVED_REPOSITORY_MESSAGE, True))
    _, _, disabled_ids = get_disabled_rules(sources, custom)
    enabled_ids = {entry["id"] for entry in sources.values() if entry.get("id") not in disabled_ids and entry.get("id")}
    repositories = {repo_id: metadata for repo_id, metadata in repositories.items() if repo_id in enabled_ids}
    warnings = [
        (url, message, ignored)
        for url, message, ignored in warnings
        if sources.get(url, {}).get("id") not in disabled_ids
    ]
    return repositories, warnings, snapshots


def apply_image_snapshot(metadata: RepositoryState, snapshot: FileSnapshot, color: str | None) -> bool:
    if snapshot.unavailable:
        had_image = bool(metadata.get("imageHash"))
        if had_image:
            metadata.pop("accentColor", None)
        metadata["imageHash"] = None
        return had_image
    if snapshot.error or (snapshot.hash == metadata.get("imageHash") and "accentColor" in metadata):
        return False
    metadata["imageHash"] = snapshot.hash
    metadata["accentColor"] = color
    return True
