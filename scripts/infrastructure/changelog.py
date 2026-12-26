from common.constants import WHATS_NEW_JSON_PATH, WHATS_NEW_PATH
from infrastructure.files import load_json, save_json

WHATS_NEW_MAX_ENTRIES = 14


def clear_notification() -> None:
    WHATS_NEW_PATH.unlink(missing_ok=True)


def read_history() -> list[dict]:
    return load_json(WHATS_NEW_JSON_PATH, [])


def write_history(entries: list[dict], notification: str) -> None:
    if notification:
        WHATS_NEW_PATH.parent.mkdir(parents=True, exist_ok=True)
        WHATS_NEW_PATH.write_text(notification + "\n", encoding="utf-8")
    if entries:
        save_json(WHATS_NEW_JSON_PATH, entries[:WHATS_NEW_MAX_ENTRIES], compact_items=True)
