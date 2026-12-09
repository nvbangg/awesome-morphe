# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import os
import time
import urllib.parse

import httpx2

from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import GITHUB_SEARCH_RESULT

SEARCH_URL = "https://api.github.com/search/code"
MANIFEST_FILENAME = "patches-bundle.json"
SEARCH_QUERY = f"filename:{MANIFEST_FILENAME} path:/"
SIZE_FILTERS = ("size:<=500", "size:501..800", "size:>800")
PAGE_SIZE = 100
MAX_SEARCH_RESULTS = 1000
RATE_LIMIT_BUFFER_SECONDS = 1.0
MAX_RATE_LIMIT_WAIT_SECONDS = 90.0


def discover() -> tuple[list[str], str | None]:
    if not (os.environ.get("GH_SEARCH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        return [], "GH_SEARCH_TOKEN or GITHUB_TOKEN is required for code search"
    discovered: dict[str, None] = {}
    warning = None
    try:
        for index, size_filter in enumerate(SIZE_FILTERS):
            params = {"q": f"{SEARCH_QUERY} {size_filter}", "per_page": PAGE_SIZE}
            url: str | None = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
            while url:
                response = request(url, timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS)
                result = GITHUB_SEARCH_RESULT.validate_python(response.json())
                if result["incomplete_results"]:
                    warning = "GitHub returned incomplete search results"
                elif result["total_count"] > MAX_SEARCH_RESULTS:
                    warning = f"GitHub search exceeds the {MAX_SEARCH_RESULTS}-result limit"
                for item in result["items"]:
                    if item["path"] == MANIFEST_FILENAME:
                        discovered[item["repository"]["html_url"]] = None
                url = response.links.get("next", {}).get("url")
                if (
                    (url or index + 1 < len(SIZE_FILTERS))
                    and response.headers.get("x-ratelimit-remaining") == "0"
                    and (reset := response.headers.get("x-ratelimit-reset"))
                ):
                    delay = float(reset) - time.time() + RATE_LIMIT_BUFFER_SECONDS
                    if delay > 0:
                        time.sleep(min(delay, MAX_RATE_LIMIT_WAIT_SECONDS))
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return list(discovered), str(error)
    except ValueError:
        return list(discovered), "Invalid provider data"
    return list(discovered), warning
