# syntax=docker/dockerfile:1

FROM --platform=$BUILDPLATFORM eclipse-temurin:25-jdk AS builder
WORKDIR /build
COPY gradlew settings.gradle.kts build.gradle.kts ./
COPY gradle ./gradle
COPY src ./src
RUN --mount=type=cache,target=/root/.gradle \
    sed -i 's/\r$//' gradlew && \
    chmod +x gradlew && \
    ./gradlew check installDist --no-daemon

FROM eclipse-temurin:25-jre
WORKDIR /app
COPY --from=builder /build/build/install/morphe-bundle-parser/lib /app/lib
COPY LICENSE /app/LICENSE
LABEL org.opencontainers.image.title="morphe-bundle-parser" \
      org.opencontainers.image.description="Morphe patch bundle (.mpp) parser" \
      org.opencontainers.image.authors="nvbangg (https://github.com/nvbangg)" \
      org.opencontainers.image.url="https://github.com/nvbangg/awesome-morphe/tree/main/bundle-parser" \
      org.opencontainers.image.source="https://github.com/nvbangg/awesome-morphe" \
      org.opencontainers.image.licenses="GPL-3.0-only"
USER 65534:65534
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=50.0", "-Djava.io.tmpdir=/tmp", "-cp", "/app/lib/*", "parser.MainKt"]
