from pathlib import Path

REPOSITORY_HOSTS = {"github": "github.com", "gitlab": "gitlab.com", "codeberg": "codeberg.org"}

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
SCRIPTS_DIR = ROOT_DIR / "scripts"
PUBLIC_DIR = ROOT_DIR / "web" / "public"

GIT_HOSTS_PATH = DATA_DIR / "git-hosts.json"
CUSTOM_JSON_PATH = DATA_DIR / "custom.json"
DISCOVERY_JSON_PATH = DATA_DIR / "discovery.json"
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
