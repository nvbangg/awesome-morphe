## [nvbangg/awesome-morphe](https://github.com/nvbangg/awesome-morphe)

<div align="center">

[![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)](https://github.com/microsoft/TypeScript)
[![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)](https://github.com/react/react)
[![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)](https://github.com/python/cpython)
[![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white)](https://github.com/JetBrains/kotlin)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?logo=githubactions&logoColor=white)](https://github.com/nvbangg/awesome-morphe/actions)
[![Cloudflare](https://img.shields.io/badge/Cloudflare-F38020?logo=cloudflare&logoColor=white)](https://www.cloudflare.com/)

</div>

### 🔗 Jump to:

- [📂 Project Structure](#project-structure)
- [🗄️ Data Files](#data-files)
- [🤖 Automation Workflows](#automation-workflows)

| Component               | Documentation                                          |
| ----------------------- | ------------------------------------------------------ |
| 🌐 Website              | [`web/README.md`](./web/README.md)                     |
| 🐍 Scripts              | [`scripts/README.md`](./scripts/README.md)             |
| 📦 Morphe Bundle Parser | [`bundle-parser/README.md`](./bundle-parser/README.md) |

> [!NOTE]
> This document gives a high-level overview of the repository structure, data files, and automation workflows behind the [Awesome Morphe Website](https://awesome-morphe.pages.dev/). Detailed setup, commands, and logic live in each component's README.

## <a id="project-structure"></a> 📂 Project Structure

```text
awesome-morphe/
├── .github/        # Automation workflows
├── bundle-parser/  # Kotlin .mpp parser
├── data/           # Fetched data, source configuration & sync state
├── scripts/        # Automated data-processing scripts
├── web/            # Website source code
├── CONTRIBUTING.md
├── LICENSE
└── README.md
```

## <a id="data-files"></a> 🗄️ Data Files

[`data/`](./data/) stores internal source configuration, fetched snapshots, and sync state shared between [`scripts/`](./scripts/) and [`web/`](./web/). [`custom.json`](./data/custom.json) holds manual and issue-submitted source rules; the remaining files are maintained by CI.

> [!TIP]
> For external consumers, use the public catalog at [`https://awesome-morphe.pages.dev/bundles.json`](https://awesome-morphe.pages.dev/bundles.json) instead of reading internal `data/` files directly. It combines repository metadata, active apps, resolved links, and patch compatibilities into a single JSON file. Each patch's `compatiblePackagesKey` is a zero-based index into the top-level `compatibilities` array; patches without it are universal.

| File                                      | Description                                                                 |
| ----------------------------------------- | --------------------------------------------------------------------------- |
| [`custom.json`](./data/custom.json)       | Custom source additions, exclusions, and overrides                          |
| [`sources.json`](./data/sources.json)     | Discovered repository URLs, IDs, disabled flags, and notes                  |
| [`repos.json`](./data/repos.json)         | Repository metadata and valid branch state by repository ID                 |
| [`bundles.json`](./data/bundles.json)     | Internal bundle snapshots with per-bundle patches and compatibility tables  |
| [`apps.json`](./data/apps.json)           | Cached Google Play and official app metadata (retains inactive app history) |
| [`whats-new.json`](./data/whats-new.json) | Daily changelog history                                                     |
| [`state.json`](./data/state.json)         | Last daily sync date, patch history, and stable `main` patch tracking state |
| [`projects.json`](./data/projects.json)   | Discovered and excluded standalone Morphe projects for README curation      |

## <a id="automation-workflows"></a> 🤖 Automation Workflows

### [Sync Workflow](../../actions/workflows/ci.yml) (CI)

A [Cloudflare Worker](./.github/ci-worker.js) triggers [`ci.yml`](./.github/workflows/ci.yml) every 4 hours. [`scripts/main.py`](./scripts/main.py) selects the sync mode automatically unless a manual run specifies `normal` or `daily`.

```mermaid
flowchart TD
    Mode["main.py: Select sync mode"] --> Discover["Discover bundle sources"]
    Discover --> Fetch["Fetch repository metadata & patch data"]
    Fetch --> Update["Update catalog & app metadata"]
    Update --> Daily1{"Daily?"}
    Daily1 -->|Yes| DailyTasks["Generate What's New, audit README & find projects"]
    DailyTasks --> Commit["Commit and push data changes, if any"]
    Daily1 -->|No| Commit
    Commit --> Deploy{"Data pushed to main and deploy hook configured?"}
    Deploy -->|Yes| Pages["Trigger Cloudflare Pages deploy"]
    Pages --> Daily2{"Daily?"}
    Deploy -->|No| Daily2
    Daily2 -->|Yes| Notify["Send Telegram notification & clean old workflow runs"]
    Notify --> Done(["Complete"])
    Daily2 -->|No| Done
```

### [Add Bundle Workflow](../../actions/workflows/add-bundle.yml)

[`add-bundle.yml`](./.github/workflows/add-bundle.yml) runs [`scripts/add_bundle.py`](./scripts/add_bundle.py) directly with system Python when an open issue is labeled [`add-bundle`](https://github.com/nvbangg/awesome-morphe/issues/new?template=add-bundle.yml) or edited (or on manual dispatch), appending valid new repository URLs to [`data/custom.json`](./data/custom.json) and reporting existing, disabled, or invalid submissions.

### [Publish Parser Workflow](../../actions/workflows/publish-parser.yml)

[`publish-parser.yml`](./.github/workflows/publish-parser.yml) builds and publishes the [`ghcr.io/nvbangg/morphe-bundle-parser`](https://github.com/nvbangg/awesome-morphe/pkgs/container/morphe-bundle-parser) container image. See [`bundle-parser/README.md`](./bundle-parser/README.md) for details.

### [Pull Request Workflow](../../actions/workflows/pr.yml)

[`pr.yml`](./.github/workflows/pr.yml) runs path-filtered checks on pull requests targeting `main` (`web/` checks, unit tests, build, and Playwright E2E; `scripts/` lint, type-check, and tests; `bundle-parser/` Gradle check and distribution build). For Dependabot pull requests, passing updates are squash-merged into `main` and trigger `publish-parser.yml` whenever `bundle-parser/` or `publish-parser.yml` changes.
