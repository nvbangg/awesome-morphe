import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import add_bundle
from common.constants import ROOT_DIR
from infrastructure import github_issues
from infrastructure.files import load_json, save_json

REPO_SLUG = "nvbangg/awesome-morphe"


def make_issue(number: int, body: str, comments: int = 0, **extra: object) -> dict:
    return {
        "number": number,
        "html_url": f"https://github.com/{REPO_SLUG}/issues/{number}",
        "body": body,
        "comments": comments,
        **extra,
    }


@pytest.mark.parametrize(
    "body,expected",
    (
        ("Please add https://github.com/owner/repo", (False, None)),
        (
            "### Repository URL\n\ngithub.com/Owner/Repo/tree/dev\n\n### Description\n\nSee https://github.com/other/repo",
            (True, ("github", "Owner/Repo")),
        ),
        ("### Repository URL\n\nhttps://gitlab.com/group/sub/repo/-/releases\n", (True, ("gitlab", "group/sub/repo"))),
        ("### Repository URL\n\nhttps://example.com/owner/repo\n", (True, None)),
        ("### Repository URL\n\nhttps://github.com/owner/a https://github.com/owner/b\n", (True, None)),
        ("### Repository URL\n\nhttps://gitlab.com/api/v4/projects/a%2Fb%0Ainjected=1\n", (True, None)),
        ("### Repository URL\n\nhttps://codeberg.org/../users\n", (True, None)),
    ),
)
def test_extract_repo_url_reads_only_form_section(body, expected) -> None:
    assert add_bundle._extract_repo_url(body) == expected


def test_add_bundle_batches_new_issues_and_deduplicates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom_path = tmp_path / "custom.json"
    sources_path = tmp_path / "sources.json"
    output_path = tmp_path / "output"
    save_json(custom_path, {"https://github.com/owner/existing": {"disabled": True}})
    save_json(sources_path, {})
    monkeypatch.setattr(add_bundle, "CUSTOM_JSON_PATH", custom_path)
    monkeypatch.setattr(add_bundle, "SOURCES_JSON_PATH", sources_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO_SLUG)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_path))

    issues = [
        make_issue(10, "Blank issue"),
        make_issue(11, "### Repository URL\n\nhttps://github.com/Owner/Alpha\n"),
        make_issue(12, "### Repository URL\n\nhttps://github.com/owner/alpha/tree/dev\n"),
        make_issue(13, "### Repository URL\n\nhttps://gitlab.com/group/beta\n"),
        make_issue(14, "### Repository URL\n\nhttps://github.com/owner/pr\n", pull_request={}),
    ]
    calls: list[tuple[str, str, dict | None]] = []

    def fake_api(path: str, method: str = "GET", payload: dict | None = None):
        calls.append((method, path, payload))
        return issues if method == "GET" and "/issues?" in path else {}

    with patch.object(github_issues, "_github_api", side_effect=fake_api):
        add_bundle.run()

    saved = load_json(custom_path)
    assert set(saved) == {
        "https://github.com/owner/existing",
        "https://github.com/Owner/Alpha",
        "https://gitlab.com/group/beta",
    }
    assert saved["https://github.com/Owner/Alpha"] == {"request": f"https://github.com/{REPO_SLUG}/issues/11"}
    output = output_path.read_text(encoding="utf-8")
    assert "closes #11" in output and "closes #13" in output
    assert ("PATCH", f"/{REPO_SLUG}/issues/12", {"state": "closed", "state_reason": "completed"}) in calls
    assert not any(path.startswith(f"/{REPO_SLUG}/issues/10") for _, path, _ in calls)
    assert not any(
        method == "POST" and path in (f"/{REPO_SLUG}/issues/11/comments", f"/{REPO_SLUG}/issues/13/comments")
        for method, path, _ in calls
    )


