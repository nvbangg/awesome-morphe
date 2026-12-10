# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor

from common.constants import (
    CONCURRENCY,
    PROJECTS_JSON_PATH,
    UNAVAILABLE_HTTP_CODES,
)
from common.files import load_json
from common.http import check_link_status
from common.models import PROJECTS
from common.repositories import build_repo_url, fetch_repo_details, parse_repo_url
from common.summary import append_step_summary, format_summary_section


def run() -> None:
    projects = PROJECTS.validate_python(load_json(PROJECTS_JSON_PATH))
    repo_urls = projects["readmeRepos"]
    link_urls = projects["readmeLinks"]
    print(f"Auditing {len(repo_urls)} repositories and {len(link_urls)} links from README...")

    issues: list[str] = []
    other_errors: list[str] = []

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        repo_futures = [(url, executor.submit(fetch_repo_details, url)) for url in repo_urls]
        link_futures = [(url, executor.submit(check_link_status, url)) for url in link_urls]

        for url, future in repo_futures:
            details = future.result()
            if details.get("is_404"):
                issues.append(f"{url}: 404 Not Found")
            elif details.get("is_451"):
                issues.append(f"{url}: 451 Unavailable For Legal Reasons")
            elif details.get("is_archived"):
                issues.append(f"{url}: Repository is archived")
            elif full_name := details.get("full_name"):
                source, original_repo = parse_repo_url(url)
                if source and original_repo and full_name.lower() != original_repo.lower():
                    issues.append(f"{url} -> {build_repo_url(source, full_name)}")
            elif details.get("error"):
                other_errors.append(f"{url}: {details['error']}")

        for url, future in link_futures:
            status = future.result()
            if status.get("is_dead") or status.get("status_code") in UNAVAILABLE_HTTP_CODES:
                issues.append(f"{url}: {status.get('error', 'Dead')}")
            elif status.get("is_redirect"):
                issues.append(f"{url} -> {status.get('final_url', '')}")
            elif status.get("error"):
                other_errors.append(f"{url}: {status['error']}")

    print(f"Audited {len(repo_urls)} repositories and {len(link_urls)} links.")

    summary_sections = ["\n".join(f"- {issue}" for issue in sorted(issues))] if issues else []
    if other_errors:
        details = format_summary_section(
            "Other errors",
            "\n".join(f"- {error}" for error in sorted(other_errors)),
            heading_level=None,
        )
        summary_sections.append("- " + details.replace("\n", "\n  "))
    if not issues and not other_errors:
        summary_sections.append("All repositories and links are active.")

    summary = format_summary_section(
        "📋 README Audit",
        "\n\n".join(summary_sections),
        len(issues) + len(other_errors),
        heading_level=2,
        display="normal",
    )
    append_step_summary(summary)
