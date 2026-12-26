# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import os
import re
from pathlib import Path
from typing import Any

from application.submissions import submit
from common.constants import (
    CUSTOM_JSON_PATH,
    SOURCES_BY_HOST,
    SOURCES_JSON_PATH,
)
from domain.repositories import build_repo_url, parse_repo_url
from infrastructure.files import load_json, save_json
from infrastructure.github_issues import close_issue, open_issues, upsert_comment

_REPO_URL_SECTION_RE = re.compile(r"^### Repository URL[ \t]*\r?\n(.*?)(?=^### |\Z)", re.MULTILINE | re.DOTALL)


def _extract_repo_url(body: str | None) -> tuple[bool, tuple[str, str] | None]:
    if not body:
        return False, None
    match = _REPO_URL_SECTION_RE.search(body)
    if not match:
        return False, None
    tokens = match.group(1).split()
    if len(tokens) != 1:
        return True, None
    cleaned = tokens[0].strip().strip("`<>").rstrip(",.;)")
    if not cleaned:
        return True, None
    if not cleaned.startswith("https://") and any(cleaned.lower().startswith(f"{host}/") for host in SOURCES_BY_HOST):
        cleaned = f"https://{cleaned}"
    source, repo = parse_repo_url(cleaned)
    return True, (source, repo) if source and repo else None


def run() -> None:
    repo_slug = os.environ.get("GITHUB_REPOSITORY")
    if not repo_slug or not os.environ.get("GITHUB_TOKEN"):
        raise SystemExit("Error: GITHUB_REPOSITORY and GITHUB_TOKEN environment variables are required.")

    issues = open_issues(repo_slug)
    if not issues:
        print("[add-bundle] No open issues found")
        return

    custom: dict[str, dict[str, Any]] = load_json(CUSTOM_JSON_PATH)
    sources: dict[str, dict[str, Any]] = load_json(SOURCES_JSON_PATH)
    added: list[tuple[str, int, bool]] = []
    for issue in issues:
        issue_number = issue["number"]
        has_comments = bool(issue.get("comments"))
        has_section, parsed = _extract_repo_url(issue.get("body"))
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
        decision, note = submit(canonical_url, issue["html_url"], custom, sources)
        if decision == "disabled":
            reason = f" ({note})" if note else ""
            upsert_comment(
                repo_slug,
                issue_number,
                f"This repository is currently disabled or excluded{reason}.",
                has_comments=has_comments,
            )
            continue

        if decision == "duplicate":
            upsert_comment(repo_slug, issue_number, "This repository is already added.", has_comments=has_comments)
            close_issue(repo_slug, issue_number)
            continue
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
    commit_message = " ".join(commit_message.splitlines())
    print(f"[add-bundle] Prepared commit: {commit_message}")
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        with Path(output_path).open("a", encoding="utf-8") as file:
            file.write(f"commit_message={commit_message}\n")


if __name__ == "__main__":
    run()
