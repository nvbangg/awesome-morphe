from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import ANY, MagicMock, call

import pytest

import main as sync
from common.files import load_json, save_json

TODAY = "2026-12-01"
PREVIOUS_DAY = "2026-11-30"


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[MagicMock, MagicMock]:
    tasks = MagicMock()
    client = MagicMock()
    clock = MagicMock()
    clock.now.return_value = datetime(2026, 12, 1, 9, tzinfo=UTC)
    monkeypatch.setattr(sync, "datetime", clock)
    tasks.fetch_bundles.side_effect = sync.fetch_bundles.run
    tasks.refresh_repos.side_effect = sync.refresh_repos.run
    monkeypatch.setattr(sync, "REPOS_JSON_PATH", tmp_path / "repos.json")
    save_json(sync.REPOS_JSON_PATH, {"repositories": {}, "sources": {}, "excludedRepos": []})
    monkeypatch.setattr(sync, "STATE_PATH", tmp_path / "state.json")
    for module in (sync.fetch_bundles, sync.refresh_repos):
        monkeypatch.setattr(module, "STATE_PATH", sync.STATE_PATH)
        monkeypatch.setattr(module, "REPOS_JSON_PATH", sync.REPOS_JSON_PATH)
    save_json(
        sync.STATE_PATH, {"lastDaily": TODAY, "nextRepoGroup": 0, "nextBundleGroup": 0, "appHashes": {}, "history": {}}
    )
    monkeypatch.setattr(sync.discover, "run", tasks.discover)
    monkeypatch.setattr(sync.fetch_bundles, "fetch_branches", MagicMock())
    monkeypatch.setattr(sync.refresh_repos, "refresh_repositories", MagicMock())
    monkeypatch.setattr(sync.fetch_bundles, "run", tasks.fetch_bundles)
    monkeypatch.setattr(sync.refresh_repos, "run", tasks.refresh_repos)
    monkeypatch.setattr(sync.update, "run", tasks.update)
    monkeypatch.setattr(sync.telegram, "run", tasks.telegram)
    monkeypatch.setattr(sync.http, "HTTP_CLIENT", client)
    monkeypatch.setattr(sync.audit_readme, "run", tasks.audit)
    monkeypatch.setattr(sync.find_projects, "run", tasks.find_projects)
    monkeypatch.setattr(sync, "append_step_summary", MagicMock())
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    return tasks, client


@pytest.mark.parametrize(
    "arguments,last_daily,daily",
    (
        ([], TODAY, False),
        ([], PREVIOUS_DAY, True),
        ([], None, True),
        (["--normal"], PREVIOUS_DAY, False),
        (["--daily"], TODAY, True),
    ),
)
def test_sync_selects_mode_runs_all_stages_and_publishes_outputs(
    arguments, last_daily, daily, pipeline, tmp_path
) -> None:
    tasks, _client = pipeline
    state = load_json(sync.STATE_PATH)
    if last_daily is None:
        state.pop("lastDaily")
    else:
        state["lastDaily"] = last_daily
    save_json(sync.STATE_PATH, state)
    assert sync.main(arguments) == 0
    expected_calls = [
        call.discover(ANY),
        call.fetch_bundles(ANY, ANY),
        call.refresh_repos(ANY, ANY),
        call.update(daily, ANY, ANY),
    ]
    if daily:
        expected_calls.extend([call.audit(), call.find_projects()])
    assert tasks.mock_calls == expected_calls
    output = dict(line.split("=", 1) for line in (tmp_path / "output").read_text(encoding="utf-8").splitlines())
    assert output["mode"] == ("daily" if daily else "normal")
    assert output["commit_message"]
    final_state = load_json(sync.STATE_PATH)
    assert final_state["nextRepoGroup"] == final_state["nextBundleGroup"] == 1
    assert final_state["lastDaily"] == (TODAY if daily else last_daily)


@pytest.mark.parametrize("stage", ("discover", "fetch_bundles", "refresh_repos", "update"))
def test_sync_failure_stops_without_marking_daily_success_or_publishing_outputs(stage, pipeline, tmp_path) -> None:
    tasks, client = pipeline
    state = {"lastDaily": PREVIOUS_DAY, "nextRepoGroup": 0, "nextBundleGroup": 0, "appHashes": {}, "history": {}}
    save_json(sync.STATE_PATH, state)
    getattr(tasks, stage).side_effect = RuntimeError("Sync failed")
    with pytest.raises(RuntimeError):
        sync.main(["--daily"])
    stages = ["discover", "fetch_bundles", "refresh_repos", "update"]
    assert [task[0] for task in tasks.mock_calls] == stages[: stages.index(stage) + 1]
    assert load_json(sync.STATE_PATH) == {
        **state,
        "nextBundleGroup": int(stage in ("refresh_repos", "update")),
        "nextRepoGroup": int(stage == "update"),
    }
    assert not (tmp_path / "output").exists()
    client.__exit__.assert_called_once()


@pytest.mark.parametrize(
    "arguments,expected",
    (
        (["discover"], call.discover()),
        (["fetch-bundles"], call.fetch_bundles()),
        (["refresh-repos"], call.refresh_repos()),
        (["update"], call.update(False)),
        (["update", "--daily"], call.update(True)),
        (["telegram", "Custom title", "notification.md"], call.telegram("Custom title", Path("notification.md"))),
    ),
)
def test_selected_task_runs_alone_without_auto_mode_or_sync_outputs(arguments, expected, pipeline, tmp_path) -> None:
    tasks, _client = pipeline
    state = {"lastDaily": PREVIOUS_DAY, "nextRepoGroup": 0, "nextBundleGroup": 0, "appHashes": {}, "history": {}}
    save_json(sync.STATE_PATH, state)
    assert sync.main(arguments) == 0
    assert tasks.mock_calls == [expected]
    assert load_json(sync.STATE_PATH) == {
        **state,
        "nextBundleGroup": int(expected[0] == "fetch_bundles"),
        "nextRepoGroup": int(expected[0] == "refresh_repos"),
    }
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    "arguments",
    (
        ["--normal", "--daily"],
        ["--normal", "update"],
        ["--daily", "fetch-bundles"],
    ),
)
def test_conflicting_or_unsupported_mode_flags_stop_before_running_tasks(arguments, pipeline) -> None:
    tasks, client = pipeline
    with pytest.raises(SystemExit) as error:
        sync.main(arguments)
    assert error.value.code == 2
    assert not tasks.mock_calls
    client.__enter__.assert_not_called()
