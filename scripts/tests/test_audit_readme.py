from unittest.mock import patch

import httpx2
import pytest

from application.ports import RepositoryResult
from cli import audit as audit_readme
from domain.repositories import parse_repo_url
from infrastructure import readme


@pytest.fixture
def readme_path(tmp_path, monkeypatch):
    readme_file = tmp_path / "README.md"
    monkeypatch.setattr(audit_readme, "README_PATH", readme_file)
    monkeypatch.setattr(readme, "README_PATH", readme_file)
    return readme_file


@pytest.mark.parametrize("source,code", (("github", 404), ("gitlab", 451)))
def test_audit_reports_unavailable_repositories(source, code, http_error, readme_path) -> None:
    repo_url = f"https://{source}.com/owner/alpha"
    readme_path.write_text(f"[Repository]({repo_url})", encoding="utf-8")
    with (
        patch.object(
            audit_readme,
            "fetch_repositories",
            return_value={repo_url: RepositoryResult({"error": str(code), f"is_{code}": True})},
        ),
        patch.object(audit_readme, "append_step_summary") as summary,
    ):
        assert audit_readme.run() == [repo_url]
    report = "\n".join(call.args[0] for call in summary.call_args_list)
    assert repo_url in report
    assert str(code) in report


def test_audit_continues_after_one_repository_fails(readme_path) -> None:
    failed_url = "https://gitlab.com/owner/failed"
    archived_url = "https://github.com/owner/archived"
    readme_path.write_text(f"- [Failed]({failed_url})\n- [Archived]({archived_url})", encoding="utf-8")
    with (
        patch.object(
            audit_readme,
            "fetch_repositories",
            return_value={
                failed_url: RepositoryResult({"error": "Invalid data"}),
                archived_url: RepositoryResult({"is_archived": True}),
            },
        ),
        patch.object(audit_readme, "append_step_summary") as summary,
    ):
        assert audit_readme.run() == [failed_url, archived_url]
    report = "\n".join(call.args[0] for call in summary.call_args_list)
    assert failed_url in report
    assert archived_url in report


def test_audit_returns_public_repos_and_reports_reachable_hidden_links(readme_path, http_error) -> None:
    github = "https://github.com/owner/project"
    gitlab = "https://gitlab.com/group/subgroup/project"
    codeberg = "https://codeberg.org/owner/project"
    search = "https://codeberg.org/explore/repos?q=morphe"
    guide = f"{github}/blob/main/guide.md"
    raw_guide = "https://raw.githubusercontent.com/owner/project/main/guide.md"
    ready = "https://example.org/ready"
    missing = "https://example.org/missing"
    heading = "https://example.org/heading"
    readme_path.write_text(
        f"# [Heading]({heading})\n\n"
        "- [Jump to section](#section)\n\n"
        f"[![Repo](https://img.shields.io/badge/repo)]({codeberg})\n\n"
        f"<details>\n\n[Guide]({guide})\n\n</details>\n\n"
        f'<a href="{gitlab}">GitLab</a> [Search]({search})\n\n'
        f'<!-- <a href="{ready}">Ready</a>\n\n[Missing]({missing}) [GitHub]({github}) [Duplicate]({codeberg}) -->',
        encoding="utf-8",
    )

    def respond(url):
        if url == missing:
            raise http_error(url, 404)
        return httpx2.Response(200, request=httpx2.Request("GET", url))

    with (
        patch.object(
            audit_readme,
            "fetch_repositories",
            side_effect=lambda urls: {
                url: RepositoryResult({"full_name": repo})
                for url in urls
                if (repo := parse_repo_url(url)[1]) is not None
            },
        ) as fetch_repo,
        patch.object(
            readme,
            "request",
            side_effect=respond,
        ) as check_link,
        patch.object(audit_readme, "append_step_summary") as summary,
    ):
        returned_repos = audit_readme.run()
    assert returned_repos == [codeberg, github, gitlab]
    assert readme.read_readme_repos() == [codeberg, github, gitlab]
    assert sorted(fetch_repo.call_args.args[0]) == sorted((github, gitlab, codeberg))
    assert sorted(call.args[0] for call in check_link.call_args_list) == sorted(
        (heading, raw_guide, search, ready, missing)
    )
    report = summary.call_args.args[0]
    assert ready in report
    assert github in report
    assert codeberg not in report
    assert missing not in report
