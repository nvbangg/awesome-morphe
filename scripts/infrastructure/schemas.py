from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import Field, OnErrorOmit, TypeAdapter, with_config

from domain.models import (
    BranchState,
    OfficialBundleMetadata,
    PatchOption,
    RepositoryMap,
    RepositorySource,
    RepositoryState,
    SourceConfig,
    SourceMap,
    UpdateState,
)

NonEmptyString = Annotated[str, Field(min_length=1)]
RepositoryId = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*:[1-9]\d*$")]


@with_config(strict=True, extra="allow")
class BundleManifest(TypedDict):
    download_url: NonEmptyString
    created_at: NotRequired[int | float | str | None]
    public_key: NotRequired[str | None]


@with_config(strict=True, extra="allow")
class PatchOptionSchema(PatchOption):
    pass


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
    options: NotRequired[list[PatchOptionSchema] | None]
    compatiblePackages: NotRequired[dict[str, list[str | PatchVersion] | None] | list[PatchCompatibility] | None]


@with_config(strict=True)
class PatchList(TypedDict):
    patches: list[OnErrorOmit[Patch]]


@with_config(strict=True, extra="allow")
class OfficialBundleSchema(OfficialBundleMetadata):
    source: NonEmptyString
    repo: NonEmptyString


@with_config(strict=True, extra="allow")
class SourceConfigSchema(SourceConfig):
    pass


@with_config(strict=True)
class ProjectLists(TypedDict):
    new: dict[RepositoryId, NonEmptyString]
    excluded: dict[RepositoryId, NonEmptyString]


@with_config(strict=True, extra="forbid")
class UpdateStateSchema(UpdateState):
    pass


@with_config(strict=True)
class OfficialCatalog(TypedDict):
    bundles: list[OnErrorOmit[OfficialBundleSchema]]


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
class BranchStateSchema(BranchState):
    hash: NonEmptyString
    updatedAt: Annotated[int, Field(ge=0)]


@with_config(strict=True, extra="forbid")
class RepositoryStateSchema(RepositoryState, total=False):
    branches: dict[str, BranchStateSchema | None]


@with_config(strict=True)
class RepositorySourceSchema(RepositorySource, total=False):
    id: RepositoryId | None


BUNDLE_MANIFEST = TypeAdapter(BundleManifest)
PATCH_LIST = TypeAdapter(PatchList)
SOURCES: TypeAdapter[dict[str, SourceConfig]] = TypeAdapter(dict[str, SourceConfigSchema])
PROJECTS = TypeAdapter(ProjectLists)
OFFICIAL_CATALOG = TypeAdapter(OfficialCatalog)
JMAN_SOURCES = TypeAdapter(dict[str, JmanSource])
GITHUB_SEARCH_RESULT = TypeAdapter(GitHubSearchResult)
GITLAB_SEARCH_PROJECTS = TypeAdapter(list[GitLabSearchProject])
CODEBERG_SEARCH_RESULT = TypeAdapter(CodebergSearchResult)
SOURCE_MAP: TypeAdapter[SourceMap] = TypeAdapter(
    dict[Annotated[str, Field(pattern=r"^[^A-Z]+$")], RepositorySourceSchema]
)
REPOSITORY_MAP: TypeAdapter[RepositoryMap] = TypeAdapter(dict[RepositoryId, RepositoryStateSchema])
UPDATE_STATE: TypeAdapter[UpdateState] = TypeAdapter(UpdateStateSchema)
