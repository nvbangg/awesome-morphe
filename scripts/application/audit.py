from urllib.parse import urlsplit

from application.ports import RepositoryResult
from domain.repositories import build_repo_url, parse_repo_url


def classify(
    public_repos: dict[str, str],
    hidden_repos: dict[str, str],
    hidden_links: list[str],
    repo_results: dict[str, RepositoryResult],
    link_results: dict[str, dict],
) -> tuple[list[str], list[str], list[str]]:
    issues: list[str] = []
    other_errors: list[str] = []
    available: list[str] = []
    repos = hidden_repos | public_repos
    for key, url in repos.items():
        details = repo_results[url].details
        if details.get("is_404"):
            unavailable = "404 Not Found"
        elif details.get("is_451"):
            unavailable = "451 Unavailable For Legal Reasons"
        elif details.get("is_archived"):
            unavailable = "Repository is archived"
        else:
            unavailable = None
        if unavailable:
            if key in public_repos:
                issues.append(f"{url} | {unavailable}")
        elif details.get("error"):
            other_errors.append(f"{url} | {details['error']}")
        elif full_name := details.get("full_name"):
            source, original_repo = parse_repo_url(url)
            renamed = original_repo and full_name.lower() != original_repo.lower()
            line = f"{url} -> {build_repo_url(source, full_name)}" if renamed else url
            if renamed and key in public_repos:
                issues.append(line)
            if key in hidden_repos:
                available.append(line)

    hidden_link_set = set(hidden_links)
    for url, status in link_results.items():
        hidden = url in hidden_link_set
        if status.get("is_redirect"):
            original = urlsplit(url)
            final = urlsplit(status["final_url"])
            is_login_redirect = (
                original.hostname == final.hostname and final.path.rstrip("/").endswith("/login") and bool(final.query)
            )
            if not is_login_redirect:
                (available if hidden else issues).append(f"{url} -> {status['final_url']}")
        elif status.get("is_restricted"):
            other_errors.append(f"{url} | {status['error']}")
        elif status.get("is_dead") or status.get("error"):
            if not hidden:
                issues.append(f"{url} | {status.get('error', 'Dead')}")
        elif hidden and status.get("is_active"):
            available.append(url)

    return issues, other_errors, available
