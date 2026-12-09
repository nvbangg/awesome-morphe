import os
import urllib.parse

import httpx2

from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import GITHUB_SEARCH_RESULT
from common.repositories import build_repo_url, parse_repo_url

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
    try:
        while url:
            response = request(url, timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS)
            result = GITHUB_SEARCH_RESULT.validate_python(response.json())
            if result["incomplete_results"]:
                return [], "GitHub returned incomplete search results"
            if result["total_count"] > MAX_SEARCH_RESULTS:
                return [], f"GitHub search exceeds the {MAX_SEARCH_RESULTS}-result limit"
            for item in result["items"]:
                repository = item["repository"]
                if item["path"] != MANIFEST_FILENAME or repository["fork"]:
                    continue
                source, repo = parse_repo_url(repository["html_url"])
                if source != "github" or not (repo_url := build_repo_url(source, repo)):
                    return [], "Invalid provider data"
                discovered.append(repo_url)
            url = response.links.get("next", {}).get("url")
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return [], str(error)
    except ValueError:
        return [], "Invalid provider data"
    return discovered, None
