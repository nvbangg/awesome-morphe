# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import os
import urllib.parse
from datetime import UTC, datetime, timedelta

import httpx2

from common.constants import BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import GITLAB_SEARCH_PROJECTS

SEARCH_URL = "https://gitlab.com/api/v4/projects"
SEARCH_QUERY = "morphe"
PAGE_SIZE = 100
ACTIVE_WITHIN_DAYS = 30


def discover() -> tuple[list[str], str | None]:
    if not os.environ.get("GITLAB_TOKEN"):
        return [], "GITLAB_TOKEN is required to exclude forks"
    last_activity_after = (datetime.now(UTC) - timedelta(days=ACTIVE_WITHIN_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {
        "search": SEARCH_QUERY,
        "visibility": "public",
        "order_by": "id",
        "sort": "desc",
        "pagination": "keyset",
        "last_activity_after": last_activity_after,
        "per_page": PAGE_SIZE,
    }
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    discovered = []
    try:
        while url:
            response = request(url, timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS)
            projects = GITLAB_SEARCH_PROJECTS.validate_python(response.json())
            for project in projects:
                if not project.get("forked_from_project") and "mr_default_target_self" not in project:
                    discovered.append(project["web_url"])
            url = response.links.get("next", {}).get("url")
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return discovered, str(error)
    except ValueError:
        return discovered, "Invalid provider data"
    return discovered, None
