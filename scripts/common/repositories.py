# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import urllib.parse
from http import HTTPStatus

import httpx2
from pydantic import ValidationError

from common.constants import DEFAULT_BRANCHES, GIT_HOSTS, MORPHE_SOURCES, UNAVAILABLE_HTTP_CODES
from common.http import request
from common.models import (
    GITEA_REPOSITORY,
    GITHUB_REPOSITORY,
    GITLAB_REPOSITORY,
    RepositoryRegistry,
    SourceConfig,
)


def apply_source_config(registry: RepositoryRegistry, custom: dict[str, SourceConfig]) -> set[str]:
    sources = registry["sources"]
    excluded_repos = {url.lower() for url in registry["excludedRepos"]}
    source_configs = {}
    owner_rules = {}
    for url, config in custom.items():
        url = url.lower()
        owner_url = url.rstrip("/")
        owner_base, _, owner = owner_url.rpartition("/")
        if get_repository_source(owner_base.removeprefix("https://")) and owner:
            owner_rules[owner_url] = config.get("disabled") is True
        else:
            source_configs[url] = config
    disabled_owners = {url for url, disabled in owner_rules.items() if disabled}
    for url in sorted(excluded_repos | source_configs.keys()):
        sources.setdefault(url, {})
    for url, entry in sources.items():
        entry.pop("disabled", None)
        entry.pop("revancedStars", None)
        config = source_configs.get(url, {})
        if "revancedStars" in config:
            entry["revancedStars"] = config["revancedStars"]
        if (
            config.get("disabled") is True
            or url in excluded_repos
            or any(url.startswith(f"{owner_url}/") for owner_url in disabled_owners)
        ):
            entry["disabled"] = True
    return disabled_owners


def get_repo_branches(
    default_branch: str | None = None, base_branches: tuple[str, ...] = DEFAULT_BRANCHES
) -> tuple[str, ...]:
    if default_branch and default_branch not in base_branches:
        return (*base_branches, default_branch)
    return base_branches


def get_repository_host(source: str | None) -> str | None:
    return GIT_HOSTS[source]["host"] if source in GIT_HOSTS else None


def get_repository_source(hostname: str | None) -> str | None:
    return next((source for source, config in GIT_HOSTS.items() if config["host"] == hostname), None)


def get_repository_api(source: str) -> str:
    if source not in GIT_HOSTS:
        raise ValueError(f"Unsupported repository host: {source}")
    return GIT_HOSTS[source]["api"]


def parse_repo_url(repo_url: str) -> tuple[str, str] | tuple[None, None]:
    try:
        parsed_url = urllib.parse.urlsplit(repo_url)
    except ValueError:
        return None, None
    if parsed_url.scheme not in ("http", "https"):
        return None, None
    hostname = parsed_url.hostname
    if hostname in ("api.github.com", "raw.githubusercontent.com"):
        hostname = "github.com"
    source = get_repository_source(hostname)
    if source is None:
        return None, None
    api = GIT_HOSTS[source]["api"]
    path = parsed_url.path.strip("/")
    if parsed_url.hostname == "api.github.com":
        if not path.startswith("repos/"):
            return None, None
        path = path.removeprefix("repos/")
    elif api in ("github", "gitea") and path.startswith("api/"):
        prefix = "api/v3/repos/" if api == "github" else "api/v1/repos/"
        if not path.startswith(prefix):
            return None, None
        path = path.removeprefix(prefix)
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
    host = get_repository_host(source)
    return f"https://{host}/{repo}" if host and repo else None


def bundle_file_stem(source: str, repo: str, branch: str) -> str:
    return "~".join(
        urllib.parse.quote(part, safe="").replace("~", "%7E") for part in (source, *repo.lower().split("/"), branch)
    )


def build_raw_url(source: str, repo: str, branch: str, file_path: str) -> str | None:
    host = get_repository_host(source)
    if not host or not repo or not branch or not file_path:
        return None
    api = GIT_HOSTS[source]["api"]
    if host == "github.com":
        return f"https://raw.githubusercontent.com/{repo}/{branch}/{file_path}"
    if api == "github":
        return f"https://{host}/{repo}/raw/{branch}/{file_path}"
    if api == "gitea":
        return f"https://{host}/api/v1/repos/{repo}/raw/{file_path}?ref={urllib.parse.quote(branch, safe='')}"
    encoded_repo = urllib.parse.quote(repo, safe="")
    encoded_file = urllib.parse.quote(file_path, safe="")
    return f"https://{host}/api/v4/projects/{encoded_repo}/repository/files/{encoded_file}/raw?ref={urllib.parse.quote(branch, safe='')}"


def build_source_links(source: str, repo: str, branch: str) -> dict[str, str]:
    host = get_repository_host(source)
    if host is None:
        raise ValueError(f"Unsupported repository host: {source}")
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


def fetch_repo_details(repo_url: str, etag: str | None = None) -> dict:
    source, repo = parse_repo_url(repo_url)
    if not source or not repo:
        return {}

    host = get_repository_host(source)
    api = get_repository_api(source)
    api_url = (
        f"https://api.github.com/repos/{repo}"
        if host == "github.com"
        else f"https://{host}/api/v3/repos/{repo}"
        if api == "github"
        else f"https://{host}/api/v1/repos/{repo}"
        if api == "gitea"
        else f"https://{host}/api/v4/projects/{urllib.parse.quote(repo, safe='')}"
    )

    try:
        response = request(api_url, {"If-None-Match": etag}) if source == "github" and etag else request(api_url)
        if api in ("github", "gitea"):
            validator = GITHUB_REPOSITORY if api == "github" else GITEA_REPOSITORY
            data = validator.validate_python(response.json())
            details = {
                "id": f"{source}:{data['id']}",
                "stars": data.get("stargazers_count" if api == "github" else "stars_count", 0),
                "description": data.get("description"),
                "avatar_url": data.get("avatar_url") or data.get("owner", {}).get("avatar_url"),
                "full_name": data["full_name"],
                "is_archived": bool(data.get("archived")),
            }
            if default_branch := data.get("default_branch"):
                details["default_branch"] = default_branch
            if source == "github":
                details["etag"] = response.headers.get("etag")
            return details

        response = GITLAB_REPOSITORY.validate_python(response.json())
        avatar = response.get("avatar_url") or (response.get("namespace") or {}).get("avatar_url")
        if isinstance(avatar, str) and avatar.startswith("/"):
            avatar = urllib.parse.urljoin(f"https://{host}/", avatar)
        details = {
            "id": f"{source}:{response['id']}",
            "stars": response.get("star_count", 0),
            "description": response.get("description"),
            "avatar_url": avatar,
            "full_name": response["path_with_namespace"],
            "is_archived": response["archived"],
        }
        if default_branch := response.get("default_branch"):
            details["default_branch"] = default_branch
        return details
    except ValidationError:
        return {"error": "Invalid repository data"}
    except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        details: dict[str, str | bool] = {"error": str(error)}
        if isinstance(error, httpx2.HTTPStatusError):
            if source == "github" and etag and error.response.status_code == HTTPStatus.NOT_MODIFIED:
                return {"not_modified": True, "etag": error.response.headers.get("etag") or etag}
            if error.response.status_code in UNAVAILABLE_HTTP_CODES:
                details[f"is_{error.response.status_code}"] = True
        return details
