from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING

from common.constants import GIT_HOSTS

if TYPE_CHECKING:
    from application.ports import BranchFetchResult
    from domain.models import BranchTarget


def _bundle_file_stem(source: str, repo: str, branch: str) -> str:
    return "~".join(
        urllib.parse.quote(part, safe="").replace("~", "%7E") for part in (source, *repo.lower().split("/"), branch)
    )


def target_name(target: BranchTarget | BranchFetchResult) -> str:
    return _bundle_file_stem(target.source, target.repo, target.branch)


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
