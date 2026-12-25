# 🐍 Scripts

<div align="center">

[![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)](https://github.com/python/cpython)
[![httpx2](https://img.shields.io/badge/httpx2-3776AB?logo=python&logoColor=white)](https://github.com/pydantic/httpx2)
[![Pydantic](https://img.shields.io/badge/Pydantic-E92063?logo=pydantic&logoColor=white)](https://github.com/pydantic/pydantic)
[![google-play-scraper](https://img.shields.io/badge/google--play--scraper-3776AB?logo=python&logoColor=white)](https://github.com/JoMingyu/google-play-scraper)
[![python-dotenv](https://img.shields.io/badge/python--dotenv-3776AB?logo=python&logoColor=white)](https://github.com/theskumar/python-dotenv)

[![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=black)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/badge/Ruff-D7FF64?logo=ruff&logoColor=black)](https://github.com/astral-sh/ruff)
[![ty](https://img.shields.io/badge/ty-46EBE1?logo=ty&logoColor=black)](https://github.com/astral-sh/ty)
[![pytest](https://img.shields.io/badge/pytest-0A9EDC?logo=pytest&logoColor=white)](https://github.com/pytest-dev/pytest)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)

</div>

Python automation scripts for discovering Morphe patch sources, fetching repository metadata and patch lists, updating the catalog, auditing `README.md`, finding new projects, and sending Telegram notifications.

Run the commands below from `scripts/` (`cd scripts` from the repository root). For the repository overview and CI workflows, see [`CONTRIBUTING.md`](../CONTRIBUTING.md).

### 🔗 Jump to:

- [⚙️ Environment Setup](#environment-setup)
- [▶️ Running](#running)
- [✅ Checks](#checks)
- [📂 Structure](#structure)
- [🛠️ Pipeline Logic](#pipeline-logic)

## <a id="environment-setup"></a> ⚙️ Environment Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) then run:

```sh
uv sync --locked
cp .env.example .env
```

Configure `.env` as described in [`.env.example`](./.env.example). On GitHub Actions, add the corresponding repository secrets; `GH_SEARCH_TOKEN` optionally provides a separate read-only PAT for GitHub search (otherwise `GITHUB_TOKEN` is used).

Install [Docker](https://docs.docker.com/get-docker/) for `.mpp` fallback parsing when `patches-list.json` is missing, invalid, or has a version mismatch. [`fetcher/parser.py`](./fetcher/parser.py) pulls [`ghcr.io/nvbangg/morphe-bundle-parser:latest`](https://github.com/nvbangg/awesome-morphe/pkgs/container/morphe-bundle-parser) (falling back to the cached local image if pulling fails) and runs each `.mpp` inside an isolated, network-disabled read-only container. See [`bundle-parser/README.md`](../bundle-parser/README.md) for parser details.

## <a id="running"></a> ▶️ Running

[`main.py`](./main.py) is the single CLI entry point for sync and individual tasks. Full sync automatically selects daily until a daily data sync succeeds for the current UTC day, then normal. Use `--normal` or `--daily` to override this selection. It automatically loads `scripts/.env`, overriding inherited environment variables for the script and its child processes.

| Command                                 | Purpose                                            |
| --------------------------------------- | -------------------------------------------------- |
| `uv run main.py`                        | Select normal or daily sync automatically          |
| `uv run main.py --normal`               | Run normal sync                                    |
| `uv run main.py --daily`                | Run daily sync                                     |
| `uv run main.py audit-readme`           | Audit README repositories and links                |
| `uv run main.py find-projects`          | Find new projects                                  |
| `uv run main.py discover-sources`       | Discover bundle sources                            |
| `uv run main.py fetch-repos`            | Fetch repository metadata and patch data           |
| `uv run main.py fetch-repos --daily`    | Fetch repositories and verify unchanged bundle URLs |
| `uv run main.py update-bundles`         | Update catalog and app metadata                    |
| `uv run main.py update-bundles --daily` | Update with daily refresh and changelog generation |
| `uv run main.py send-telegram`          | Send Telegram notification                         |

Use `uv run main.py --help` or `uv run main.py COMMAND --help` for available arguments.

## <a id="checks"></a> ✅ Checks

Check formatting, lint, types, and run tests:

```sh
uv run ruff check --fix .
uv run ruff format .
uv run ty check
uv run pytest
```

## <a id="structure"></a> 📂 Structure

```text
scripts/
├── main.py                 # Single CLI entry point for sync and tasks
├── add_bundle.py           # Issue handler for adding custom bundle URLs
├── discover_sources.py     # Discover bundle sources
├── fetch_repos.py          # Fetch repository metadata and patch data
├── update_bundles.py       # Update catalog and app metadata
├── audit_readme.py         # Audit README repositories and links
├── find_projects.py        # Find new projects
├── send_telegram.py        # Send Telegram notification
├── common/                 # Shared utilities and data schemas
├── discovery/              # Bundle source providers
│   ├── github.py           # Search GitHub bundle manifests
│   ├── gitlab.py           # Search GitLab repositories
│   ├── codeberg.py         # Search Codeberg repositories
│   ├── jman.py             # Fetch Jman sources
│   └── official.py         # Fetch official Morphe sources
├── fetcher/                # Repo metadata, branch fetch, .mpp verification and parser helpers
│   ├── repo.py             # Fetch repository metadata, images and GitHub funding links
│   ├── branch.py           # Fetch and validate branch manifests and patch lists
│   ├── mpp.py              # Download, verify Ed25519 signatures and inspect .mpp files
│   └── parser.py           # Run the containerized .mpp parser fallback
├── updater/                # Catalog, app metadata and changelog processing
│   ├── catalog.py          # Rank bundles and build catalog and app store
│   ├── gplay_scrape.py     # Sync Google Play and official app metadata
│   ├── local_data.py       # Parse and select local bundle data
│   └── whats_new.py        # Generate What's New content
├── tests/                  # Python tests
├── .env.example            # Environment configuration template
└── README.md
```

## <a id="pipeline-logic"></a> 🛠️ Pipeline Logic

### Discover bundle sources ([`discover_sources.py`](./discover_sources.py))

Finds repository URLs through the providers below and adds new URLs to [`data/sources.json`](../data/sources.json). Missing search results do not remove sources.

#### Discovered Sources

- [Morphe Community Patches](https://morphe-patches.software)
- [Jman's Patch Bundle Registry](https://github.com/Jman-Github/Patch-Bundle-Registry)
- Searches on [GitHub](https://github.com/search?q=path%3A%2F%5Epatches-bundle%5C.json%24%2F&type=code), [GitLab](https://gitlab.com/explore/projects?name=morphe) and [Codeberg](https://codeberg.org/explore/repos?q=morphe).

#### Custom Configuration

Add sources to [`data/custom.json`](../data/custom.json), or set `disabled: true` to disable a repository or owner.

Fetch and Update merge this configuration with [`data/sources.json`](../data/sources.json) in memory independently of Discover, without writing `disabled` or `revancedStars` back to `data/sources.json`. Removing a rule from `data/custom.json` takes effect immediately without touching the source map, while manual `disabled: true` entries in `data/sources.json` remain disabled on their own.

```json
{
	"https://github.com/owner/repo-to-add": {},
	"https://gitlab.com/owner/repo-to-exclude": {
		"disabled": true
	},
	"https://gitlab.com/disabled-owner": {
		"disabled": true
	}
}
```

### Fetch repository metadata and patch data ([`fetch_repos.py`](./fetch_repos.py))

```mermaid
flowchart TD
    Sources["data/sources.json"] --> Meta["Fetch every enabled repo: GitHub/GitLab GraphQL; other hosts REST"]
    Meta --> Manifest["Read main & dev branch manifests and PNG fingerprint"]
    Manifest --> Result{"Fetch result?"}
    Result -->|Temporary error| Keep["Keep cached data"]
    Result -->|Unavailable or invalid manifest| Exclude["Exclude affected branch"]
    Result -->|Success| Source{"Download repo matches source or repo ID?"}
    Source -->|No| Reject["Exclude branch & add download repo URL to sources.json"]
    Source -->|Yes| Changed{"Manifest changed?"}
    Changed -->|Yes| Download["Download .mpp, verify Ed25519 signature & read name"]
    Download --> PatchList["Fetch patches-list.json"]
    PatchList --> Valid{"Valid JSON & version matches?"}
    Valid -->|No| Parser["Generate patch list with sandboxed Docker Kotlin parser"]
    Valid -->|Yes| Media
    Parser --> Media
    Changed -->|No| Needed{"Selected branch needs patch data?"}
    Needed -->|Yes| Download
    Needed -->|No| Verify["Daily: verify unchanged .mpp URL"]
    Verify --> Media["Refresh PNG & avatar accent colors when changed or missing"]
    Media --> Save["Save data/repos.json & data/sources.json"]
    Keep --> Save
    Exclude --> Save
    Reject --> Save
```

### Update catalog and app metadata ([`update_bundles.py`](./update_bundles.py))

```mermaid
flowchart TD
    Local["Read data/repos.json, bundles.json, apps.json & temporary patch lists"] --> Select["Pick highest SemVer branch: main or dev"]
    Select --> Patches["Reuse cached patches or parse updates; restore only a valid cached branch"]
    Patches --> Apps["Refresh active apps only; retain inactive app cache & firstSeen"]
    Apps --> Daily{"Daily?"}
    Daily -->|Yes| All["Refresh Google Play & missing app colors"]
    Daily -->|No| Needed["Fetch missing app metadata & needed colors"]
    All --> Save["Apply official overrides; save data/bundles.json & data/apps.json"]
    Needed --> Save
    Save --> News{"Daily?"}
    News -->|Yes| History["Write data/whats-new.json & Telegram HTML"]
    History --> State["Save data/state.json"]
    News -->|No| State
```

Only `main` is stable. A bundle without a valid `main` is prerelease; otherwise only patches absent from `main` are marked prerelease.

### Audit README repositories and links ([`audit_readme.py`](./audit_readme.py))

Runs during daily sync (or standalone) to audit [`README.md`](../README.md) repositories and links. Hidden links that are reachable appear separately in the summary.

### Find new projects ([`find_projects.py`](./find_projects.py))

Runs during daily sync (or standalone) to search recent standalone Morphe projects on GitHub with a README, skipping known README, excluded, and bundle repositories. A successful run replaces `new` in [`data/projects.json`](../data/projects.json). An incomplete search or a temporary error preserves the saved list.

### Send Telegram notification ([`send_telegram.py`](./send_telegram.py))

Sends HTML using `TG_TOKEN` and `TG_CHAT`. Skips missing or empty files.

- **Default:** Sends `scripts/temp/whats-new.html`, titled `🔔 What's New (Month Day)`.
- **`"Custom Title"`:** Sets the title.
- **`"Custom Title" "path/to/file.html"`:** Sets the title and input file.
