from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest

from application.ports import ProjectCandidate
from cli import projects as find_projects
from infrastructure import projects as repository_search
from infrastructure import readme
from infrastructure.files import load_json, save_json


def make_candidate(
    repo_id: int,
    full_name: str,
    *,
    default_branch: str = "main",
    stars: int = 0,
    description: str = "",
    created_at: str = "2026-01-01",
    pushed_at: str = "2026-01-02",
) -> ProjectCandidate:
    return ProjectCandidate(
        id=f"github:{repo_id}",
        name=full_name.rsplit("/", 1)[-1],
        full_name=full_name,
        stars=stars,
        description=description,
        created_at=created_at,
        pushed_at=pushed_at,
        url=f"https://github.com/{full_name}",
        default_branch=default_branch,
    )


@pytest.mark.parametrize(
    "readme_status,expected",
    (
        (200, True),
        (404, False),
        (403, None),
        ("network", None),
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
    candidate = make_candidate(1, "owner/project", default_branch="develop")
    assert repository_search._check_readme(candidate) == expected
    block_network.assert_called_once()


def test_filter_excludes_known_projects_and_sources_without_confusing_hosts(tmp_path, monkeypatch) -> None:
    projects_path = tmp_path / "projects.json"
    sources_path = tmp_path / "sources.json"
    readme_path = tmp_path / "README.md"
    readme_path.write_text("[Known](https://github.com/owner/known)", encoding="utf-8")
    save_json(
        projects_path,
        {
            "excluded": {"github:3": "https://github.com/owner/old-excluded"},
            "new": {},
        },
    )
    save_json(
        sources_path,
        {
            "https://github.com/owner/bundle": {},
            "https://github.com/owner/old-disabled": {"id": "github:4", "disabled": True},
            "https://codeberg.org/owner/project": {},
        },
    )
    monkeypatch.setattr(find_projects, "PROJECTS_JSON_PATH", projects_path)
    monkeypatch.setattr(find_projects, "SOURCES_JSON_PATH", sources_path)
    monkeypatch.setattr(readme, "README_PATH", readme_path)
    candidates = [
        make_candidate(repo_id, name)
        for repo_id, name in (
            (1, "Owner/Bundle"),
            (2, "owner/known"),
            (3, "owner/renamed-excluded"),
            (4, "owner/renamed-disabled"),
            (5, "owner/project"),
        )
    ]
    assert find_projects._filter_repos(candidates) == [candidates[-1]]
    assert find_projects._filter_repos(
        candidates,
        sources={"https://github.com/owner/bundle": {}, "https://github.com/owner/old-disabled": {"id": "github:4"}},
        readme_repos=["https://github.com/owner/known"],
    ) == [candidates[-1]]


@pytest.mark.parametrize("rejected_check", (False, None))
def test_verified_projects_replace_saved_results(tmp_path: Path, rejected_check) -> None:
    candidates = [
        make_candidate(10, "owner/valid"),
        make_candidate(20, "owner/rejected"),
    ]
    output_path = tmp_path / "projects.json"
    saved = {
        "new": {"github:99": "https://github.com/owner/saved-project"},
        "excluded": {
            "github:2": "https://github.com/owner/last",
            "github:1": "https://github.com/owner/first",
        },
    }
    save_json(output_path, saved)
    with (
        patch.object(find_projects, "PROJECTS_JSON_PATH", output_path),
        patch.object(
            repository_search,
            "_check_readme",
            side_effect=lambda repo: True if repo.full_name == "owner/valid" else rejected_check,
        ),
    ):
        find_projects._verify_and_export_repos(candidates, len(candidates))
    if rejected_check is None:
        assert load_json(output_path) == saved
        return
    assert load_json(output_path) == {
        **saved,
        "new": {"github:10": "https://github.com/owner/valid"},
    }


def test_search_repos_maps_github_items_to_project_candidates(block_network) -> None:
    block_network.side_effect = [
        httpx2.Response(
            200,
            json={
                "items": [
                    {
                        "id": 42,
                        "name": "morphe-tool",
                        "full_name": "owner/morphe-tool",
                        "stargazers_count": 12,
                        "description": "Standalone tool",
                        "created_at": "2026-02-01T10:00:00Z",
                        "pushed_at": "2026-02-05T12:30:00Z",
                        "html_url": "https://github.com/owner/morphe-tool",
                        "default_branch": "develop",
                    }
                ],
                "total_count": 1,
            },
        )
    ]
    assert repository_search.search_repos(["morphe"]) == [
        ProjectCandidate(
            id="github:42",
            name="morphe-tool",
            full_name="owner/morphe-tool",
            stars=12,
            description="Standalone tool",
            created_at="2026-02-01",
            pushed_at="2026-02-05",
            url="https://github.com/owner/morphe-tool",
            default_branch="develop",
        )
    ]


@pytest.mark.parametrize("search_failed", (False, True))
def test_project_search_replaces_results_only_on_success(
    tmp_path: Path, monkeypatch, block_network, search_failed
) -> None:
    output_path = tmp_path / "projects.json"
    readme_path = tmp_path / "README.md"
    readme_path.write_text("", encoding="utf-8")
    save_json(
        output_path,
        {
            "new": {"github:99": "https://github.com/owner/saved-project"},
            "excluded": {},
        },
    )
    monkeypatch.setattr(find_projects, "PROJECTS_JSON_PATH", output_path)
    monkeypatch.setattr(readme, "README_PATH", readme_path)
    monkeypatch.setattr(repository_search, "build_queries", lambda: ["morphe", "user:owner"])
    block_network.side_effect = [
        httpx2.Response(200, json={"items": [], "total_count": 0}),
        httpx2.Response(429) if search_failed else httpx2.Response(200, json={"items": [], "total_count": 0}),
    ]
    original = load_json(output_path)
    find_projects.run()
    assert load_json(output_path) == (original if search_failed else {**original, "new": {}})
