from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from pydantic import Field, OnErrorOmit, TypeAdapter, with_config

from common.repositories import build_repo_url, bundle_file_stem

NonEmptyString = Annotated[str, Field(min_length=1)]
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


class PatchTarget(TypedDict):
    version: str | None
    isExperimental: NotRequired[bool]


class AppCompatibility(TypedDict):
    packageName: str
    targets: NotRequired[list[PatchTarget]]


class ProcessedPatch(TypedDict):
    name: str
    description: NotRequired[str]
    category: NotRequired[str]
    default: NotRequired[bool]
    isPreRelease: NotRequired[bool]
    options: NotRequired[list[PatchOption]]
    firstSeen: NotRequired[int]
    compatiblePackages: NotRequired[list[AppCompatibility]]
    compatiblePackagesKey: NotRequired[int]


class AppMetadata(TypedDict, total=False):
    name: str | None
    iconUrl: str | None
    accentColor: str | None
    description: str | None
    installs: int | None
    category: str | None
    firstSeen: int


AppStore = dict[str, AppMetadata]
AppHashes = dict[str, dict[str, str]]
PatchHistory = dict[str, dict[str, list[str]]]
CurrentPatchHistory = dict[str, dict[str, set[str]]]


class BundleWorkspace(TypedDict):
    source: str
    repo: str
    stars: int
    avatarUrl: str
    branch: NotRequired[str]
    name: NotRequired[str]
    updatedAt: NotRequired[int]
    isPreRelease: NotRequired[bool]
    appFirstSeen: NotRequired[dict[str, int]]
    appUpdates: NotRequired[dict[str, int]]
    patches: NotRequired[list[ProcessedPatch]]


class CatalogBundleMetadata(TypedDict, total=False):
    branch: str
    donate: str
    stars: int
    isOfficial: bool
    isPreRelease: bool


class CatalogBundle(CatalogBundleMetadata):
    hotRank: int
    firstSeen: int
    appFirstSeen: dict[str, int]
    appUpdates: dict[str, int]
    patches: list[ProcessedPatch]
    compatibilities: list[list[AppCompatibility]]


BundleCatalog = dict[str, CatalogBundle]


class OfficialBundleMetadata(TypedDict, total=False):
    source: str
    repo: str
    hotRank: int | float | None
    donate: str


class OfficialMetadata(TypedDict):
    bundles: list[OfficialBundleMetadata]
    store: NotRequired[AppStore]


@with_config(strict=True, extra="allow")
class SourceConfig(TypedDict, total=False):
    disabled: bool
    revancedStars: int


@with_config(strict=True)
class ProjectLists(TypedDict):
    new: dict[RepositoryId, NonEmptyString]
    excluded: dict[RepositoryId, NonEmptyString]


@with_config(strict=True, extra="forbid")
class UpdateState(TypedDict):
    lastDaily: NotRequired[str]
    mainPatches: PatchHistory
    appHashes: AppHashes
    history: PatchHistory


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


@with_config(strict=True, extra="forbid")
class RepositoryState(TypedDict, total=False):
    repo: str
    description: str
    donate: str
    stars: int
    isArchived: bool
    forkedFrom: str
    imageHash: str | None
    avatarUrl: str
    accentColor: str | None
    branches: dict[str, BranchState | None]


@with_config(strict=True)
class RepositorySource(TypedDict, total=False):
    id: RepositoryId | None
    disabled: bool
    note: str


SourceMap = dict[str, RepositorySource]
RepositoryMap = dict[str, RepositoryState]


class RepositoryDetails(TypedDict, total=False):
    id: str
    full_name: str
    stars: int
    description: str | None
    avatar_url: str | None
    is_archived: bool
    forked_from: str | None
    donate: str | None
    etag: str
    not_modified: bool
    error: str
    is_404: bool
    is_451: bool


@dataclass
class FileSnapshot:
    hash: str | None = None
    content: bytes | None = None
    error: str | None = None
    unavailable: bool = False


@dataclass
class RepositoryResult:
    details: RepositoryDetails
    manifests: dict[str, FileSnapshot] = field(default_factory=dict)
    image: FileSnapshot | None = None


@dataclass(frozen=True)
class BranchTarget:
    source: str
    repo: str
    branch: str
    metadata: BranchState

    @property
    def file_stem(self) -> str:
        return bundle_file_stem(self.source, self.repo, self.branch)


@dataclass
class BranchFetchResult:
    source: str
    repo: str
    branch: str
    new_hash: str | None
    status_changed: bool = False
    needs_parse: bool = False
    bundle_name: str | None = None
    signing_key: str | None = None
    error_message: str | None = None
    verification_url: str | None = None
    download_url: str | None = None
    updated_at: int = 0
    version: str = ""
    patches_content: bytes | None = None
    mpp_content: bytes | None = None
    repo_id: str = ""

    @property
    def target_name(self) -> str:
        return bundle_file_stem(self.source, self.repo, self.branch)

    @property
    def repo_url(self) -> str:
        url = build_repo_url(self.source, self.repo)
        assert url is not None
        return url.lower()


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
    id: Annotated[int, Field(gt=0)]
    full_name: NonEmptyString
    stargazers_count: NotRequired[int]
    description: NotRequired[str | None]
    owner: NotRequired[RepositoryAvatar]
    archived: NotRequired[bool]
    parent: NotRequired[RepositoryParent | None]