def test_add_bundle_skips_existing_disabled_and_invalid_without_modifying_custom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_path = tmp_path / "custom.json"
    sources_path = tmp_path / "sources.json"
    initial_custom = {
        "https://github.com/owner/disabled": {"disabled": True, "note": "Archived"},
        "https://gitlab.com/blocked-owner": {"disabled": True},
    }
    save_json(custom_path, initial_custom)
    save_json(
        sources_path,
        {
            "https://github.com/owner/existing": {"id": "github:1"},
            "https://github.com/owner/excluded": {"disabled": True, "note": "Not a patch bundle"},
        },
    )
    monkeypatch.setattr(add_bundle, "CUSTOM_JSON_PATH", custom_path)
    monkeypatch.setattr(add_bundle, "SOURCES_JSON_PATH", sources_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO_SLUG)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")

    issues = [
        make_issue(20, "### Repository URL\n\nhttps://github.com/owner/existing\n"),
        make_issue(21, "### Repository URL\n\nhttps://github.com/owner/disabled\n"),
        make_issue(22, "### Repository URL\n\nhttps://gitlab.com/blocked-owner/repo\n"),
        make_issue(23, "### Repository URL\n\nhttps://github.com/owner/excluded\n"),
        make_issue(24, "### Repository URL\n\nhttps://example.org/unsupported\n"),
    ]
    posted: dict[int, str] = {}
    closed: list[int] = []

    def fake_api(path: str, method: str = "GET", payload: dict | None = None):
        if method == "GET" and "/issues?" in path:
            return issues
        if method == "POST" and path.endswith("/comments"):
            assert payload is not None
            posted[int(path.split("/issues/")[1].split("/")[0])] = payload["body"]
        elif method == "PATCH" and "/issues/" in path:
            closed.append(int(path.rsplit("/", 1)[1]))
        return {}

    with patch.object(github_issues, "_github_api", side_effect=fake_api):
        add_bundle.run()

    assert load_json(custom_path) == initial_custom
    assert closed == [20]
    assert set(posted) == {20, 21, 22, 23, 24}
    assert "Archived" in posted[21]
    assert "Not a patch bundle" in posted[23]


def test_upsert_comment_avoids_duplicates_and_updates_when_changed() -> None:
    calls: list[tuple[str, str]] = []
    existing_body = f"{github_issues.BOT_COMMENT_MARKER}\nold"
    comments = [
        {"id": 97, "user": None, "body": existing_body},
        {"id": 98, "user": {"login": "someone"}, "body": f"> {existing_body}"},
        {"id": 99, "user": {"login": github_issues.BOT_COMMENT_AUTHOR}, "body": existing_body},
    ]

    def fake_api(path: str, method: str = "GET", **_kwargs: object):
        calls.append((method, path))
        return comments if method == "GET" else {}

    with patch.object(github_issues, "_github_api", side_effect=fake_api):
        github_issues.upsert_comment(REPO_SLUG, 30, "old")
        github_issues.upsert_comment(REPO_SLUG, 30, "new", update_only=True)

    assert calls == [
        ("GET", f"/{REPO_SLUG}/issues/30/comments?per_page={github_issues.ISSUES_PAGE_SIZE}"),
        ("GET", f"/{REPO_SLUG}/issues/30/comments?per_page={github_issues.ISSUES_PAGE_SIZE}"),
        ("PATCH", f"/{REPO_SLUG}/issues/comments/99"),
    ]


def _sparse_checkout_paths(workflow_path: Path) -> list[str]:
    paths: list[str] = []
    in_sparse_block = False
    block_indent = 0
    for line in workflow_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not in_sparse_block:
            if stripped == "sparse-checkout: |":
                in_sparse_block = True
                block_indent = len(line) - len(line.lstrip())
            continue
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= block_indent:
            break
        paths.append(stripped)
    return paths


def test_workflow_sparse_checkout_imports_add_bundle_with_stdlib_only(tmp_path: Path) -> None:
    workflow_path = ROOT_DIR / ".github" / "workflows" / "add-bundle.yml"
    paths = _sparse_checkout_paths(workflow_path)
    assert paths
    for relative in paths:
        source = ROOT_DIR / relative
        target = tmp_path / relative
        assert source.exists(), f"Missing sparse-checkout path: {relative}"
        if source.is_dir():
            shutil.copytree(
                source,
                target,
                ignore=shutil.ignore_patterns(
                    "__pycache__", ".venv", ".ruff_cache", ".pytest_cache", ".env", "temp", "*.egg-info"
                ),
            )
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

    result = subprocess.run(
        [
            sys.executable,
            "-S",
            "-c",
            (
                "import sys; sys.path.insert(0, '.'); import add_bundle; "
                "assert add_bundle._extract_repo_url('### Repository URL\\nhttps://github.com/owner/repo') "
                "== (True, ('github', 'owner/repo'))"
            ),
        ],
        cwd=tmp_path / "scripts",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
