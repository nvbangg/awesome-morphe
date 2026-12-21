import json
import os
import shutil
import subprocess
import sys
import time

from common.constants import MPP_DIR, PATCHES_DIR, SCRIPTS_DIR
from common.files import load_json
from common.log import format_elapsed, log_block
from common.models import BranchFetchResult
from common.patches import parse_patches_list

BUNDLE_PARSER_DIR = SCRIPTS_DIR / "bundle-parser"
PARSER_DIST_DIR = BUNDLE_PARSER_DIR / "build" / "install" / "bundle-parser"
GRADLE_EXECUTABLE_NAME = "gradlew.bat" if sys.platform == "win32" else "gradlew"
GRADLE_EXECUTABLE_PATH = BUNDLE_PARSER_DIR / GRADLE_EXECUTABLE_NAME
DOCKER_EXECUTABLE_NAME = "docker"
DOCKER_JRE_IMAGE = "eclipse-temurin:21-jre"
DOCKER_MEMORY_LIMIT = "2g"
DOCKER_PIDS_LIMIT = "512"
DOCKER_TMPFS_SIZE = "256m"
DOCKER_COORDINATOR_HEAP = "256m"
DOCKER_FALLBACK_USER = "65534:65534"


def _docker_user() -> str:
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    if callable(getuid) and callable(getgid):
        return f"{getuid()}:{getgid()}"
    return DOCKER_FALLBACK_USER


def _build_docker_command(docker_executable: str) -> list[str]:
    return [
        docker_executable,
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={_docker_user()}",
        f"--memory={DOCKER_MEMORY_LIMIT}",
        f"--pids-limit={DOCKER_PIDS_LIMIT}",
        f"--tmpfs=/tmp:rw,noexec,nosuid,size={DOCKER_TMPFS_SIZE}",
        "-v",
        f"{PARSER_DIST_DIR.resolve()}:/app:ro",
        "-v",
        f"{MPP_DIR.resolve()}:/in:ro",
        "-v",
        f"{PATCHES_DIR.resolve()}:/out:rw",
        DOCKER_JRE_IMAGE,
        "java",
        f"-Xmx{DOCKER_COORDINATOR_HEAP}",
        "-Djava.io.tmpdir=/tmp",
        "-cp",
        "/app/lib/*",
        "parser.MainKt",
        "/in",
        "/out",
    ]


def run_bundle_parser(targets: list[BranchFetchResult]) -> None:
    if not targets:
        return
    docker_executable = shutil.which(DOCKER_EXECUTABLE_NAME)
    if not docker_executable:
        raise RuntimeError("Docker is required to run bundle-parser inside an isolated sandbox")
    started_at = time.perf_counter()
    for target in targets:
        (PATCHES_DIR / f"{target.target_name}.json").unlink(missing_ok=True)
    with log_block(f"[fetch-repos] Parsing {len(targets)} targets..."):
        subprocess.run(
            [str(GRADLE_EXECUTABLE_PATH), "installDist"],
            cwd=str(BUNDLE_PARSER_DIR),
            text=True,
            check=True,
        )
        subprocess.run(
            _build_docker_command(docker_executable),
            cwd=str(BUNDLE_PARSER_DIR),
            text=True,
            check=True,
        )
    parsed_count = 0
    for target in targets:
        output_path = PATCHES_DIR / f"{target.target_name}.json"
        if output_path.is_file():
            try:
                parsed, reason = parse_patches_list(load_json(output_path), {})
            except (json.JSONDecodeError, UnicodeDecodeError):
                parsed, reason = None, "Invalid data"
            if parsed:
                parsed_count += 1
                continue
            output_path.unlink(missing_ok=True)
            target.error_message = reason or "Invalid data"
        else:
            target.error_message = "Failed to generate `patches-list.json`"
        target.new_hash = None
        target.bundle_name = None
    print(f"[fetch-repos] Parsed {parsed_count}/{len(targets)} targets | {format_elapsed(started_at)}")
