# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import httpx2

from common.constants import (
    OFFICIAL_BUNDLES_PATH,
    PROJECT_USER_AGENT,
)
from common.files import save_json
from common.http import request
from common.models import OFFICIAL_CATALOG
from common.repositories import build_repo_url

BUNDLES_URL = "https://morphe-patches.software/data/bundles.json"
HEADERS = {
    "Referer": "https://morphe-patches.software/",
    "User-Agent": PROJECT_USER_AGENT,
}


OFFICIAL_STORE_FIELDS = ("name", "iconUrl", "description")
HTTP_URL_PREFIXES = ("http://", "https://")


def _extract_official_data(data: dict) -> dict:
    bundles = []
    for bundle in data.get("bundles", []):
        if not isinstance(bundle, dict) or not bundle.get("source") or not bundle.get("repo"):
            continue
        entry: dict = {"source": bundle["source"], "repo": bundle["repo"]}
        hot_rank = bundle.get("hotRank")
        if isinstance(hot_rank, (int, float)) and not isinstance(hot_rank, bool):
            entry["hotRank"] = hot_rank
        donate = bundle.get("donate")
        if isinstance(donate, str) and donate.startswith(HTTP_URL_PREFIXES):
            entry["donate"] = donate
        bundles.append(entry)
    store = {
        package_name: fields
        for package_name, app in (data.get("store") or {}).items()
        if isinstance(app, dict)
        and (
            fields := {
                field: value for field in OFFICIAL_STORE_FIELDS if isinstance(value := app.get(field), str) and value
            }
        )
    }
    return {"bundles": bundles, "store": store}


def discover() -> tuple[list[str], dict, str | None]:
    try:
        data = request(BUNDLES_URL, HEADERS).json()
        catalog = OFFICIAL_CATALOG.validate_python(data)
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return [], {}, str(error)
    except ValueError as error:
        print(f"[warning] [official] Invalid provider data: {error}")
        return [], {}, "Invalid provider data"

    discovered = [url for bundle in catalog["bundles"] if (url := build_repo_url(bundle["source"], bundle["repo"]))]
    if not discovered:
        return [], {}, None
    official_data = _extract_official_data(data)
    save_json(OFFICIAL_BUNDLES_PATH, official_data)
    return discovered, official_data, None
