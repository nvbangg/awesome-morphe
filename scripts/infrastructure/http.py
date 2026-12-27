import io
import os
import time
import urllib.parse
from collections.abc import Callable
from http import HTTPStatus
from threading import Lock
from typing import Any

import httpx2

from common.constants import (
    CONCURRENCY,
    GIT_HOSTS,
    PROJECT_USER_AGENT,
)

BROWSER_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
GIT_HOST_NAMES = frozenset(config["host"] for config in GIT_HOSTS.values())
HTTP_TIMEOUT_SECONDS = 60
HTTP_CHUNK_BYTES = 64 * 1024
DEFAULT_MAX_RESPONSE_BYTES = 100 * 1024 * 1024
MAX_ERROR_BODY_BYTES = 64 * 1024


def _require_https(outgoing_request: httpx2.Request) -> None:
    if outgoing_request.url.scheme != "https" or not outgoing_request.url.host:
        raise ValueError("URL must use HTTPS")


HTTP_CLIENT = httpx2.Client(
    follow_redirects=True,
    timeout=HTTP_TIMEOUT_SECONDS,
    limits=httpx2.Limits(max_keepalive_connections=CONCURRENCY),
    event_hooks={"request": [_require_https]},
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


GITLAB_RATE_LIMITER = _RateLimiter(requests=95, window_seconds=60)


def _get_auth_headers(
    url: str,
    headers: dict[str, str] | None = None,
    *,
    auth: bool = False,
) -> httpx2.Headers:
    result_headers = httpx2.Headers(headers)
    parsed_url = urllib.parse.urlsplit(url)
    hostname = parsed_url.hostname or ""

    if "user-agent" not in result_headers:
        is_git_host = hostname in GIT_HOST_NAMES or hostname.endswith((".github.com", ".githubusercontent.com"))
        result_headers["User-Agent"] = PROJECT_USER_AGENT if is_git_host else BROWSER_USER_AGENT

    if not auth or parsed_url.scheme != "https" or "authorization" in result_headers:
        return result_headers

    if hostname == "api.github.com":
        github_token = (
            os.environ.get("GH_SEARCH_TOKEN") if parsed_url.path.startswith("/search/") else None
        ) or os.environ.get("GITHUB_TOKEN")
        if github_token:
            result_headers["Authorization"] = f"Bearer {github_token}"
    elif (
        hostname == "gitlab.com"
        and (parsed_url.path.startswith("/api/v4/") or parsed_url.path == "/api/graphql")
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


def _read_bounded_body(response: httpx2.Response, max_bytes: int | None, *, truncate: bool = False) -> bytes:
    if max_bytes is not None and not truncate:
        content_length = response.headers.get("Content-Length")
        if content_length and content_length.strip().isdigit() and int(content_length.strip()) > max_bytes:
            raise ValueError("Response exceeds size limit")
    buffer = io.BytesIO()
    for chunk in response.iter_bytes(HTTP_CHUNK_BYTES):
        if max_bytes is not None and buffer.tell() + len(chunk) > max_bytes:
            if truncate:
                buffer.write(chunk[: max_bytes - buffer.tell()])
                break
            raise ValueError("Response exceeds size limit")
        buffer.write(chunk)
    return buffer.getvalue()


def request(
    url: str,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    *,
    current_hash: str | None = None,
    auth: bool = False,
    max_bytes: int | None = DEFAULT_MAX_RESPONSE_BYTES,
    validate_response: Callable[[httpx2.Response], None] | None = None,
    **kwargs: Any,
) -> httpx2.Response:
    parsed_url = urllib.parse.urlsplit(url)
    if parsed_url.scheme != "https" or not parsed_url.hostname:
        raise ValueError("URL must use HTTPS")
    if parsed_url.hostname == "gitlab.com":
        GITLAB_RATE_LIMITER.wait()
    request_headers = _get_auth_headers(url, headers, auth=auth)
    if current_hash:
        request_headers["If-None-Match"] = current_hash
    with HTTP_CLIENT.stream(method, url, headers=request_headers, **kwargs) as response:
        if not response.is_success and not (current_hash and response.status_code == HTTPStatus.NOT_MODIFIED):
            response._content = _read_bounded_body(response, MAX_ERROR_BODY_BYTES, truncate=True)
            raise httpx2.HTTPStatusError(
                f"HTTP Error {response.status_code}: {response.reason_phrase}",
                request=response.request,
                response=response,
            )
        if validate_response is not None:
            validate_response(response)
        if method.upper() == "HEAD" or response.status_code == HTTPStatus.NOT_MODIFIED:
            response._content = b""
        else:
            response._content = _read_bounded_body(response, max_bytes)
        return response
