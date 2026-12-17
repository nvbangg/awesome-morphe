# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from common.constants import (
    CUSTOM_JSON_PATH,
    PROJECT_USER_AGENT,
    REPOS_JSON_PATH,
)
from common.files import load_json, save_json
from common.repositories import (
    SOURCES_BY_HOST,
    build_repo_url,
    get_disabled_ids,
    parse_owner_url,
)
from common.repositories import parse_repo_url as parse_repository_url

ADD_BUNDLE_LABEL = "add-bundle"
BOT_COMMENT_MARKER = "<!-- add-bundle-bot -->"
GITHUB_API_BASE = "https://api.github.com/repos"
ISSUES_PAGE_SIZE = 100
REQUEST_TIMEOUT_SECONDS = 15

_REPO_URL_SECTION_RE = re.compile(r"^### Repository URL[ \t]*\r?\n(.*?)(?=^### |\Z)", re.MULTILINE | re.DOTALL)


def parse_repo_url(raw_url: str) -> tuple[str, str] | tuple[None, None]:
    cleaned = raw_url.strip().strip("`<>").rstrip(",.;)")
    if not cleaned:
        return None, None
    if not cleaned.startswith(("http://", "https://")) and any(
        cleaned.lower().startswith(f"{host}/") for host in SOURCES_BY_HOST
    ):
        cleaned = f"https://{cleaned}"
    return parse_repository_url(cleaned)


def extract_repo_url(body: str | None) -> tuple[bool, tuple[str, str] | None]:
    if not body:
        return False, None
    match = _REPO_URL_SECTION_RE.search(body)
    if not match:
        return False, None
    tokens = match.group(1).split()
    if len(tokens) != 1:
        return True, None
    source, repo = parse_repo_url(tokens[0])
    return True, (source, repo) if source and repo else None


def github_api(path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {os.environ.get('GITHUB_TOKEN')}",
        "User-Agent": PROJECT_USER_AGENT,
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{GITHUB_API_BASE}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        content = response.read()
        return json.loads(content) if content else None


def upsert_comment(
    repo_slug: str,
    issue_number: int,
    message: str,
    *,
    has_comments: bool = True,
    update_only: bool = False,
) -> None:
    body = f"{BOT_COMMENT_MARKER}\n{message}"
    existing = None
    if has_comments:
        comments = github_api(f"/{repo_slug}/issues/{issue_number}/comments?per_page={ISSUES_PAGE_SIZE}") or []
        existing = next(
            (comment for comment in comments if BOT_COMMENT_MARKER in (comment.get("body") or "")),
            None,
        )
    if existing is not None:
        if (existing.get("body") or "").strip() == body:
            return
        github_api(f"/{repo_slug}/issues/comments/{existing['id']}", method="PATCH", payload={"body": body})
    elif not update_only:
        github_api(f"/{repo_slug}/issues/{issue_number}/comments", method="POST", payload={"body": body})


def run() -> None:
    repo_slug = os.environ.get("GITHUB_REPOSITORY")
    if not repo_slug or not os.environ.get("GITHUB_TOKEN"):
        raise SystemExit("Error: GITHUB_REPOSITORY and GITHUB_TOKEN environment variables are required.")

    query = urllib.parse.urlencode(
        {
            "state": "open",
            "labels": ADD_BUNDLE_LABEL,
            "sort": "created",
            "direction": "asc",
            "per_page": ISSUES_PAGE_SIZE,
        }
    )
    issues = [issue for issue in (github_api(f"/{repo_slug}/issues?{query}") or []) if "pull_request" not in issue]
    if not issues:
        print("[add-bundle] No open issues found")
        return

    custom: dict[str, dict[str, Any]] = load_json(CUSTOM_JSON_PATH)
    registry: dict[str, Any] = load_json(REPOS_JSON_PATH)
    sources: dict[str, dict[str, Any]] = registry.get("sources", {})
    excluded_repos = {url.lower() for url in registry.get("excludedRepos", [])}
    custom_by_lower = {url.lower(): config for url, config in custom.items() if isinstance(config, dict)}
    disabled_owners = {
        owner_url: config
        for url, config in custom_by_lower.items()
        if (owner_url := parse_owner_url(url)) and config.get("disabled") is True
    }
    disabled_ids = get_disabled_ids(sources)

    added: list[tuple[str, int, bool]] = []
    for issue in issues:
        issue_number = issue["number"]
        has_comments = bool(issue.get("comments"))
        has_section, parsed = extract_repo_url(issue.get("body"))
        if not has_section:
            continue
        if parsed is None:
            upsert_comment(
                repo_slug,
                issue_number,
                "Invalid or unsupported repository URL.",
                has_comments=has_comments,
            )
            continue

        source, repo = parsed
        canonical_url = build_repo_url(source, repo)
        assert canonical_url is not None
        lower_url = canonical_url.lower()
        source_entry = sources.get(lower_url, {})
        custom_entry = custom_by_lower.get(lower_url)
        owner_entry = next(
            (config for owner_url, config in disabled_owners.items() if lower_url.startswith(f"{owner_url}/")),
            None,
        )
        if (
            (custom_entry is not None and custom_entry.get("disabled") is True)
            or owner_entry is not None
            or lower_url in excluded_repos
            or source_entry.get("disabled") is True
            or source_entry.get("id") in disabled_ids
        ):
            note = (custom_entry or {}).get("note") or (owner_entry or {}).get("note")
            reason = f" ({note.strip()})" if isinstance(note, str) and note.strip() else ""
            upsert_comment(
                repo_slug,
                issue_number,
                f"This repository is currently disabled or excluded{reason}.",
                has_comments=has_comments,
            )
            continue

        if custom_entry is not None or lower_url in sources:
            upsert_comment(repo_slug, issue_number, "This repository is already added.", has_comments=has_comments)
            github_api(
                f"/{repo_slug}/issues/{issue_number}",
                method="PATCH",
                payload={"state": "closed", "state_reason": "completed"},
            )
            continue

        entry = {"request": issue["html_url"]}
        custom[canonical_url] = entry
        custom_by_lower[lower_url] = entry
        added.append((repo, issue_number, has_comments))

    if not added:
        print("[add-bundle] No new bundles added")
        return

    save_json(CUSTOM_JSON_PATH, custom)
    for repo, issue_number, has_comments in added:
        if has_comments:
            upsert_comment(
                repo_slug,
                issue_number,
                f"Added `{repo}`. It will be synced on the next scheduled run.",
                update_only=True,
            )
    closes = ", ".join(f"closes #{number}" for _, number, _ in added)
    commit_message = f"Add {added[0][0]} ({closes})" if len(added) == 1 else f"Add {len(added)} bundles ({closes})"
    print(f"[add-bundle] Prepared commit: {commit_message}")
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        with Path(output_path).open("a", encoding="utf-8") as file:
            file.write(f"commit_message={commit_message}\n")


if __name__ == "__main__":
    run()
