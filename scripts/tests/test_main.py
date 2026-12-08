from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest
from pydantic import ValidationError

import main as sync
from common.files import load_json, save_json
from common.models import SourceObservations

TODAY = "2026-12-01"
PREVIOUS_DAY = "2026-11-30"


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[MagicMock, MagicMock]:
    tasks = MagicMock()
    tasks.discover.return_value = ({"https://github.com/owner/found"}, {"codeberg.org"})
    client = MagicMock()
    clock = MagicMock()
    clock.now.return_value = datetime(2026, 12, 1, 9, tzinfo=UTC)
    monkeypatch.setattr(sync, "datetime", clock)
    tasks.fetch.side_effect = sync.fetch.run
    monkeypatch.setattr(sync, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(sync.fetch, "STATE_PATH", sync.STATE_PATH)
    save_json(sync.STATE_PATH, {"lastDaily": TODAY, "nextRepoGroup": 0, "appHashes": {}, "history": {}})
    monkeypatch.setattr(sync.discover, "run", tasks.discover)
    monkeypatch.setattr(
        sync.fetch,
        "fetch_all_repos",
        MagicMock(return_value=({"https://github.com/owner/download"}, {"https://github.com/owner/timeout"})),
    )
    monkeypatch.setattr(sync.fetch, "run", tasks.fetch)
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
    observations = SourceObservations(
        {"https://github.com/owner/found", "https://github.com/owner/download"},
        {"codeberg.org"},
        {"https://github.com/owner/timeout"},
    )
    assert tasks.mock_calls == [
        call.audit(),
        call.find_projects(),
        call.discover(),
        call.fetch(),
        call.update(daily, observations),
    ]
    expected_mode = "daily" if daily else "normal"
    output = dict(line.split("=", 1) for line in (tmp_path / "output").read_text(encoding="utf-8").splitlines())
    assert output["mode"] == expected_mode
    assert output["commit_message"]
    final_state = load_json(sync.STATE_PATH)
    assert final_state["nextRepoGroup"] == 1
    assert final_state["lastDaily"] == (TODAY if daily else last_daily)


@pytest.mark.parametrize("stage", ("discover", "fetch", "update"))
def test_sync_failure_stops_without_marking_daily_success_or_publishing_outputs(stage, pipeline, tmp_path) -> None:
    tasks, client = pipeline
    state = {"lastDaily": PREVIOUS_DAY, "nextRepoGroup": 0, "appHashes": {}, "history": {}}
    save_json(sync.STATE_PATH, state)
    getattr(tasks, stage).side_effect = RuntimeError("Sync failed")
    with pytest.raises(RuntimeError, match="Sync failed"):
        sync.main(["--daily"])
    stages = ["discover", "fetch", "update"]
    assert [task[0] for task in tasks.mock_calls] == ["audit", "find_projects"] + stages[: stages.index(stage) + 1]
    assert load_json(sync.STATE_PATH) == {**state, "nextRepoGroup": 1 if stage == "update" else 0}
    assert not (tmp_path / "output").exists()
    client.__exit__.assert_called_once()


@pytest.mark.parametrize(
    "arguments,expected",
    (
        (["audit-readme"], call.audit()),
        (["find-projects"], call.find_projects()),
        (["discover"], call.discover()),
        (["fetch"], call.fetch()),
        (["update"], call.update(False)),
        (["update", "--daily"], call.update(True)),
        (["--daily", "update"], call.update(True)),
        (["telegram"], call.telegram(None, sync.WHATS_NEW_PATH)),
        (["telegram", "Custom title", "notification.md"], call.telegram("Custom title", Path("notification.md"))),
    ),
)
def test_selected_task_runs_alone_without_auto_mode_or_sync_outputs(arguments, expected, pipeline, tmp_path) -> None:
    tasks, _client = pipeline
    state = {"lastDaily": PREVIOUS_DAY, "nextRepoGroup": 0, "appHashes": {}, "history": {}}
    save_json(sync.STATE_PATH, state)
    assert sync.main(arguments) == 0
    assert tasks.mock_calls == [expected]
    assert load_json(sync.STATE_PATH) == {**state, "nextRepoGroup": 1 if expected[0] == "fetch" else 0}
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    "arguments",
    (
        ["--normal", "--daily"],
        ["update", "--normal"],
        ["--normal", "update"],
        ["--normal", "update", "--daily"],
        ["--daily", "update", "--normal"],
        ["fetch", "--daily"],
        ["--daily", "fetch"],
        ["--normal", "fetch"],
        ["--daily", "discover"],
    ),
)
def test_conflicting_or_unsupported_mode_flags_stop_before_running_tasks(arguments, pipeline) -> None:
    tasks, client = pipeline
    with pytest.raises(SystemExit) as error:
        sync.main(arguments)
    assert error.value.code == 2
    assert not tasks.mock_calls
    client.__enter__.assert_not_called()


def test_missing_state_stops_before_running_tasks(pipeline) -> None:
    tasks, client = pipeline
    sync.STATE_PATH.unlink()
    with pytest.raises(ValidationError):
        sync.main([])
    assert not tasks.mock_calls
    assert not sync.STATE_PATH.exists()
    client.__exit__.assert_called_once()


def test_group_is_saved_before_update_and_daily_marker_preserves_new_state(pipeline) -> None:
    tasks, _client = pipeline
    state = dict(reversed(load_json(sync.STATE_PATH).items()))
    save_json(sync.STATE_PATH, state)
    new_hashes = {"github:1": {"app": "new-hash"}}
    new_history = {"github:1": {"app": ["New patch"]}}

    def update(_daily, _observations):
        state = load_json(sync.STATE_PATH)
        assert state["nextRepoGroup"] == 1
        state.update(appHashes=new_hashes, history=new_history)
        save_json(sync.STATE_PATH, state)

    tasks.update.side_effect = update
    assert sync.main(["--daily"]) == 0
    assert load_json(sync.STATE_PATH) == {
        "lastDaily": TODAY,
        "nextRepoGroup": 1,
        "appHashes": new_hashes,
        "history": new_history,
    }
    assert list(load_json(sync.STATE_PATH)) == list(state)


def test_local_sync_does_not_write_workflow_outputs(pipeline, monkeypatch, tmp_path) -> None:
    tasks, _client = pipeline
    monkeypatch.delenv("GITHUB_OUTPUT")
    assert sync.main(["--normal"]) == 0
    assert tasks.update.call_args.args[0] is False
    assert not (tmp_path / "output").exists()
