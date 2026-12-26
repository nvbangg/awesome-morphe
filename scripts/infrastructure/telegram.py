import os

import httpx2

from infrastructure.http import request


class TelegramError(Exception):
    pass


def send(message: str) -> None:
    token = os.environ.get("TG_TOKEN")
    chat_id = os.environ.get("TG_CHAT")
    if not token or not chat_id:
        raise TelegramError("Error: TG_TOKEN or TG_CHAT environment variables are not set.")

    try:
        request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            method="POST",
            data={
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            },
        )
    except httpx2.HTTPStatusError as error:
        error_message = f"HTTP {error.response.status_code}: {error.response.reason_phrase}"
        try:
            response = error.response.json()
        except ValueError:
            response = {}
        if isinstance(response, dict) and isinstance(description := response.get("description"), str) and description:
            error_message = f"HTTP {error.response.status_code}: {description}"
        raise TelegramError(
            f"Failed to send Telegram notification: {error_message.replace(token, '[redacted]')}"
        ) from None
    except (httpx2.RequestError, httpx2.InvalidURL) as error:
        message = str(error).replace(token, "[redacted]")
        raise TelegramError(f"Failed to send Telegram notification: {message}") from None
