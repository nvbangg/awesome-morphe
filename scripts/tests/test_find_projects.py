from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest

import find_projects
from common.files import load_json, save_json


@pytest.mark.parametrize(
    "readme_status,expected",
    (
        (200, True),
        (404, False),
        (403, False),
        ("network", False),
    ),
)
def test_project_checks_only_readme_on_default_branch(readme_status, expected, block_network) -> None:
    def open_url(request):
        assert request.method == "HEAD"
        assert str(request.url) == "https://raw.githubusercontent.com/owner/project/develop/README.md"
        if readme_status == "network":
            raise httpx2.ConnectError("DNS lookup failed", request=request)
        return httpx2.Response(readme_status)

    block_network.side_effect = open_url
    assert find_projects.is_valid_candidate({"full_name": "owner/project", "default_branch": "develop"}) == expected
    block_network.assert_called_once()


def test_filter_excludes_known_projects_and_sources_without_confusing_hosts(tmp_path, monkeypatch) -> None:
    projects_path = tmp_path / "projects.json"
    repos_path = tmp_path / "repos.json"
    save_json(
        projects_path,
        {
            "readmeRepos": ["https://github.com/owner/known"],
            "excludedRepos": {"github:3": "https://github.com/owner/old-excluded"},
            "newRepos": {},
            "readmeLinks": [],
        },
    )
    save_json(
        repos_path,
        {
            "sources": {
                "https://github.com/owner/bundle": {},
                "https://github.com/owner/old-disabled": {"id": "github:4", "disabled": True},
                "https://codeberg.org/owner/project": {},
            },
            "repositories": {},
            "excludedRepos": [],
        },
    )
    monkeypatch.setattr(find_projects, "PROJECTS_JSON_PATH", projects_path)
    monkeypatch.setattr(find_projects, "REPOS_JSON_PATH", repos_path)
    candidates = [
        {"id": repo_id, "full_name": name, "html_url": f"https://github.com/{name}"}
        for repo_id, name in (
            (1, "Owner/Bundle"),
            (2, "owner/known"),
            (3, "owner/renamed-excluded"),
            (4, "owner/renamed-disabled"),
            (5, "owner/project"),
        )
    ]
    assert find_projects.filter_repos(candidates) == [candidates[-1]]


def test_only_verified_projects_are_exported(tmp_path: Path) -> None:
    candidates = [
        {"id": 10, "full_name": "owner/valid", "html_url": "https://github.com/owner/valid"},
        {
            "id": 20,
            "full_name": "owner/rejected",
            "html_url": "https://github.com/owner/rejected",
        },
    ]
    output_path = tmp_path / "projects.json"
    saved = {
        "newRepos": {"github:99": "https://github.com/owner/saved-project"},
        "excludedRepos": {
            "github:2": "https://github.com/owner/last",
            "github:1": "https://github.com/owner/first",
        },
        "readmeRepos": ["https://github.com/owner/zebra", "https://github.com/owner/alpha"],
        "readmeLinks": ["https://example.com/second", "https://example.com/first"],
    }
    save_json(output_path, saved)
    with (
        patch.multiple(
            find_projects,
            ROOT_DIR=tmp_path,
            PROJECTS_JSON_PATH=output_path,
        ),
        patch.object(
            find_projects,
            "is_valid_candidate",
            side_effect=lambda repo: repo["full_name"] == "owner/valid",
        ),
    ):
        report = find_projects.verify_and_export_repos(candidates)
    assert load_json(output_path) == {
        **saved,
        "newRepos": {
            "github:99": "https://github.com/owner/saved-project",
            "github:10": "https://github.com/owner/valid",
        },
    }
    assert "https://github.com/owner/valid" in report
    assert "https://github.com/owner/rejected" not in report


def test_no_candidates_preserves_saved_project_file(tmp_path: Path) -> None:
    output_path = tmp_path / "projects.json"
    save_json(
        output_path,
        {
            "readmeRepos": [],
            "readmeLinks": [],
            "newRepos": {"github:99": "https://github.com/owner/saved-project"},
            "excludedRepos": {},
        },
    )
    saved_content = output_path.read_bytes()
    with patch.object(find_projects, "PROJECTS_JSON_PATH", output_path):
        find_projects.verify_and_export_repos([])
    assert output_path.read_bytes() == saved_content
