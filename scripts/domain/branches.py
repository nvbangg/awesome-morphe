import re
from collections.abc import Mapping

from common.constants import DEFAULT_BRANCHES
from domain.models import BranchState, BranchTarget

_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def _parse_semver(version: str) -> tuple[tuple[int, ...], int, tuple[tuple[int, int, str], ...]] | None:
    match = _SEMVER_RE.match(version.strip())
    if not match:
        return None
    core = [int(part) for part in match.group(1).split(".")]
    while len(core) > 1 and core[-1] == 0:
        core.pop()
    prerelease = match.group(2)
    if not prerelease:
        return (tuple(core), 1, ())
    identifiers = tuple(
        (0, int(identifier), "") if identifier.isdigit() else (1, 0, identifier.lower())
        for identifier in prerelease.split(".")
    )
    return (tuple(core), 0, identifiers)


def _is_newer_branch(candidate: BranchState, current: BranchState) -> bool:
    candidate_version = _parse_semver(candidate["version"])
    current_version = _parse_semver(current["version"])
    if candidate_version is not None and current_version is not None:
        return candidate_version > current_version
    return candidate["updatedAt"] > current["updatedAt"]


def select_repo_branch(
    source: str,
    repo: str,
    branches: Mapping[str, BranchState | None],
) -> tuple[BranchTarget | None, BranchTarget | None]:
    branch_targets: dict[str, BranchTarget] = {}
    for branch in DEFAULT_BRANCHES:
        metadata = branches.get(branch)
        if metadata:
            branch_targets[branch] = BranchTarget(source, repo, branch, metadata)
    main_target = branch_targets.get("main")
    chosen = main_target
    for branch in DEFAULT_BRANCHES[1:]:
        candidate = branch_targets.get(branch)
        if candidate and (chosen is None or _is_newer_branch(candidate.metadata, chosen.metadata)):
            chosen = candidate
    return chosen, main_target


def matches_download(
    source: str, repo: str, repo_id: str, download_source: str | None, download_repo: str, download_id: str | None
) -> bool:
    same_repo = download_source == source and download_repo.lower() == repo.lower()
    return same_repo or bool(repo_id and download_id == repo_id)
