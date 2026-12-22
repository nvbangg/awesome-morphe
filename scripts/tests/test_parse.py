import io
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from common.files import load_json, save_json
from common.models import BranchFetchResult
from fetcher import parser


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
        self.dist_dir = self.root / "dist"
        self.dist_dir.mkdir()
        self.gradle_path = self.root / parser.GRADLE_EXECUTABLE_NAME
        self.docker_path = "/usr/bin/docker"
        self.patch_context.enter_context(
            patch.multiple(
                parser,
                BUNDLE_PARSER_DIR=self.root,
                PARSER_DIST_DIR=self.dist_dir,
                MPP_DIR=self.mpp_dir,
                PATCHES_DIR=self.patches_dir,
                GRADLE_EXECUTABLE_PATH=self.gradle_path,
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
            (self.mpp_dir / f"{result.target_name}.mpp").write_bytes(b"fake-mpp")
        return result

    def valid_payload(self, name: str = "Valid patch") -> bytes:
        return json.dumps({"version": "1.0.0", "patches": [{"name": name}]}).encode("utf-8")

    def test_empty_queue_does_not_launch_gradle_or_docker(self) -> None:
        parser.run_bundle_parser([])
        self.which_docker.assert_not_called()
        self.run_process.assert_not_called()
        self.popen_process.assert_not_called()

    def test_missing_docker_fails_closed_without_running_gradle(self) -> None:
        self.which_docker.return_value = None
        with pytest.raises(RuntimeError, match="Docker"):
            parser.run_bundle_parser([self.target()])
        self.run_process.assert_not_called()
        self.popen_process.assert_not_called()

    def test_gradle_environment_strips_unrelated_secrets(self) -> None:
        with patch.dict(
            parser.os.environ,
            {
                "PATH": "/usr/bin",
                "GITHUB_ACTOR": "tester",
                "GITHUB_TOKEN": "ghp_pkg",
                "GH_SEARCH_TOKEN": "ghp_search",
                "GITLAB_TOKEN": "glpat_secret",
                "CODEBERG_TOKEN": "cb_secret",
                "TG_TOKEN": "tg_secret",
                "CLOUDFLARE_DEPLOY_HOOK": "https://hooks.example/secret",
            },
            clear=True,
        ):
            env = parser._gradle_environment()
        assert env == {"PATH": "/usr/bin", "GITHUB_ACTOR": "tester", "GITHUB_TOKEN": "ghp_pkg"}

    def test_multiple_targets_build_distribution_and_run_isolated_containers(self) -> None:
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
        parser.run_bundle_parser(targets)

        assert self.run_process.call_count == 2
        gradle_args, gradle_kwargs = self.run_process.call_args_list[0]
        assert gradle_args[0] == [str(self.gradle_path), "installDist", "--no-daemon"]
        assert gradle_kwargs["cwd"] == str(self.root)
        assert gradle_kwargs["timeout"] == parser.GRADLE_TIMEOUT_SECONDS
        assert gradle_kwargs["check"] is True
        assert isinstance(gradle_kwargs["env"], dict)
        assert self.run_process.call_args_list[1].args[0] == [
            self.docker_path,
            "image",
            "inspect",
            parser.DOCKER_JRE_IMAGE,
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
            assert len(volume_mounts) == 2
            assert all(mount.endswith(":ro") for mount in volume_mounts)
            assert f"{self.dist_dir.resolve()}:/app:ro" in volume_mounts
            assert command[-2:] == ["parser.MainKt", "/in/bundle.mpp"]

        for target in targets:
            assert target.new_hash == "new-sha"
            output_file = self.patches_dir / f"{target.target_name}.json"
            assert output_file.is_file()
            assert load_json(output_file)["patches"][0]["name"] == "Valid patch"

    def test_missing_docker_image_is_pulled_once_before_parallel_parsing(self) -> None:
        targets = [self.target(), self.target(branch_name="dev")]
        self.run_process.side_effect = [
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 1),
            subprocess.CompletedProcess([], 0),
        ]
        self.popen_process.side_effect = lambda *_args, **_kwargs: _FakeProcess(stdout=self.valid_payload())
        parser.run_bundle_parser(targets)
        assert [call_item.args[0] for call_item in self.run_process.call_args_list] == [
            [str(self.gradle_path), "installDist", "--no-daemon"],
            [self.docker_path, "image", "inspect", parser.DOCKER_JRE_IMAGE],
            [self.docker_path, "pull", parser.DOCKER_JRE_IMAGE],
        ]

    def test_gradle_failure_removes_stale_output_before_raising(self) -> None:
        target = self.target()
        stale_output = self.patches_dir / f"{target.target_name}.json"
        save_json(stale_output, {"patches": [{"name": "Stale patch"}]})
        self.run_process.side_effect = subprocess.CalledProcessError(1, [])
        with pytest.raises(subprocess.CalledProcessError):
            parser.run_bundle_parser([target])
        assert not stale_output.exists()

    def test_partial_success_isolates_failed_target_and_removes_stale_output(self) -> None:
        main_target = self.target()
        dev_target = self.target(branch_name="dev")
        stale_dev = self.patches_dir / f"{dev_target.target_name}.json"
        save_json(stale_dev, {"patches": [{"name": "Stale patch"}]})

        def launch_docker(command: list[str], *_args: object, **_kwargs: object) -> _FakeProcess:
            if any(dev_target.target_name in part for part in command):
                return _FakeProcess(stderr=b"IllegalArgumentException: No patches found\n", returncode=1)
            return _FakeProcess(stdout=self.valid_payload())

        self.popen_process.side_effect = launch_docker
        parser.run_bundle_parser([main_target, dev_target])
        assert main_target.new_hash == "new-sha"
        assert main_target.bundle_name == "owner/alpha main"
        assert (self.patches_dir / f"{main_target.target_name}.json").is_file()
        assert dev_target.new_hash is None
        assert dev_target.bundle_name is None
        assert dev_target.error_message == "IllegalArgumentException: No patches found"
        assert not stale_dev.exists()

    def test_invalid_output_clears_target_without_writing_file(self) -> None:
        target = self.target()
        self.popen_process.return_value = _FakeProcess(stdout=b"{invalid json")
        parser.run_bundle_parser([target])
        assert target.new_hash is None
        assert target.bundle_name is None
        assert target.error_message == "Invalid data"
        assert not (self.patches_dir / f"{target.target_name}.json").exists()

    def test_oversized_output_kills_container_and_fails_target(self) -> None:
        target = self.target()
        with patch.object(parser, "MAX_PARSER_OUTPUT_BYTES", 32):
            self.popen_process.return_value = _FakeProcess(stdout=b"x" * 128)
            parser.run_bundle_parser([target])
        assert target.new_hash is None
        assert target.bundle_name is None
        assert target.error_message == "Parser output exceeds size limit"
        assert not (self.patches_dir / f"{target.target_name}.json").exists()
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
        parser.run_bundle_parser([target])
        assert target.new_hash is None
        assert target.error_message == f"Timed out after {parser.DOCKER_TARGET_TIMEOUT_SECONDS}s"
        assert any(
            call_args.args[0][:3] == [self.docker_path, "rm", "-f"] for call_args in self.run_process.call_args_list
        )

    def test_deeply_nested_output_and_missing_input_fail_safely(self) -> None:
        nested_target = self.target()
        self.popen_process.return_value = _FakeProcess(stdout=b"[" * 5000 + b"]" * 5000)
        parser.run_bundle_parser([nested_target])
        assert nested_target.new_hash is None
        assert nested_target.error_message == "Invalid data"

        missing_target = self.target(branch_name="dev")
        (self.mpp_dir / f"{missing_target.target_name}.mpp").unlink()
        self.popen_process.reset_mock()
        parser.run_bundle_parser([missing_target])
        assert missing_target.new_hash is None
        assert missing_target.error_message == "Bundle file not found"
        self.popen_process.assert_not_called()
