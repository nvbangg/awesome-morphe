# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from collections.abc import Iterable

from application import projects
from application.ports import ProjectCandidate
from common.constants import (
    PROJECTS_JSON_PATH,
    SOURCES_JSON_PATH,
)
from domain.models import SourceMap
from domain.repositories import parse_repo_url
from infrastructure import projects as repository_search
from infrastructure.files import load_model, save_json
from infrastructure.log import append_step_summary, format_elapsed, log_block
from infrastructure.readme import read_readme_repos
from infrastructure.schemas import PROJECTS, SOURCE_MAP
from presentation.reports import projects_report


def _filter_repos(
    repos: list[ProjectCandidate],
    sources: SourceMap | None = None,
    readme_repos: Iterable[str] | None = None,
) -> list[ProjectCandidate]:
    if not repos:
        return []

    projects_data = load_model(PROJECTS_JSON_PATH, PROJECTS)
    if sources is None:
        sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    if readme_repos is None:
        readme_repos = read_readme_repos()
    readme_repo_names = {(parse_repo_url(link)[1] or link).lower() for link in readme_repos}
    return projects.filter_repos(repos, sources, projects_data["excluded"], readme_repo_names)


def _verify_and_export_repos(
    candidates: list[ProjectCandidate], scanned_count: int, started_at: float | None = None
) -> str:
    elapsed_start = time.perf_counter() if started_at is None else started_at
    repos = projects.verify(candidates, repository_search.check_readmes(candidates))
    if repos is None:
        print(f"[projects] Skipped: README check failed | {format_elapsed(elapsed_start)}")
        return ""
    projects_data = load_model(PROJECTS_JSON_PATH, PROJECTS)
    new_projects = {repo.id: repo.url for repo in repos}
    if new_projects != projects_data["new"]:
        projects_data["new"] = new_projects
        save_json(PROJECTS_JSON_PATH, projects_data)
    print(
        f"[projects] Done: {len(repos)} new projects ({scanned_count} scanned, {len(candidates)} candidates) "
        f"| {format_elapsed(elapsed_start)}"
    )
    return projects_report(repos)


def run(
    sources: SourceMap | None = None,
    readme_repos: Iterable[str] | None = None,
) -> None:
    started_at = time.perf_counter()
    if readme_repos is None:
        try:
            readme_repos = read_readme_repos()
        except (OSError, ValueError) as error:
            print(f"[projects] Skipped: could not read README ({error}) | {format_elapsed(started_at)}")
            return
    queries = repository_search.build_queries()
    if not queries:
        print(f"[projects] Done: no search queries | {format_elapsed(started_at)}")
        return
    with log_block("[projects] Search queries"):
        print("\n".join(queries))
        if projects.EXCLUDED_KEYWORDS:
            print(f"\nExcluded keywords: {', '.join(projects.EXCLUDED_KEYWORDS)}")
    raw_repos = repository_search.search_repos(queries)
    if raw_repos is None:
        print(f"[projects] Skipped: search incomplete | {format_elapsed(started_at)}")
        return
    candidates = _filter_repos(raw_repos, sources, readme_repos)
    summary = _verify_and_export_repos(candidates, len(raw_repos), started_at)
    append_step_summary(summary)
