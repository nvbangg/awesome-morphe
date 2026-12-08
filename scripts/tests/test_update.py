import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from google_play_scraper.exceptions import ExtraHTTPError
from pydantic import ValidationError

import update as bundle_update
from common import repositories
from common.constants import PACKAGE_UNIVERSAL
from common.files import load_json, save_json
from common.models import SourceObservations
from updater import gplay_scrape, local_data, whats_new

CURRENT_TIME_SECONDS = 1_800_000_000
BUNDLE_TIME_MS = 1_700_000_000_000
FIRST_SEEN_MS = 1_600_000_000_000


TEST_REPO_IDS = {
    "owner/alpha": 1,
    "MorpheApp/morphe-patches": 2,
    "owner/beta": 3,
    "owner/invalid": 4,
    "owner/official-a": 5,
    "owner/official-b": 6,
    "owner/old-newer": 7,
    "owner/old-popular": 8,
    "owner/recent-newer": 9,
    "owner/recent-popular": 10,
    "owner/saved": 11,
    "owner/template": 12,
    "owner/unavailable": 13,
    "owner/Zulu": 14,
    "owner/removed": 15,
    "owner/renamed": 16,
}


def repo_key(repo: str, source: str = "github") -> str:
    return f"{source}:{TEST_REPO_IDS[repo]}"


