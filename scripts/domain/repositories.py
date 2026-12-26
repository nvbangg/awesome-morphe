import re
import urllib.parse
from collections.abc import Mapping
from typing import Any

from common.constants import GIT_HOSTS, SOURCES_BY_HOST

_REPO_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_INVALID_REPO_SEGMENTS = frozenset({".", ".."})


def _is_valid_repo_path(repo: str) -> bool:
    segments = repo.split("/")
    return len(segments) >= 2 and all(
        segment not in _INVALID_REPO_SEGMENTS and bool(_REPO_SEGMENT_RE.fullmatch(segment)) for segment in segments
    )


def parse_custom_config(
    custom: Mapping[str, Any],
) -> tuple[dict[str, Mapping[str, Any]], dict[str, Mapping[str, Any]]]:
    source_configs: dict[str, Mapping[str, Any]] = {}
    owner_configs: dict[str, Mapping[str, Any]] = {}
    for url, config in custom.items():
        if not isinstance(config, Mapping):
            continue
        lower_url = url.lower()
        owner_url = lower_url.rstrip("/")
        owner_base, _, owner = owner_url.rpartition("/")
        if owner_base.removeprefix("https://") in SOURCES_BY_HOST and owner:
            owner_configs[owner_url] = config
        else:
            source_configs[lower_url] = config
    return source_configs, owner_configs


def sync_custom_sources(sources: dict[str, Any], custom: Mapping[str, Any]) -> None:
    source_configs, _ = parse_custom_config(custom)
    for url in sorted(source_configs):
        sources.setdefault(url, {})


def get_disabled_rules(
    sources: Mapping[str, Any],
    custom: Mapping[str, Any] | None = None,
) -> tuple[set[str], set[str], set[str]]:
    source_configs, owner_configs = parse_custom_config(custom or {})
    disabled_owners = {url for url, config in owner_configs.items() if config.get("disabled") is True}
    disabled_owner_prefixes = tuple(f"{owner_url}/" for owner_url in disabled_owners)
    disabled_urls: set[str] = set()
    disabled_ids: set[str] = set()
    for url, entry in sources.items():
        if (
            entry.get("disabled") is True
            or source_configs.get(url, {}).get("disabled") is True
            or url.startswith(disabled_owner_prefixes)
        ):
            disabled_urls.add(url)
            if repo_id := entry.get("id"):
                disabled_ids.add(repo_id)
    for url, config in source_configs.items():
        if config.get("disabled") is True or url.startswith(disabled_owner_prefixes):
            disabled_urls.add(url)
    return disabled_urls, disabled_owners, disabled_ids


def is_source_disabled(
    url: str,
    entry: Mapping[str, Any],
    disabled_urls: set[str],
    disabled_owners: set[str],
    disabled_ids: set[str],
) -> bool:
    return (
        url in disabled_urls
        or entry.get("disabled") is True
        or entry.get("id") in disabled_ids
        or any(url.startswith(f"{owner_url}/") for owner_url in disabled_owners)
    )


def build_repo_url(source: object, repo: object) -> str | None:
    if not isinstance(source, str) or not isinstance(repo, str) or source not in GIT_HOSTS:
        return None
    cleaned_repo = repo.strip("/")
    if not _is_valid_repo_path(cleaned_repo):
        return None
    return f"https://{GIT_HOSTS[source]['host']}/{cleaned_repo}"


def canonical_repo_url(repo_id: str | None, repos: Mapping[str, Any]) -> str | None:
    if not repo_id or not (repo := repos.get(repo_id, {}).get("repo")):
        return None
    url = build_repo_url(repo_id.split(":", 1)[0], repo)
    return url.lower() if url else None


def parse_repo_url(repo_url: str) -> tuple[str, str] | tuple[None, None]:
    try:
        parsed_url = urllib.parse.urlsplit(repo_url)
    except ValueError:
        return None, None
    if parsed_url.scheme != "https":
        return None, None
    hostname = parsed_url.hostname
    if not hostname:
        return None, None
    if hostname in ("api.github.com", "raw.githubusercontent.com"):
        hostname = "github.com"
    source = SOURCES_BY_HOST.get(hostname)
    if source is None:
        return None, None
    api = GIT_HOSTS[source]["api"]
    path = parsed_url.path.strip("/")
    if parsed_url.hostname == "api.github.com":
        if not path.startswith("repos/"):
            return None, None
        path = path.removeprefix("repos/")
    elif api == "gitea" and path.startswith("api/"):
        if not path.startswith("api/v1/repos/"):
            return None, None
        path = path.removeprefix("api/v1/repos/")
    elif api == "gitea" and path.startswith(("attachments/", "avatars/")):
        return None, None
    if api == "gitlab":
        if path.startswith("api/v4/projects/"):
            project = urllib.parse.unquote(path.removeprefix("api/v4/projects/").split("/", 1)[0]).strip("/")
        elif path.startswith("-/"):
            return None, None
        else:
            project = path.split("/-/", 1)[0].removesuffix(".git")
        if _is_valid_repo_path(project):
            return source, project
    else:
        owner, separator, repository_path = path.partition("/")
        repo = repository_path.split("/", 1)[0].removesuffix(".git")
        full_repo = f"{owner}/{repo}"
        if owner and separator and repo and _is_valid_repo_path(full_repo):
            return source, full_repo
    return None, None
