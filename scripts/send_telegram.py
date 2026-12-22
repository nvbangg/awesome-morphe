# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import html
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx2

from common.http import request


def run(title: str | None, filepath: Path) -> None:
    current_time = datetime.now(UTC)
    formatted_date = f"{current_time.strftime('%B')} {current_time.day}"
    title = title if title is not None else f"🔔 What's New ({formatted_date})"

    if not filepath.exists() or not (content := filepath.read_text(encoding="utf-8").strip()):
        print(f"[telegram] {filepath} not found or empty, skipped")
        return

    formatted_title = f"<b>{html.escape(title)}</b>"

    token = os.environ.get("TG_TOKEN")
    chat_id = os.environ.get("TG_CHAT")
    if not token or not chat_id:
        raise SystemExit("Error: TG_TOKEN or TG_CHAT environment variables are not set.")

    try:
        request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            method="POST",
            data={
                "chat_id": chat_id,
                "text": f"{formatted_title}\n\n{content}",
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            },
        )
        print("[telegram] Notification sent")
    except httpx2.HTTPStatusError as error:
        error_message = f"HTTP {error.response.status_code}: {error.response.reason_phrase}"
        try:
            response = error.response.json()
        except ValueError:
            response = {}
        if isinstance(response, dict) and isinstance(description := response.get("description"), str) and description:
            error_message = f"HTTP {error.response.status_code}: {description}"
        raise SystemExit(
            f"Failed to send Telegram notification: {error_message.replace(token, '[redacted]')}"
        ) from None
    except (httpx2.RequestError, httpx2.InvalidURL) as error:
        message = str(error).replace(token, "[redacted]")
        raise SystemExit(f"Failed to send Telegram notification: {message}") from None
