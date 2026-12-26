import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from itertools import batched
from urllib.parse import parse_qs, urlsplit

import httpx2
from PIL import Image

from common.constants import CONCURRENCY, MAX_IMAGE_BYTES
from infrastructure.http import request

IMAGE_SIZE_PIXELS = 128
COLOR_SAMPLE_SIZE = 16
COLOR_CHANNELS = 4
MIN_COLOR_ALPHA = 200
MIN_COLOR_RANGE = 40


def extract_accent_color(content: bytes) -> tuple[str | None, bool]:
    try:
        with Image.open(BytesIO(content)) as image:
            pixels = (
                image.convert("RGBA")
                .resize((COLOR_SAMPLE_SIZE, COLOR_SAMPLE_SIZE), Image.Resampling.BILINEAR)
                .tobytes()
            )
    except (OSError, ValueError, Image.DecompressionBombError):
        return None, False
    red_total = green_total = blue_total = count = 0
    for red, green, blue, alpha in batched(pixels, COLOR_CHANNELS):
        if alpha < MIN_COLOR_ALPHA or max(red, green, blue) - min(red, green, blue) < MIN_COLOR_RANGE:
            continue
        red_total += red
        green_total += green
        blue_total += blue
        count += 1
    return (f"#{red_total // count:02x}{green_total // count:02x}{blue_total // count:02x}" if count else None), True


def _fetch_icon_color(url: str) -> tuple[str | None, bool]:
    try:
        return extract_accent_color(request(url, max_bytes=MAX_IMAGE_BYTES).content)
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError):
        return None, False


def fetch_icon_colors(urls: Iterable[str]) -> dict[str, str | None]:
    unique_urls = dict.fromkeys(url for url in urls if url)
    if not unique_urls:
        return {}
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        return {
            url: color
            for url, (color, loaded) in zip(unique_urls, executor.map(_fetch_icon_color, unique_urls))
            if loaded
        }


def has_versioned_avatar_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        return bool(
            (parsed.hostname == "avatars.githubusercontent.com" and query.get("u"))
            or (parsed.hostname == "gitlab.com" and parsed.path.startswith("/uploads/") and query.get("v"))
        )
    except ValueError:
        return False


def _set_query_param(url: str, pattern: str, param: str) -> str:
    updated_url, replacement_count = re.subn(pattern, rf"\1{param}", url)
    if replacement_count:
        return updated_url
    return f"{url}&{param}" if "?" in url else f"{url}?{param}"


def normalize_image_url(url: object) -> str:
    if not isinstance(url, str):
        return ""
    if "googleusercontent.com" in url or "ggpht.com" in url:
        return re.sub(r"=(?:s|w)\d+.*$", "", url) + f"=s{IMAGE_SIZE_PIXELS}-rw"
    if "avatars.githubusercontent.com" in url or "gravatar.com" in url:
        return _set_query_param(url, r"([?&])(?:size|s)=\d+", f"s={IMAGE_SIZE_PIXELS}")
    if "gitlab.com" in url:
        return _set_query_param(url, r"([?&])width=\d+", f"width={IMAGE_SIZE_PIXELS}")
    return url
