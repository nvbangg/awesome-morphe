from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

import main as sync
from common.files import load_json, save_json
from common.summary import append_step_summary

TODAY = "2026-12-01"
PREVIOUS_DAY = "2026-11-30"


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[MagicMock, MagicMock, MagicMock, MagicMock]:
    tasks = MagicMock()
    client = MagicMock()
    git_status = MagicMock(return_value=b" M data/state.json\n")
    summary = MagicMock()
    clock = MagicMock()
    clock.now.return_value = datetime(2026, 12, 1, 9, tzinfo=UTC)
    monkeypatch.setattr(sync, "datetime", clock)
    tasks.discover.return_value = 0
    tasks.update.return_value = 0
    tasks.fetch.return_value = 1
    monkeypatch.setattr(sync, "STATE_PATH", tmp_path / "state.json")
    save_json(sync.STATE_PATH, {"lastDaily": TODAY, "nextRepoGroup": 0, "appHashes": {}, "history": {}})
    monkeypatch.setattr(sync.discover, "run", tasks.discover)
    monkeypatch.setattr(sync.fetch, "fetch_all_repos", tasks.fetch)
    monkeypatch.setattr(sync.update, "run", tasks.update)
    monkeypatch.setattr(sync.telegram, "send_notification", tasks.telegram)
    monkeypatch.setattr(sync.http, "HTTP_CLIENT", client)
    monkeypatch.setattr(sync.subprocess, "check_output", git_status)
    tasks.audit.return_value = "Audit"
    tasks.find_projects.return_value = "Projects"
    monkeypatch.setattr(sync.audit_readme, "audit_repos_and_links", tasks.audit)
    monkeypatch.setattr(sync.find_projects, "run", tasks.find_projects)
    monkeypatch.setattr(sync, "append_step_summary", summary)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    return tasks, git_status, client, summary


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
    tasks, git_status, _client, summary = pipeline
    state = load_json(sync.STATE_PATH)
    if last_daily is None:
        state.pop("lastDaily")
    else:
        state["lastDaily"] = last_daily
    save_json(sync.STATE_PATH, state)
    assert sync.main(arguments) == 0
    assert tasks.mock_calls == [call.audit(), call.find_projects(), call.discover(), call.fetch(0), call.update(daily)]
    expected_mode = "daily" if daily else "normal"
    output = dict(line.split("=", 1) for line in (tmp_path / "output").read_text(encoding="utf-8").splitlines())
    assert output == {
        "mode": expected_mode,
        "updated": "true",
        "commit_message": f"Update history ({TODAY})" if daily else "Sync bundles",
    }
    final_state = load_json(sync.STATE_PATH)
    assert final_state["nextRepoGroup"] == 1
    assert final_state["lastDaily"] == (TODAY if daily else last_daily)
    assert summary.call_args_list[0] == call(f"# Mode: {expected_mode.title()}")
    report = summary.call_args_list[1].args[0]
    assert report.index("Audit") < report.index("Projects")
    assert summary.call_count == 2
    git_status.assert_called_once_with(
        ["git", "status", "--porcelain", "--", "data/", "web/public/"], cwd=sync.ROOT_DIR
    )


@pytest.mark.parametrize("stage", ("discover", "fetch", "update"))
def test_sync_failure_stops_without_marking_daily_success_or_publishing_outputs(stage, pipeline, tmp_path) -> None:
    tasks, git_status, client, _summary = pipeline
    state = {"lastDaily": PREVIOUS_DAY, "nextRepoGroup": 0, "appHashes": {}, "history": {}}
    save_json(sync.STATE_PATH, state)
    if stage == "fetch":
        tasks.fetch.side_effect = RuntimeError("Fetch failed")
        with pytest.raises(RuntimeError, match="Fetch failed"):
            sync.main(["--daily"])
    else:
        getattr(tasks, stage).return_value = 1
        assert sync.main(["--daily"]) == 1
    stages = ["discover", "fetch", "update"]
    assert [task[0] for task in tasks.mock_calls] == ["audit", "find_projects"] + stages[: stages.index(stage) + 1]
    assert load_json(sync.STATE_PATH) == {**state, "nextRepoGroup": 1 if stage == "update" else 0}
    assert not (tmp_path / "output").exists()
    git_status.assert_not_called()
    client.__exit__.assert_called_once()


