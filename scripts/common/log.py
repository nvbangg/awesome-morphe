import os
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path


def format_elapsed(started_at: float) -> str:
    elapsed = max(0.0, time.perf_counter() - started_at)
    rounded_tenths = round(elapsed, 1)
    if rounded_tenths < 60:
        return f"{rounded_tenths:.1f}s"
    minutes, seconds = divmod(round(elapsed), 60)
    return f"{minutes}m {seconds}s"


def _sanitize_log_line(line: str, *, escape_command: bool = False) -> str:
    cleaned = " ".join(line.splitlines()).strip()
    if escape_command and cleaned.startswith("::"):
        return cleaned.replace("::", ": :", 1)
    return cleaned


@contextmanager
def log_block(title: str) -> Generator[None]:
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    safe_title = _sanitize_log_line(title)
    print(f"::group::{safe_title}" if in_ci else safe_title, flush=True)
    try:
        yield
    finally:
        if in_ci:
            print("::endgroup::", flush=True)


def log_group(title: str, lines: Sequence[str]) -> None:
    if not lines:
        return
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    prefix = "" if in_ci else "  "
    with log_block(f"{title} ({len(lines)})"):
        print("\n".join(f"{prefix}{_sanitize_log_line(line, escape_command=in_ci)}" for line in lines))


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
