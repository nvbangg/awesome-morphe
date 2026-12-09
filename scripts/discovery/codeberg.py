# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import urllib.parse

import httpx2

from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import CODEBERG_SEARCH_RESULT

SEARCH_URL = "https://codeberg.org/api/v1/repos/search"
SEARCH_QUERY = "morphe"
PAGE_SIZE = 50


def discover() -> tuple[list[str], str | None]:
    params = {
        "q": SEARCH_QUERY,
        "private": "false",
        "includeDesc": "true",
        "sort": "id",
        "order": "desc",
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
                if not repository["fork"]:
                    discovered.append(repository["html_url"])
            url = response.links.get("next", {}).get("url")
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return discovered, str(error)
    except ValueError:
        return discovered, "Invalid provider data"
    return discovered, None
