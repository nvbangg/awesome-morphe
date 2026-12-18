from pathlib import Path
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import Field, OnErrorOmit, TypeAdapter, with_config

from common.files import load_json

NonEmptyString = Annotated[str, Field(min_length=1)]
HttpUrlString = Annotated[str, Field(pattern=r"^https?://\S+$")]
RepositoryId = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*:[1-9]\d*$")]


@with_config(strict=True, extra="allow")
class BundleManifest(TypedDict):
    download_url: NonEmptyString
    created_at: NotRequired[int | float | str | None]
    public_key: NotRequired[str | None]


@with_config(strict=True, extra="allow")
class PatchOption(TypedDict):
    key: str
    title: NotRequired[str | None]
    description: NotRequired[str | None]


@with_config(strict=True, extra="allow")
class PatchVersion(TypedDict):
    version: str | None


@with_config(strict=True, extra="allow")
class PatchCompatibility(TypedDict):
    packageName: str
    name: NotRequired[str | None]
    targets: NotRequired[list[str | PatchVersion] | None]


@with_config(strict=True, extra="allow")
class Patch(TypedDict):
    name: Annotated[str, Field(pattern=r"\S")]
    description: NotRequired[str | None]
    category: NotRequired[str | None]
    default: NotRequired[bool]
    use: NotRequired[bool]
    isPreRelease: NotRequired[bool]
    options: NotRequired[list[PatchOption] | None]
    compatiblePackages: NotRequired[dict[str, list[str | PatchVersion] | None] | list[PatchCompatibility] | None]


@with_config(strict=True)
class PatchList(TypedDict):
    patches: list[OnErrorOmit[Patch]]


@with_config(strict=True, extra="allow")
class SourceConfig(TypedDict, total=False):
    disabled: bool
    revancedStars: int


@with_config(strict=True)
class ProjectLists(TypedDict):
    readmeRepos: list[NonEmptyString]
    readmeLinks: list[NonEmptyString]
    newRepos: dict[RepositoryId, NonEmptyString]
    excludedRepos: dict[RepositoryId, NonEmptyString]


@with_config(strict=True)
class UpdateState(TypedDict):
    lastDaily: NotRequired[str]
    nextRepoGroup: NotRequired[Annotated[int, Field(ge=0)]]
    mainPatchNames: dict[str, list[str]]
    appHashes: dict[str, dict[str, str]]
    history: dict[str, dict[str, list[str]]]


@with_config(strict=True)
class BundleSource(TypedDict):
    source: NonEmptyString
    repo: NonEmptyString


@with_config(strict=True)
class OfficialCatalog(TypedDict):
    bundles: list[OnErrorOmit[BundleSource]]


@with_config(strict=True)
class JmanSource(TypedDict):
    patches: NonEmptyString
    disabled: NotRequired[bool]


@with_config(strict=True)
class GitHubSearchRepository(TypedDict):
    html_url: NonEmptyString


@with_config(strict=True)
class GitHubSearchFile(TypedDict):
    path: NonEmptyString
    repository: GitHubSearchRepository


@with_config(strict=True)
class GitHubSearchResult(TypedDict):
    total_count: int
    incomplete_results: bool
    items: list[GitHubSearchFile]


@with_config(strict=True)
class GitLabSearchProject(TypedDict):
    web_url: NonEmptyString
    forked_from_project: NotRequired[dict | None]
    mr_default_target_self: NotRequired[bool]


@with_config(strict=True)
class CodebergSearchRepository(TypedDict):
    html_url: NonEmptyString
    fork: bool


@with_config(strict=True)
class CodebergSearchResult(TypedDict):
    ok: Literal[True]
    data: list[CodebergSearchRepository]


@with_config(strict=True)
class BranchState(TypedDict):
    hash: NonEmptyString
    name: str
    updatedAt: Annotated[int, Field(ge=0)]
    version: str
    signingKey: NotRequired[str]


