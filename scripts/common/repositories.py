# Copyright (c) 2026 nvbangg (github.com/nvbangg)

from __future__ import annotations

import urllib.parse
import zlib
from collections.abc import Mapping
from typing import Any

from common.constants import DEFAULT_BRANCHES, GIT_HOSTS, MORPHE_SOURCES, REPO_GROUPS

SOURCES_BY_HOST = {config["host"]: source for source, config in GIT_HOSTS.items()}


def is_in_repo_group(key: str, repo_group: int) -> bool:
    return zlib.crc32(key.encode()) % REPO_GROUPS == repo_group


def is_id_in_repo_group(repo_id: str, repo_group: int) -> bool:
    return int(repo_id.split(":", 1)[1]) % REPO_GROUPS == repo_group


def parse_owner_url(url: str) -> str | None:
    owner_url = url.rstrip("/")
    owner_base, _, owner = owner_url.rpartition("/")
    if owner_base.removeprefix("https://") in SOURCES_BY_HOST and owner:
        return owner_url
    return None


def parse_custom_config(
    custom: Mapping[str, Any],
) -> tuple[dict[str, Mapping[str, Any]], dict[str, Mapping[str, Any]]]:
    source_configs: dict[str, Mapping[str, Any]] = {}
    owner_configs: dict[str, Mapping[str, Any]] = {}
    for url, config in custom.items():
        if not isinstance(config, Mapping):
            continue
        lower_url = url.lower()
        if owner_url := parse_owner_url(lower_url):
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


def get_disabled_ids(
    sources: Mapping[str, Any],
    custom: Mapping[str, Any] | None = None,
) -> set[str]:
    _, _, disabled_ids = get_disabled_rules(sources, custom)
    return disabled_ids


def get_revanced_stars_by_id(
    sources: Mapping[str, Any],
    custom: Mapping[str, Any],
    repos: Mapping[str, Any] | None = None,
) -> dict[str, int]:
    source_configs, _ = parse_custom_config(custom)
    stars_by_url = {
        url: config["revancedStars"]
        for url, config in source_configs.items()
        if isinstance(config.get("revancedStars"), int) and not isinstance(config.get("revancedStars"), bool)
    }
    if not stars_by_url:
        return {}
    stars_by_id: dict[str, int] = {}
    for url, entry in sources.items():
        if (repo_id := entry.get("id")) and url in stars_by_url:
            stars_by_id[repo_id] = max(stars_by_id.get(repo_id, 0), stars_by_url[url])
    if repos:
        for repo_id, metadata in repos.items():
            repo = metadata.get("repo")
            canonical_url = build_repo_url(repo_id.split(":", 1)[0], repo) if repo else None
            if canonical_url and (lower_url := canonical_url.lower()) in stars_by_url:
                stars_by_id[repo_id] = max(stars_by_id.get(repo_id, 0), stars_by_url[lower_url])
    return stars_by_id


def get_repo_branches(default_branch: str | None) -> tuple[str, ...]:
    if default_branch and default_branch not in DEFAULT_BRANCHES:
        return (*DEFAULT_BRANCHES, default_branch)
    return DEFAULT_BRANCHES


def parse_repo_url(repo_url: str) -> tuple[str, str] | tuple[None, None]:
    try:
        parsed_url = urllib.parse.urlsplit(repo_url)
    except ValueError:
        return None, None
    if parsed_url.scheme not in ("http", "https"):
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
        if "/" in project and all(project.split("/")):
            return source, project
    else:
        owner, separator, repository_path = path.partition("/")
        repo = repository_path.split("/", 1)[0].removesuffix(".git")
        if owner and separator and repo:
            return source, f"{owner}/{repo}"
    return None, None


def build_repo_url(source: str | None, repo: str | None) -> str | None:
    if not source or not repo or source not in GIT_HOSTS:
        return None
    return f"https://{GIT_HOSTS[source]['host']}/{repo}"


def bundle_file_stem(source: str, repo: str, branch: str) -> str:
    return "~".join(
        urllib.parse.quote(part, safe="").replace("~", "%7E") for part in (source, *repo.lower().split("/"), branch)
    )


def build_raw_url(source: str, repo: str, branch: str, file_path: str) -> str | None:
    if source not in GIT_HOSTS or not repo or not branch or not file_path:
        return None
    host = GIT_HOSTS[source]["host"]
    api = GIT_HOSTS[source]["api"]
    if api == "github":
        return f"https://raw.githubusercontent.com/{repo}/{branch}/{file_path}"
    if api == "gitea":
        return f"https://{host}/api/v1/repos/{repo}/raw/{file_path}?ref={urllib.parse.quote(branch, safe='')}"
    encoded_repo = urllib.parse.quote(repo, safe="")
    encoded_file = urllib.parse.quote(file_path, safe="")
    return f"https://{host}/api/v4/projects/{encoded_repo}/repository/files/{encoded_file}/raw?ref={urllib.parse.quote(branch, safe='')}"


def build_source_links(source: str, repo: str, branch: str) -> dict[str, str]:
    if source not in GIT_HOSTS:
        raise ValueError(f"Unsupported repository host: {source}")
    host = GIT_HOSTS[source]["host"]
    api = GIT_HOSTS[source]["api"]
    repo_url = f"https://{host}/{repo}"
    links = {"repoUrl": repo_url}
    if source in MORPHE_SOURCES:
        links.update(source=source, repo=repo)
    if source in MORPHE_SOURCES and "/" not in branch:
        branch_path = {"github": "tree", "gitlab": "-/tree", "gitea": "src/branch"}[api]
        target = repo if branch == "main" else f"{repo}/{branch_path}/{branch}"
        links["deepLink"] = f"https://morphe.software/add-source?{source}={target}"
    else:
        manifest_url = build_raw_url(source, repo, branch, "patches-bundle.json")
        assert manifest_url is not None
        if api == "gitlab":
            manifest_url = f"{repo_url}/-/raw/{branch}/patches-bundle.json"
        links["deepLink"] = manifest_url
    links["releasesUrl"] = f"{repo_url}/{'-/releases' if api == 'gitlab' else 'releases'}"
    return links
