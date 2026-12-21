from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from typing import Literal

from google_play_scraper import app as gplay_app
from google_play_scraper.exceptions import GooglePlayScraperException, NotFoundError

from common.constants import CONCURRENCY, PACKAGE_UNIVERSAL
from common.images import normalize_image_url
from common.models import AppMetadata, AppStore

PRESERVED_TEXT_FIELDS: tuple[Literal["name", "iconUrl", "description"], ...] = ("name", "iconUrl", "description")
SCRAPED_APP_FIELDS = (*PRESERVED_TEXT_FIELDS, "installs", "category")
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


def _fetch_app_details(package_name: str) -> tuple[AppMetadata | None, bool, str | None]:
    try:
        result = gplay_app(package_name, lang="en", country="us")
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


def process(
    apps_dict: AppStore, official_store: AppStore, daily: bool = False, errors: list[str] | None = None
) -> None:
    apps_to_scrape = [
        package_name
        for package_name, app_data in apps_dict.items()
        if package_name != PACKAGE_UNIVERSAL and (daily or any(field not in app_data for field in SCRAPED_APP_FIELDS))
    ]
    if apps_to_scrape:
        print(f"[update] Scraping Google Play for {len(apps_to_scrape)} apps...")
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
            for package_name, (details, is_404, error) in zip(
                apps_to_scrape,
                executor.map(_fetch_app_details, apps_to_scrape),
            ):
                current_app = apps_dict[package_name]
                if details:
                    for key in PRESERVED_TEXT_FIELDS:
                        if key not in details:
                            continue
                        value = details.get(key)
                        if value is not None:
                            current_app[key] = value
                        else:
                            current_app.setdefault(key, None)
                    if "installs" in details:
                        current_app["installs"] = details["installs"]
                    if "category" in details:
                        current_app["category"] = details["category"]
                elif is_404:
                    current_app["installs"] = None
                    current_app["category"] = None
                    for field in PRESERVED_TEXT_FIELDS:
                        current_app.setdefault(field, None)
                elif error and errors is not None:
                    errors.append(f"`{package_name}`: {error}")
    for package_name, app_data in apps_dict.items():
        official_app = official_store.get(package_name)
        if isinstance(official_app, dict):
            for field_name in PRESERVED_TEXT_FIELDS:
                field_value = official_app.get(field_name)
                if isinstance(field_value, str) and field_value:
                    app_data[field_name] = field_value

        if icon_url := app_data.get("iconUrl"):
            app_data["iconUrl"] = normalize_image_url(icon_url)
