# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import urllib.parse
from http import HTTPStatus

import httpx2
from pydantic import ValidationError

from common.constants import REPOSITORY_HOSTS, UNAVAILABLE_HTTP_CODES
from common.http import request
from common.models import CODEBERG_REPOSITORY, GITHUB_REPOSITORY, GITLAB_REPOSITORY


def parse_repo_url(repo_url: str) -> tuple[str, str] | tuple[None, None]:
    try:
        parsed_url = urllib.parse.urlsplit(repo_url)
    except ValueError:
        return None, None
    if parsed_url.scheme not in ("http", "https"):
        return None, None
    path = parsed_url.path.strip("/")
    if parsed_url.hostname == "codeberg.org" and path.startswith(("attachments/", "avatars/")):
        return None, None
    if parsed_url.hostname == "api.github.com":
        if not path.startswith("repos/"):
            return None, None
        path = path.removeprefix("repos/")
    if parsed_url.hostname == "codeberg.org" and path.startswith("api/"):
        if not path.startswith("api/v1/repos/"):
            return None, None
        path = path.removeprefix("api/v1/repos/")
    if parsed_url.hostname in ("codeberg.org", "github.com", "raw.githubusercontent.com", "api.github.com"):
        owner, separator, repository_path = path.partition("/")
        repo = repository_path.split("/", 1)[0].removesuffix(".git")
        if owner and separator and repo:
            source = "codeberg" if parsed_url.hostname == "codeberg.org" else "github"
            return source, f"{owner}/{repo}"
    elif parsed_url.hostname == "gitlab.com":
        if path.startswith("api/v4/projects/"):
            project = urllib.parse.unquote(path.removeprefix("api/v4/projects/").split("/", 1)[0]).strip("/")
        else:
            project = path.split("/-/", 1)[0].removesuffix(".git")
        if "/" in project and all(project.split("/")):
            return "gitlab", project
    return None, None


def build_repo_url(source: str | None, repo: str | None) -> str | None:
    return f"https://{REPOSITORY_HOSTS[source]}/{repo}" if source in REPOSITORY_HOSTS and repo else None


def build_raw_url(source: str, repo: str, branch: str, file_path: str) -> str | None:
    if not source or not repo or not branch or not file_path:
        return None
    if source == "github":
        return f"https://raw.githubusercontent.com/{repo}/{branch}/{file_path}"
    if source == "codeberg":
        return f"https://codeberg.org/api/v1/repos/{repo}/raw/{file_path}?ref={branch}"
    if source == "gitlab":
        encoded_repo = urllib.parse.quote(repo, safe="")
        encoded_file = urllib.parse.quote(file_path, safe="")
        return f"https://gitlab.com/api/v4/projects/{encoded_repo}/repository/files/{encoded_file}/raw?ref={branch}"
    return None


def fetch_repo_details(repo_url: str, etag: str | None = None) -> dict:
    source, repo = parse_repo_url(repo_url)
    if not source or not repo:
        return {}

    api_url = (
        f"https://api.github.com/repos/{repo}"
        if source == "github"
        else f"https://codeberg.org/api/v1/repos/{repo}"
        if source == "codeberg"
        else f"https://gitlab.com/api/v4/projects/{urllib.parse.quote(repo, safe='')}"
    )

    try:
        response = request(api_url, {"If-None-Match": etag}) if source == "github" and etag else request(api_url)
        if source in ("github", "codeberg"):
            validator = GITHUB_REPOSITORY if source == "github" else CODEBERG_REPOSITORY
            data = validator.validate_python(response.json())
            details = {
                "id": f"{source}:{data['id']}",
                "stars": data.get("stargazers_count" if source == "github" else "stars_count", 0),
                "description": data.get("description"),
                "avatar_url": data.get("avatar_url") or data.get("owner", {}).get("avatar_url"),
                "full_name": data["full_name"],
                "is_archived": bool(data.get("archived")),
            }
            if source == "github":
                details["etag"] = response.headers.get("etag")
            return details

        response = GITLAB_REPOSITORY.validate_python(response.json())
        avatar = response.get("avatar_url") or (response.get("namespace") or {}).get("avatar_url")
        if isinstance(avatar, str) and avatar.startswith("/"):
            avatar = urllib.parse.urljoin("https://gitlab.com/", avatar)
        return {
            "id": f"gitlab:{response['id']}",
            "stars": response.get("star_count", 0),
            "description": response.get("description"),
            "avatar_url": avatar,
            "full_name": response["path_with_namespace"],
            "is_archived": response["archived"],
        }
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
