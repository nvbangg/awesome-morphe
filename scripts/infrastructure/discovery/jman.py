import httpx2

from domain.repositories import build_repo_url, parse_repo_url
from infrastructure.http import request
from infrastructure.schemas import JMAN_SOURCES

SOURCES_URL = (
    "https://raw.githubusercontent.com/Jman-Github/Patch-Bundle-Registry/refs/heads/bundles/config/sources.json"
)


def discover() -> tuple[list[str], str | None]:
    try:
        sources = JMAN_SOURCES.validate_python(request(SOURCES_URL).json())
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        return [], str(error)
    except ValueError as error:
        print(f"[warning] [jman] Invalid provider data: {error}")
        return [], "Invalid provider data"

    discovered = []
    for value in sources.values():
        if value.get("disabled"):
            continue
        source, repo = parse_repo_url(value["patches"])
        if canonical_url := build_repo_url(source, repo):
            discovered.append(canonical_url)
    return discovered, None
