import json
import urllib.parse
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from itertools import batched
from threading import BoundedSemaphore
from typing import Any

import httpx2
from pydantic import ValidationError

from common.constants import CONCURRENCY, GIT_HOSTS, UNAVAILABLE_HTTP_CODES
from common.http import request
from common.models import (
    GITEA_REPOSITORY,
    GITHUB_GRAPHQL_BLOB,
    GITHUB_GRAPHQL_FILE_ENTRY,
    GITHUB_GRAPHQL_FILE_REF,
    GITHUB_GRAPHQL_IDENTITY,
    GITHUB_GRAPHQL_REF_NAME,
    GITHUB_GRAPHQL_REPOSITORY,
    GITHUB_REPOSITORY,
    GITLAB_GRAPHQL_BLOB,
    GITLAB_GRAPHQL_BLOBS,
    GITLAB_GRAPHQL_IDENTITY,
    GITLAB_GRAPHQL_PATH,
    GITLAB_GRAPHQL_REPOSITORY,
    GITLAB_GRAPHQL_ROOT,
    GITLAB_GRAPHQL_USERS,
    GITLAB_REPOSITORY,
    GRAPHQL_CONNECTION,
    GRAPHQL_OBJECT_ID,
    GRAPHQL_RESPONSE,
    FileSnapshot,
    GraphQLError,
    RepositoryDetails,
    RepositoryResult,
)
from common.repositories import parse_repo_url

GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"
GITLAB_GRAPHQL_URL = "https://gitlab.com/api/graphql"
METADATA_BATCH_SIZE = 100
GITHUB_SYNC_BATCH_SIZE = 50
GITLAB_PATH_BATCH_SIZE = 50
GRAPHQL_CONCURRENCY = 16
GRAPHQL_SLOTS = BoundedSemaphore(GRAPHQL_CONCURRENCY)
GITHUB_IDENTITY = "fullDatabaseId nameWithOwner isArchived isDisabled"
GITLAB_IDENTITY = "id fullPath archived"
GITHUB_SYNC_FIELDS = """description stargazerCount owner { avatarUrl }
parent { nameWithOwner } fundingLinks { platform url }
defaultBranchRef { ...ManifestRef }
main: ref(qualifiedName: "refs/heads/main") {
  ...ManifestRef
  target { ... on Commit { image: file(path: "patches-bundle.png") { oid type } } }
}
dev: ref(qualifiedName: "refs/heads/dev") { ...ManifestRef }"""
GITHUB_FILE_FRAGMENTS = """fragment ManifestRef on Ref {
  name target { ... on Commit {
    manifest: file(path: "patches-bundle.json") {
      type object { ... on Blob { oid text isTruncated byteSize } }
    }
  } }
}"""
GITLAB_SYNC_FIELDS = """description starCount avatarUrl namespace { avatarUrl }
forkedFrom { fullPath }
repository {
  rootRef
  main: blobs(paths: ["patches-bundle.json"], ref: "main", first: 1) { ...ManifestBlobs }
  dev: blobs(paths: ["patches-bundle.json"], ref: "dev", first: 1) { ...ManifestBlobs }
  defaultManifest: blobs(paths: ["patches-bundle.json"], first: 1) { ...ManifestBlobs }
  image: blobs(paths: ["patches-bundle.png"], ref: "main", first: 1) { nodes { oid } }
}"""
GITLAB_FILE_FRAGMENTS = """fragment ManifestBlobs on RepositoryBlobConnection {
  nodes { oid rawTextBlob size storedExternally }
}"""


def _error_for(errors: list[GraphQLError], path: list[str | int]) -> GraphQLError | None:
    for error in errors:
        error_path = error.get("path")
        if error_path is None or error_path[: len(path)] == path or path[: len(error_path)] == error_path:
            return error
    return None


def _file_error(error: GraphQLError | None) -> FileSnapshot | None:
    if error is None:
        return None
    unavailable = error.get("type") == "NOT_FOUND"
    return FileSnapshot(
        error=None if unavailable else error.get("message") or "GraphQL file error", unavailable=unavailable
    )


