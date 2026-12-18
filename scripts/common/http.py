import hashlib
import os
import time
import urllib.parse
from http import HTTPStatus
from threading import Lock
from typing import Any

import httpx2
from pydantic import ValidationError

from common.constants import (
    CONCURRENCY,
    DEAD_LINK_HTTP_CODES,
    GIT_HOSTS,
    HASH_REQUEST_HEADERS,
    PROJECT_USER_AGENT,
    UNAVAILABLE_HTTP_CODES,
)
from common.models import GITEA_REPOSITORY, GITHUB_REPOSITORY, GITLAB_REPOSITORY
from common.repositories import parse_repo_url

BROWSER_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
GIT_HOST_NAMES = frozenset(config["host"] for config in GIT_HOSTS.values())
HTTP_TIMEOUT_SECONDS = 30
HTTP_MAX_CONNECTIONS = 100
HTTP_CLIENT = httpx2.Client(
    follow_redirects=True,
    timeout=HTTP_TIMEOUT_SECONDS,
    limits=httpx2.Limits(max_connections=HTTP_MAX_CONNECTIONS, max_keepalive_connections=CONCURRENCY),
)


class _RateLimiter:
    def __init__(self, requests: int = 0, window_seconds: float = 0) -> None:
        self.interval = window_seconds / requests if requests > 0 else 0.0
        self.lock = Lock()
        self.next_request = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            scheduled = max(now, self.next_request)
            self.next_request = scheduled + self.interval
            delay = scheduled - now
        if delay > 0:
            time.sleep(delay)


GITLAB_RATE_LIMITER = _RateLimiter(requests=85, window_seconds=60)


def _get_auth_headers(url: str, headers: dict[str, str] | None = None) -> httpx2.Headers:
    result_headers = httpx2.Headers(headers)
    parsed_url = urllib.parse.urlsplit(url)
    hostname = parsed_url.hostname or ""

    if "user-agent" not in result_headers:
        is_git_host = hostname in GIT_HOST_NAMES or hostname.endswith((".github.com", ".githubusercontent.com"))
        result_headers["User-Agent"] = PROJECT_USER_AGENT if is_git_host else BROWSER_USER_AGENT

    if parsed_url.scheme != "https" or "authorization" in result_headers:
        return result_headers

    if hostname == "api.github.com":
        github_token = (
            os.environ.get("GH_SEARCH_TOKEN") if parsed_url.path.startswith("/search/") else None
        ) or os.environ.get("GITHUB_TOKEN")
        if github_token:
            result_headers["Authorization"] = f"Bearer {github_token}"
    elif (
        hostname == "gitlab.com"
        and parsed_url.path.startswith("/api/v4/")
        and (gitlab_token := os.environ.get("GITLAB_TOKEN"))
    ):
        result_headers["Authorization"] = f"Bearer {gitlab_token}"
    elif (
        hostname == "codeberg.org"
        and parsed_url.path.startswith("/api/v1/")
        and (codeberg_token := os.environ.get("CODEBERG_TOKEN"))
    ):
        result_headers["Authorization"] = f"token {codeberg_token}"

    return result_headers


def request(
    url: str,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    **kwargs: Any,
) -> httpx2.Response:
    if urllib.parse.urlsplit(url).hostname == "gitlab.com":
        GITLAB_RATE_LIMITER.wait()
    response = HTTP_CLIENT.request(method, url, headers=_get_auth_headers(url, headers), **kwargs)
    if not response.is_success:
        raise httpx2.HTTPStatusError(
            f"HTTP Error {response.status_code}: {response.reason_phrase}",
            request=response.request,
            response=response,
        )
    return response


def get_conditional_file(url: str, current_hash: str | None) -> tuple[str, bytes | None]:
    headers = dict(HASH_REQUEST_HEADERS)
    if current_hash:
        headers["If-None-Match"] = f'"{current_hash}"'
    try:
        response = request(url, headers)
        remote_hash = response.headers.get("ETag")
        if not remote_hash:
            remote_hash = hashlib.sha256(response.content).hexdigest()
        return remote_hash.removeprefix("W/").strip('"'), response.content
    except httpx2.HTTPStatusError as error:
        if error.response.status_code == HTTPStatus.NOT_MODIFIED and current_hash:
            return current_hash, None
        raise


def check_link_status(url: str) -> dict:
    try:
        response = request(url)
        final_url = str(response.url).rstrip("/")
        original_url = str(httpx2.URL(url)).rstrip("/")
        if final_url != original_url:
            return {"is_redirect": True, "final_url": final_url}
        return {"is_active": True}
    except httpx2.HTTPStatusError as error:
        if error.response.status_code in DEAD_LINK_HTTP_CODES:
            return {"is_dead": True, "error": str(error)}
        return {"error": str(error), "status_code": error.response.status_code}
    except (httpx2.RequestError, httpx2.InvalidURL, ValueError) as error:
        return {"error": str(error)}


def fetch_repo_details(repo_url: str, etag: str | None = None) -> dict:
    source, repo = parse_repo_url(repo_url)
    if not source or not repo:
        return {}

    host = GIT_HOSTS[source]["host"]
    api = GIT_HOSTS[source]["api"]
    api_url = (
        f"https://api.github.com/repos/{repo}"
        if api == "github"
        else f"https://{host}/api/v1/repos/{repo}"
        if api == "gitea"
        else f"https://{host}/api/v4/projects/{urllib.parse.quote(repo, safe='')}"
    )

    try:
        response = request(api_url, {"If-None-Match": etag}) if source == "github" and etag else request(api_url)
        if api in ("github", "gitea"):
            validator = GITHUB_REPOSITORY if api == "github" else GITEA_REPOSITORY
            data = validator.validate_python(response.json())
            stars = data.get("stargazers_count" if api == "github" else "stars_count", 0)
            avatar = data.get("avatar_url") or data.get("owner", {}).get("avatar_url")
            full_name = data["full_name"]
            parent = data.get("parent")
            forked_from = parent.get("full_name") if parent else None
        else:
            data = GITLAB_REPOSITORY.validate_python(response.json())
            stars = data.get("star_count", 0)
            avatar = data.get("avatar_url") or (data.get("namespace") or {}).get("avatar_url")
            if isinstance(avatar, str) and avatar.startswith("/"):
                avatar = urllib.parse.urljoin(f"https://{host}/", avatar)
            full_name = data["path_with_namespace"]
            parent = data.get("forked_from_project")
            forked_from = parent.get("path_with_namespace") if parent else None
        details = {
            "id": f"{source}:{data['id']}",
            "stars": stars,
            "description": data.get("description"),
            "avatar_url": avatar,
            "full_name": full_name,
            "is_archived": bool(data.get("archived")),
        }
        if default_branch := data.get("default_branch"):
            details["default_branch"] = default_branch
        if isinstance(forked_from, str) and (parent_repo := forked_from.strip()):
            details["forked_from"] = parent_repo
        if source == "github":
            details["etag"] = response.headers.get("etag")
        return details
    except ValidationError as error:
        print(f"[warning] {repo_url}: Invalid repository data: {error}")
        return {"error": "Invalid repository data"}
    except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        details: dict[str, str | bool] = {"error": str(error)}
        if isinstance(error, httpx2.HTTPStatusError):
            if source == "github" and etag and error.response.status_code == HTTPStatus.NOT_MODIFIED:
                return {"not_modified": True, "etag": error.response.headers.get("etag") or etag}
            if error.response.status_code in UNAVAILABLE_HTTP_CODES:
                details[f"is_{error.response.status_code}"] = True
        return details
