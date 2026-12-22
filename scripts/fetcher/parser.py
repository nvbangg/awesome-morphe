import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import IO

from common.constants import MPP_DIR, PATCHES_DIR, SCRIPTS_DIR
from common.log import format_elapsed, log_block
from common.models import BranchFetchResult
from common.patches import parse_patches_list

BUNDLE_PARSER_DIR = SCRIPTS_DIR / "bundle-parser"
PARSER_DIST_DIR = BUNDLE_PARSER_DIR / "build" / "install" / "bundle-parser"
GRADLE_EXECUTABLE_NAME = "gradlew.bat" if sys.platform == "win32" else "gradlew"
GRADLE_EXECUTABLE_PATH = BUNDLE_PARSER_DIR / GRADLE_EXECUTABLE_NAME
GRADLE_TIMEOUT_SECONDS = 300
GRADLE_ALLOWED_ENV_VARS = frozenset(
    {
        "APPDATA",
        "COMSPEC",
        "GITHUB_ACTOR",
        "GITHUB_TOKEN",
        "GRADLE_OPTS",
        "GRADLE_USER_HOME",
        "HOME",
        "HOMEDRIVE",
        "HOMEPATH",
        "JAVA_HOME",
        "LANG",
        "LC_ALL",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATH",
        "PATHEXT",
        "PROGRAMDATA",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "WINDIR",
    }
)
DOCKER_EXECUTABLE_NAME = "docker"
DOCKER_JRE_IMAGE = "eclipse-temurin:21-jre"
DOCKER_MEMORY_LIMIT = "2g"
DOCKER_CPU_LIMIT = "2"
DOCKER_PIDS_LIMIT = "256"
DOCKER_TMPFS_SIZE = "768m"
DOCKER_JVM_HEAP = "1024m"
DOCKER_FALLBACK_USER = "65534:65534"
DOCKER_MAX_WORKERS = 4
DOCKER_TARGET_TIMEOUT_SECONDS = 120
DOCKER_CLEANUP_TIMEOUT_SECONDS = 10
DOCKER_INSPECT_TIMEOUT_SECONDS = 15
DOCKER_PULL_TIMEOUT_SECONDS = 180
DOCKER_CONTAINER_PREFIX = "bundle-parser-"
DOCKER_CONTAINER_ID_LENGTH = 12
MAX_PARSER_OUTPUT_BYTES = 64 * 1024 * 1024
MAX_PARSER_STDERR_BYTES = 64 * 1024
PARSER_READ_CHUNK_BYTES = 64 * 1024


def _docker_user() -> str:
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    if callable(getuid) and callable(getgid):
        return f"{getuid()}:{getgid()}"
    return DOCKER_FALLBACK_USER


def _gradle_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.upper() in GRADLE_ALLOWED_ENV_VARS}


def _build_docker_command(docker_executable: str, container_name: str, mpp_path: Path) -> list[str]:
    return [
        docker_executable,
        "run",
        "--rm",
        "--init",
        "--name",
        container_name,
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={_docker_user()}",
        f"--memory={DOCKER_MEMORY_LIMIT}",
        f"--memory-swap={DOCKER_MEMORY_LIMIT}",
        f"--cpus={DOCKER_CPU_LIMIT}",
        f"--pids-limit={DOCKER_PIDS_LIMIT}",
        f"--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={DOCKER_TMPFS_SIZE}",
        "-v",
        f"{PARSER_DIST_DIR.resolve()}:/app:ro",
        "-v",
        f"{mpp_path.resolve()}:/in/bundle.mpp:ro",
        DOCKER_JRE_IMAGE,
        "java",
        f"-Xmx{DOCKER_JVM_HEAP}",
        "-Djava.io.tmpdir=/tmp",
        "-cp",
        "/app/lib/*",
        "parser.MainKt",
        "/in/bundle.mpp",
    ]