def _github_file(ref: Any, path: list[str | int], errors: list[GraphQLError], *, image: bool = False) -> FileSnapshot:
    name = "image" if image else "manifest"
    if failed := _file_error(_error_for(errors, [*path, "target", name])):
        return failed
    if ref is None:
        return _file_error(_error_for(errors, path)) or FileSnapshot(unavailable=True)
    try:
        target = GITHUB_GRAPHQL_FILE_REF.validate_python(ref)["target"]
        if target is None:
            return FileSnapshot(unavailable=True)
        entry = target[name]
        if entry is None:
            return FileSnapshot(unavailable=True)
        if GITHUB_GRAPHQL_FILE_ENTRY.validate_python(entry)["type"] != "blob":
            return FileSnapshot(error="Expected a file", unavailable=True)
        if image:
            return FileSnapshot(hash=GRAPHQL_OBJECT_ID.validate_python(entry)["oid"])
        blob = GITHUB_GRAPHQL_BLOB.validate_python(entry["object"])
        if blob["isTruncated"]:
            raise ValueError("Manifest content is truncated")
        text = blob["text"]
        if text is None:
            return FileSnapshot(error="Manifest is not text", unavailable=True)
        content = text.encode("utf-8")
        if len(content) != blob["byteSize"]:
            raise ValueError("Manifest size does not match its content")
        return FileSnapshot(hash=blob["oid"], content=content)
    except (ValueError, TypeError, KeyError) as error:
        return FileSnapshot(error=str(error))


def _gitlab_file(repository: Any, path: list[str | int], errors: list[GraphQLError], name: str) -> FileSnapshot:
    if failed := _file_error(_error_for(errors, [*path, name])):
        return failed
    try:
        nodes = GITLAB_GRAPHQL_BLOBS.validate_python(repository[name])["nodes"]
        if not nodes:
            return FileSnapshot(unavailable=True)
        if name == "image":
            return FileSnapshot(hash=GRAPHQL_OBJECT_ID.validate_python(nodes[0])["oid"])
        blob = GITLAB_GRAPHQL_BLOB.validate_python(nodes[0])
        if blob["storedExternally"]:
            raise ValueError("Externally stored manifest is unsupported")
        text = blob["rawTextBlob"]
        if text is None:
            return FileSnapshot(error="Manifest is not text", unavailable=True)
        content = text.encode("utf-8")
        if len(content) != int(blob["size"]):
            raise ValueError("Manifest size does not match its content")
        return FileSnapshot(hash=blob["oid"], content=content)
    except (ValueError, TypeError, KeyError) as error:
        return FileSnapshot(error=str(error))


def _metadata(source: str, raw: Any, sync: bool, avatars: dict[str, str | None]) -> RepositoryDetails:
    github = source == "github"
    validator = (
        (GITHUB_GRAPHQL_REPOSITORY if sync else GITHUB_GRAPHQL_IDENTITY)
        if github
        else (GITLAB_GRAPHQL_REPOSITORY if sync else GITLAB_GRAPHQL_IDENTITY)
    )
    data: dict[str, Any] = dict(validator.validate_python(raw))
    identifier = data["fullDatabaseId" if github else "id"]
    numeric_id = identifier if github else identifier.removeprefix("gid://gitlab/Project/")
    numeric_id = str(int(numeric_id))
    full_name = data["nameWithOwner" if github else "fullPath"]
    details: RepositoryDetails = {
        "id": f"{source}:{numeric_id}",
        "full_name": full_name,
        "is_archived": data["isArchived" if github else "archived"],
    }
    if github and data["isDisabled"]:
        return {**details, "error": "Repository is disabled", "is_404": True}
    if not sync:
        return details
    details.update(
        description=data["description"],
        stars=data["stargazerCount" if github else "starCount"],
    )
    if github:
        details["avatar_url"] = data["owner"]["avatarUrl"]
        default_ref = data["defaultBranchRef"]
        details["default_branch"] = default_ref["name"] if default_ref is not None else None
        parent = data["parent"]
        details["forked_from"] = parent["nameWithOwner"] if parent is not None else None
        links = data["fundingLinks"]
        donate = None
        if links:
            link = links[0]
            donate = link["url"]
            platform = link["platform"]
            parsed = urllib.parse.urlsplit(donate)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("Invalid funding URL")
            if platform == "GITHUB" and parsed.hostname == "github.com" and "/" not in parsed.path.strip("/"):
                donate = f"https://github.com/sponsors/{parsed.path.strip('/')}"
        details["donate"] = donate
    else:
        avatar = data["avatarUrl"]
        namespace = data["namespace"]
        if namespace is not None:
            avatar = avatar or namespace["avatarUrl"]
        owner = full_name.rsplit("/", 1)[0]
        details["avatar_url"] = (
            urllib.parse.urljoin("https://gitlab.com/", avatar or avatars.get(owner.lower()) or "")
            if avatar or avatars.get(owner.lower())
            else ""
        )
        repository = data["repository"]
        details["default_branch"] = repository["rootRef"] if repository is not None else None
        parent = data["forkedFrom"]
        details["forked_from"] = parent["fullPath"] if parent is not None else None
    return details