class TestBundleUpdate:
    @pytest.fixture(autouse=True)
    def prepare(self, tmp_path: Path, patch_context) -> None:
        self.patch_context = patch_context
        self.root = tmp_path
        self.bundles_dir = self.root / "bundles"
        self.patches_dir = self.root / "patches"
        self.repos_path = self.root / "repos.json"
        self.custom_path = self.root / "custom.json"
        save_json(self.custom_path, {})
        self.public_path = self.root / "catalog.json"
        self.state_path = self.root / "state.json"
        self.official_path = self.root / "official.json"
        self.changelog_path = self.root / "whats-new.json"
        self.markdown_path = self.root / "whats-new.md"
        self.state_paths = [
            self.repos_path,
            self.public_path,
            self.state_path,
        ]
        for path in [*self.state_paths, self.official_path]:
            save_json(path, {})
        save_json(
            self.state_path,
            {"history": {}, "appHashes": {}, "lastDaily": "2026-01-01", "nextRepoGroup": 1},
        )
        save_json(self.changelog_path, [])
        save_json(
            self.repos_path,
            {"repositories": {}, "sources": {}, "excludedRepos": []},
        )
        self.patch_context.enter_context(
            patch.multiple(
                whats_new,
                WHATS_NEW_JSON_PATH=self.changelog_path,
                WHATS_NEW_PATH=self.markdown_path,
            )
        )
        self.clock = self.patch_context.enter_context(patch.object(whats_new, "datetime"))
        self.clock.now.return_value = datetime.fromtimestamp(CURRENT_TIME_SECONDS, UTC)
        self.patch_context.enter_context(patch.object(whats_new, "append_step_summary"))
        self.patch_context.enter_context(
            patch.multiple(
                bundle_update,
                REPOS_JSON_PATH=self.repos_path,
                CUSTOM_JSON_PATH=self.custom_path,
                BUNDLES_JSON_PATH=self.public_path,
                STATE_PATH=self.state_path,
                OFFICIAL_BUNDLES_PATH=self.official_path,
            )
        )
        self.patch_context.enter_context(
            patch.multiple(local_data, BUNDLES_DIR=self.bundles_dir, PATCHES_DIR=self.patches_dir)
        )
        self.fetch_repo = self.patch_context.enter_context(
            patch.object(
                repositories,
                "fetch_repo_details",
                side_effect=AssertionError("Update must not request repository metadata"),
            )
        )
        self.fetch_app = self.patch_context.enter_context(
            patch.object(gplay_scrape, "fetch_app_details", return_value=(None, False))
        )
        self.patch_context.enter_context(patch.object(bundle_update, "append_step_summary"))

    def add_target(
        self,
        repo: str = "owner/alpha",
        source: str = "github",
        branch: str = "main",
        timestamp: int = BUNDLE_TIME_MS,
        patches: list | None = None,
        sha: str | None = "downloaded-sha",
    ) -> Path:
        registry = load_json(self.repos_path)
        repository_id = repo_key(repo, source)
        registry["repositories"].setdefault(repository_id, {"repo": repo})
        url = str(repositories.build_repo_url(source, repo)).lower()
        registry["sources"].setdefault(url, {"id": repository_id}).setdefault("branchHashes", {})[branch] = sha
        save_json(self.repos_path, registry)
        prefix = repositories.bundle_file_stem(source, repo, branch)
        release_path = "-/releases" if repositories.get_repository_api(source) == "gitlab" else "releases"
        save_json(
            self.bundles_dir / f"{prefix}.json",
            {
                "download_url": f"{repositories.build_repo_url(source, repo)}/{release_path}/bundle.mpp",
                "created_at": timestamp,
                "version": "1.0.0",
            },
        )
        patch_path = self.patches_dir / f"{prefix}.json"
        save_json(
            patch_path,
            {"patches": patches if patches is not None else [self.app_patch()]},
        )
        return patch_path

    def app_patch(self, name: str = "Patch", package_name: str = "com.test.app") -> dict:
        return {
            "name": name,
            "compatiblePackages": [{"packageName": package_name, "targets": [{"version": "1.0"}]}],
        }

    def save_repos(self, repositories: dict) -> None:
        registry = load_json(self.repos_path)
        registry["repositories"] = repositories
        save_json(self.repos_path, registry)

    def save_history(self, history: dict) -> None:
        state = load_json(self.state_path)
        state["history"] = history
        save_json(self.state_path, state)

    def run_update(self, mode: str = "default") -> dict:
        previous_state = load_json(self.state_path)
        previous_registry = load_json(self.repos_path)
        with patch("time.time", return_value=CURRENT_TIME_SECONDS):
            bundle_update.run(mode == "daily")
        state = load_json(self.state_path)
        registry = load_json(self.repos_path)
        assert list(registry) == list(previous_registry)
        assert list(state) == list(previous_state)
        assert registry["excludedRepos"] == previous_registry["excludedRepos"]
        assert registry["sources"] == previous_registry["sources"]
        assert state["lastDaily"] == previous_state["lastDaily"]
        assert state["nextRepoGroup"] == previous_state["nextRepoGroup"]
        return load_json(self.public_path)

    def snapshot(self) -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in self.state_paths}

    def test_full_sync_maintenance_keeps_bundle_and_removes_only_orphan_cache(self) -> None:
        self.add_target()
        catalog = self.run_update()
        registry = load_json(self.repos_path)
        old_url = "https://github.com/owner/old-name"
        registry["sources"][old_url] = {"id": repo_key("owner/alpha"), "branchHashes": {"main": None}}
        registry["sources"]["https://github.com/owner/unused"] = {}
        save_json(self.repos_path, registry)
        orphan_bundle = self.bundles_dir / "github~owner~old-name~main.json"
        orphan_patch_list = self.patches_dir / "github~owner~old-name~main.json"
        save_json(orphan_bundle, {"download_url": "https://example.org/bundle.mpp"})
        save_json(orphan_patch_list, {"patches": [{"name": "Old patch"}]})
        with patch("time.time", return_value=CURRENT_TIME_SECONDS):
            bundle_update.run(observations=SourceObservations(set(), set(), set()))
        updated = load_json(self.repos_path)
        assert old_url not in updated["sources"]
        assert updated["sources"]["https://github.com/owner/unused"]["unusedSince"]
        assert not orphan_bundle.exists()
        assert not orphan_patch_list.exists()
        assert load_json(self.public_path) == catalog

    def test_codeberg_catalog_and_changelog_keep_platform_identity(self) -> None:
        self.add_target(source="codeberg")
        data = self.run_update("daily")
        assert data["bundles"][0]["id"] == "codeberg:1"
        assert data["bundles"][0]["source"] == "codeberg"
        assert "https://codeberg.org/owner/alpha" in json.dumps(load_json(self.changelog_path))
        self.fetch_repo.assert_not_called()

    def test_excluded_identity_cannot_be_published_through_another_alias(self) -> None:
        self.add_target()
        registry = load_json(self.repos_path)
        excluded_url = "https://github.com/owner/old-name"
        registry["excludedRepos"] = [excluded_url]
        registry["sources"][excluded_url] = {"id": repo_key("owner/alpha")}
        save_json(self.repos_path, registry)
        assert self.run_update()["bundles"] == []
        self.fetch_repo.assert_not_called()

    def test_custom_disable_and_unblock_apply_without_discovery(self) -> None:
        self.add_target()
        save_json(self.custom_path, {"https://github.com/owner/alpha": {"disabled": True}})
        assert self.run_update()["bundles"] == []
        save_json(self.custom_path, {})
        assert len(self.run_update()["bundles"]) == 1
        self.fetch_repo.assert_not_called()

    @pytest.mark.parametrize("missing_manifest", (False, True))
    def test_unusable_canonical_alias_does_not_hide_another_valid_alias(self, missing_manifest) -> None:
        self.add_target()
        repos = load_json(self.repos_path)["repositories"]
        repos["github:1"]["repo"] = "Owner/Renamed"
        self.save_repos(repos)
        registry = load_json(self.repos_path)
        registry["sources"]["https://github.com/owner/renamed"] = {
            "id": "github:1",
            "branchHashes": {"main": "new"},
        }
        save_json(self.repos_path, registry)
        if not missing_manifest:
            save_json(
                self.bundles_dir / "github~owner~renamed~main.json", {"download_url": "https://example.org/bundle.mpp"}
            )
        save_json(self.patches_dir / "github~owner~renamed~main.json", {"patches": []})
        with patch.object(bundle_update, "write_summary") as summary:
            catalog = self.run_update()
        assert not summary.call_args.args[0]
        assert len(catalog["bundles"]) == 1
        assert catalog["bundles"][0]["repo"] == "Owner/Renamed"
        assert catalog["bundles"][0]["patches"][0]["name"] == "Patch"

    def test_catalog_keeps_stored_app_and_bundle_colors_without_downloading_icons(self) -> None:
        self.add_target()
        repos = load_json(self.repos_path)["repositories"]
        repos[repo_key("owner/alpha")]["accentColor"] = "#dc3c28"
        self.save_repos(repos)
        app = {"name": "Saved app", "iconUrl": "https://example.org/saved.png", "accentColor": "#518cfc"}
        save_json(self.public_path, {"store": {"com.test.app": app}})
        data = self.run_update()
        assert data["bundles"][0]["accentColor"] == "#dc3c28"
        assert data["store"]["com.test.app"]["accentColor"] == "#518cfc"

    @pytest.mark.parametrize("mode", ("default", "daily"))
    def test_only_daily_refreshes_avatar_colors_and_retries_missing_bundle_colors(self, mode) -> None:
        self.add_target()
        self.add_target(repo="owner/beta")
        repos = load_json(self.repos_path)["repositories"]
        repos[repo_key("owner/alpha")].update(image="image-hash", avatarUrl="https://example.org/owner.png")
        repos[repo_key("owner/beta")].update(avatarUrl="https://example.org/saved.png", accentColor="#518cfc")
        self.save_repos(repos)
        icon_url = repositories.build_raw_url("github", "owner/alpha", "main", "patches-bundle.png")
        requested = []

        def colors(urls):
            urls = list(urls)
            requested.extend(urls)
            return {url: "#dc3c28" if url == icon_url else None for url in urls}

        with patch.object(bundle_update, "fetch_icon_colors", side_effect=colors):
            catalog = self.run_update(mode)
        expected = "#dc3c28" if mode == "daily" else None
        expected_urls = [icon_url, "https://example.org/saved.png"] if mode == "daily" else []
        assert requested == expected_urls
        assert catalog["bundles"][0].get("accentColor") == expected
        assert load_json(self.repos_path)["repositories"][repo_key("owner/alpha")].get("accentColor") == expected
        assert catalog["bundles"][1].get("accentColor") == (None if mode == "daily" else "#518cfc")
        assert load_json(self.repos_path)["repositories"][repo_key("owner/beta")].get("accentColor") == (
            None if mode == "daily" else "#518cfc"
        )
        with patch.object(bundle_update, "fetch_icon_colors", side_effect=colors):
            assert self.run_update() == catalog
        assert requested == expected_urls

    def test_self_hosted_bundle_uses_id_links_and_keeps_inactive_store(self) -> None:
        self.add_target(source="gitea.com")
        inactive = {"name": "Manual app", "iconUrl": "https://example.org/icon.png", "updatedAt": 123}
        save_json(self.public_path, {"store": {"com.old.app": inactive}})
        data = self.run_update("daily")
        bundle = data["bundles"][0]
        assert bundle["id"] == "gitea.com:1"
        assert "source" not in bundle and "repo" not in bundle
        assert bundle["repoUrl"] == "https://gitea.com/owner/alpha"
        assert bundle["version"] == "1.0.0"
        assert bundle["deepLink"] == repositories.build_raw_url(
            "gitea.com", "owner/alpha", "main", "patches-bundle.json"
        )
        assert data["store"]["com.old.app"] == inactive
        assert all(call.args[0] != "com.old.app" for call in self.fetch_app.call_args_list)
        assert load_json(self.changelog_path)[0]["bundles"]["gitea.com:1"]["repoUrl"] == bundle["repoUrl"]
        assert "bundle=gitea.com%3A1" in self.markdown_path.read_text(encoding="utf-8")
        assert self.run_update()["store"]["com.old.app"] == inactive

    def test_missing_state_stops_before_writing_catalog(self) -> None:
        self.state_path.unlink()
        saved_catalog = self.public_path.read_bytes()
        with pytest.raises(ValidationError):
            bundle_update.run()
        assert self.public_path.read_bytes() == saved_catalog
        assert not self.state_path.exists()
        self.fetch_app.assert_not_called()

    def test_parsed_release_version_can_differ_from_manifest(self) -> None:
        patch_path = self.add_target()
        manifest_path = self.bundles_dir / patch_path.name
        save_json(manifest_path, {**load_json(manifest_path), "version": "1.54.0"})
        save_json(patch_path, {**load_json(patch_path), "version": "4.3.0"})
        assert self.run_update()["bundles"][0]["patches"][0]["name"] == self.app_patch()["name"]

    @pytest.mark.parametrize(
        "rejected",
        (
            None,
            {"name": " "},
            {"name": 7},
            {"name": "Patch", "description": 123},
            {"name": "Patch", "options": [{"key": 42}]},
            {"name": "Patch", "options": [{"key": "setting", "title": 42}]},
            {"name": "Patch", "options": [{"key": "setting", "description": 42}]},
            {"name": "Patch", "compatiblePackages": {"com.test.app": [{"version": 123}]}},
            {
                "name": "Patch",
                "compatiblePackages": [{"packageName": "com.test.app", "targets": [{"version": 123}]}],
            },
            {"name": "Patch", "compatiblePackages": [{"packageName": 123}]},
            {"name": "Patch", "compatiblePackages": [{"packageName": "com.test.app", "name": 123}]},
            {"name": "Patch", "compatiblePackages": [{"packageName": "com.test.app", "targets": "1.0"}]},
        ),
    )
    def test_rejected_patch_does_not_change_app_hash_or_updates(self, rejected) -> None:
        valid_patch = self.app_patch()
        self.add_target(patches=[valid_patch])
        baseline = self.run_update()
        baseline_hashes = load_json(self.state_path)["appHashes"]
        if isinstance(rejected, dict):
            rejected = {
                "compatiblePackages": valid_patch["compatiblePackages"],
                **rejected,
            }
        self.add_target(patches=[valid_patch, rejected])
        catalog = self.run_update()
        assert catalog == baseline
        assert load_json(self.state_path)["appHashes"] == baseline_hashes

    @pytest.mark.parametrize(
        "field,value",
        (
            ("description", "Changed description"),
            ("options", [{"key": "setting", "title": "Changed option"}]),
            (
                "compatiblePackages",
                [{"packageName": "com.test.app", "targets": [{"version": "2.0"}]}],
            ),
        ),
    )
    def test_accepted_patch_content_still_changes_app_hash(self, field, value) -> None:
        valid_patch = self.app_patch()
        self.add_target(patches=[valid_patch])
        self.run_update()
        previous_hashes = load_json(self.state_path)["appHashes"]
        self.add_target(patches=[{**valid_patch, field: value}], timestamp=BUNDLE_TIME_MS + 1)
        catalog = self.run_update()
        assert load_json(self.state_path)["appHashes"] != previous_hashes
        assert catalog["bundles"][0]["appUpdates"]["com.test.app"] == BUNDLE_TIME_MS + 1

    @pytest.mark.parametrize(
        "invalid_kind",
        (
            "missing-file",
            "invalid-json",
            "invalid-encoding",
            "empty-patches",
            "template-only",
            "invalid-compatibility",
        ),
    )
    def test_unusable_patch_list_does_not_publish_stale_catalog(self, invalid_kind) -> None:
        path = self.add_target()
        if invalid_kind == "missing-file":
            path.unlink()
        else:
            content = {
                "invalid-json": b"{broken",
                "invalid-encoding": b"\xff",
                "empty-patches": b'{"patches": []}',
                "template-only": json.dumps({"patches": [self.app_patch(package_name="com.example.app")]}).encode(),
                "invalid-compatibility": b'{"patches": [{"name": "Patch", "compatiblePackages": {"com.test.app": 5}}]}',
            }[invalid_kind]
            path.write_bytes(content)
        save_json(
            self.public_path,
            {
                "bundles": [
                    {
                        "id": repo_key("owner/alpha"),
                        "source": "github",
                        "repo": "owner/alpha",
                        "patches": [{"name": "Old patch"}],
                    }
                ],
                "store": {"com.old.app": {"name": "Old app"}},
            },
        )
        catalog = self.run_update()
        assert catalog["bundles"] == []
        assert catalog["store"] == {"com.old.app": {"name": "Old app"}}
        assert catalog["compatibilities"] == []
        assert (
            load_json(self.repos_path)["sources"]["https://github.com/owner/alpha"]["branchHashes"]["main"]
            == "downloaded-sha"
        )

    def test_null_sha_prevents_reading_old_valid_patch_list(self) -> None:
        self.add_target(sha=None)
        self.add_target(branch="dev", sha=None)
        with patch.object(local_data, "load_branch_data", wraps=local_data.load_branch_data) as load_branch:
            assert self.run_update()["bundles"] == []
        load_branch.assert_not_called()
        self.fetch_repo.assert_not_called()

    @pytest.mark.parametrize("metadata", (None, {}, b"{broken", b"\xff"))
    def test_unusable_bundle_metadata_does_not_exclude_valid_bundle(self, metadata) -> None:
        self.add_target()
        self.add_target(repo="owner/beta")
        bundle_path = self.bundles_dir / "github~owner~alpha~main.json"
        if metadata is None:
            bundle_path.unlink()
        elif isinstance(metadata, bytes):
            bundle_path.write_bytes(metadata)
        else:
            save_json(bundle_path, metadata)
        with patch.object(bundle_update, "write_summary") as summary:
            catalog = self.run_update()
        assert [bundle["repo"] for bundle in catalog["bundles"]] == ["owner/beta"]
        if metadata is None:
            assert any("Missing `patches-bundle.json`" in issue for issue in summary.call_args.args[0])

    @pytest.mark.parametrize("timestamp", (float("nan"), float("inf")))
    def test_nonfinite_bundle_timestamp_keeps_bundle_with_unknown_update_time(self, timestamp) -> None:
        patch_path = self.add_target()
        manifest_path = self.bundles_dir / patch_path.name
        save_json(manifest_path, {**load_json(manifest_path), "created_at": timestamp})
        bundle = self.run_update()["bundles"][0]
        assert bundle["updatedAt"] == 0
        assert bundle["patches"][0]["name"] == self.app_patch()["name"]

    def test_invalid_source_does_not_exclude_other_host(self) -> None:
        self.add_target(patches=[])
        self.add_target(source="gitlab", patches=[{"name": "Universal patch"}])
        assert self.run_update()["bundles"][0]["source"] == "gitlab"

    def test_newer_dev_is_selected_and_only_dev_patches_are_prerelease(self) -> None:
        self.add_target(patches=[self.app_patch("Stable patch")])
        self.add_target(
            branch="dev",
            timestamp=BUNDLE_TIME_MS + 1,
            patches=[self.app_patch("Stable patch"), self.app_patch("Dev patch")],
        )
        catalog = self.run_update()
        bundle = catalog["bundles"][0]
        assert "isPreRelease" not in bundle
        patches = {patch["name"]: patch for patch in bundle["patches"]}
        assert "isPreRelease" not in patches["Stable patch"]
        assert patches["Dev patch"]["isPreRelease"]
        assert "isPreRelease" not in catalog["store"]["com.test.app"]

    @pytest.mark.parametrize("valid_branch", ("main", "dev"))
    def test_valid_branch_remains_available_when_other_branch_is_invalid(self, valid_branch) -> None:
        invalid_branch = "dev" if valid_branch == "main" else "main"
        self.add_target(branch=invalid_branch).write_text("{broken", encoding="utf-8")
        self.add_target(branch=valid_branch, patches=[self.app_patch("Valid patch")])
        catalog = self.run_update()
        bundle = catalog["bundles"][0]
        assert bundle["patches"][0]["name"] == "Valid patch"
        assert bool(bundle.get("isPreRelease")) == (valid_branch == "dev")
        assert bool(catalog["store"]["com.test.app"].get("isPreRelease")) == (valid_branch == "dev")

    def test_unconfirmed_branch_cannot_restore_stale_patches(self) -> None:
        self.add_target(branch="main", patches=[])
        self.add_target(branch="dev", sha=None)
        assert self.run_update()["bundles"] == []

    def test_newer_main_supplies_patches_and_app_metadata(self) -> None:
        main = self.app_patch("Main patch")
        main["compatiblePackages"][0]["name"] = "Stable app"
        dev = self.app_patch("Dev patch")
        dev["compatiblePackages"][0]["name"] = "Dev app"
        self.add_target(timestamp=BUNDLE_TIME_MS + 1, patches=[main])
        self.add_target(branch="dev", patches=[dev])
        catalog = self.run_update()
        assert catalog["bundles"][0]["patches"][0]["name"] == "Main patch"
        assert catalog["store"]["com.test.app"]["name"] == "Stable app"

    def test_compatibility_is_deduplicated_once_without_changing_public_schema(
        self,
    ) -> None:
        self.add_target(patches=[self.app_patch("Alpha patch"), {"name": "Universal patch"}])
        self.add_target(repo="owner/beta", patches=[self.app_patch("Beta patch")])
        catalog = self.run_update()
        assert catalog["compatibilities"] == [[{"packageName": "com.test.app", "targets": [{"version": "1.0"}]}]]
        for bundle in catalog["bundles"]:
            for patch_data in bundle["patches"]:
                assert "compatiblePackages" not in patch_data
                if patch_data["name"] == "Universal patch":
                    assert "compatiblePackagesKey" not in patch_data
                else:
                    assert patch_data["compatiblePackagesKey"] == 0
        assert PACKAGE_UNIVERSAL in catalog["bundles"][0]["appFirstSeen"]

    @pytest.mark.parametrize("mode", ("default", "daily"))
    def test_modes_keep_metadata_refresh_and_official_store_priority(self, mode) -> None:
        self.add_target()
        existing_catalog = {
            "bundles": [
                {"id": repo_key("owner/alpha"), "source": "github", "repo": "owner/alpha", "firstSeen": FIRST_SEEN_MS}
            ],
            "store": {
                "com.test.app": {
                    "name": "Cached app",
                    "iconUrl": "https://example.com/cached.png",
                    "accentColor": "#518cfc",
                    "description": "Cached description",
                    "installs": 10,
                    "category": "Tools",
                    "firstSeen": FIRST_SEEN_MS,
                }
            },
        }
        save_json(
            self.official_path,
            {
                "bundles": [{"id": repo_key("owner/alpha"), "source": "github", "repo": "owner/alpha", "hotRank": 0}],
                "store": {"com.test.app": {"name": "Official app"}},
            },
        )
        save_json(self.public_path, existing_catalog)
        self.fetch_repo.reset_mock()
        self.fetch_app.reset_mock()
        with patch.object(bundle_update, "fetch_icon_colors", return_value={}):
            catalog = self.run_update(mode)
        assert self.fetch_repo.call_count == 0
        assert self.fetch_app.call_count == (1 if mode == "daily" else 0)
        assert catalog["store"]["com.test.app"]["name"] == "Official app"
        assert catalog["bundles"][0]["firstSeen"] == FIRST_SEEN_MS
        assert catalog["bundles"][0]["isOfficial"]

    def test_repository_rename_keeps_id_cache_and_first_seen(self) -> None:
        self.add_target()
        save_json(self.official_path, {"bundles": [{"source": "github", "repo": "owner/alpha", "hotRank": 0}]})
        original = self.run_update()
        saved_bundle = original["bundles"][0]
        repos = load_json(self.repos_path)["repositories"]
        repos[repo_key("owner/alpha")]["repo"] = "owner/renamed"
        self.save_repos(repos)
        renamed = self.run_update()["bundles"][0]
        assert renamed["id"] == saved_bundle["id"]
        assert renamed["repo"] == "owner/renamed"
        for field in ("firstSeen", "appFirstSeen", "appUpdates", "patches", "hotRank", "isOfficial"):
            assert renamed[field] == saved_bundle[field]
        assert (self.patches_dir / "github~owner~alpha~main.json").is_file()

    def test_hot_ranks_follow_official_and_activity_priority_without_gaps(self) -> None:
        now_ms = CURRENT_TIME_SECONDS * 1000
        targets = (
            ("owner/official-a", BUNDLE_TIME_MS, 0),
            ("owner/official-b", now_ms, 1000),
            ("owner/recent-popular", now_ms - 2, 30),
            ("owner/recent-newer", now_ms - 1, 10),
            ("owner/old-newer", now_ms - bundle_update.HOT_RANK_ACTIVE_MS - 1, 1),
            ("owner/old-popular", now_ms - bundle_update.HOT_RANK_ACTIVE_MS - 2, 100),
            ("MorpheApp/morphe-patches", BUNDLE_TIME_MS, 0),
        )
        for repo, timestamp, _stars in targets:
            self.add_target(repo=repo, timestamp=timestamp)
        self.add_target(repo="owner/invalid", patches=[])
        repos = load_json(self.repos_path)["repositories"]
        for repo, _timestamp, stars in targets:
            repos[repo_key(repo)]["stars"] = stars
        self.save_repos(repos)
        save_json(
            self.official_path,
            {
                "bundles": [
                    {"source": "github", "repo": "owner/invalid", "hotRank": 0},
                    {"source": "github", "repo": "owner/official-a", "hotRank": 2},
                    {"source": "github", "repo": "owner/official-b", "hotRank": 8},
                ]
            },
        )
        catalog = self.run_update()
        expected_order = [
            "MorpheApp/morphe-patches",
            "owner/official-a",
            "owner/official-b",
            "owner/recent-popular",
            "owner/recent-newer",
            "owner/old-newer",
            "owner/old-popular",
        ]
        assert len(catalog["bundles"]) == len(expected_order)
        assert {bundle["repo"]: bundle["hotRank"] for bundle in catalog["bundles"]} == {
            repo: rank for rank, repo in enumerate(expected_order)
        }

    @pytest.mark.parametrize("has_current_name", (True, False))
    def test_official_aliases_prefer_current_name_then_best_rank(self, has_current_name) -> None:
        self.add_target()
        self.add_target(repo="owner/beta")
        repos = load_json(self.repos_path)["repositories"]
        repos[repo_key("owner/alpha")]["repo"] = "owner/renamed"
        self.save_repos(repos)
        registry = load_json(self.repos_path)
        registry["sources"]["https://github.com/owner/older"] = {"id": repo_key("owner/alpha")}
        registry["sources"]["https://github.com/owner/renamed"] = {"id": repo_key("owner/alpha")}
        save_json(self.repos_path, registry)
        official = [
            {"source": "github", "repo": "owner/alpha", "hotRank": 8},
            {"source": "github", "repo": "owner/older", "hotRank": 2},
            {"source": "github", "repo": "owner/beta", "hotRank": 5},
        ]
        if has_current_name:
            official.append({"source": "github", "repo": "owner/renamed", "hotRank": 9})
        save_json(self.official_path, {"bundles": official})
        bundles = {bundle["repo"]: bundle for bundle in self.run_update()["bundles"]}
        assert bundles["owner/renamed"]["isOfficial"]
        assert bundles["owner/renamed"]["hotRank"] == (1 if has_current_name else 0)
        assert bundles["owner/beta"]["hotRank"] == (0 if has_current_name else 1)

    def test_bundle_storage_uses_discovery_date_and_url_order(self) -> None:
        self.add_target(repo="owner/Zulu", timestamp=BUNDLE_TIME_MS - 1)
        self.add_target(repo="owner/alpha", timestamp=BUNDLE_TIME_MS)
        self.add_target(repo="owner/saved")
        save_json(
            self.public_path,
            {
                "bundles": [
                    {
                        "source": "github",
                        "repo": "owner/saved",
                        "id": repo_key("owner/saved"),
                        "firstSeen": FIRST_SEEN_MS,
                    }
                ]
            },
        )
        expected = [
            ("owner/saved", FIRST_SEEN_MS),
            ("owner/alpha", CURRENT_TIME_SECONDS * 1000),
            ("owner/Zulu", CURRENT_TIME_SECONDS * 1000),
        ]
        for _run in range(2):
            catalog = self.run_update()
            assert [(bundle["repo"], bundle["firstSeen"]) for bundle in catalog["bundles"]] == expected

    def test_normal_update_preserves_daily_history_baseline(self) -> None:
        self.add_target()
        self.run_update()
        assert load_json(self.state_path)["history"] == {}
        assert load_json(self.changelog_path) == []
        self.run_update("daily")
        repo_url = repo_key("owner/alpha")
        assert load_json(self.state_path)["history"] == {repo_url: {"com.test.app": ["Patch"]}}
        assert load_json(self.changelog_path)[0]["bundles"][repo_key("owner/alpha")]["isNew"]
        assert self.markdown_path.is_file()

    @pytest.mark.parametrize("mode", ("default", "daily"))
    def test_unavailable_and_invalid_bundles_keep_history_without_being_published(self, mode) -> None:
        unavailable_url = repo_key("owner/unavailable")
        invalid_url = repo_key("owner/invalid")
        removed_url = repo_key("owner/removed")
        saved_history = {
            unavailable_url: {"com.old.app": ["Old patch"]},
            invalid_url: {"com.invalid.app": ["Old patch"]},
            removed_url: {"com.removed.app": ["Old patch"]},
        }
        self.save_history(saved_history)
        self.add_target(repo="owner/unavailable", sha=None)
        self.add_target(repo="owner/invalid", patches=[])
        self.add_target(
            repo="owner/template",
            patches=[self.app_patch(package_name="com.example.app")],
        )
        catalog = self.run_update(mode)
        assert catalog["bundles"] == []
        assert "com.old.app" not in catalog["store"]
        assert load_json(self.state_path)["history"] == saved_history
        assert load_json(self.changelog_path) == []

    def test_returning_bundle_only_announces_added_patches(self) -> None:
        repo_url = repo_key("owner/alpha")
        self.save_history({repo_url: {"com.test.app": ["Patch"]}})
        self.add_target(sha=None)
        self.run_update("daily")
        self.add_target()
        self.run_update("daily")
        assert load_json(self.changelog_path) == []
        self.add_target(patches=[self.app_patch(), self.app_patch(name="Added patch")])
        self.run_update("daily")
        changes = load_json(self.changelog_path)[0]["bundles"][repo_key("owner/alpha")]
        assert "isNew" not in changes
        assert changes["apps"] == {"com.test.app": {"patches": ["Added patch"]}}

    def test_known_app_in_new_bundle_is_not_a_new_app_in_telegram(self) -> None:
        old_url = repo_key("owner/unavailable")
        self.save_history({old_url: {"com.test.app": ["Patch"]}})
        self.add_target()
        self.run_update("daily")
        assert old_url in load_json(self.state_path)["history"]
        markdown = self.markdown_path.read_text(encoding="utf-8")
        assert "owner/alpha" in markdown
        assert "com.test.app" not in markdown

    def test_known_app_added_to_existing_bundle_is_not_announced(self) -> None:
        repo_url = repo_key("owner/alpha")
        self.save_history(
            {
                repo_key("owner/unavailable"): {"com.test.app": ["Patch"]},
                repo_url: {"com.other.app": ["Other patch"]},
            },
        )
        self.add_target(
            patches=[
                self.app_patch(),
                self.app_patch(name="Other patch", package_name="com.other.app"),
            ]
        )
        self.run_update("daily")
        changes = load_json(self.changelog_path)[0]["bundles"][repo_key("owner/alpha")]
        assert "isNew" not in changes
        assert changes["apps"] == {"com.test.app": {"patches": ["Patch"], "isNew": True}}
        assert not self.markdown_path.exists()

    def test_unchanged_daily_removes_the_previous_notification(self) -> None:
        self.add_target()
        self.run_update("daily")
        history = load_json(self.state_path)["history"]
        changelog = self.changelog_path.read_bytes()
        assert self.markdown_path.exists()
        self.run_update("daily")
        assert not self.markdown_path.exists()
        assert load_json(self.state_path)["history"] == history
        assert self.changelog_path.read_bytes() == changelog

    def test_same_day_skip_preserves_baseline_and_removes_stale_notification(
        self,
    ) -> None:
        self.clock.now.return_value = datetime(2026, 11, 15, 23, 30, tzinfo=UTC)
        self.add_target()
        self.run_update("daily")
        assert load_json(self.changelog_path)[0]["date"] == "November 15, 2026"
        history = load_json(self.state_path)["history"]
        changelog = self.changelog_path.read_bytes()
        assert self.markdown_path.exists()
        self.add_target(patches=[self.app_patch(name="Next patch")])
        self.run_update("daily")
        assert load_json(self.state_path)["history"] == history
        assert self.changelog_path.read_bytes() == changelog
        assert not self.markdown_path.exists()
        self.clock.now.return_value += timedelta(days=1)
        self.run_update("daily")
        assert load_json(self.changelog_path)[0]["date"] == "November 16, 2026"
        changes = load_json(self.changelog_path)[0]["bundles"]
        assert changes[repo_key("owner/alpha")]["apps"] == {"com.test.app": {"patches": ["Next patch"]}}

    def test_changelog_failure_propagates_without_advancing_state(self) -> None:
        self.add_target()
        previous_state = self.state_path.read_bytes()
        with (
            patch.object(whats_new, "generate", side_effect=OSError("Cannot write changelog")),
            pytest.raises(OSError),
        ):
            self.run_update("daily")
        assert self.state_path.read_bytes() == previous_state

    @pytest.mark.parametrize("failure_stage", ("process", "fetch_app_details"))
    def test_failure_before_final_output_does_not_write_state_or_cleanup_files(
        self,
        failure_stage,
    ) -> None:
        self.add_target()
        self.save_history(
            {repo_key("owner/alpha"): {"patches": ["Patch"]}},
        )
        orphan_file = self.patches_dir / "orphan.json"
        save_json(orphan_file, {})
        repos = load_json(self.repos_path)["repositories"]
        repos[repo_key("owner/alpha")]["repo"] = "owner/renamed"
        self.save_repos(repos)
        snapshot = self.snapshot()
        with (
            patch.object(
                gplay_scrape,
                failure_stage,
                side_effect=RuntimeError("Unexpected processing failure"),
            ),
            pytest.raises(RuntimeError),
        ):
            self.run_update("daily")
        assert self.snapshot() == snapshot
        assert orphan_file.exists()

    def test_successful_update_cleans_orphans_after_catalog_write(self) -> None:
        self.add_target()
        orphan_file = self.patches_dir / "orphan.json"
        save_json(orphan_file, {})

        def write_output(path: Path, data: dict) -> None:
            if path == self.public_path:
                assert orphan_file.exists()
            save_json(path, data)

        with patch.object(bundle_update, "save_json", side_effect=write_output):
            self.run_update()
        assert not orphan_file.exists()

    def test_official_status_and_metadata_do_not_leak_across_hosts(self) -> None:
        self.add_target()
        self.add_target(source="gitlab")
        repos = load_json(self.repos_path)["repositories"]
        repos[repo_key("owner/alpha")].update({"stars": 100, "description": "GitHub", "isArchived": True})
        repos[repo_key("owner/alpha", "gitlab")].update({"stars": 5, "description": "GitLab"})
        self.save_repos(repos)
        save_json(
            self.official_path,
            {"bundles": [{"id": repo_key("owner/alpha"), "source": "github", "repo": "owner/alpha", "hotRank": 0}]},
        )
        bundles = {bundle["source"]: bundle for bundle in self.run_update()["bundles"]}
        assert bundles["github"]["isOfficial"]
        assert "isOfficial" not in bundles["gitlab"]
        assert bundles["github"]["stars"] == 100
        assert bundles["gitlab"]["stars"] == 5
        assert bundles["github"]["isArchived"]
        assert "isArchived" not in bundles["gitlab"]