@with_config(strict=True)
class GiteaRepository(TypedDict):
    id: Annotated[int, Field(gt=0)]
    full_name: NonEmptyString
    stars_count: NotRequired[int]
    description: NotRequired[str | None]
    avatar_url: NotRequired[str | None]
    owner: NotRequired[RepositoryAvatar]
    archived: NotRequired[bool]
    parent: NotRequired[RepositoryParent | None]


@with_config(strict=True)
class GitLabRepository(TypedDict):
    id: Annotated[int, Field(gt=0)]
    path_with_namespace: NonEmptyString
    archived: bool
    star_count: NotRequired[int]
    description: NotRequired[str | None]
    avatar_url: NotRequired[str | None]
    namespace: NotRequired[RepositoryAvatar | None]
    forked_from_project: NotRequired[GitLabRepositoryParent | None]


@with_config(strict=True)
class GraphQLError(TypedDict, total=False):
    message: str
    path: list[str | int] | None
    type: str


@with_config(strict=True)
class GraphQLResponse(TypedDict, total=False):
    data: dict[str, Any] | None
    errors: list[GraphQLError]


@with_config(strict=True)
class GraphQLConnection[T](TypedDict):
    nodes: list[T]


@with_config(strict=True)
class GraphQLObjectId(TypedDict):
    oid: NonEmptyString


@with_config(strict=True)
class GitHubGraphQLIdentity(TypedDict):
    fullDatabaseId: Annotated[str, Field(pattern=r"^[1-9]\d*$")]
    nameWithOwner: Annotated[str, Field(pattern=r"^[^/]+/.+$")]
    isArchived: bool
    isDisabled: bool


@with_config(strict=True)
class GitHubGraphQLOwner(TypedDict):
    avatarUrl: str


@with_config(strict=True)
class GitHubGraphQLParent(TypedDict):
    nameWithOwner: str


@with_config(strict=True)
class GitHubGraphQLFundingLink(TypedDict):
    platform: str
    url: str


@with_config(strict=True)
class GitHubGraphQLRepository(GitHubGraphQLIdentity):
    description: str | None
    stargazerCount: int
    owner: GitHubGraphQLOwner
    parent: GitHubGraphQLParent | None
    fundingLinks: list[GitHubGraphQLFundingLink]


@with_config(strict=True)
class GitHubGraphQLFileRef(TypedDict):
    target: dict[str, Any] | None


@with_config(strict=True)
class GitHubGraphQLFileEntry(TypedDict):
    type: str


@with_config(strict=True)
class GitHubGraphQLBlob(GraphQLObjectId):
    text: str | None
    isTruncated: bool
    byteSize: Annotated[int, Field(ge=0)]


@with_config(strict=True)
class GitLabGraphQLPath(TypedDict):
    fullPath: Annotated[str, Field(pattern=r"^[^/]+/.+$")]


@with_config(strict=True)
class GitLabGraphQLIdentity(GitLabGraphQLPath):
    id: Annotated[str, Field(pattern=r"^gid://gitlab/Project/[1-9]\d*$")]
    archived: bool


@with_config(strict=True)
class GitLabGraphQLAvatar(TypedDict):
    avatarUrl: str | None


@with_config(strict=True)
class GitLabGraphQLUser(GitLabGraphQLAvatar):
    username: str


@with_config(strict=True)
class GitLabGraphQLRepository(GitLabGraphQLIdentity, GitLabGraphQLAvatar):
    description: str | None
    starCount: int
    namespace: GitLabGraphQLAvatar | None
    forkedFrom: GitLabGraphQLPath | None


@with_config(strict=True)
class GitLabGraphQLBlobs(TypedDict):
    nodes: Annotated[list[dict[str, Any]], Field(max_length=1)]


@with_config(strict=True)
class GitLabGraphQLBlob(GraphQLObjectId):
    rawTextBlob: str | None
    size: Annotated[int, Field(ge=0)] | Annotated[str, Field(pattern=r"^\d+$")]
    storedExternally: bool | None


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
GITEA_REPOSITORY = TypeAdapter(GiteaRepository)
GITHUB_REPOSITORY = TypeAdapter(GitHubRepository)
GITLAB_REPOSITORY = TypeAdapter(GitLabRepository)
GRAPHQL_RESPONSE = TypeAdapter(GraphQLResponse)
GRAPHQL_CONNECTION = TypeAdapter(GraphQLConnection[Any])
GRAPHQL_OBJECT_ID = TypeAdapter(GraphQLObjectId)
GITHUB_GRAPHQL_IDENTITY = TypeAdapter(GitHubGraphQLIdentity)
GITHUB_GRAPHQL_REPOSITORY = TypeAdapter(GitHubGraphQLRepository)
GITHUB_GRAPHQL_FILE_REF = TypeAdapter(GitHubGraphQLFileRef)
GITHUB_GRAPHQL_FILE_ENTRY = TypeAdapter(GitHubGraphQLFileEntry)
GITHUB_GRAPHQL_BLOB = TypeAdapter(GitHubGraphQLBlob)
GITLAB_GRAPHQL_PATH = TypeAdapter(GitLabGraphQLPath)
GITLAB_GRAPHQL_IDENTITY = TypeAdapter(GitLabGraphQLIdentity)
GITLAB_GRAPHQL_REPOSITORY = TypeAdapter(GitLabGraphQLRepository)
GITLAB_GRAPHQL_USERS = TypeAdapter(GraphQLConnection[GitLabGraphQLUser])
GITLAB_GRAPHQL_BLOBS = TypeAdapter(GitLabGraphQLBlobs)
GITLAB_GRAPHQL_BLOB = TypeAdapter(GitLabGraphQLBlob)
