import os
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def log_block(title: str) -> Generator[None]:
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    print(f"::group::{title}" if in_ci else title, flush=True)
    try:
        yield
    finally:
        if in_ci:
            print("::endgroup::", flush=True)


def log_group(title: str, lines: Iterable[str]) -> None:
    items = list(lines)
    if not items:
        return
    prefix = "" if os.environ.get("GITHUB_ACTIONS") == "true" else "  "
    with log_block(f"{title} ({len(items)})"):
        for line in items:
            print(f"{prefix}{line}")


def format_summary_section(
    title: str,
    content: str,
    result_count: int | None = None,
    heading_level: int | None = 2,
    details: bool = False,
) -> str:
    label = title if result_count is None else f"{title} ({result_count})"
    if heading_level is not None:
        label = f"<h{heading_level}>{label}</h{heading_level}>" if details else f"{'#' * heading_level} {label}"
    if details:
        return f"<details>\n<summary>{label}</summary>\n\n{content}\n\n</details>"
    return f"{label}\n\n{content}"


def report_group(stage: str, title: str, lines: Iterable[str], *, details: bool = False) -> str:
    items = list(lines)
    if not items:
        return ""
    log_group(f"[{stage}] {title}", items)
    content = "\n".join(f"- {item}" for item in items)
    if details:
        return format_summary_section(title, content, len(items), heading_level=None, details=True)
    return content


def append_step_summary(markdown_content: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and (content := markdown_content.strip()):
        with Path(summary_path).open("a", encoding="utf-8") as file:
            file.write(content + "\n\n")
