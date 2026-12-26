from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Literal, TypedDict

from domain.models import (
    AppMetadata,
    BranchTarget,
    ProcessedPatch,
)
from domain.repositories import build_repo_url

PatchStatus = Literal["missing", "invalid", "ok"]


@dataclass(frozen=True)
class PatchInput:
    status: PatchStatus
    patches: list[ProcessedPatch] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True)
class ProjectCandidate:
    id: str
    name: str
    full_name: str
    stars: int
    description: str
    created_at: str
    pushed_at: str
    url: str
    default_branch: str = "main"


class RepositoryDetails(TypedDict, total=False):
    id: str
    full_name: str
    stars: int
    description: str | None
    avatar_url: str | None
    is_archived: bool
    forked_from: str | None
    donate: str | None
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
    def repo_url(self) -> str:
        url = build_repo_url(self.source, self.repo)
        assert url is not None
        return url.lower()

    def mark_failed(self, message: str | None, unavailable: bool) -> None:
        self.error_message = message
        if unavailable:
            self.new_hash = None
            self.status_changed = True
            self.bundle_name = None


@dataclass(frozen=True)
class ImageFetchTarget:
    repo_id: str
    source: str
    repo: str
    current_hash: str | None
    color_known: bool
    snapshot: FileSnapshot | None


ReadPatches = Callable[[BranchTarget], PatchInput]
AppDetails = tuple[AppMetadata | None, bool, str | None]
FetchApps = Callable[[list[str]], Iterable[AppDetails]]
FetchColors = Callable[[Iterable[str]], dict[str, str | None]]


@dataclass(frozen=True)
class UpdatePorts:
    read_patches: ReadPatches
    fetch_apps: FetchApps
    normalize_icon: Callable[[str], str | None]
    fetch_colors: FetchColors
    now_ms: Callable[[], int]


BranchTask = tuple[str, str, str, str, str | None]
LoadMetadata = Callable[[list[str]], dict[str, RepositoryResult]]
FetchBundleImages = Callable[[list[ImageFetchTarget]], dict[str, tuple[FileSnapshot, str | None]]]
ParseBundles = Callable[[list[BranchFetchResult]], list[str | None]]


@dataclass(frozen=True)
class FetchPorts:
    load_metadata: LoadMetadata
    prepare_downloads: Callable[[], None]
    fetch_images: FetchBundleImages
    fetch_avatar_colors: FetchColors
    has_versioned_avatar: Callable[[str], bool]
    fetch_branches: Callable[
        [list[BranchTask], dict[str, str], dict[str, RepositoryResult], bool, bool], list[BranchFetchResult]
    ]
    verify: Callable[[list[BranchFetchResult]], None]
    save_branches: Callable[[list[BranchFetchResult]], None]
    parse: ParseBundles
