# morphe-bundle-parser

<div align="center">

[![Java](https://img.shields.io/badge/Java-ED8B00?logo=openjdk&logoColor=white)](https://github.com/openjdk/jdk)
[![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white)](https://github.com/JetBrains/kotlin)
[![Morphe Patcher](https://img.shields.io/badge/Morphe_Patcher-3DDC84?logo=android&logoColor=black)](https://github.com/MorpheApp/morphe-patcher)
[![Gradle](https://img.shields.io/badge/Gradle-02303A?logo=gradle&logoColor=white)](https://github.com/gradle/gradle)
[![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)

</div>

Extracts patch metadata from Morphe `.mpp` patch bundles and prints a `patches-list.json`-compatible JSON object to `stdout`.

Published as a multi-architecture (`linux/amd64`, `linux/arm64`) container image on GitHub Container Registry: [`ghcr.io/nvbangg/morphe-bundle-parser`](https://github.com/nvbangg/awesome-morphe/pkgs/container/morphe-bundle-parser).

## Usage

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

## Structure

```text
bundle-parser/
├── src/
│   ├── main/kotlin/parser/
│   │   ├── Main.kt             # CLI entry point (JSON on stdout, logs/errors on stderr)
│   │   ├── PreparedJar.kt      # Direct JVM .mpp loading & DEX-to-JAR fallback via dex2jar/ASM
│   │   └── PatchExtractor.kt   # Patch loading via morphe-patcher, sorting & JSON serialization
│   └── test/kotlin/parser/
│       └── BundleParserTest.kt # Unit tests for JVM/DEX parsing and limits
├── gradle/libs.versions.toml   # Dependency & plugin versions
├── build.gradle.kts            # Gradle build & ktlint configuration
├── Dockerfile                  # Multi-stage Java 25 build & non-root runtime image
├── LICENSE                     # GNU GPL v3.0 license
└── README.md
```

## How It Works

1. Accepts a single `.mpp` file path and redirects `System.out` to `System.err` so `stdout` contains only the serialized JSON output.
2. Uses the `.mpp` directly when it contains JVM `.class` files; otherwise translates root `classes*.dex` entries to a temporary JAR with `dex2jar` and ASM (enforcing DEX count/size and resource limits) and cleans up the temporary directory afterward.
3. Reads the bundle version from `META-INF/MANIFEST.MF` (`Version`, `Bundle-Version`, or `Implementation-Version`), loads patches via `morphe-patcher`, excludes unnamed patches, sorts deterministically by name, first compatible package, and description, and outputs `{"version": "...", "patches": [...]}`.

## Development

### Environment Setup

Install [Docker](https://docs.docker.com/get-docker/) to build and test the container image locally. Install [JDK 25](https://www.oracle.com/java/technologies/downloads/#java25) only if you want to run Gradle directly for auto-formatting or faster local tests.

### Build & Checks

Build and test the container image locally:

```sh
docker build -t morphe-bundle-parser .
```

Or run Gradle directly with JDK 25:

```sh
./gradlew ktlintFormat
./gradlew check
```

## Publishing

[`.github/workflows/publish-parser.yml`](../.github/workflows/publish-parser.yml) automatically builds and publishes multi-architecture (`linux/amd64`, `linux/arm64`) images tagged `:latest` and `:sha-<commit>` to GHCR when `bundle-parser/**` changes on `main`, after Dependabot auto-merge updates `bundle-parser/**`, or on manual dispatch.

## License

Licensed under [GPL-3.0-only](./LICENSE) because it depends on [Morphe Patcher](https://github.com/MorpheApp/morphe-patcher).