def test_google_play_failure_preserves_saved_app_and_updates_other_apps() -> None:
    saved_app = {"name": "Saved app", "installs": 100, "category": "Tools"}
    apps = {"com.test.failed": dict(saved_app), "com.test.working": {}}

    def fetch_app(package_name: str, **_kwargs: object) -> dict:
        if package_name == "com.test.failed":
            raise ExtraHTTPError("HTTP 503")
        return {"title": "Working app", "realInstalls": 1234}

    with patch.object(gplay_scrape, "gplay_app", side_effect=fetch_app):
        gplay_scrape.process(apps, {}, True)
    assert apps["com.test.failed"] == saved_app
    assert apps["com.test.working"]["name"] == "Working app"
    assert apps["com.test.working"]["installs"] == 1234


@pytest.mark.parametrize("mode", ("default", "daily"))
def test_universal_skips_google_play_and_keeps_official_metadata(mode) -> None:
    apps = {PACKAGE_UNIVERSAL: {"name": "Saved universal"}, "com.test.app": {}}
    official = {
        "store": {
            PACKAGE_UNIVERSAL: {
                "name": "Universal patches",
                "description": "Works with every app",
                "iconUrl": "https://example.com/universal.png",
            }
        }
    }
    with patch.object(
        gplay_scrape,
        "fetch_app_details",
        return_value=({"name": "Real app"}, False),
    ) as request:
        gplay_scrape.process(apps, official["store"], mode == "daily")
    request.assert_called_once_with("com.test.app")
    assert apps[PACKAGE_UNIVERSAL] == official["store"][PACKAGE_UNIVERSAL]
    assert apps["com.test.app"]["name"] == "Real app"


