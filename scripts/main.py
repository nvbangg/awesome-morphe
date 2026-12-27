# Copyright (c) 2026 nvbangg (github.com/nvbangg)

import argparse
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

from cli import audit as audit_readme
from cli import discover as discover_sources
from cli import fetch as fetch_repos
from cli import projects as find_projects
from cli import telegram as send_telegram
from cli import update as update_bundles
from common.constants import (
    BUNDLES_JSON_PATH,
    REPOS_JSON_PATH,
    ROOT_DIR,
    SCRIPTS_DIR,
    SOURCES_JSON_PATH,
    STATE_PATH,
    WHATS_NEW_PATH,
)
from infrastructure import http
from infrastructure.files import load_json, load_model, save_json
from infrastructure.log import append_step_summary, format_elapsed
from infrastructure.schemas import REPOSITORY_MAP, SOURCE_MAP, UPDATE_STATE


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run sync tasks. Full sync selects normal or daily mode automatically.",
        epilog="Use uv run main.py COMMAND --help for command details.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--normal", action="store_true", help="Run normal sync")
    mode.add_argument("--daily", action="store_true", help="Run daily sync")
    commands = parser.add_subparsers(dest="task", title="commands")
    descriptions = {
        "audit-readme": "Audit README repositories and links",
        "find-projects": "Find new projects",
        "discover-sources": "Discover bundle sources",
        "fetch-repos": "Fetch repository metadata and patch data",
        "update-bundles": "Update catalog and app metadata",
        "send-telegram": "Send Telegram notification",
    }
    task_parsers = {
        task: commands.add_parser(task, help=description, description=description)
        for task, description in descriptions.items()
    }
    task_parsers["update-bundles"].add_argument(
        "--daily",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Refresh all app metadata, generate What's New, and update history",
    )
    task_parsers["fetch-repos"].add_argument(
        "--daily",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Also verify unchanged bundle download URLs",
    )
    notification = task_parsers["send-telegram"]
    notification.add_argument(
        "title", nargs="?", metavar="TITLE", help="Notification title (default: generated from the UTC date)"
    )
    notification.add_argument(
        "filepath",
        nargs="?",
        type=Path,
        default=WHATS_NEW_PATH,
        metavar="FILEPATH",
        help=f"HTML file (default: {WHATS_NEW_PATH.relative_to(ROOT_DIR).as_posix()})",
    )
    args = parser.parse_args(argv)
    if args.normal and args.task is not None:
        parser.error("--normal is only supported for full sync")
    if args.daily and args.task not in (None, "update-bundles", "fetch-repos"):
        parser.error(f"{args.task} does not accept --daily")
    return args


def _run_sync(mode: Literal["normal", "daily"] | None = None) -> None:
    started_at = time.perf_counter()
    today = datetime.now(UTC).date().isoformat()
    state = load_model(STATE_PATH, UPDATE_STATE)
    sources = load_model(SOURCES_JSON_PATH, SOURCE_MAP)
    repos = load_model(REPOS_JSON_PATH, REPOSITORY_MAP)
    existing_bundles = load_json(BUNDLES_JSON_PATH)
    mode = mode or ("daily" if state.get("lastDaily") != today else "normal")
    daily = mode == "daily"
    print(f"[sync] Starting {mode} sync...")
    append_step_summary(f"# Mode: {mode.title()}")

    official_data = discover_sources.run(sources)
    fetch_repos.run(sources, repos, existing_bundles=existing_bundles, daily=daily)
    update_bundles.run(daily, sources, repos, state, official_data=official_data, existing_bundles=existing_bundles)
    if daily:
        readme_repos = audit_readme.run()
        find_projects.run(sources, readme_repos)
        state["lastDaily"] = today
        save_json(STATE_PATH, state)
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        commit_message = f"Sync ({today})" if mode == "daily" else "Sync"
        with Path(output_path).open("a", encoding="utf-8") as file:
            file.write(f"mode={mode}\ncommit_message={commit_message}\n")
    print(f"[sync] Done | {format_elapsed(started_at)}")


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    load_dotenv(SCRIPTS_DIR / ".env", override=True)
    with http.HTTP_CLIENT:
        match args.task:
            case None:
                _run_sync("normal" if args.normal else "daily" if args.daily else None)
            case "audit-readme":
                audit_readme.run()
            case "find-projects":
                find_projects.run()
            case "discover-sources":
                discover_sources.run()
            case "fetch-repos":
                fetch_repos.run(daily=args.daily)
            case "update-bundles":
                update_bundles.run(args.daily)
            case "send-telegram":
                send_telegram.run(args.title, args.filepath)
    return 0


if __name__ == "__main__":
    sys.exit(main())
