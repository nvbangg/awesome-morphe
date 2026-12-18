## [nvbangg/awesome-morphe](https://github.com/nvbangg/awesome-morphe)

<div align="center">

[![Next.js](https://img.shields.io/badge/Next.js-000000?logo=nextdotjs&logoColor=white)](https://github.com/vercel/next.js)
[![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)](https://github.com/react/react)
[![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)](https://github.com/microsoft/TypeScript)
[![Node.js](https://img.shields.io/badge/Node.js-339933?logo=nodedotjs&logoColor=white)](https://github.com/nodejs/node)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?logo=tailwindcss&logoColor=white)](https://github.com/tailwindlabs/tailwindcss)
[![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)](https://github.com/python/cpython)
[![Java](https://img.shields.io/badge/Java-ED8B00?logo=openjdk&logoColor=white)](https://github.com/openjdk/jdk)
[![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white)](https://github.com/JetBrains/kotlin)

[![pnpm](https://img.shields.io/badge/pnpm-F69220?logo=pnpm&logoColor=white)](https://github.com/pnpm/pnpm)
[![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=black)](https://github.com/astral-sh/uv)
[![Gradle](https://img.shields.io/badge/Gradle-02303A?logo=gradle&logoColor=white)](https://github.com/gradle/gradle)
[![Biome](https://img.shields.io/badge/Biome-60A5FA?logo=biome&logoColor=white)](https://github.com/biomejs/biome)
[![Ruff](https://img.shields.io/badge/Ruff-D7FF64?logo=ruff&logoColor=black)](https://github.com/astral-sh/ruff)
[![ty](https://img.shields.io/badge/ty-46EBE1?logo=ty&logoColor=black)](https://github.com/astral-sh/ty)
[![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?logo=githubactions&logoColor=white)](https://github.com/nvbangg/awesome-morphe/actions)
[![Cloudflare](https://img.shields.io/badge/Cloudflare-F38020?logo=cloudflare&logoColor=white)](https://www.cloudflare.com/)

</div>

### 🔗 Jump to:

- [📂 Project Structure](#project-structure)
- [💻 Local Development](#local-development)
  - [🌐 Website](#website)
  - [🐍 Scripts](#local-scripts)
- [🤖 Automation Workflows](#automation-workflows)
- [🛠️ Script Logic](#script-logic)
- [🌐 Website Logic](#website-logic)

> [!NOTE]
> This document describes the project structure, automation workflows, and data-processing logic behind the [Awesome Morphe Website](https://awesome-morphe.pages.dev/).

## <a id="project-structure"></a> 📂 Project Structure

```text
awesome-morphe/
├── .github/   # Automation workflows
├── data/      # Raw fetched data, source configuration & sync state
├── scripts/   # Automated data-processing scripts
├── web/       # Website source code
│   ├── public/
│   │   ├── bundles.json    # Metadata of all active bundles, patches & apps
│   │   └── whats-new.json  # Rolling changelog
│   └── ...
├── CONTRIBUTING.md
├── LICENSE
└── README.md
```

## <a id="local-development"></a> 💻 Local Development

### <a id="website"></a> 🌐 Website

Run the following commands from [`web/`](./web/) (`cd web` from the repository root).

#### Environment Setup

Install [Node.js](https://nodejs.org/en/download) (>= 24) then run:

```sh
npm install -g pnpm
pnpm install --frozen-lockfile
pnpm exec playwright install chromium
```

#### Running

Run the development server:

```sh
pnpm dev
```

#### Checks

Check formatting, lint, types, and run unit and desktop/mobile browser tests:

```sh
pnpm check
pnpm test
pnpm test:e2e
```

### <a id="local-scripts"></a> 🐍 Scripts

Run the following commands from [`scripts/`](./scripts/) (`cd scripts` from the repository root).

#### Environment Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) then run:

```sh
uv sync --locked
cp .env.example .env
```

Configure `.env` as described in [`.env.example`](./scripts/.env.example).

Install [JDK 21](https://www.oracle.com/java/technologies/downloads/#java21) to parse bundles when `patches-list.json` is unavailable, contains invalid JSON, or lacks a matching version. Set `JAVA_HOME` in `.env` to its installation directory if needed.

Bundle parsing also requires `GITHUB_ACTOR` and a `GITHUB_TOKEN` with `read:packages` for GitHub Packages access.

For GitHub Actions, add the corresponding values to repository secrets as needed.

`GH_SEARCH_TOKEN` optionally uses a separate read-only PAT for GitHub search. Other API requests and workflow operations keep using `GITHUB_TOKEN`. If unset, search also uses `GITHUB_TOKEN`.

#### Running

[`main.py`](./scripts/main.py) is the single CLI entry point for sync and individual tasks. Full sync automatically selects daily until a daily data sync succeeds for the current UTC day, then normal. Use `--normal` or `--daily` to override this selection. It automatically loads `scripts/.env`, overriding inherited environment variables for the script and its child processes.

| Command                                 | Purpose                                            |
| --------------------------------------- | -------------------------------------------------- |
| `uv run main.py`                        | Select normal or daily sync automatically          |
| `uv run main.py --normal`               | Run normal sync                                    |
| `uv run main.py --daily`                | Run daily sync                                     |
| `uv run main.py audit-readme`           | Audit README repositories and links                |
| `uv run main.py find-projects`          | Find new projects                                  |
| `uv run main.py discover-sources`       | Discover bundle sources                            |
| `uv run main.py fetch-repos`            | Fetch repository metadata and patch data           |
| `uv run main.py update-bundles`         | Update catalog and app metadata                    |
| `uv run main.py update-bundles --daily` | Update with daily refresh and changelog generation |
| `uv run main.py send-telegram`          | Send Telegram notification                         |

Use `uv run main.py --help` or `uv run main.py COMMAND --help` for available arguments.

#### Checks

Check formatting, lint, types, and run tests:

```sh
uv run ruff check --fix .
uv run ruff format .
uv run ty check
uv run pytest
```

## <a id="automation-workflows"></a> 🤖 Automation Workflows

### [Sync Workflow](../../actions/workflows/ci.yml) (CI)

[`ci.yml`](./.github/workflows/ci.yml) (triggered by a Cloudflare Worker every 4 hours) runs [`main.py`](./scripts/main.py), which selects the mode and coordinates data processing.

```mermaid
flowchart TD
    Mode["ci.yml: Select mode"] --> Discover["Discover bundle sources"]
    Discover --> Fetch["Fetch repository metadata & patch data"]
    Fetch --> Update["Update catalog & app metadata"]
    Update --> Daily1{"Daily?"}
    Daily1 -->|Yes| DailyTasks["Generate What's New, audit README & find projects"]
    DailyTasks --> Commit["Commit and push"]
    Daily1 -->|No| Commit
    Commit --> Daily2{"Daily?"}
    Daily2 -->|Yes| Notify["Send Telegram notification & clean old workflow runs"]
    Notify --> Done(["Complete"])
    Daily2 -->|No| Done
```

### [Add Bundle Workflow](../../actions/workflows/add-bundle.yml)

[`add-bundle.yml`](./.github/workflows/add-bundle.yml) runs [`add_bundle.py`](./scripts/add_bundle.py) directly with system `python3` when an `add-bundle` issue is opened or edited, appending valid new repository URLs to [`data/custom.json`](./data/custom.json) and reporting existing, disabled, or invalid submissions.

## <a id="script-logic"></a> 🛠️ Script Logic

<div align="center">

[![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)](https://github.com/python/cpython)
[![Java](https://img.shields.io/badge/Java-ED8B00?logo=openjdk&logoColor=white)](https://github.com/openjdk/jdk)
[![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white)](https://github.com/JetBrains/kotlin)

[![httpx2](https://img.shields.io/badge/httpx2-3776AB?logo=python&logoColor=white)](https://github.com/pydantic/httpx2)
[![Pydantic](https://img.shields.io/badge/Pydantic-E92063?logo=pydantic&logoColor=white)](https://github.com/pydantic/pydantic)
[![google-play-scraper](https://img.shields.io/badge/google--play--scraper-3776AB?logo=python&logoColor=white)](https://github.com/JoMingyu/google-play-scraper)
[![python-dotenv](https://img.shields.io/badge/python--dotenv-3776AB?logo=python&logoColor=white)](https://github.com/theskumar/python-dotenv)
[![Morphe Patcher](https://img.shields.io/badge/Morphe_Patcher-3DDC84?logo=android&logoColor=black)](https://github.com/MorpheApp/morphe-patcher)

[![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=black)](https://github.com/astral-sh/uv)
[![Gradle](https://img.shields.io/badge/Gradle-02303A?logo=gradle&logoColor=white)](https://github.com/gradle/gradle)
[![Ruff](https://img.shields.io/badge/Ruff-D7FF64?logo=ruff&logoColor=black)](https://github.com/astral-sh/ruff)
[![ty](https://img.shields.io/badge/ty-46EBE1?logo=ty&logoColor=black)](https://github.com/astral-sh/ty)
[![pytest](https://img.shields.io/badge/pytest-0A9EDC?logo=pytest&logoColor=white)](https://github.com/pytest-dev/pytest)
[![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?logo=githubactions&logoColor=white)](https://github.com/nvbangg/awesome-morphe/actions)
[![Cloudflare Workers](https://img.shields.io/badge/Cloudflare_Workers-F38020?logo=cloudflareworkers&logoColor=white)](https://developers.cloudflare.com/workers/)

</div>

Core automation scripts are written in Python under [`scripts/`](./scripts/), with a Java/Kotlin parser for `.mpp` files.

```text
scripts/
├── main.py                 # Run sync tasks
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
│   └── parser.py           # Run the Kotlin .mpp parser fallback
├── updater/                # Catalog, app metadata and changelog processing
│   ├── catalog.py          # Rank bundles and build catalog and app store
│   ├── gplay_scrape.py     # Sync Google Play and official app metadata
│   ├── local_data.py       # Parse and select local bundle data
│   └── whats_new.py        # Generate What's New content
├── bundle-parser/          # Java/Kotlin .mpp parser
├── tests/                  # Python tests
├── .env.example            # Environment configuration template
└── ...                     # Other configuration files
```

### Discover bundle sources ([discover_sources.py](./scripts/discover_sources.py))

Finds repository URLs through the providers below and adds new URLs to [`data/sources.json`](./data/sources.json). Missing search results do not remove sources.

#### Discovered Sources

- [Morphe Community Patches](https://morphe-patches.software)
- [Jman's Patch Bundle Registry](https://github.com/Jman-Github/Patch-Bundle-Registry)
- Searches on [GitHub](https://github.com/search?q=path%3A%2F%5Epatches-bundle%5C.json%24%2F&type=code), [GitLab](https://gitlab.com/explore/projects?name=morphe) and [Codeberg](https://codeberg.org/explore/repos?q=morphe).

#### Custom Configuration

Add sources to [`data/custom.json`](./data/custom.json), or set `disabled: true` to disable a repository or owner.

Fetch and Update merge this configuration with [`data/sources.json`](./data/sources.json) in memory independently of Discover, without writing `disabled` or `revancedStars` back to `data/sources.json`. Removing a rule from `data/custom.json` takes effect immediately without touching the source map, while manual `disabled: true` entries in `data/sources.json` remain disabled on their own.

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

### Fetch repository metadata and patch data ([fetch_repos.py](./scripts/fetch_repos.py))

```mermaid
flowchart TD
    Sources["data/sources.json"] --> Meta["Fetch repo metadata by URL (new & missing-repo immediately; id:null & cached rotate by group)"]
    Meta --> Filter["Exclude disabled IDs & save active repos to data/repos.json"]
    Filter --> Manifest["Check main, dev & defaultBranch manifests (inactive repos rotate by group)"]
    Manifest --> Source{"Download repo matches source or repo ID?"}
    Source -->|No| Reject["Exclude branch & add download repo URL to sources.json"]
    Source -->|Yes| Changed{"Manifest changed?"}
    Changed -->|Yes| Download["Download .mpp, verify Ed25519 signature & read name"]
    Download --> PatchList["Fetch patches-list.json"]
    PatchList --> Valid{"Valid JSON & version matches?"}
    Valid -->|No| Parser["Generate patch list with Kotlin parser"]
    Valid -->|Yes| Media
    Parser --> Media
    Changed -->|No| Verify["Verify .mpp availability (by group)"]
    Verify --> Media["Refresh bundle images & GitHub funding links"]
    Media --> Save["Save data/repos.json, data/sources.json & data/state.json"]
```

- [`data/sources.json`](./data/sources.json) maps lowercase repository URLs to `id` (`null` after 404/451 or broken alias redirects, rotated by group to recover if recreated), optional `disabled`, and optional `note`.
- [`data/repos.json`](./data/repos.json) stores active, non-disabled repositories keyed by repository ID (`repo`, metadata, `etag`, `image`, `accentColor`, `donate`, and per-branch `branches`).
- Bundle downloads skip disabled URLs, disabled owners, and known disabled repository IDs; disabled repositories are removed from `data/repos.json`.
- A branch in `branches` stores its manifest hash, bundle name, update timestamp, and version. An unnamed bundle uses an empty name. A verified signing key is stored when available. `null` marks an unavailable branch.
- Only `.mpp` downloads are accepted; recognizable download repositories must match the source repository or resolve to the same repository ID in `data/sources.json` (external hosts and numeric GitLab URLs remain allowed). New cross-repository download URLs are recorded in `data/sources.json` for the next sync.
- Temporary request errors keep saved data, while unavailable branches, invalid signatures, invalid patch lists, and parser failures exclude that branch.
- Newly downloaded or parsed patch lists are saved temporarily under `scripts/temp/patches/`; unchanged branches are only refetched when their selected branch is missing from `web/public/bundles.json`.

### Update catalog and app metadata ([update_bundles.py](./scripts/update_bundles.py))

```mermaid
flowchart TD
    Local["Read bundles.json, temp patch lists & repo metadata"] --> Select["Pick highest SemVer branch (main, dev, or defaultBranch)"]
    Select --> Daily{"--daily?"}
    Daily -->|Yes| RefreshAll["Refresh all Google Play apps, bundle colors & missing app colors"]
    Daily -->|No| RefreshNeeded["Fetch missing Google Play apps & new/changed colors"]
    RefreshAll --> Official["Apply official overrides & write web/public/bundles.json"]
    RefreshNeeded --> Official
    Official --> Changelog{"--daily?"}
    Changelog -->|Yes| News["Generate What's New & update history"]
    News --> State["Save data/state.json"]
    Changelog -->|No| State
```

- Only `main` is stable; `dev`, `defaultBranch`, and non-`main` patches are marked prerelease (apps are prerelease only if all their patches are).
- The selected branch supplies the bundle name, version, update timestamp, and signing key alongside its patch list.
- History and exported bundle data key by repository ID to preserve data across renames.

### Audit README repositories and links ([audit_readme.py](./scripts/audit_readme.py))

Runs during daily sync (or standalone) to audit [`README.md`](./README.md) and refresh its public repository and link lists in [`data/projects.json`](./data/projects.json). Hidden links that are reachable appear separately in the summary.

### Find new projects ([find_projects.py](./scripts/find_projects.py))

Runs during daily sync (or standalone) to search recent standalone Morphe projects on GitHub with a README, skipping known README, excluded, and bundle repositories. A successful run replaces `newRepos` in [`data/projects.json`](./data/projects.json). An incomplete search or a temporary error preserves the saved list.

### Send Telegram notification ([send_telegram.py](./scripts/send_telegram.py))

Sends Markdown using `TG_TOKEN` and `TG_CHAT`. Skips missing or empty files.

- **Default:** Sends `scripts/temp/whats-new.md`, titled `🔔 What's New (Month Day)`.
- **`"Custom Title"`:** Sets the title.
- **`"Custom Title" "path/to/file.md"`:** Sets the title and input file.

## <a id="website-logic"></a> 🌐 Website Logic

<div align="center">

[![Node.js](https://img.shields.io/badge/Node.js-339933?logo=nodedotjs&logoColor=white)](https://github.com/nodejs/node)
[![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)](https://github.com/microsoft/TypeScript)
[![Next.js](https://img.shields.io/badge/Next.js-000000?logo=nextdotjs&logoColor=white)](https://github.com/vercel/next.js)
[![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)](https://github.com/react/react)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?logo=tailwindcss&logoColor=black)](https://github.com/tailwindlabs/tailwindcss)

[![Base UI](https://img.shields.io/badge/Base_UI-EDEDED?logo=baseui&logoColor=black)](https://github.com/mui/base-ui)
[![TanStack Query](https://img.shields.io/badge/TanStack_Query-FF4154?logo=reactquery&logoColor=white)](https://github.com/TanStack/query)
[![nuqs](https://img.shields.io/badge/nuqs-20232A?logo=react&logoColor=61DAFB)](https://github.com/47ng/nuqs)
[![Zod](https://img.shields.io/badge/Zod-408AFF?logo=zod&logoColor=white)](https://github.com/colinhacks/zod)
[![Lucide](https://img.shields.io/badge/Lucide-F56565?logo=lucide&logoColor=white)](https://github.com/lucide-icons/lucide)
[![next-themes](https://img.shields.io/badge/next--themes-000000?logo=nextdotjs&logoColor=white)](https://github.com/pacocoursey/next-themes)

[![pnpm](https://img.shields.io/badge/pnpm-F69220?logo=pnpm&logoColor=black)](https://github.com/pnpm/pnpm)
[![PostCSS](https://img.shields.io/badge/PostCSS-DD3A0A?logo=postcss&logoColor=white)](https://github.com/postcss/postcss)
[![React Compiler](https://img.shields.io/badge/React_Compiler-20232A?logo=react&logoColor=61DAFB)](https://github.com/react/react/tree/main/compiler)
[![Biome](https://img.shields.io/badge/Biome-60A5FA?logo=biome&logoColor=black)](https://github.com/biomejs/biome)
[![Knip](https://img.shields.io/badge/Knip-F56E0F?logo=knip&logoColor=white)](https://github.com/webpro-nl/knip)
[![Vitest](https://img.shields.io/badge/Vitest-00FF74?logo=vitest&logoColor=black)](https://github.com/vitest-dev/vitest)
[![Playwright](https://img.shields.io/badge/Playwright-F7DF1E?logo=javascript&logoColor=black)](https://github.com/microsoft/playwright)
[![axe-core](https://img.shields.io/badge/axe--core-F7DF1E?logo=javascript&logoColor=black)](https://github.com/dequelabs/axe-core-npm)
[![serve](https://img.shields.io/badge/serve-339933?logo=nodedotjs&logoColor=white)](https://github.com/vercel/serve)
[![Cloudflare Pages](https://img.shields.io/badge/Cloudflare_Pages-F38020?logo=cloudflarepages&logoColor=white)](https://pages.cloudflare.com/)

</div>

The website is built with Next.js and React in TypeScript under [`web/`](./web/) and exported as a static site.

```text
web/
├── src/                   # Website source code
│   ├── app/               # Routes, layout and providers
│   │   ├── apps/          # App catalog route
│   │   ├── bundles/       # Bundle catalog route
│   │   ├── whats-new/     # What's New route
│   │   ├── layout.tsx     # Root layout and site metadata
│   │   ├── page.tsx       # Home page with app catalog
│   │   └── providers.tsx  # Query, theme and URL state providers
│   ├── components/        # Shared UI and layout components
│   │   ├── common/        # Shared UI components
│   │   └── layout/        # Header, footer and theme controls
│   ├── features/          # Feature-specific views and data handling
│   │   ├── catalog/       # Data model, search and detail views
│   │   ├── test-bundle/   # Remote patch-list previews
│   │   └── whats-new/     # Changelog loading and views
│   ├── hooks/             # Shared React hooks
│   ├── lib/               # HTTP, string and formatting helpers
│   ├── constants/         # Shared application constants
│   └── index.css          # Global styles and color tokens
├── public/                # Static assets and generated data
│   ├── assets/            # Site icons and images
│   ├── bundles.json       # Generated app and bundle catalog
│   └── whats-new.json     # Generated What's New content
├── tests/                 # Unit tests and fixtures
├── e2e/                   # Browser and accessibility tests
└── ...                    # Other configuration files
```

Loads the catalog from [`web/public/bundles.json`](./web/public/bundles.json) and What's New from [`web/public/whats-new.json`](./web/public/whats-new.json).

### Sorting

#### Apps

- **Default:** Most Google Play installs, then most patches, then name. Universal patches stay last.
- Other sorts: newest, updated, patch count, or name. Ties use the default order. Recently updated uses the latest patch change recorded for each app.

#### Bundles

- **Default:** Uses the [Morphe Hot ranking](https://morphe-patches.software/), with `MorpheApp/morphe-patches` first. Remaining bundles updated within 30 days are sorted by stars then update time; older bundles follow, sorted by update time then stars. This order is stored as `hotRank`.
- Other sorts: newest, updated, stars, app count, patch count, or name. Ties use the default order.

#### Patches

Patches first seen within seven days are sorted newest first, followed by older patches in their original order.

### Search and Filters

All search words must match. Matching ignores case, accents, and punctuation.

- **Apps:** Name, package name, and description.
- **Bundles:** Name, source, and repository.
- **Details:** App/bundle names, package/repository names, patch text, and options.

Apps filter by Google Play category or "Not on Google Play"; bundles by official/unofficial status.

### Status Labels

- **New:** First seen within seven days.
- **Pre-release:** Uses prerelease bundle or patch data; applies to an app only when all its patches are prerelease.
- **Unofficial:** Not in the official bundle list.
- **Archived:** Repository is archived.
- **off:** Patch is disabled by default.

### URL Navigation

Pages: `/` (or `/apps`), `/bundles`, and `/whats-new`. Query parameters control sorting and filters (`?sort=stars&category=official`) and open details:

- `?app=package.name` opens an app.
- `?github=owner/repo` or `?gitlab=owner/repo` opens a bundle.
- `?patch=patch-name` searches patches in the open detail view.

### Test Bundle

Previews `patches-list.json` from `main` and `dev` on GitHub, GitLab or Codeberg. Does not parse `.mpp` files or add bundles to the catalog.