@pytest.mark.parametrize("daily", (False, True))
def test_app_colors_refresh_same_urls_daily_and_distinguish_failed_downloads(daily) -> None:
    apps = {
        "changed": {"iconUrl": "https://example.org/new.png", "accentColor": "#123456"},
        "saved": {"iconUrl": "https://example.org/saved.png", "accentColor": "#518cfc"},
        "missing": {"iconUrl": "https://example.org/missing.png"},
        "neutral": {"iconUrl": "https://example.org/neutral.png", "accentColor": "#123456"},
        "failed": {"iconUrl": "https://example.org/failed.png", "accentColor": "#123456"},
    }
    previous = {
        "changed": "https://example.org/old.png",
        "saved": apps["saved"]["iconUrl"],
        "missing": apps["missing"]["iconUrl"],
        "neutral": apps["neutral"]["iconUrl"],
        "failed": apps["failed"]["iconUrl"],
    }
    requested = []

    def colors(urls):
        requested.extend(urls)
        return {
            url: "#dc3c28" if url.endswith(("missing.png", "saved.png")) else None
            for url in requested
            if not url.endswith("failed.png")
        }

    with patch.object(bundle_update, "fetch_icon_colors", side_effect=colors):
        bundle_update.refresh_app_colors(apps, previous, daily)
    assert requested == [
        "https://example.org/new.png",
        *([f"https://example.org/{name}.png" for name in ("saved", "missing", "neutral", "failed")] if daily else []),
    ]
    assert "accentColor" not in apps["changed"]
    assert apps["saved"]["accentColor"] == ("#dc3c28" if daily else "#518cfc")
    assert apps["missing"].get("accentColor") == ("#dc3c28" if daily else None)
    assert apps["neutral"].get("accentColor") == (None if daily else "#123456")
    assert apps["failed"]["accentColor"] == "#123456"


def test_avatar_download_failure_keeps_color_and_known_bundle_image_is_not_downloaded() -> None:
    bundles = {
        "github:1": {"avatarUrl": "https://example.org/avatar.png", "accentColor": "#518cfc"},
        "github:2": {"avatarUrl": "https://example.org/bundle.png", "accentColor": "#dc3c28"},
    }
    repos = {repo_id: dict(metadata) for repo_id, metadata in bundles.items()}
    repos["github:2"]["image"] = "unchanged-hash"
    with patch.object(bundle_update, "fetch_icon_colors", return_value={}) as colors:
        assert not bundle_update.refresh_bundle_colors(bundles, repos)
    assert list(colors.call_args.args[0]) == ["https://example.org/avatar.png"]
    assert bundles["github:1"]["accentColor"] == repos["github:1"]["accentColor"] == "#518cfc"
