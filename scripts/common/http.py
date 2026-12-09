import os
import re
import time
import urllib.parse
from http import HTTPStatus
from math import ceil
from threading import Lock
from typing import Any

import httpx2

from common.constants import DEAD_LINK_HTTP_CODES, PROJECT_USER_AGENT

GITLAB_REQUESTS_PER_MINUTE = 90  # GitLab Free API limit: 100 requests per minute.
GITHUB_SEARCH_REQUESTS_PER_MINUTE = 9
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_MAX_RETRIES = 2
RATE_LIMIT_BACKOFF_FACTOR = 2
GITHUB_RETRY_DELAY_PATTERN = re.compile(r"\btry again in (\d+(?:\.\d+)?)s\b", re.IGNORECASE)

HTTP_CLIENT = httpx2.Client(follow_redirects=True)


class _RateLimiter:
    def __init__(self, interval: float) -> None:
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


GITLAB_RATE_LIMITER = _RateLimiter(RATE_LIMIT_WINDOW_SECONDS / GITLAB_REQUESTS_PER_MINUTE)
GITHUB_SEARCH_RATE_LIMITER = _RateLimiter(RATE_LIMIT_WINDOW_SECONDS / GITHUB_SEARCH_REQUESTS_PER_MINUTE)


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

    if hostname == "api.github.com":
        github_token = (
            os.environ.get("GH_SEARCH_TOKEN") if parsed_url.path.startswith("/search/") else None
        ) or os.environ.get("GITHUB_TOKEN")
        if github_token:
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
    parsed_url = urllib.parse.urlsplit(url)
    is_gitlab = parsed_url.hostname == "gitlab.com"
    is_github_search = parsed_url.hostname == "api.github.com" and parsed_url.path.startswith("/search/")
    limiter = GITLAB_RATE_LIMITER if is_gitlab else GITHUB_SEARCH_RATE_LIMITER if is_github_search else None
    rate_details = ""
    for attempt in range(RATE_LIMIT_MAX_RETRIES + 1):
        if limiter is not None:
            limiter.wait()
        response = HTTP_CLIENT.request(method, url, headers=get_auth_headers(url, headers), **kwargs)
        rate_limited = response.status_code == HTTPStatus.TOO_MANY_REQUESTS or (
            is_github_search
            and response.status_code == HTTPStatus.FORBIDDEN
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or "retry-after" in response.headers
                or "rate limit" in response.text.lower()
            )
        )
        if limiter is None or not rate_limited:
            break
        if is_github_search:
            rate_details = f"path={parsed_url.path}" + "".join(
                f", {name}={value}"
                for name in (
                    "x-ratelimit-resource",
                    "x-ratelimit-limit",
                    "x-ratelimit-remaining",
                    "x-ratelimit-used",
                    "x-ratelimit-reset",
                    "retry-after",
                    "x-github-request-id",
                    "server",
                    "date",
                )
                if (value := response.headers.get(name)) is not None
            )
        retry_after = response.headers.get("Retry-After", "")
        reset = response.headers.get("x-ratelimit-reset", "")
        if is_github_search:
            try:
                delay = ceil(float(retry_after))
            except (ValueError, OverflowError):
                delay = 0
            if match := GITHUB_RETRY_DELAY_PATTERN.search(response.text):
                delay = max(delay, ceil(float(match.group(1))))
            if response.headers.get("x-ratelimit-remaining") == "0" and reset.isdecimal():
                delay = max(delay, ceil(int(reset) - time.time()))
            if delay <= 0:
                delay = RATE_LIMIT_WINDOW_SECONDS * RATE_LIMIT_BACKOFF_FACTOR**attempt
        else:
            delay = int(retry_after) if retry_after.isdecimal() else RATE_LIMIT_WINDOW_SECONDS
        limiter.defer(delay)
        if attempt == RATE_LIMIT_MAX_RETRIES or method.upper() not in ("GET", "HEAD"):
            break
        if is_github_search:
            print(f"[warning] GitHub search rate limited; retrying after {ceil(delay)} seconds ({rate_details})")
    if not response.is_success:
        message = f"HTTP Error {response.status_code}: {response.reason_phrase}"
        if is_github_search:
            try:
                details = response.json()
            except ValueError:
                details = {}
            if isinstance(details, dict) and details.get("message"):
                message += f": {details['message']}"
            if rate_details:
                message += f" ({rate_details})"
        raise httpx2.HTTPStatusError(
            message,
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
