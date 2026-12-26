from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException

from google_play_scraper import app as gplay_app
from google_play_scraper.exceptions import GooglePlayScraperException, NotFoundError

from application.ports import AppDetails
from common.constants import CONCURRENCY

INSTALL_ROUNDING_STEPS = (
    (1_000_000_000, 100_000_000),
    (1_000_000, 100_000),
    (1_000, 100),
)


def _round_installs(installs: int) -> int:
    if installs <= 0:
        return 0
    for threshold, step in INSTALL_ROUNDING_STEPS:
        if installs >= threshold:
            return ((installs + step // 2) // step) * step
    return installs


def _fetch_app_details(package_name: str) -> AppDetails:
    try:
        result = gplay_app(package_name)
        if not result:
            return None, False, None
        categories = result.get("categories") or []
        category = result.get("genre") or (categories[0].get("name") if categories else None) or None
        return (
            {
                "name": result.get("title") or None,
                "iconUrl": result.get("icon") or None,
                "description": result.get("summary") or None,
                "installs": _round_installs(result.get("realInstalls") or 0),
                "category": category,
            },
            False,
            None,
        )
    except NotFoundError:
        return None, True, None
    except (OSError, HTTPException, ValueError, GooglePlayScraperException) as error:
        return None, False, str(error)


def fetch_apps(packages: list[str]) -> list[AppDetails]:
    if not packages:
        return []
    print(f"[update] Scraping Google Play for {len(packages)} apps...")
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        return list(executor.map(_fetch_app_details, packages))
