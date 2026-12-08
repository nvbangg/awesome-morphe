import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

import audit_readme
import discover
import fetch
import find_projects
import telegram
import update
from common import http
from common.constants import ROOT_DIR, SCRIPTS_DIR, STATE_PATH, WHATS_NEW_PATH
from common.files import load_json, save_json
from common.models import UPDATE_STATE, SourceObservations
from common.summary import append_step_summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run sync tasks. Full sync selects normal or daily mode automatically.",
        epilog="Use uv run main.py COMMAND --help for command details.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--normal", action="store_true", help="Run normal sync")
    mode.add_argument("--daily", action="store_true", help="Run daily sync")
    commands = parser.add_subparsers(dest="task", title="commands")
    commands.add_parser(
        "audit-readme",
        help="Audit README repositories and links",
        description="Audit README repositories and links",
    )
    commands.add_parser(
        "find-projects",
        help="Find new projects",
        description="Find new projects",
    )
    commands.add_parser("discover", help="Discover bundle sources", description="Discover bundle sources")
    commands.add_parser(
        "fetch",
        help="Fetch bundle data",
        description="Fetch bundle data",
    )
    update_parser = commands.add_parser(
        "update", help="Update catalog and app metadata", description="Update catalog and app metadata"
    )
    update_parser.add_argument(
        "--daily",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Refresh all app metadata, generate What's New, and update history",
    )
    notification = commands.add_parser(
        "telegram",
        help="Send Telegram notification",
        description="Send Telegram notification",
    )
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
    if args.daily and args.task not in (None, "update"):
        parser.error(f"{args.task} does not accept --daily")
    return args


def run_sync(mode: Literal["normal", "daily"] | None = None) -> None:
    today = datetime.now(UTC).date().isoformat()
    if mode is None:
        state = UPDATE_STATE.validate_python(load_json(STATE_PATH))
        mode = "daily" if state.get("lastDaily") != today else "normal"
    daily = mode == "daily"
    append_step_summary(f"# Mode: {mode.title()}")

    audit_readme.run()
    find_projects.run()

    observed_urls, failed_hosts = discover.run()
    download_urls, uncertain_urls = fetch.run()
    update.run(daily, SourceObservations(observed_urls | download_urls, failed_hosts, uncertain_urls))

    if daily:
        state = load_json(STATE_PATH)
        state["lastDaily"] = today
        save_json(STATE_PATH, state)
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        commit_message = f"Sync ({today})" if daily else "Sync"
        with Path(output_path).open("a", encoding="utf-8") as file:
            file.write(f"mode={mode}\ncommit_message={commit_message}\n")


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
            case "discover":
                discover.run()
            case "fetch":
                fetch.run()
            case "update":
                update.run(args.daily)
            case "telegram":
                telegram.run(args.title, args.filepath)
    return 0


if __name__ == "__main__":
    sys.exit(main())
