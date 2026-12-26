from collections.abc import Iterable, Sequence

from application.fetch import FetchResult
from application.ports import BranchFetchResult, ProjectCandidate
from common.constants import PACKAGE_EXAMPLE, PACKAGE_UNIVERSAL
from domain.models import AppStore


def format_summary(
    title: str,
    content: str,
    count: int = 0,
    *,
    heading: bool = True,
) -> str:
    content = content.strip()
    if not content:
        return ""
    if count:
        title = f"{title} ({count})"
    if heading:
        return f"## {title}\n\n{content}"
    return f"<details>\n<summary>{title}</summary>\n\n{content}\n\n</details>"


def format_group(lines: Sequence[str], title: str | None = None) -> str:
    if not lines:
        return ""
    content = "\n".join(f"- {line}" for line in lines)
    return format_summary(title, content, len(lines), heading=False) if title else content


def incomplete_apps_report(apps: AppStore, active_apps: set[str]) -> list[str]:
    incomplete_apps: list[tuple[bool, str]] = []
    for package_name in active_apps:
        app_data = apps.get(package_name)
        if app_data is None:
            continue
        name = app_data.get("name")
        icon_url = app_data.get("iconUrl")
        if package_name not in (PACKAGE_UNIVERSAL, PACKAGE_EXAMPLE):
            issues = []
            if icon_url is None:
                issues.append("missing icon")
            if name is None:
                issues.append("missing name")
            if issues:
                display_name = f" ({name})" if name else ""
                incomplete_apps.append(
                    (
                        bool(name),
                        f"`{package_name}`{display_name}: {', '.join(issues)}",
                    )
                )
    return [message for _, message in sorted(incomplete_apps)]


def _split_fetch_errors(results: Iterable[BranchFetchResult]) -> tuple[list[str], list[str]]:
    ignored: list[str] = []
    issues: list[str] = []
    for result in results:
        if not result.error_message:
            continue
        entry = f"{result.repo_url} ({result.branch}) | {result.error_message}"
        (ignored if result.status_changed else issues).append(entry)
    return ignored, issues


def fetch_error_sections(result: FetchResult) -> dict[str, tuple[list[str], list[str]]]:
    patch_ignored, patch_issues = _split_fetch_errors(result.branches)
    repository_issues: list[str] = []
    repository_ignored: list[str] = []
    for url, message, is_ignored in result.repository_warnings:
        (repository_ignored if is_ignored else repository_issues).append(f"{url} | {message}")
    return {
        "Metadata": (sorted(set(repository_issues), key=str.lower), sorted(set(repository_ignored), key=str.lower)),
        "Patches": (sorted(set(patch_issues), key=str.lower), sorted(set(patch_ignored), key=str.lower)),
        "Images": (sorted(set(result.image_issues), key=str.lower), []),
    }


def projects_report(repos: list[ProjectCandidate]) -> str:
    summary_sections = []
    for repo in repos:
        clean_desc = " ".join(repo.description.split())
        desc = f"\n  - Description: {clean_desc}" if clean_desc else ""
        summary_sections.append(
            f"- [{repo.full_name}]({repo.url}) | ⭐ {repo.stars}\n"
            f"  - Created: `{repo.created_at}` | Updated: `{repo.pushed_at}`{desc}"
        )

    return format_summary("🧭 New Projects", "\n\n".join(summary_sections), len(repos))
