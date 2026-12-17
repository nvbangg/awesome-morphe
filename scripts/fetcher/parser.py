# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import json
import subprocess
import sys

from common.constants import PATCHES_DIR, SCRIPTS_DIR
from common.files import load_json
from common.log import format_elapsed, log_block, start_timer
from common.patches import parse_patches_list
from fetcher.branch import BranchFetchResult

BUNDLE_PARSER_DIR = SCRIPTS_DIR / "bundle-parser"
MPP_DIR = BUNDLE_PARSER_DIR / "mpp"
UPDATED_FILES_PATH = BUNDLE_PARSER_DIR / "updated_files.txt"
PARSED_FILES_PATH = BUNDLE_PARSER_DIR / "parsed_files.txt"
GRADLE_EXECUTABLE_NAME = "gradlew.bat" if sys.platform == "win32" else "gradlew"
GRADLE_EXECUTABLE_PATH = BUNDLE_PARSER_DIR / GRADLE_EXECUTABLE_NAME


def run_bundle_parser(targets: list[BranchFetchResult]) -> None:
    if not targets:
        UPDATED_FILES_PATH.unlink(missing_ok=True)
        return
    started_at = start_timer()
    UPDATED_FILES_PATH.write_text(
        "\n".join(f"mpp/{target.target_name}.mpp" for target in targets),
        encoding="utf-8",
    )
    PARSED_FILES_PATH.unlink(missing_ok=True)
    with log_block(f"[fetch-patches] Parsing {len(targets)} bundles..."):
        subprocess.run(
            [str(GRADLE_EXECUTABLE_PATH), "run", "--args=updated_files.txt"],
            cwd=str(BUNDLE_PARSER_DIR),
            text=True,
            check=True,
        )
    if not PARSED_FILES_PATH.is_file():
        raise RuntimeError("bundle-parser did not write parsed_files.txt")
    successful_files = set(PARSED_FILES_PATH.read_text(encoding="utf-8").splitlines())
    parsed_count = 0
    for target in targets:
        output_name = f"{target.target_name}.json"
        output_path = PATCHES_DIR / output_name
        if output_name in successful_files and output_path.is_file():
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
        target.new_sha = None
        target.bundle_name = None
    print(f"[fetch-patches] Parsed {parsed_count}/{len(targets)} bundles ({format_elapsed(started_at)})")
