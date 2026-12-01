import argparse
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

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
from common.models import UPDATE_STATE, UpdateState
from common.summary import append_step_summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run sync tasks. Without a command, select normal or daily sync automatically.",
        epilog="Use uv run main.py COMMAND --help for command details.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--normal", action="store_true", help="Run normal sync without automatic mode selection")
    mode.add_argument(
        "--daily", action="store_true", help="Run daily sync with app metadata refresh and changelog generation"
    )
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
    update_mode = update_parser.add_mutually_exclusive_group()
    update_mode.add_argument(
        "--normal",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Fetch missing app metadata",
    )
    update_mode.add_argument(
        "--daily",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Also refresh all app metadata and generate the changelog",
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
    if args.normal and args.daily:
        parser.error("--normal and --daily cannot be used together")
    if args.task not in (None, "update") and (args.normal or args.daily):
        parser.error(f"{args.task} does not accept --normal or --daily")

    load_dotenv(SCRIPTS_DIR / ".env", override=True)
    with http.HTTP_CLIENT:
        if args.task == "telegram":
            telegram.send_notification(args.title, args.filepath)
            return 0

        state: UpdateState = {"appHashes": {}, "history": {}}
        if args.task in (None, "fetch"):
            state = UPDATE_STATE.validate_python(load_json(STATE_PATH, state))
        today = datetime.now(UTC).date().isoformat()
        daily = args.daily or (args.task is None and not args.normal and state.get("lastDaily") != today)
        if args.task is None:
            append_step_summary(f"# Mode: {'Daily' if daily else 'Normal'}")

        if args.task in (None, "audit-readme", "find-projects"):
            sections = ["## 📋 Review:"]
            if args.task in (None, "audit-readme"):
                sections.append(audit_readme.audit_repos_and_links())
            if args.task in (None, "find-projects"):
                sections.append(find_projects.run())
            append_step_summary("\n\n".join(sections))
            if args.task is not None:
                return 0

        if args.task in (None, "discover"):
            result = discover.run()
            if result or args.task == "discover":
                return result

        if args.task in (None, "fetch"):
            next_repo_group = fetch.fetch_all_repos(state.get("nextRepoGroup", 0))
            if next_repo_group is not None:
                state["nextRepoGroup"] = next_repo_group
                save_json(STATE_PATH, UPDATE_STATE.validate_python(state))
            if args.task == "fetch":
                return 0

        result = update.run(daily)
        if result:
            return result

        if args.task is None:
            if daily:
                state = load_json(STATE_PATH)
                state["lastDaily"] = today
                save_json(STATE_PATH, UPDATE_STATE.validate_python(state))
            if output_path := os.environ.get("GITHUB_OUTPUT"):
                changed = bool(
                    subprocess.check_output(
                        ["git", "status", "--porcelain", "--", "data/", "web/public/"], cwd=ROOT_DIR
                    )
                )
                commit_message = f"Update history ({today})" if daily else "Sync bundles"
                with Path(output_path).open("a", encoding="utf-8") as file:
                    file.write(
                        f"mode={'daily' if daily else 'normal'}\n"
                        f"updated={str(changed).lower()}\n"
                        f"commit_message={commit_message}\n"
                    )
        return result


if __name__ == "__main__":
    sys.exit(main())
