# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException

from google_play_scraper import app as gplay_app
from google_play_scraper.exceptions import GooglePlayScraperException, NotFoundError

from common.constants import CONCURRENCY, PACKAGE_UNIVERSAL
from common.images import normalize_image_url

INSTALL_ROUNDING_STEPS = (
    (1_000_000_000, 100_000_000),
    (1_000_000, 100_000),
    (1_000, 100),
)


def round_installs(installs: int) -> int:
    if installs <= 0:
        return 0
    for threshold, step in INSTALL_ROUNDING_STEPS:
        if installs >= threshold:
            return ((installs + step // 2) // step) * step
    return installs


def fetch_app_details(package_name: str) -> tuple[dict | None, bool, str | None]:
    try:
        result = gplay_app(package_name, lang="en", country="us")
        if not result:
            return None, False, None
        categories = result.get("categories") or []
        category = result.get("genre") or (categories[0].get("name") if categories else "") or ""
        return (
            {
                "name": result.get("title"),
                "iconUrl": result.get("icon") or "",
                "description": result.get("summary") or "",
                "installs": round_installs(result.get("realInstalls") or 0),
                "category": category,
            },
            False,
            None,
        )
    except NotFoundError:
        return None, True, None
    except (OSError, HTTPException, ValueError, GooglePlayScraperException) as error:
        return None, False, str(error)


def process(apps_dict: dict, official_store: dict, daily: bool = False, errors: list[str] | None = None) -> None:
    apps_to_scrape = [
        package_name
        for package_name, app_data in apps_dict.items()
        if package_name != PACKAGE_UNIVERSAL
        and (
            daily
            or any(
                app_data.get(field) is None
                for field in (
                    "name",
                    "iconUrl",
                    "description",
                    "installs",
                    "category",
                )
            )
        )
    ]
    if apps_to_scrape:
        print(f"[update] Scraping Google Play for {len(apps_to_scrape)} apps...")
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
            for package_name, (details, is_404, error) in zip(
                apps_to_scrape,
                executor.map(fetch_app_details, apps_to_scrape),
            ):
                current_app = apps_dict[package_name]
                if not is_404 and details:
                    current_app.update((key, value) for key, value in details.items() if value is not None)
                elif is_404:
                    current_app["installs"] = 0
                    current_app["category"] = ""
                else:
                    if error and errors is not None:
                        errors.append(f"`{package_name}`: {error}")
                    continue
                for field in ("name", "iconUrl", "description"):
                    if current_app.get(field) is None:
                        current_app[field] = ""
    for package_name, app_data in apps_dict.items():
        official_app = official_store.get(package_name)
        if official_app:
            for field_name in ("name", "iconUrl", "description"):
                field_value = official_app.get(field_name)
                if field_value:
                    app_data[field_name] = field_value

        if app_data.get("iconUrl"):
            app_data["iconUrl"] = normalize_image_url(app_data["iconUrl"])
