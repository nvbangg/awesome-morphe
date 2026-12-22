import httpx2

from common.constants import PROJECT_USER_AGENT
from common.http import request
from common.models import OFFICIAL_CATALOG, OfficialMetadata
from common.repositories import build_repo_url

BUNDLES_URL = "https://morphe-patches.software/data/bundles.json"
HEADERS = {
    "Referer": "https://morphe-patches.software/",
    "User-Agent": PROJECT_USER_AGENT,
}


def extract_urls(data: OfficialMetadata | None) -> list[str]:
    if not data:
        return []
    return [
        url
        for bundle in data["bundles"]
        if isinstance(bundle, dict)
        and (repo := bundle.get("repo"))
        and (url := build_repo_url(bundle.get("source"), repo))
    ]


def fetch_catalog() -> tuple[OfficialMetadata | None, str | None]:
    try:
        data = request(BUNDLES_URL, HEADERS).json()
        catalog = OFFICIAL_CATALOG.validate_python(data)
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return None, str(error)
    except ValueError as error:
        print(f"[warning] [official] Invalid provider data: {error}")
        return None, "Invalid provider data"

    if not catalog["bundles"]:
        return None, None
    result: OfficialMetadata = {"bundles": catalog["bundles"]}
    if isinstance(store := data.get("store"), dict):
        result["store"] = store
    return result, None


def discover() -> tuple[list[str], str | None]:
    data, error = fetch_catalog()
    return extract_urls(data), error