@with_config(strict=True)
class RepositoryState(TypedDict, total=False):
    repo: str
    defaultBranch: str
    etag: str
    image: str | None
    description: str
    avatarUrl: str
    accentColor: str
    donate: str
    stars: int
    isArchived: bool
    forkedFrom: str
    branches: dict[str, BranchState | None]


@with_config(strict=True)
class RepositorySource(TypedDict, total=False):
    id: RepositoryId | None
    disabled: bool
    note: str


SourceMap = dict[str, RepositorySource]
RepositoryMap = dict[str, RepositoryState]


@with_config(strict=True)
class RepositoryAvatar(TypedDict, total=False):
    avatar_url: str | None


@with_config(strict=True)
class RepositoryParent(TypedDict, total=False):
    full_name: str | None


@with_config(strict=True)
class GitLabRepositoryParent(TypedDict, total=False):
    path_with_namespace: str | None


@with_config(strict=True)
class GitHubRepository(TypedDict):
    id: int
    full_name: NonEmptyString
    stargazers_count: NotRequired[int]
    description: NotRequired[str | None]
    owner: NotRequired[RepositoryAvatar]
    archived: NotRequired[bool]
    default_branch: NotRequired[str | None]
    parent: NotRequired[RepositoryParent | None]


@with_config(strict=True)
class GiteaRepository(TypedDict):
    id: int
    full_name: NonEmptyString
    stars_count: NotRequired[int]
    description: NotRequired[str | None]
    avatar_url: NotRequired[str | None]
    owner: NotRequired[RepositoryAvatar]
    archived: NotRequired[bool]
    default_branch: NotRequired[str | None]
    parent: NotRequired[RepositoryParent | None]


@with_config(strict=True)
class GitLabRepository(TypedDict):
    path_with_namespace: NonEmptyString
    archived: bool
    id: int
    star_count: NotRequired[int]
    description: NotRequired[str | None]
    avatar_url: NotRequired[str | None]
    namespace: NotRequired[RepositoryAvatar | None]
    default_branch: NotRequired[str | None]
    forked_from_project: NotRequired[GitLabRepositoryParent | None]


@with_config(strict=True)
class GitHubFundingLink(TypedDict):
    platform: str
    url: HttpUrlString


@with_config(strict=True)
class GitHubFundingRepository(TypedDict):
    fundingLinks: list[OnErrorOmit[GitHubFundingLink]]


@with_config(strict=True)
class GitHubFundingResponse(TypedDict):
    data: dict[str, GitHubFundingRepository | None]


BUNDLE_MANIFEST = TypeAdapter(BundleManifest)
PATCH_LIST = TypeAdapter(PatchList)
SOURCES = TypeAdapter(dict[str, SourceConfig])
PROJECTS = TypeAdapter(ProjectLists)
OFFICIAL_CATALOG = TypeAdapter(OfficialCatalog)
JMAN_SOURCES = TypeAdapter(dict[str, JmanSource])
GITHUB_SEARCH_RESULT = TypeAdapter(GitHubSearchResult)
GITLAB_SEARCH_PROJECTS = TypeAdapter(list[GitLabSearchProject])
CODEBERG_SEARCH_RESULT = TypeAdapter(CodebergSearchResult)
SOURCE_MAP: TypeAdapter[SourceMap] = TypeAdapter(dict[Annotated[str, Field(pattern=r"^[^A-Z]+$")], RepositorySource])
REPOSITORY_MAP: TypeAdapter[RepositoryMap] = TypeAdapter(dict[RepositoryId, RepositoryState])
UPDATE_STATE = TypeAdapter(UpdateState)
GITHUB_REPOSITORY = TypeAdapter(GitHubRepository)
GITEA_REPOSITORY = TypeAdapter(GiteaRepository)
GITLAB_REPOSITORY = TypeAdapter(GitLabRepository)
GITHUB_FUNDING_RESPONSE = TypeAdapter(GitHubFundingResponse)


def load_model[T](path: str | Path, adapter: TypeAdapter[T]) -> T:
    data = load_json(path)
    adapter.validate_python(data)
    return data
