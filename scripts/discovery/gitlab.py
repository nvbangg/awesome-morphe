import os
import urllib.parse

import httpx2

from common.constants import BUNDLE_SEARCH_KEYWORD, BUNDLE_SEARCH_TIMEOUT_SECONDS
from common.http import request
from common.models import GITLAB_SEARCH_PROJECTS
from common.repositories import build_repo_url, parse_repo_url

SEARCH_URL = "https://gitlab.com/api/v4/projects"
PAGE_SIZE = 100


def discover() -> tuple[list[str], str | None]:
    if not os.environ.get("GITLAB_TOKEN"):
        return [], "GITLAB_TOKEN is required to exclude forks"
    params = {
        "search": BUNDLE_SEARCH_KEYWORD,
        "visibility": "public",
        "order_by": "id",
        "sort": "asc",
        "pagination": "keyset",
        "per_page": PAGE_SIZE,
    }
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    discovered = []
    try:
        while url:
            response = request(url, timeout=BUNDLE_SEARCH_TIMEOUT_SECONDS)
            projects = GITLAB_SEARCH_PROJECTS.validate_python(response.json())
            for project in projects:
                if project.get("forked_from_project") or "mr_default_target_self" in project:
                    continue
                source, repo = parse_repo_url(project["web_url"])
                if source != "gitlab" or not (repo_url := build_repo_url(source, repo)):
                    return [], "Invalid provider data"
                discovered.append(repo_url)
            url = response.links.get("next", {}).get("url")
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return [], str(error)
    except ValueError:
        return [], "Invalid provider data"
    return discovered, None
