import os
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

SECONDS_PER_MINUTE = 60


def start_timer() -> float:
    return time.perf_counter()


def format_elapsed(started_at: float) -> str:
    elapsed = max(0.0, time.perf_counter() - started_at)
    rounded_tenths = round(elapsed, 1)
    if rounded_tenths < SECONDS_PER_MINUTE:
        return f"{rounded_tenths:.1f}s"
    minutes, seconds = divmod(round(elapsed), SECONDS_PER_MINUTE)
    return f"{minutes}m {seconds}s"


@contextmanager
def log_block(title: str) -> Generator[None]:
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    print(f"::group::{title}" if in_ci else title, flush=True)
    try:
        yield
    finally:
        if in_ci:
            print("::endgroup::", flush=True)


def log_group(title: str, lines: Sequence[str]) -> None:
    if not lines:
        return
    prefix = "" if os.environ.get("GITHUB_ACTIONS") == "true" else "  "
    with log_block(f"{title} ({len(lines)})"):
        print("\n".join(f"{prefix}{line}" for line in lines))


def format_summary(
    title: str,
    content: str,
    count: int = 0,
    *,
    heading: bool = True,
) -> str:
    content = content.strip()
    if not content:
        return ""
    if count:
        title = f"{title} ({count})"
    if heading:
        return f"## {title}\n\n{content}"
    return f"<details>\n<summary>{title}</summary>\n\n{content}\n\n</details>"


def report_group(stage: str, title: str, lines: Sequence[str], *, details: bool = False) -> str:
    if not lines:
        return ""
    log_group(f"[{stage}] {title}", lines)
    content = "\n".join(f"- {line}" for line in lines)
    return format_summary(title, content, len(lines), heading=False) if details else content


def append_step_summary(markdown_content: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and (content := markdown_content.strip()):
        with Path(summary_path).open("a", encoding="utf-8") as file:
            file.write(content + "\n\n")


def report_sync_errors(stage: str, title: str, issues: Sequence[str], ignored: Sequence[str]) -> None:
    errors = sorted(set(issues), key=str.lower)
    summary = report_group(stage, "Errors", errors)
    log_group(f"[{stage}] Ignored logs", sorted(set(ignored), key=str.lower))
    append_step_summary(format_summary(title, summary, len(errors)))