def _graphql(endpoint: str, query: str, variables: dict) -> tuple[dict[str, Any], list[GraphQLError]]:
    with GRAPHQL_SLOTS:
        payload = GRAPHQL_RESPONSE.validate_python(
            request(endpoint, method="POST", json={"query": query, "variables": variables}).json()
        )
    data, errors = payload.get("data"), payload.get("errors", [])
    if data is None:
        raise ValueError(
            "; ".join(error.get("message") or "GraphQL error" for error in errors) or "Missing GraphQL data"
        )
    return data, errors


def _github_batch(urls: tuple[str, ...], sync: bool) -> dict[str, RepositoryResult]:
    fields = []
    for index, url in enumerate(urls):
        _, repo = parse_repo_url(url)
        assert repo is not None
        owner, name = repo.split("/", 1)
        fields.append(
            f"r{index}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ "
            f"{GITHUB_IDENTITY} {GITHUB_SYNC_FIELDS if sync else ''} }}"
        )
    data, errors = _graphql(
        GITHUB_GRAPHQL_URL, "query { " + " ".join(fields) + " } " + (GITHUB_FILE_FRAGMENTS if sync else ""), {}
    )
    results = {}
    metadata_errors = [
        error
        for error in errors
        if not set(error.get("path") or []).intersection(("main", "dev", "target", "manifest", "image"))
    ]
    for index, url in enumerate(urls):
        alias = f"r{index}"
        raw = data.get(alias)
        root_error = _error_for(errors, [alias])
        if raw is None:
            unavailable = bool(
                root_error and root_error.get("path") == [alias] and root_error.get("type") == "NOT_FOUND"
            )
            results[url] = RepositoryResult(
                {"error": (root_error or {}).get("message") or "Missing repository data", "is_404": unavailable}
            )
            continue
        if not isinstance(raw, dict):
            results[url] = RepositoryResult({"error": "Invalid repository data"})
            continue
        try:
            details = _metadata("github", raw, sync, {})
            if failure := _error_for(metadata_errors, [alias]):
                raise ValueError(failure.get("message") or "GraphQL metadata error")
        except (ValueError, TypeError) as error:
            details = RepositoryDetails(error=str(error))
            try:
                details.update(_metadata("github", raw, False, {}))
            except (ValueError, TypeError):
                pass
        result = RepositoryResult(details)
        if sync:
            for ref_name in ("main", "dev", "defaultBranchRef"):
                if ref_name not in raw:
                    if ref_name != "defaultBranchRef":
                        result.manifests[ref_name] = FileSnapshot(error="Missing GraphQL reference")
                    continue
                ref = raw.get(ref_name)
                branch = ref_name
                if ref_name == "defaultBranchRef":
                    if ref is None:
                        continue
                    try:
                        branch = GITHUB_GRAPHQL_REF_NAME.validate_python(ref)["name"]
                    except ValidationError:
                        continue
                snapshot = _github_file(ref, [alias, ref_name], errors)
                if branch not in result.manifests or (not result.manifests[branch].hash and snapshot.hash):
                    result.manifests[branch] = snapshot
            result.image = (
                _github_file(raw["main"], [alias, "main"], errors, image=True)
                if "main" in raw
                else FileSnapshot(error="Missing GraphQL reference")
            )
        results[url] = result
    return results


