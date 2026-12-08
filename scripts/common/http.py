import os
import time
import urllib.parse
from http import HTTPStatus
from threading import Lock
from typing import Any

import httpx2

from common.constants import DEAD_LINK_HTTP_CODES, PROJECT_USER_AGENT

GITLAB_REQUESTS_PER_MINUTE = 90  # GitLab Free API limit: 100 requests per minute.
GITLAB_RATE_LIMIT_WINDOW_SECONDS = 60
GITLAB_MAX_RETRIES = 2

HTTP_CLIENT = httpx2.Client(follow_redirects=True)


class _GitLabRateLimiter:
    def __init__(self, interval: float = GITLAB_RATE_LIMIT_WINDOW_SECONDS / GITLAB_REQUESTS_PER_MINUTE) -> None:
        self.interval = interval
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

    def defer(self, seconds: float) -> None:
        with self.lock:
            self.next_request = max(self.next_request, time.monotonic() + seconds)


GITLAB_RATE_LIMITER = _GitLabRateLimiter()


def get_auth_headers(url: str, headers: dict[str, str] | None = None) -> httpx2.Headers:
    result_headers = httpx2.Headers(headers)
    parsed_url = urllib.parse.urlparse(url)
    hostname = parsed_url.hostname or ""
    is_github = any(
        hostname == domain or hostname.endswith(f".{domain}") for domain in ("github.com", "githubusercontent.com")
    )
    is_gitlab = hostname == "gitlab.com"

    if "user-agent" not in result_headers:
        result_headers["User-Agent"] = (
            PROJECT_USER_AGENT
            if is_github or is_gitlab or hostname == "codeberg.org"
            else "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        )

    if parsed_url.scheme != "https" or "authorization" in result_headers:
        return result_headers

    if hostname == "api.github.com" and (github_token := os.environ.get("GITHUB_TOKEN")):
        result_headers["Authorization"] = f"Bearer {github_token}"
    elif (
        is_gitlab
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
    is_gitlab = urllib.parse.urlsplit(url).hostname == "gitlab.com"
    for attempt in range(GITLAB_MAX_RETRIES + 1):
        if is_gitlab:
            GITLAB_RATE_LIMITER.wait()
        response = HTTP_CLIENT.request(method, url, headers=get_auth_headers(url, headers), **kwargs)
        if not is_gitlab or response.status_code != HTTPStatus.TOO_MANY_REQUESTS:
            break
        retry_after = response.headers.get("Retry-After", "")
        delay = int(retry_after) if retry_after.isdecimal() else GITLAB_RATE_LIMIT_WINDOW_SECONDS
        GITLAB_RATE_LIMITER.defer(delay)
        if attempt == GITLAB_MAX_RETRIES or method.upper() not in ("GET", "HEAD"):
            break
    if not response.is_success:
        raise httpx2.HTTPStatusError(
            f"HTTP Error {response.status_code}: {response.reason_phrase}",
            request=response.request,
            response=response,
        )
    return response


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
