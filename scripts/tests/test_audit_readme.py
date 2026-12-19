from unittest.mock import patch

import httpx2
import pytest

import audit_readme
from common import repositories
from common.files import load_json, save_json
from common.models import RepositoryResult


@pytest.fixture
def paths(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    projects = tmp_path / "projects.json"
    monkeypatch.setattr(audit_readme, "README_PATH", readme)
    monkeypatch.setattr(audit_readme, "PROJECTS_JSON_PATH", projects)
    save_json(projects, {"readmeRepos": [], "readmeLinks": [], "newRepos": {}, "excludedRepos": {}})
    return readme, projects


@pytest.mark.parametrize("source,code", (("github", 404), ("gitlab", 451)))
def test_audit_reports_unavailable_repositories(source, code, http_error, paths) -> None:
    repo_url = f"https://{source}.com/owner/alpha"
    paths[0].write_text(f"[Repository]({repo_url})", encoding="utf-8")
    with (
        patch.object(
            audit_readme,
            "fetch_repositories",
            return_value={repo_url: RepositoryResult({"error": str(code), f"is_{code}": True})},
        ),
        patch.object(audit_readme, "append_step_summary") as summary,
    ):
        audit_readme.run()
    report = "\n".join(call.args[0] for call in summary.call_args_list)
    assert repo_url in report
    assert str(code) in report


def test_audit_continues_after_one_repository_fails(paths) -> None:
    failed_url = "https://gitlab.com/owner/failed"
    archived_url = "https://github.com/owner/archived"
    paths[0].write_text(f"- [Failed]({failed_url})\n- [Archived]({archived_url})", encoding="utf-8")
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
        audit_readme.run()
    report = "\n".join(call.args[0] for call in summary.call_args_list)
    assert failed_url in report
    assert archived_url in report


def test_audit_saves_public_targets_and_reports_reachable_hidden_links(paths, http_error) -> None:
    readme, projects_path = paths
    github = "https://github.com/owner/project"
    gitlab = "https://gitlab.com/group/subgroup/project"
    codeberg = "https://codeberg.org/owner/project"
    search = "https://codeberg.org/explore/repos?q=morphe"
    guide = f"{github}/blob/main/guide.md"
    raw_guide = "https://raw.githubusercontent.com/owner/project/main/guide.md"
    ready = "https://example.org/ready"
    missing = "https://example.org/missing"
    heading = "https://example.org/heading"
    readme.write_text(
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
                if (repo := repositories.parse_repo_url(url)[1]) is not None
            },
        ) as fetch_repo,
        patch.object(
            audit_readme,
            "request",
            side_effect=respond,
        ) as check_link,
        patch.object(audit_readme, "append_step_summary") as summary,
    ):
        audit_readme.run()
    projects = load_json(projects_path)
    assert projects["readmeRepos"] == [codeberg, github, gitlab]
    assert projects["readmeLinks"] == [heading, guide, search]
    assert sorted(fetch_repo.call_args.args[0]) == sorted((github, gitlab, codeberg))
    assert sorted(call.args[0] for call in check_link.call_args_list) == sorted(
        (heading, raw_guide, search, ready, missing)
    )
    report = summary.call_args.args[0]
    assert ready in report
    assert github in report
    assert codeberg not in report
    assert missing not in report