def _ensure_docker_image(docker_executable: str) -> None:
    inspect = subprocess.run(
        [docker_executable, "image", "inspect", DOCKER_JRE_IMAGE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=DOCKER_INSPECT_TIMEOUT_SECONDS,
        check=False,
    )
    if inspect.returncode == 0:
        return
    subprocess.run(
        [docker_executable, "pull", DOCKER_JRE_IMAGE],
        timeout=DOCKER_PULL_TIMEOUT_SECONDS,
        text=True,
        check=True,
    )


def _remove_container(docker_executable: str, container_name: str) -> None:
    try:
        subprocess.run(
            [docker_executable, "rm", "-f", container_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=DOCKER_CLEANUP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _stop_container(docker_executable: str, container_name: str, process: subprocess.Popen[bytes]) -> None:
    _remove_container(docker_executable, container_name)
    try:
        process.kill()
    except OSError:
        pass


def _read_bounded(stream: IO[bytes] | None, limit: int, *, drain_excess: bool) -> tuple[bytes, bool]:
    if stream is None:
        return b"", False
    buffer = bytearray()
    exceeded = False
    while chunk := stream.read(PARSER_READ_CHUNK_BYTES):
        if not exceeded:
            remaining = limit - len(buffer)
            if len(chunk) > remaining:
                buffer.extend(chunk[:remaining])
                exceeded = True
                if not drain_excess:
                    break
            else:
                buffer.extend(chunk)
    return bytes(buffer), exceeded


def _extract_stderr_message(stderr_bytes: bytes) -> str:
    text = stderr_bytes.decode("utf-8", errors="replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "Failed to generate `patches-list.json`"


def _fail_target(target: BranchFetchResult, message: str) -> bool:
    target.error_message = message
    target.new_hash = None
    target.bundle_name = None
    print(f"{target.target_name}.mpp: {message}")
    return False


def _parse_target(docker_executable: str, target: BranchFetchResult) -> bool:
    mpp_path = MPP_DIR / f"{target.target_name}.mpp"
    if mpp_path.is_symlink() or not mpp_path.is_file():
        return _fail_target(target, "Bundle file not found")

    container_name = f"{DOCKER_CONTAINER_PREFIX}{uuid.uuid4().hex[:DOCKER_CONTAINER_ID_LENGTH]}"
    command = _build_docker_command(docker_executable, container_name, mpp_path)
    process = subprocess.Popen(
        command,
        cwd=str(BUNDLE_PARSER_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    timed_out = threading.Event()
    finished = threading.Event()
    state_lock = threading.Lock()
    stderr_result: list[bytes] = [b""]

    def drain_stderr() -> None:
        stderr_result[0], _ = _read_bounded(process.stderr, MAX_PARSER_STDERR_BYTES, drain_excess=True)

    def on_timeout() -> None:
        with state_lock:
            if finished.is_set():
                return
            timed_out.set()
        _stop_container(docker_executable, container_name, process)

    stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
    timer = threading.Timer(DOCKER_TARGET_TIMEOUT_SECONDS, on_timeout)
    stdout_bytes = b""
    stdout_exceeded = False
    return_code: int | None = None
    try:
        stderr_thread.start()
        timer.start()
        stdout_bytes, stdout_exceeded = _read_bounded(
            process.stdout,
            MAX_PARSER_OUTPUT_BYTES,
            drain_excess=False,
        )
        if stdout_exceeded:
            _stop_container(docker_executable, container_name, process)
        try:
            return_code = process.wait(timeout=DOCKER_TARGET_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            on_timeout()
    finally:
        with state_lock:
            finished.set()
        timer.cancel()
        if process.poll() is None or timed_out.is_set() or stdout_exceeded:
            _remove_container(docker_executable, container_name)
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=DOCKER_CLEANUP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
        stderr_thread.join(timeout=DOCKER_CLEANUP_TIMEOUT_SECONDS)
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None and not stderr_thread.is_alive():
            process.stderr.close()

    if timed_out.is_set():
        return _fail_target(target, f"Timed out after {DOCKER_TARGET_TIMEOUT_SECONDS}s")
    if stdout_exceeded:
        return _fail_target(target, "Parser output exceeds size limit")
    if return_code != 0:
        return _fail_target(target, _extract_stderr_message(stderr_result[0]))

    try:
        payload = json.loads(stdout_bytes.decode("utf-8"))
        parsed, reason = parse_patches_list(payload, {})
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        parsed, reason = None, "Invalid data"
    if not parsed:
        return _fail_target(target, reason or "Invalid data")

    output_path = PATCHES_DIR / f"{target.target_name}.json"
    output_path.write_bytes(stdout_bytes)
    print(f"{target.target_name}.mpp: Parsed successfully")
    return True


def run_bundle_parser(targets: list[BranchFetchResult]) -> None:
    if not targets:
        return
    docker_executable = shutil.which(DOCKER_EXECUTABLE_NAME)
    if not docker_executable:
        raise RuntimeError("Docker is required to run bundle-parser inside an isolated sandbox")
    started_at = time.perf_counter()
    PATCHES_DIR.mkdir(parents=True, exist_ok=True)
    for target in targets:
        (PATCHES_DIR / f"{target.target_name}.json").unlink(missing_ok=True)
    with log_block(f"[fetch-repos] Parsing {len(targets)} targets..."):
        subprocess.run(
            [str(GRADLE_EXECUTABLE_PATH), "installDist", "--no-daemon"],
            cwd=str(BUNDLE_PARSER_DIR),
            env=_gradle_environment(),
            timeout=GRADLE_TIMEOUT_SECONDS,
            text=True,
            check=True,
        )
        _ensure_docker_image(docker_executable)
        with ThreadPoolExecutor(max_workers=min(DOCKER_MAX_WORKERS, len(targets))) as executor:
            parsed_count = sum(executor.map(lambda target: _parse_target(docker_executable, target), targets))
    print(f"[fetch-repos] Parsed {parsed_count}/{len(targets)} targets | {format_elapsed(started_at)}")
