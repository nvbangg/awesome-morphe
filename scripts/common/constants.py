from pathlib import Path

GIT_HOSTS: dict[str, dict[str, str]] = {
    "github": {"host": "github.com", "api": "github"},
    "gitlab": {"host": "gitlab.com", "api": "gitlab"},
    "codeberg": {"host": "codeberg.org", "api": "gitea"},
    "gitea": {"host": "gitea.com", "api": "gitea"},
    "gitdab": {"host": "gitdab.com", "api": "gitea"},
}
SOURCES_BY_HOST = {config["host"]: source for source, config in GIT_HOSTS.items()}
MORPHE_SOURCES = frozenset({"github", "gitlab", "codeberg"})

ROOT_DIR = Path(__file__).resolve().parents[2]
README_PATH = ROOT_DIR / "README.md"

DATA_DIR = ROOT_DIR / "data"
CUSTOM_JSON_PATH = DATA_DIR / "custom.json"
PROJECTS_JSON_PATH = DATA_DIR / "projects.json"
REPOS_JSON_PATH = DATA_DIR / "repos.json"
SOURCES_JSON_PATH = DATA_DIR / "sources.json"
STATE_PATH = DATA_DIR / "state.json"
BUNDLES_JSON_PATH = DATA_DIR / "bundles.json"
APPS_JSON_PATH = DATA_DIR / "apps.json"
WHATS_NEW_JSON_PATH = DATA_DIR / "whats-new.json"

SCRIPTS_DIR = ROOT_DIR / "scripts"
MPP_DIR = SCRIPTS_DIR / "temp" / "mpp"
PATCHES_DIR = SCRIPTS_DIR / "temp" / "patches"
WHATS_NEW_PATH = SCRIPTS_DIR / "temp" / "whats-new.html"

TARGET_USERS = ("MorpheApp", "rushiranpise")
DEFAULT_BRANCHES = ("main", "dev")
MILLISECONDS_PER_SECOND = 1000
PACKAGE_UNIVERSAL = "__universal__"
PACKAGE_EXAMPLE = "com.example.app"

CONCURRENCY = 24
MAX_IMAGE_BYTES = 32 * 1024 * 1024
HASH_REQUEST_HEADERS = {"Accept-Encoding": "identity"}
PROJECT_USER_AGENT = "AwesomeMorphe/1.0 (+https://github.com/nvbangg/awesome-morphe)"

UNAVAILABLE_HTTP_CODES = (404, 451)
DEAD_LINK_HTTP_CODES = (404, 410)
