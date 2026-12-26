import io
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from application.fetch import _parse_bundles
from application.ports import BranchFetchResult
from infrastructure import parser
from infrastructure.files import load_json, save_json
from infrastructure.repositories.urls import target_name


class _FakeProcess:
    def __init__(self, stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0) -> None:
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.returncode = returncode
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class TestBundleParser:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context) -> None:
        self.patch_context = patch_context
        self.root = tmp_path
        self.mpp_dir = self.root / "mpp"
        self.mpp_dir.mkdir()
        self.patches_dir = self.root / "patches"
        self.patches_dir.mkdir()
        self.docker_path = "/usr/bin/docker"
        self.patch_context.enter_context(
            patch.multiple(
                parser,
                MPP_DIR=self.mpp_dir,
                PATCHES_DIR=self.patches_dir,
            )
        )
        self.which_docker = self.patch_context.enter_context(
            patch.object(parser.shutil, "which", return_value=self.docker_path)
        )
        self.run_process = self.patch_context.enter_context(
            patch.object(parser.subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
        )
        self.popen_process = self.patch_context.enter_context(patch.object(parser.subprocess, "Popen"))

    def target(
        self,
        repo: str = "owner/alpha",
        branch_name: str = "main",
        source: str = "github",
        *,
        create_mpp: bool = True,
    ) -> BranchFetchResult:
        result = BranchFetchResult(
            source,
            repo,
            branch_name,
            "new-sha",
            status_changed=True,
            needs_parse=True,
            bundle_name=f"{repo} {branch_name}",
        )
        if create_mpp:
            (self.mpp_dir / f"{target_name(result)}.mpp").write_bytes(b"fake-mpp")
        return result

    def valid_payload(self, name: str = "Valid patch") -> bytes:
        return json.dumps({"version": "1.0.0", "patches": [{"name": name}]}).encode("utf-8")

    def test_empty_queue_does_not_launch_docker(self) -> None:
        _parse_bundles([], parser.run_bundle_parser)
        self.which_docker.assert_not_called()
        self.run_process.assert_not_called()
        self.popen_process.assert_not_called()

    def test_missing_docker_fails_closed(self) -> None:
        self.which_docker.return_value = None
        with pytest.raises(RuntimeError, match="Docker"):
            _parse_bundles([self.target()], parser.run_bundle_parser)
        self.run_process.assert_not_called()
        self.popen_process.assert_not_called()

    def test_multiple_targets_pull_image_once_and_run_isolated_containers(self) -> None:
        targets = [
            self.target(),
            self.target(branch_name="dev"),
            self.target("owner/beta", source="gitlab"),
        ]
        docker_commands: list[list[str]] = []

        def launch_docker(command: list[str], *_args: object, **_kwargs: object) -> _FakeProcess:
            docker_commands.append(command)
            return _FakeProcess(stdout=self.valid_payload())

        self.popen_process.side_effect = launch_docker
        _parse_bundles(targets, parser.run_bundle_parser)

        assert [call_item.args[0] for call_item in self.run_process.call_args_list] == [
            [self.docker_path, "pull", parser.DOCKER_PARSER_IMAGE],
        ]

        assert len(docker_commands) == len(targets)
        for command in docker_commands:
            assert command[0] == self.docker_path
            assert "--init" in command
            assert "--network=none" in command
            assert "--read-only" in command
            assert "--cap-drop=ALL" in command
            assert "--security-opt=no-new-privileges" in command
            assert f"--memory={parser.DOCKER_MEMORY_LIMIT}" in command
            assert f"--memory-swap={parser.DOCKER_MEMORY_LIMIT}" in command
            assert f"--cpus={parser.DOCKER_CPU_LIMIT}" in command
            assert f"--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={parser.DOCKER_TMPFS_SIZE}" in command
            assert "-e" not in command
            volume_mounts = [command[index + 1] for index, arg in enumerate(command) if arg == "-v"]
            assert len(volume_mounts) == 1
            assert volume_mounts[0].endswith(":/in/bundle.mpp:ro")
            assert command[-2:] == [parser.DOCKER_PARSER_IMAGE, "/in/bundle.mpp"]

        for target in targets:
            assert target.new_hash == "new-sha"
            output_file = self.patches_dir / f"{target_name(target)}.json"
            assert output_file.is_file()
            assert load_json(output_file)["patches"][0]["name"] == "Valid patch"

    def test_pull_failure_falls_back_to_cached_local_image(self) -> None:
        target = self.target()
        self.run_process.side_effect = [
            subprocess.CalledProcessError(1, "docker pull"),
            subprocess.CompletedProcess([], 0),
        ]
        self.popen_process.return_value = _FakeProcess(stdout=self.valid_payload())
        _parse_bundles([target], parser.run_bundle_parser)
        assert [call_item.args[0] for call_item in self.run_process.call_args_list] == [
            [self.docker_path, "pull", parser.DOCKER_PARSER_IMAGE],
            [self.docker_path, "image", "inspect", parser.DOCKER_PARSER_IMAGE],
        ]
        assert all(call_item.kwargs["check"] for call_item in self.run_process.call_args_list)
        assert (self.patches_dir / f"{target_name(target)}.json").is_file()

    def test_pull_failure_without_cached_image_removes_stale_output_and_raises(self) -> None:
        target = self.target()
        stale_output = self.patches_dir / f"{target_name(target)}.json"
        save_json(stale_output, {"patches": [{"name": "Stale patch"}]})
        pull_error = subprocess.CalledProcessError(1, "docker pull")
        self.run_process.side_effect = [
            pull_error,
            subprocess.CalledProcessError(1, "docker image inspect"),
        ]
        with pytest.raises(subprocess.CalledProcessError) as failure:
            _parse_bundles([target], parser.run_bundle_parser)
        assert failure.value is pull_error
        assert not stale_output.exists()

    def test_partial_success_isolates_failed_target_and_removes_stale_output(self) -> None:
        main_target = self.target()
        dev_target = self.target(branch_name="dev")
        stale_dev = self.patches_dir / f"{target_name(dev_target)}.json"
        save_json(stale_dev, {"patches": [{"name": "Stale patch"}]})

        def launch_docker(command: list[str], *_args: object, **_kwargs: object) -> _FakeProcess:
            if any(target_name(dev_target) in part for part in command):
                return _FakeProcess(stderr=b"IllegalArgumentException: No patches found\n", returncode=1)
            return _FakeProcess(stdout=self.valid_payload())

        self.popen_process.side_effect = launch_docker
        _parse_bundles([main_target, dev_target], parser.run_bundle_parser)
        assert main_target.new_hash == "new-sha"
        assert main_target.bundle_name == "owner/alpha main"
        assert (self.patches_dir / f"{target_name(main_target)}.json").is_file()
        assert dev_target.new_hash is None
        assert dev_target.bundle_name is None
        assert dev_target.error_message == "IllegalArgumentException: No patches found"
        assert not stale_dev.exists()

    def test_invalid_output_clears_target_without_writing_file(self) -> None:
        target = self.target()
        self.popen_process.return_value = _FakeProcess(stdout=b"{invalid json")
        _parse_bundles([target], parser.run_bundle_parser)
        assert target.new_hash is None
        assert target.bundle_name is None
        assert target.error_message == "Invalid data"
        assert not (self.patches_dir / f"{target_name(target)}.json").exists()

    def test_oversized_output_kills_container_and_fails_target(self) -> None:
        target = self.target()
        with patch.object(parser, "MAX_PARSER_OUTPUT_BYTES", 32):
            self.popen_process.return_value = _FakeProcess(stdout=b"x" * 128)
            _parse_bundles([target], parser.run_bundle_parser)
        assert target.new_hash is None
        assert target.bundle_name is None
        assert target.error_message == "Parser output exceeds size limit"
        assert not (self.patches_dir / f"{target_name(target)}.json").exists()
        assert any(
            call_args.args[0][:3] == [self.docker_path, "rm", "-f"] for call_args in self.run_process.call_args_list
        )

    def test_timeout_stops_container_and_fails_target(self) -> None:
        target = self.target()

        class _TimeoutProcess(_FakeProcess):
            def wait(self, timeout: float | None = None) -> int:
                if not self.killed:
                    raise subprocess.TimeoutExpired(["docker"], timeout or 1)
                return self.returncode

        self.popen_process.return_value = _TimeoutProcess()
        _parse_bundles([target], parser.run_bundle_parser)
        assert target.new_hash is None
        assert target.error_message == f"Timed out after {parser.DOCKER_TARGET_TIMEOUT_SECONDS}s"
        assert any(
            call_args.args[0][:3] == [self.docker_path, "rm", "-f"] for call_args in self.run_process.call_args_list
        )

    def test_deeply_nested_output_and_missing_input_fail_safely(self) -> None:
        nested_target = self.target()
        self.popen_process.return_value = _FakeProcess(stdout=b"[" * 5000 + b"]" * 5000)
        _parse_bundles([nested_target], parser.run_bundle_parser)
        assert nested_target.new_hash is None
        assert nested_target.error_message == "Invalid data"

        missing_target = self.target(branch_name="dev")
        (self.mpp_dir / f"{target_name(missing_target)}.mpp").unlink()
        self.popen_process.reset_mock()
        _parse_bundles([missing_target], parser.run_bundle_parser)
        assert missing_target.new_hash is None
        assert missing_target.error_message == "Bundle file not found"
        self.popen_process.assert_not_called()