def _gitlab_batch(urls: tuple[str, ...], sync: bool) -> dict[str, RepositoryResult]:
    paths = [repo for url in urls if (repo := parse_repo_url(url)[1]) is not None]
    variables = {}
    declarations = []
    selections = []
    for index, group in enumerate(batched(paths, GITLAB_PATH_BATCH_SIZE)):
        declarations.append(f"$paths{index}: [String!]!")
        variables[f"paths{index}"] = list(group)
        selections.append(
            f"g{index}: projects(fullPaths: $paths{index}, first: {len(group)}) {{ nodes {{ ...Metadata }} }}"
        )
    owners = sorted({path.split("/")[0] for path in paths if path.count("/") == 1}) if sync else []
    if owners:
        declarations.append("$owners: [String!]")
        variables["owners"] = owners
        selections.append(
            f"owners: users(usernames: $owners, first: {len(owners)}) {{ nodes {{ username avatarUrl }} }}"
        )
    query = (
        "query("
        + ", ".join(declarations)
        + ") { "
        + " ".join(selections)
        + " } "
        + f"fragment Metadata on Project {{ {GITLAB_IDENTITY} {GITLAB_SYNC_FIELDS if sync else ''} }} "
        + (GITLAB_FILE_FRAGMENTS if sync else "")
    )
    data, errors = _graphql(GITLAB_GRAPHQL_URL, query, variables)
    avatars = {}
    owner_error = _error_for(errors, ["owners"]) if owners else None
    if owners and not owner_error:
        try:
            for user in GITLAB_GRAPHQL_USERS.validate_python(data.get("owners"))["nodes"]:
                avatars[user["username"].lower()] = user["avatarUrl"]
        except (ValueError, TypeError) as error:
            owner_error = {"message": str(error), "path": ["owners"]}
    results = {}
    metadata_errors = [
        error
        for error in errors
        if not set(error.get("path") or []).intersection(("main", "dev", "defaultManifest", "image"))
    ]
    for index, group in enumerate(batched(urls, GITLAB_PATH_BATCH_SIZE)):
        alias = f"g{index}"
        try:
            nodes = GRAPHQL_CONNECTION.validate_python(data.get(alias))["nodes"]
        except ValidationError as error:
            failure = _error_for(errors, [alias]) or {}
            results.update({url: RepositoryResult({"error": str(failure.get("message") or error)}) for url in group})
            continue
        found = {}
        lookup_error = None
        for node_index, raw in enumerate(nodes):
            try:
                full_path = GITLAB_GRAPHQL_PATH.validate_python(raw)["fullPath"]
                found[full_path.lower()] = (node_index, raw)
            except ValidationError as error:
                lookup_error = str(error)
        for url in group:
            repo = parse_repo_url(url)[1]
            assert repo is not None
            match = found.get(repo.lower())
            if match is None:
                failure = _error_for(errors, [alias])
                results[url] = RepositoryResult(
                    {
                        "error": (failure or {}).get("message") or lookup_error or "404 Not Found",
                        "is_404": failure is None and lookup_error is None,
                    }
                )
                continue
            node_index, raw = match
            path = [alias, "nodes", node_index]
            try:
                details = _metadata("gitlab", raw, sync, avatars)
                if failure := _error_for(metadata_errors, path):
                    raise ValueError(failure.get("message") or "GraphQL metadata error")
                if (
                    sync
                    and owner_error
                    and not raw.get("avatarUrl")
                    and not (raw.get("namespace") or {}).get("avatarUrl")
                    and raw["fullPath"].count("/") == 1
                ):
                    raise ValueError(owner_error.get("message") or "GraphQL avatar error")
            except (ValueError, TypeError) as error:
                details = RepositoryDetails(error=str(error))
                try:
                    details.update(_metadata("gitlab", raw, False, {}))
                except (ValueError, TypeError):
                    pass
            result = RepositoryResult(details)
            if sync:
                repository = raw.get("repository")
                for name in ("main", "dev", "defaultManifest"):
                    branch = name
                    if name == "defaultManifest":
                        try:
                            branch = GITLAB_GRAPHQL_ROOT.validate_python(repository)["rootRef"]
                        except ValidationError:
                            continue
                    if branch:
                        snapshot = _gitlab_file(repository, [*path, "repository"], errors, name)
                        if branch not in result.manifests or (not result.manifests[branch].hash and snapshot.hash):
                            result.manifests[branch] = snapshot
                result.image = _gitlab_file(repository, [*path, "repository"], errors, "image")
            results[url] = result
    return results


