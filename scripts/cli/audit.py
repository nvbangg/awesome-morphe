# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import time
from concurrent.futures import ThreadPoolExecutor

from application.audit import classify
from common.constants import CONCURRENCY, README_PATH
from infrastructure.log import append_step_summary, format_elapsed, log_group
from infrastructure.readme import check_readme_link, read_links, targets
from infrastructure.repositories.api import fetch_repositories
from presentation.reports import format_group, format_summary


def run() -> list[str] | None:
    started_at = time.perf_counter()
    print("[audit] Auditing README...")
    try:
        public_urls, hidden_urls = read_links(README_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        append_step_summary(format_summary("📋 README Audit", "- Could not read README links", 1))
        print(f"[audit] Could not read README links: {error} | {format_elapsed(started_at)}")
        return None

    public_repos, link_urls = targets(public_urls, include_parent_repos=True)
    hidden_repos, hidden_links = targets(hidden_urls, include_parent_repos=False)
    public_url_keys = {url.lower().rstrip("/").removesuffix(".git") for url in public_urls}
    hidden_repos = {key: url for key, url in hidden_repos.items() if key not in public_url_keys}
    repo_urls = list(public_repos.values())

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        repos = hidden_repos | public_repos
        repo_future = executor.submit(fetch_repositories, repos.values())
        link_futures = {url: executor.submit(check_readme_link, url) for url in (*link_urls, *hidden_links)}

        repo_results = repo_future.result()
        link_results = {url: future.result() for url, future in link_futures.items()}
    issues, other_errors, available = classify(public_repos, hidden_repos, hidden_links, repo_results, link_results)
    sorted_issues = sorted(issues)
    sorted_other = sorted(other_errors)
    sorted_available = sorted(available)
    log_group("[audit] Errors", sorted_issues)
    log_group("[audit] Other errors", sorted_other)
    log_group("[audit] Hidden links available for review", sorted_available)
    errors_summary = format_group(sorted_issues)
    other_summary = format_group(sorted_other, "Other errors")
    available_summary = format_group(sorted_available, "Hidden links available for review")
    summary_body = "\n\n".join(filter(None, (errors_summary, other_summary, available_summary)))
    summary = format_summary("📋 README Audit", summary_body, len(issues))
    append_step_summary(summary)
    print(
        f"[audit] Done: {len(repos)} repos and {len(link_futures)} links checked, "
        f"{len(issues) + len(other_errors)} issues | {format_elapsed(started_at)}"
    )
    return repo_urls
