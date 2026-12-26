# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from datetime import UTC, datetime
from pathlib import Path

from infrastructure.telegram import TelegramError, send
from presentation.whats_new import format_message


def run(title: str | None, filepath: Path) -> None:
    current_time = datetime.now(UTC)
    formatted_date = f"{current_time.strftime('%B')} {current_time.day}"
    title = title if title is not None else f"🔔 What's New ({formatted_date})"

    if not filepath.exists() or not (content := filepath.read_text(encoding="utf-8").strip()):
        print(f"[telegram] {filepath} not found or empty, skipped")
        return

    try:
        send(format_message(title, content))
    except TelegramError as error:
        raise SystemExit(str(error)) from None
    print("[telegram] Notification sent")
