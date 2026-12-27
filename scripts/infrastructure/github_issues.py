import json
import os
import urllib.parse
import urllib.request
from typing import Any

from common.constants import PROJECT_USER_AGENT

ADD_BUNDLE_LABEL = "add-bundle"
BOT_COMMENT_AUTHOR = "github-actions[bot]"
BOT_COMMENT_MARKER = "<!-- add-bundle-bot -->"
GITHUB_API_BASE = "https://api.github.com/repos"
ISSUES_PAGE_SIZE = 100
REQUEST_TIMEOUT_SECONDS = 15


def _github_api(path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> Any:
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
        comments = _github_api(f"/{repo_slug}/issues/{issue_number}/comments?per_page={ISSUES_PAGE_SIZE}") or []
        existing = next(
            (
                comment
                for comment in comments
                if (comment.get("user") or {}).get("login") == BOT_COMMENT_AUTHOR
                and (comment.get("body") or "").startswith(BOT_COMMENT_MARKER)
            ),
            None,
        )
    if existing is not None:
        if (existing.get("body") or "").strip() == body:
            return
        _github_api(f"/{repo_slug}/issues/comments/{existing['id']}", method="PATCH", payload={"body": body})
    elif not update_only:
        _github_api(f"/{repo_slug}/issues/{issue_number}/comments", method="POST", payload={"body": body})


def open_issues(repo_slug: str) -> list[dict]:
    query = urllib.parse.urlencode(
        {
            "state": "open",
            "labels": ADD_BUNDLE_LABEL,
            "sort": "created",
            "direction": "asc",
            "per_page": ISSUES_PAGE_SIZE,
        }
    )
    return [issue for issue in (_github_api(f"/{repo_slug}/issues?{query}") or []) if "pull_request" not in issue]


def close_issue(repo_slug: str, issue_number: int) -> None:
    _github_api(
        f"/{repo_slug}/issues/{issue_number}", method="PATCH", payload={"state": "closed", "state_reason": "completed"}
    )
