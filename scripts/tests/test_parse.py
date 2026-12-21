import subprocess
from pathlib import Path
from unittest.mock import call, patch

import pytest

from common.files import save_json
from common.models import BranchFetchResult
from fetcher import parser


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
        self.run_process = self.patch_context.enter_context(patch.object(parser.subprocess, "run"))

    def target(self, repo: str = "owner/alpha", branch_name: str = "main", source: str = "github") -> BranchFetchResult:
        return BranchFetchResult(
            source,
            repo,
            branch_name,
            "new-sha",
            status_changed=True,
            needs_parse=True,
            bundle_name=f"{repo} {branch_name}",
        )

    def complete_parser(
        self,
        targets: list[BranchFetchResult],
    ) -> None:

        def run_parser(command: list[str], *_args: object, **_kwargs: object) -> subprocess.CompletedProcess:
            if command[0] == self.docker_path:
                for target in targets:
                    save_json(
                        self.patches_dir / f"{target.target_name}.json",
                        {"patches": [{"name": "Valid patch"}]},
                    )
            return subprocess.CompletedProcess(command, 0)

        self.run_process.side_effect = run_parser

    def test_empty_queue_does_not_launch_gradle_or_docker(self) -> None:
        parser.run_bundle_parser([])
        self.which_docker.assert_not_called()
        self.run_process.assert_not_called()

    def test_missing_docker_fails_closed_without_running_gradle(self) -> None:
        self.which_docker.return_value = None
        with pytest.raises(RuntimeError, match="Docker"):
            parser.run_bundle_parser([self.target()])
        self.run_process.assert_not_called()

    def test_multiple_targets_build_distribution_and_run_locked_down_docker_sandbox(self) -> None:
        targets = [
            self.target(),
            self.target(branch_name="dev"),
            self.target("owner/beta", source="gitlab"),
        ]
        self.complete_parser(targets)
        parser.run_bundle_parser(targets)
        expected_docker = parser._build_docker_command(self.docker_path)
        assert "--network=none" in expected_docker
        assert "--read-only" in expected_docker
        assert "--cap-drop=ALL" in expected_docker
        assert "--security-opt=no-new-privileges" in expected_docker
        assert "-e" not in expected_docker
        assert f"{self.dist_dir.resolve()}:/app:ro" in expected_docker
        assert f"{self.mpp_dir.resolve()}:/in:ro" in expected_docker
        assert f"{self.patches_dir.resolve()}:/out:rw" in expected_docker
        assert self.run_process.call_args_list == [
            call([str(self.gradle_path), "installDist"], cwd=str(self.root), text=True, check=True),
            call(expected_docker, cwd=str(self.root), text=True, check=True),
        ]
        assert all(target.new_hash == "new-sha" for target in targets)

    def test_process_failure_removes_stale_output_before_raising(self) -> None:
        target = self.target()
        stale_output = self.patches_dir / f"{target.target_name}.json"
        save_json(stale_output, {"patches": [{"name": "Stale patch"}]})
        self.run_process.side_effect = subprocess.CalledProcessError(1, [])
        with pytest.raises(subprocess.CalledProcessError):
            parser.run_bundle_parser([target])
        assert not stale_output.exists()

    def test_partial_success_clears_only_failed_target_and_removes_stale_output(self) -> None:
        main_target = self.target()
        dev_target = self.target(branch_name="dev")
        stale_dev = self.patches_dir / f"{dev_target.target_name}.json"
        save_json(stale_dev, {"patches": [{"name": "Stale patch"}]})
        self.complete_parser([main_target])
        parser.run_bundle_parser([main_target, dev_target])
        assert main_target.new_hash == "new-sha"
        assert main_target.bundle_name == "owner/alpha main"
        assert dev_target.new_hash is None
        assert dev_target.bundle_name is None
        assert dev_target.error_message
        assert not stale_dev.exists()

    def test_invalid_output_clears_target_and_deletes_invalid_file(self) -> None:
        target = self.target()
        output_path = self.patches_dir / f"{target.target_name}.json"

        def run_parser(command: list[str], *_args: object, **_kwargs: object) -> subprocess.CompletedProcess:
            if command[0] == self.docker_path:
                output_path.write_text("{invalid json", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0)

        self.run_process.side_effect = run_parser
        parser.run_bundle_parser([target])
        assert target.new_hash is None
        assert target.bundle_name is None
        assert target.error_message == "Invalid data"
        assert not output_path.exists()
