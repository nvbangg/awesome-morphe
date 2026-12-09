from pathlib import Path

GIT_HOSTS: dict[str, dict[str, str]] = {
    "github": {"host": "github.com", "api": "github"},
    "gitlab": {"host": "gitlab.com", "api": "gitlab"},
    "codeberg": {"host": "codeberg.org", "api": "gitea"},
    "gitea": {"host": "gitea.com", "api": "gitea"},
    "gitdab": {"host": "gitdab.com", "api": "gitea"},
}
MORPHE_SOURCES = frozenset({"github", "gitlab", "codeberg"})

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
SCRIPTS_DIR = ROOT_DIR / "scripts"
PUBLIC_DIR = ROOT_DIR / "web" / "public"

CUSTOM_JSON_PATH = DATA_DIR / "custom.json"
BUNDLES_DIR = DATA_DIR / "bundles"
PATCHES_DIR = DATA_DIR / "patches"
PROJECTS_JSON_PATH = DATA_DIR / "projects.json"
REPOS_JSON_PATH = DATA_DIR / "repos.json"
OFFICIAL_BUNDLES_PATH = DATA_DIR / "official-bundles.json"
STATE_PATH = DATA_DIR / "state.json"

WHATS_NEW_PATH = SCRIPTS_DIR / "temp" / "whats-new.md"

DEFAULT_BRANCHES = ("main", "dev")
PACKAGE_UNIVERSAL = "__universal__"
PACKAGE_EXAMPLE = "com.example.app"

CONCURRENCY = 16
BUNDLE_SEARCH_KEYWORD = "morphe"
BUNDLE_SEARCH_TIMEOUT_SECONDS = 30
PROJECT_USER_AGENT = "AwesomeMorphe/1.0 (+https://github.com/nvbangg/awesome-morphe)"

UNAVAILABLE_HTTP_CODES = (404, 451)
DEAD_LINK_HTTP_CODES = (404, 410)
