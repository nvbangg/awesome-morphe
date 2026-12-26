from typing import Literal

from common.constants import PACKAGE_UNIVERSAL
from domain.models import AppMetadata, AppStore

PRESERVED_TEXT_FIELDS: tuple[Literal["name", "iconUrl", "description"], ...] = ("name", "iconUrl", "description")
SCRAPED_APP_FIELDS = (*PRESERVED_TEXT_FIELDS, "installs", "category")


def refresh_targets(apps_dict: AppStore, daily: bool) -> list[str]:
    return [
        package_name
        for package_name, app_data in apps_dict.items()
        if package_name != PACKAGE_UNIVERSAL and (daily or any(field not in app_data for field in SCRAPED_APP_FIELDS))
    ]


def merge_details(current_app: AppMetadata, details: AppMetadata | None, not_found: bool) -> None:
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
    elif not_found:
        current_app["installs"] = None
        current_app["category"] = None
        for field in PRESERVED_TEXT_FIELDS:
            current_app.setdefault(field, None)


def apply_official_metadata(apps_dict: AppStore, official_store: AppStore) -> None:
    for package_name, app_data in apps_dict.items():
        official_app = official_store.get(package_name)
        if isinstance(official_app, dict):
            for field_name in PRESERVED_TEXT_FIELDS:
                field_value = official_app.get(field_name)
                if isinstance(field_value, str) and field_value:
                    app_data[field_name] = field_value


def build_apps_store(
    apps_dict: AppStore,
    active_apps: set[str],
    now_ms: int,
) -> AppStore:
    apps_store: AppStore = {}
    for package_name, app_data in sorted(apps_dict.items()):
        if package_name not in active_apps:
            apps_store[package_name] = app_data.copy()
            continue
        app_entry: AppMetadata = {}
        if "name" in app_data:
            app_entry["name"] = app_data["name"]
        if "iconUrl" in app_data:
            app_entry["iconUrl"] = app_data["iconUrl"]
        if color := app_data.get("accentColor"):
            app_entry["accentColor"] = color
        if "description" in app_data:
            app_entry["description"] = app_data["description"]
        if "installs" in app_data:
            app_entry["installs"] = app_data["installs"]
        if "category" in app_data:
            app_entry["category"] = app_data["category"]
        app_entry["firstSeen"] = app_data.get("firstSeen", now_ms)
        apps_store[package_name] = app_entry
    return apps_store