@pytest.mark.parametrize(
    "arguments,expected",
    (
        (["audit-readme"], call.audit()),
        (["find-projects"], call.find_projects()),
        (["discover"], call.discover()),
        (["fetch"], call.fetch(0)),
        (["update"], call.update(False)),
        (["update", "--normal"], call.update(False)),
        (["--normal", "update"], call.update(False)),
        (["update", "--daily"], call.update(True)),
        (["--daily", "update"], call.update(True)),
        (["telegram", "Custom title", "notification.md"], call.telegram("Custom title", Path("notification.md"))),
    ),
)
def test_selected_task_runs_alone_without_auto_mode_or_sync_outputs(arguments, expected, pipeline, tmp_path) -> None:
    tasks, git_status, _client, summary = pipeline
    state = {"lastDaily": PREVIOUS_DAY, "nextRepoGroup": 0, "appHashes": {}, "history": {}}
    save_json(sync.STATE_PATH, state)
    assert sync.main(arguments) == 0
    assert tasks.mock_calls == [expected]
    assert load_json(sync.STATE_PATH) == {**state, "nextRepoGroup": 1 if expected[0] == "fetch" else 0}
    assert not (tmp_path / "output").exists()
    assert not any(str(item.args[0]).startswith("# Mode:") for item in summary.call_args_list)
    git_status.assert_not_called()


@pytest.mark.parametrize(
    "arguments",
    (
        ["--normal", "--daily"],
        ["--normal", "update", "--daily"],
        ["--daily", "update", "--normal"],
        ["fetch", "--daily"],
        ["--daily", "fetch"],
        ["--normal", "fetch"],
        ["--daily", "discover"],
    ),
)
def test_conflicting_or_unsupported_mode_flags_stop_before_running_tasks(arguments, pipeline) -> None:
    tasks, _git_status, client, _summary = pipeline
    with pytest.raises(SystemExit) as error:
        sync.main(arguments)
    assert error.value.code == 2
    assert not tasks.mock_calls
    client.__enter__.assert_not_called()


def test_group_rotation_without_data_changes_still_runs_update(pipeline) -> None:
    tasks, _git_status, _client, _summary = pipeline
    tasks.fetch.side_effect = lambda group: (group + 1) % 2
    for expected_group in (1, 0, 1):
        assert sync.main([]) == 0
        assert load_json(sync.STATE_PATH)["nextRepoGroup"] == expected_group
    assert tasks.fetch.call_args_list == [call(0), call(1), call(0)]
    assert tasks.update.call_args_list == [call(False)] * 3


def test_group_is_saved_before_update_and_daily_marker_preserves_new_state(pipeline) -> None:
    tasks, _git_status, _client, _summary = pipeline
    new_hashes = {"github:1": {"app": "new-hash"}}
    new_history = {"github:1": {"app": ["New patch"]}}

    def update(daily):
        state = load_json(sync.STATE_PATH)
        assert state["nextRepoGroup"] == 1
        state.update(appHashes=new_hashes, history=new_history)
        save_json(sync.STATE_PATH, state)
        return 0

    tasks.update.side_effect = update
    assert sync.main(["--daily"]) == 0
    assert load_json(sync.STATE_PATH) == {
        "lastDaily": TODAY,
        "nextRepoGroup": 1,
        "appHashes": new_hashes,
        "history": new_history,
    }
    assert list(load_json(sync.STATE_PATH)) == ["lastDaily", "nextRepoGroup", "appHashes", "history"]


def test_final_change_check_can_skip_empty_commit_without_skipping_update(pipeline, tmp_path) -> None:
    tasks, git_status, _client, _summary = pipeline
    tasks.fetch.return_value = 0
    git_status.return_value = b""
    assert sync.main(["--normal"]) == 0
    tasks.update.assert_called_once_with(False)
    assert "updated=false\n" in (tmp_path / "output").read_text(encoding="utf-8")


def test_local_sync_does_not_require_git_output(pipeline, monkeypatch) -> None:
    tasks, git_status, _client, _summary = pipeline
    monkeypatch.delenv("GITHUB_OUTPUT")
    assert sync.main(["--normal"]) == 0
    tasks.update.assert_called_once_with(False)
    git_status.assert_not_called()


def test_full_sync_summary_starts_with_resolved_mode(pipeline, monkeypatch, tmp_path) -> None:
    summary_path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))
    monkeypatch.setattr(sync, "append_step_summary", append_step_summary)
    assert sync.main(["--normal"]) == 0
    report = summary_path.read_text(encoding="utf-8")
    assert report.startswith("# Mode: Normal\n")
    assert report.count("# Mode:") == 1
    assert report.index("Audit") < report.index("Projects")