def fetch_repository(repo_url: str, etag: str | None = None) -> RepositoryDetails:
    source, repo = parse_repo_url(repo_url)
    if not source or not repo:
        return {"error": "Invalid repository URL"}
    host = GIT_HOSTS[source]["host"]
    api = GIT_HOSTS[source]["api"]
    if api == "github":
        api_url = f"https://api.github.com/repos/{repo}"
        validator = GITHUB_REPOSITORY
    elif api == "gitlab":
        api_url = f"https://{host}/api/v4/projects/{urllib.parse.quote(repo, safe='')}"
        validator = GITLAB_REPOSITORY
    elif api == "gitea":
        api_url = f"https://{host}/api/v1/repos/{repo}"
        validator = GITEA_REPOSITORY
    else:
        return {"error": f"Unsupported repository API: {api}"}

    try:
        response = request(api_url, current_hash=etag)
        if etag and response.status_code == HTTPStatus.NOT_MODIFIED:
            return {"not_modified": True, "etag": response.headers.get("etag") or etag}
        data: dict[str, Any] = dict(validator.validate_python(response.json()))
        if api == "gitlab":
            full_name = data["path_with_namespace"]
            stars = data.get("star_count", 0)
            avatar = data.get("avatar_url") or (data.get("namespace") or {}).get("avatar_url")
            if avatar:
                avatar = urllib.parse.urljoin(f"https://{host}/", avatar)
            parent = data.get("forked_from_project")
            forked_from = parent.get("path_with_namespace") if parent else None
        else:
            full_name = data["full_name"]
            stars = data.get("stargazers_count" if api == "github" else "stars_count", 0)
            avatar = data.get("avatar_url") or data.get("owner", {}).get("avatar_url")
            parent = data.get("parent")
            forked_from = parent.get("full_name") if parent else None
        details: RepositoryDetails = {
            "id": f"{source}:{data['id']}",
            "full_name": full_name,
            "stars": stars,
            "description": data.get("description"),
            "avatar_url": avatar,
            "is_archived": bool(data.get("archived")),
        }
        if default_branch := data.get("default_branch"):
            details["default_branch"] = default_branch
        if isinstance(forked_from, str) and (parent_repo := forked_from.strip()):
            details["forked_from"] = parent_repo
        if response_etag := response.headers.get("etag"):
            details["etag"] = response_etag
        return details
    except ValidationError:
        return {"error": "Invalid repository data"}
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL, ValueError) as error:
        details = {"error": str(error)}
        if isinstance(error, httpx2.HTTPStatusError):
            status = error.response.status_code
            if status in UNAVAILABLE_HTTP_CODES:
                details["is_404" if status == HTTPStatus.NOT_FOUND else "is_451"] = True
        return details


def fetch_repositories(urls: Iterable[str], *, sync: bool = False) -> dict[str, RepositoryResult]:
    groups: dict[str, list[str]] = {}
    results = {}
    for url in sorted(set(urls)):
        source, repo = parse_repo_url(url)
        if source and repo:
            groups.setdefault(source, []).append(url)
        else:
            results[url] = RepositoryResult({"error": "Invalid repository URL"})

    def fetch(source: str, batch: tuple[str, ...]) -> dict[str, RepositoryResult]:
        try:
            if source == "github":
                return _github_batch(batch, sync)
            if source == "gitlab":
                return _gitlab_batch(batch, sync)
            return {url: RepositoryResult(fetch_repository(url)) for url in batch}
        except (OSError, httpx2.HTTPError, ValueError, TypeError) as error:
            return {url: RepositoryResult({"error": str(error)}) for url in batch}

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        pending = []
        for source, targets in groups.items():
            size = (
                GITHUB_SYNC_BATCH_SIZE
                if source == "github" and sync
                else METADATA_BATCH_SIZE
                if source in ("github", "gitlab")
                else 1
            )
            pending.extend(executor.submit(fetch, source, batch) for batch in batched(targets, size))
        for future in pending:
            results.update(future.result())
    return results
