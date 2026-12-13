import hashlib
import os
import time
import urllib.parse
from http import HTTPStatus
from threading import Lock
from typing import Any

import httpx2

from common.constants import CONCURRENCY, DEAD_LINK_HTTP_CODES, GIT_HOSTS, PROJECT_USER_AGENT

BROWSER_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
HASH_REQUEST_HEADERS = {"Accept-Encoding": "identity"}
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
        while True:
            with self.lock:
                now = time.monotonic()
                delay = self.next_request - now
                if delay <= 0:
                    self.next_request = now + self.interval
                    return
            time.sleep(delay)


GITLAB_RATE_LIMITER = _RateLimiter(requests=85, window_seconds=60)


def get_auth_headers(url: str, headers: dict[str, str] | None = None) -> httpx2.Headers:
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
        and "private-token" not in result_headers
        and (gitlab_token := os.environ.get("GITLAB_TOKEN"))
    ):
        result_headers["PRIVATE-TOKEN"] = gitlab_token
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
    response = HTTP_CLIENT.request(method, url, headers=get_auth_headers(url, headers), **kwargs)
    if not response.is_success:
        raise httpx2.HTTPStatusError(
            f"HTTP Error {response.status_code}: {response.reason_phrase}",
            request=response.request,
            response=response,
        )
    return response


def get_conditional_file(url: str, current_sha: str | None) -> tuple[str, bytes | None]:
    headers = dict(HASH_REQUEST_HEADERS)
    if current_sha:
        headers["If-None-Match"] = f'"{current_sha}"'
    try:
        response = request(url, headers)
        remote_hash = response.headers.get("ETag")
        if not remote_hash:
            remote_hash = hashlib.sha256(response.content).hexdigest()
        return remote_hash.removeprefix("W/").strip('"'), response.content
    except httpx2.HTTPStatusError as error:
        if error.response.status_code == HTTPStatus.NOT_MODIFIED and current_sha:
            return current_sha, None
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
