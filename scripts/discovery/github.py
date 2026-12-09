# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import os
import urllib.parse

import httpx2

from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import GITHUB_SEARCH_RESULT

SEARCH_URL = "https://api.github.com/search/code"
MANIFEST_FILENAME = "patches-bundle.json"
SEARCH_QUERY = f"filename:{MANIFEST_FILENAME} path:/"
PAGE_SIZE = 100
MAX_SEARCH_RESULTS = 1000


def discover() -> tuple[list[str], str | None]:
    if not (os.environ.get("GH_SEARCH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        return [], "GH_SEARCH_TOKEN or GITHUB_TOKEN is required for code search"
    params = {"q": SEARCH_QUERY, "per_page": PAGE_SIZE}
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    discovered = []
    warning = None
    try:
        while url:
            response = request(url, timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS)
            result = GITHUB_SEARCH_RESULT.validate_python(response.json())
            if result["incomplete_results"]:
                warning = "GitHub returned incomplete search results"
            elif result["total_count"] > MAX_SEARCH_RESULTS:
                warning = f"GitHub search exceeds the {MAX_SEARCH_RESULTS}-result limit"
            for item in result["items"]:
                if item["path"] == MANIFEST_FILENAME:
                    discovered.append(item["repository"]["html_url"])
            url = response.links.get("next", {}).get("url")
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return discovered, str(error)
    except ValueError:
        return discovered, "Invalid provider data"
    return discovered, warning
