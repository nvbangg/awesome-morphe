from typing import Annotated, Any, NotRequired, TypedDict

from pydantic import Field, TypeAdapter, with_config

from infrastructure.schemas import NonEmptyString


@with_config(strict=True)
class RepositoryAvatar(TypedDict, total=False):
    avatar_url: str | None


@with_config(strict=True)
class RepositoryParent(TypedDict, total=False):
    full_name: str | None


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


GITEA_REPOSITORY = TypeAdapter(GiteaRepository)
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
