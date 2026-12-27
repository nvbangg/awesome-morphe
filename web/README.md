# 🌐 Website

<div align="center">

[![Node.js](https://img.shields.io/badge/Node.js-339933?logo=nodedotjs&logoColor=white)](https://github.com/nodejs/node)
[![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)](https://github.com/microsoft/TypeScript)
[![Vite](https://img.shields.io/badge/Vite-646CFF?logo=vite&logoColor=white)](https://vite.dev/)
[![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)](https://github.com/react/react)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?logo=tailwindcss&logoColor=black)](https://github.com/tailwindlabs/tailwindcss)

[![Base UI](https://img.shields.io/badge/Base_UI-EDEDED?logo=baseui&logoColor=black)](https://github.com/mui/base-ui)
[![TanStack Query](https://img.shields.io/badge/TanStack_Query-FF4154?logo=reactquery&logoColor=white)](https://github.com/TanStack/query)
[![React Router](https://img.shields.io/badge/React_Router-CA4245?logo=reactrouter&logoColor=white)](https://reactrouter.com/)
[![Zod](https://img.shields.io/badge/Zod-408AFF?logo=zod&logoColor=white)](https://github.com/colinhacks/zod)
[![Lucide](https://img.shields.io/badge/Lucide-F56565?logo=lucide&logoColor=white)](https://github.com/lucide-icons/lucide)
[![next-themes](https://img.shields.io/badge/next--themes-000000?logo=nextdotjs&logoColor=white)](https://github.com/pacocoursey/next-themes)

[![pnpm](https://img.shields.io/badge/pnpm-F69220?logo=pnpm&logoColor=black)](https://github.com/pnpm/pnpm)
[![Biome](https://img.shields.io/badge/Biome-60A5FA?logo=biome&logoColor=black)](https://github.com/biomejs/biome)
[![Vitest](https://img.shields.io/badge/Vitest-00FF74?logo=vitest&logoColor=black)](https://github.com/vitest-dev/vitest)
[![Playwright](https://img.shields.io/badge/Playwright-F7DF1E?logo=javascript&logoColor=black)](https://github.com/microsoft/playwright)
[![axe-core](https://img.shields.io/badge/axe--core-F7DF1E?logo=javascript&logoColor=black)](https://github.com/dequelabs/axe-core-npm)
[![Cloudflare Pages](https://img.shields.io/badge/Cloudflare_Pages-F38020?logo=cloudflarepages&logoColor=white)](https://pages.cloudflare.com/)

</div>

React single-page application built with Vite, TypeScript, and React Router for the [Awesome Morphe Website](https://awesome-morphe.pages.dev/), deployed as a static build from `web/dist/` on Cloudflare Pages.

Run the commands below from `web/` (`cd web` from the repository root). For the repository overview and CI workflows, see [`CONTRIBUTING.md`](../CONTRIBUTING.md).

### 🔗 Jump to:

- [⚙️ Environment Setup](#environment-setup)
- [▶️ Running](#running)
- [✅ Checks](#checks)
- [📂 Structure](#structure)
- [🔄 Build & Data Flow](#build-and-data-flow)
- [✨ Features & Behavior](#features-and-behavior)

## <a id="environment-setup"></a> ⚙️ Environment Setup

Install [Node.js](https://nodejs.org/en/download) (>= 24) then run:

```sh
npm install -g pnpm
pnpm install --frozen-lockfile
pnpm exec playwright install chromium
```

## <a id="running"></a> ▶️ Running

Run the development server or build/preview locally:

```sh
pnpm dev
pnpm build
pnpm preview
```

## <a id="checks"></a> ✅ Checks

Check formatting, lint, types, and run unit and desktop/mobile browser tests:

```sh
pnpm check
pnpm test
pnpm test:e2e
```

## <a id="structure"></a> 📂 Structure

```text
web/
├── index.html                 # Site metadata and Vite entry point
├── scripts/
│   └── generate-catalog.ts    # Build-time catalog & patch artifact generator
├── src/                       # Website source code
│   ├── App.tsx                # Routes and shared layout
│   ├── main.tsx               # React entry and providers
│   ├── components/            # Shared UI and layout components
│   │   ├── common/            # Shared UI components
│   │   └── layout/            # Header, footer and theme controls
│   ├── features/              # Feature modules (data, schemas, models and views)
│   │   ├── catalog/           # Catalog API, schema, types, mapper, model, search and views
│   │   ├── test-bundle/       # Remote patch-list API, schema, model and preview modals
│   │   └── whats-new/         # Changelog API, schema, types, model and views
│   ├── hooks/                 # Shared React hooks
│   ├── lib/                   # HTTP, string and formatting helpers
│   ├── constants/             # Shared application constants
│   └── index.css              # Global styles and color tokens
├── public/                    # Static assets, Cloudflare config & generated data
│   ├── assets/                # Site icons and images
│   ├── _headers               # Immutable cache headers for /patches/* & /static/*
│   ├── _redirects             # SPA route rewrites for /apps, /bundles & /whats-new
│   ├── catalog.json           # Generated catalog metadata
│   ├── patches/               # Per-bundle patch details
│   ├── bundles.json           # Full public catalog for external consumers
│   └── whats-new.json         # Generated changelog
├── tests/                     # Unit tests and fixtures
├── e2e/                       # Browser and accessibility tests
└── README.md
```

## <a id="build-and-data-flow"></a> 🔄 Build & Data Flow

```mermaid
flowchart LR
    Data["data/repos.json + bundles.json + apps.json"] --> Build["generate-catalog.ts: derive & split"]
    History["data/whats-new.json"] --> Build
    Build --> Catalog["public/catalog.json: metadata & active apps"]
    Build --> Details["public/patches/id-hash.json: patches & local compatibilities"]
    Build --> Public["public/bundles.json: full public catalog"]
    Build --> News["public/whats-new.json"]
    Catalog --> UI["Website (load patches on demand)"]
    Details --> UI
    News --> UI
```

`pnpm dev` and `pnpm build` generate the catalog files in `public/`, including `bundles.json`. Git ignores these generated files. During `vite build`, [`vite.config.ts`](./vite.config.ts) copies `dist/index.html` to `dist/404.html` so Cloudflare Pages serves known SPA routes via [`public/_redirects`](./public/_redirects) while unknown paths and stale `/patches/*.json` URLs return real HTTP `404` responses; [`public/_headers`](./public/_headers) caches hashed assets under `/patches/*` and `/static/*` immutably.

## <a id="features-and-behavior"></a> ✨ Features & Behavior

### Sorting

#### Apps

- **Default:** Most Google Play installs, then most patches, then name.
- Other sorts: newest, updated, patch count, or name. Ties use the default order. Recently updated uses the latest patch change recorded for each app.
- The Universal group appears first in every sort order when it matches the current search and filters.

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

The app catalog uses `/`, alongside `/bundles` and `/whats-new`. Existing `/apps` links redirect to `/` with their query parameters intact.

Query parameters control sorting and filters (`?sort=stars&category=official`) and open details:

- `?app=package.name` opens an app.
- `?github=owner/repo`, `?gitlab=owner/repo`, or `?codeberg=owner/repo` opens a bundle.
- `?bundle=<id>` opens a bundle by its catalog ID.
- `?patch=patch-name` searches patches in the open detail view.
- `?test-bundle` opens the Test Bundle dialog.

### Test Bundle

Previews `patches-list.json` from `main` and `dev` on GitHub, GitLab, or Codeberg. Does not parse `.mpp` files or add bundles to the catalog.
