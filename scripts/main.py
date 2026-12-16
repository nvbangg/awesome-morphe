import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

import audit_readme
import discover_sources
import fetch_patches
import fetch_repos
import find_projects
import send_telegram
import update_bundles
from common import http
from common.constants import REPOS_JSON_PATH, ROOT_DIR, SCRIPTS_DIR, STATE_PATH, WHATS_NEW_PATH
from common.files import load_json, save_json
from common.log import append_step_summary, format_elapsed, start_timer
from common.models import REPOSITORY_REGISTRY, UPDATE_STATE


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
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
        "fetch-patches": "Fetch patch data",
        "fetch-repos": "Fetch repository metadata",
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
        help=f"Markdown file (default: {WHATS_NEW_PATH.relative_to(ROOT_DIR).as_posix()})",
    )
    args = parser.parse_args(argv)
    if args.normal and args.task is not None:
        parser.error("--normal is only supported for full sync")
    if args.daily and args.task not in (None, "update-bundles"):
        parser.error(f"{args.task} does not accept --daily")
    return args


def run_sync(mode: Literal["normal", "daily"] | None = None) -> None:
    started_at = start_timer()
    today = datetime.now(UTC).date().isoformat()
    state = load_json(STATE_PATH)
    UPDATE_STATE.validate_python(state)
    registry = load_json(REPOS_JSON_PATH)
    REPOSITORY_REGISTRY.validate_python(registry)
    if mode is None:
        mode = "daily" if state.get("lastDaily") != today else "normal"
    daily = mode == "daily"
    print(f"[sync] Starting {mode} sync...")
    append_step_summary(f"# Mode: {mode.title()}")

    official_data = discover_sources.run(registry)
    fetch_patches.run(registry, state)
    fetch_repos.run(registry, state)
    update_bundles.run(daily, registry, state, official_data)

    if daily:
        audit_readme.run()
        find_projects.run()
        state["lastDaily"] = today
        save_json(STATE_PATH, state)
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        commit_message = f"Sync ({today})" if daily else "Sync"
        with Path(output_path).open("a", encoding="utf-8") as file:
            file.write(f"mode={mode}\ncommit_message={commit_message}\n")
    print(f"[sync] Done ({format_elapsed(started_at)})")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    load_dotenv(SCRIPTS_DIR / ".env", override=True)
    with http.HTTP_CLIENT:
        match args.task:
            case None:
                run_sync("normal" if args.normal else "daily" if args.daily else None)
            case "audit-readme":
                audit_readme.run()
            case "find-projects":
                find_projects.run()
            case "discover-sources":
                discover_sources.run()
            case "fetch-patches":
                fetch_patches.run()
            case "fetch-repos":
                fetch_repos.run()
            case "update-bundles":
                update_bundles.run(args.daily)
            case "send-telegram":
                send_telegram.run(args.title, args.filepath)
    return 0


if __name__ == "__main__":
    sys.exit(main())
