import os
from collections.abc import Iterable
from pathlib import Path
from typing import Literal


def log_group(title: str, lines: Iterable[str]) -> None:
    items = list(lines)
    if not items:
        return
    header = f"{title} ({len(items)})"
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::group::{header}")
        for line in items:
            print(line)
        print("::endgroup::")
    else:
        print(header)
        for line in items:
            print(f"  {line}")


def format_summary_section(
    title: str,
    content: str,
    result_count: int | None = None,
    heading_level: int | None = 3,
    display: Literal["normal", "details"] = "details",
) -> str:
    label = title if result_count is None else f"{title} ({result_count})"
    if display != "normal":
        heading = f"<h{heading_level}>{label}</h{heading_level}>" if heading_level else label
        return f"<details>\n<summary>{heading}</summary>\n\n{content}\n\n</details>"
    heading = f"{'#' * heading_level} {label}" if heading_level else label
    return f"{heading}\n\n{content}"


def append_step_summary(markdown_content: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and (content := markdown_content.strip()):
        with Path(summary_path).open("a", encoding="utf-8") as file:
            file.write(content + "\n\n")
