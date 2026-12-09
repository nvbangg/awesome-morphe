from pathlib import Path

GIT_HOSTS: dict[str, dict[str, str]] = {
    "github.com": {"api": "github", "source": "github"},
    "gitlab.com": {"api": "gitlab", "source": "gitlab"},
    "codeberg.org": {"api": "gitea", "source": "codeberg"},
    "gitea.com": {"api": "gitea"},
    "gitdab.com": {"api": "gitea"},
}
REPOSITORY_HOSTS: dict[str, str] = {
    source: host for host, config in GIT_HOSTS.items() if (source := config.get("source"))
}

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
