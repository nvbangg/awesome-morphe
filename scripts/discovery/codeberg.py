import urllib.parse

import httpx2

from common.constants import BUNDLE_SEARCH_KEYWORD, BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import CODEBERG_SEARCH_RESULT
from common.repositories import build_repo_url, parse_repo_url

SEARCH_URL = "https://codeberg.org/api/v1/repos/search"
PAGE_SIZE = 50


def discover() -> tuple[list[str], str | None]:
    params = {
        "q": BUNDLE_SEARCH_KEYWORD,
        "private": "false",
        "includeDesc": "true",
        "sort": "id",
        "order": "asc",
        "limit": PAGE_SIZE,
        "page": 1,
    }
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    discovered = []
    try:
        while url:
            response = request(url, timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS)
            result = CODEBERG_SEARCH_RESULT.validate_python(response.json())
            for repository in result["data"]:
                if repository["fork"]:
                    continue
                source, repo = parse_repo_url(repository["html_url"])
                if source != "codeberg" or not (repo_url := build_repo_url(source, repo)):
                    return [], "Invalid provider data"
                discovered.append(repo_url)
            url = response.links.get("next", {}).get("url")
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return [], str(error)
    except ValueError:
        return [], "Invalid provider data"
    return discovered, None
