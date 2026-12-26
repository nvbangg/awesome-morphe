from dataclasses import dataclass
from typing import Any, NotRequired, TypedDict


class PatchOption(TypedDict):
    key: str
    title: NotRequired[str | None]
    description: NotRequired[str | None]


class PatchTarget(TypedDict):
    version: str | None
    isExperimental: NotRequired[bool]


class AppCompatibility(TypedDict):
    packageName: str
    targets: NotRequired[list[PatchTarget]]


class PatchFields(TypedDict):
    name: str
    description: NotRequired[str]
    category: NotRequired[str]
    default: NotRequired[bool]
    isPreRelease: NotRequired[bool]
    options: NotRequired[list[PatchOption]]
    firstSeen: NotRequired[int]


class ProcessedPatch(PatchFields):
    compatiblePackages: NotRequired[list[AppCompatibility]]


class AppMetadata(TypedDict, total=False):
    name: str | None
    iconUrl: str | None
    accentColor: str | None
    description: str | None
    installs: int | None
    category: str | None
    firstSeen: int


AppStore = dict[str, AppMetadata]
PatchHistory = dict[str, dict[str, list[str]]]


class BundleWorkspace(TypedDict):
    source: str
    repo: str
    stars: int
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


class BundleHeader(CatalogBundleMetadata):
    hotRank: int
    firstSeen: int
    appFirstSeen: dict[str, int]
    appUpdates: dict[str, int]


class CatalogBundle(BundleHeader):
    patches: list[ProcessedPatch]


BundleCatalog = dict[str, CatalogBundle]


class OfficialBundleMetadata(TypedDict):
    source: str
    repo: str
    hotRank: NotRequired[Any]
    donate: NotRequired[Any]


class OfficialMetadata(TypedDict):
    bundles: list[OfficialBundleMetadata]
    store: NotRequired[AppStore]


class SourceConfig(TypedDict, total=False):
    disabled: bool
    revancedStars: int


class UpdateState(TypedDict):
    lastDaily: NotRequired[str]
    mainPatches: PatchHistory
    history: PatchHistory


class BranchState(TypedDict):
    hash: str
    name: str
    updatedAt: int
    version: str
    signingKey: NotRequired[str]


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


class RepositorySource(TypedDict, total=False):
    id: str | None
    disabled: bool
    note: str


SourceMap = dict[str, RepositorySource]
RepositoryMap = dict[str, RepositoryState]


@dataclass(frozen=True)
class BranchTarget:
    source: str
    repo: str
    branch: str
    metadata: BranchState
