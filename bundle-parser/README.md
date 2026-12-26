# 📦 Morphe Bundle Parser

<div align="center">

[![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white)](https://github.com/JetBrains/kotlin)
[![Morphe Patcher](https://img.shields.io/badge/Morphe_Patcher-3DDC84?logo=android&logoColor=black)](https://github.com/MorpheApp/morphe-patcher)
[![Gradle](https://img.shields.io/badge/Gradle-02303A?logo=gradle&logoColor=white)](https://github.com/gradle/gradle)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)

</div>

Extracts patch metadata from Morphe `.mpp` patch bundles and prints a `patches-list.json`-compatible JSON object to `stdout`.

Published as a multi-architecture (`linux/amd64`, `linux/arm64`) container image on GitHub Container Registry: [`ghcr.io/nvbangg/morphe-bundle-parser`](https://github.com/nvbangg/awesome-morphe/pkgs/container/morphe-bundle-parser).

### 🔗 Jump to:

- [▶️ Usage](#usage)
- [📂 Structure](#structure)
- [⚙️ How It Works](#how-it-works)
- [💻 Development](#development)
- [🚀 Publishing](#publishing)
- [📄 License](#license)

## <a id="usage"></a> ▶️ Usage

Pull or update the image:

```sh
docker pull ghcr.io/nvbangg/morphe-bundle-parser:latest
```

Parse a `.mpp` bundle:

```sh
docker run --rm --network=none \
  -v /path/to/bundle.mpp:/in/bundle.mpp:ro \
  ghcr.io/nvbangg/morphe-bundle-parser:latest \
  /in/bundle.mpp > patches-list.json
```

## <a id="structure"></a> 📂 Structure

```text
bundle-parser/
├── src/
│   ├── main/kotlin/parser/
│   │   ├── Main.kt             # CLI entry point
│   │   ├── PreparedJar.kt      # JVM loader & DEX-to-JAR fallback
│   │   └── PatchExtractor.kt   # Patch loading & JSON serialization
│   └── test/kotlin/parser/
│       └── BundleParserTest.kt # Unit tests
├── gradle/libs.versions.toml   # Dependency & plugin versions
├── build.gradle.kts            # Gradle build & ktlint configuration
├── Dockerfile                  # Multi-stage Java 25 container build
├── LICENSE                     # GNU GPL v3.0 license
└── README.md
```

## <a id="how-it-works"></a> ⚙️ How It Works

1. Accepts a single `.mpp` file path and redirects `System.out` to `System.err` so `stdout` contains only the serialized JSON output.
2. Uses the `.mpp` directly when it contains JVM `.class` files; otherwise translates root `classes*.dex` entries to a temporary JAR with `dex2jar` and ASM (enforcing DEX count/size and resource limits) and cleans up the temporary directory afterward.
3. Reads the bundle version from `META-INF/MANIFEST.MF` (`Version`, `Bundle-Version`, or `Implementation-Version`), loads patches via `morphe-patcher`, excludes unnamed patches, sorts deterministically by name, first compatible package, and description, and outputs `{"version": "...", "patches": [...]}`.

## <a id="development"></a> 💻 Development

Run the commands below from `bundle-parser/`. For the repository overview and CI workflows, see [`CONTRIBUTING.md`](../CONTRIBUTING.md).

Build and test the container image with [Docker](https://docs.docker.com/get-docker/):

```sh
docker build -t morphe-bundle-parser .
```

Or run Gradle directly with [JDK 25](https://www.oracle.com/java/technologies/downloads/#java25) for auto-formatting and faster local tests:

```sh
./gradlew ktlintFormat
./gradlew check
```

## <a id="publishing"></a> 🚀 Publishing

[`publish-parser.yml`](../.github/workflows/publish-parser.yml) publishes a multi-architecture image (`linux/amd64`, `linux/arm64`) to GHCR when a push to `main` changes `bundle-parser/**` or the workflow itself. [`pr.yml`](../.github/workflows/pr.yml) calls it with the merged commit after auto-merging a Dependabot PR that changes either path. You can also run it manually.

Each image gets a `:sha-<short-sha>` tag. Runs on `main` and Dependabot merges into `main` also update `:latest`.

## <a id="license"></a> 📄 License

Licensed under [GPL-3.0-only](./LICENSE) because it depends on [Morphe Patcher](https://github.com/MorpheApp/morphe-patcher).
