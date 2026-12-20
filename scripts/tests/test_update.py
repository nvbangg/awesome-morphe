from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from google_play_scraper.exceptions import ExtraHTTPError

import update_bundles as bundle_update
from common import repositories, repository_api
from common.constants import PACKAGE_UNIVERSAL
from common.files import load_json, save_json
from updater import catalog as catalog_module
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
        self.patches_dir = self.root / "patches"
        self.sources_path = self.root / "sources.json"
        self.repos_path = self.root / "repos.json"
        self.custom_path = self.root / "custom.json"
        save_json(self.custom_path, {})
        self.public_path = self.root / "catalog.json"
        self.state_path = self.root / "state.json"
        self.official_path = self.root / "official.json"
        self.changelog_path = self.root / "whats-new.json"
        self.markdown_path = self.root / "whats-new.md"
        for path in (self.repos_path, self.public_path, self.state_path):
            save_json(path, {})
        save_json(self.official_path, {"bundles": [{"source": "github", "repo": "MorpheApp/morphe-patches"}]})
        save_json(
            self.state_path,
            {
                "history": {},
                "mainPatches": {},
                "appHashes": {},
                "lastDaily": "2026-01-01",
            },
        )
        save_json(self.changelog_path, [])
        save_json(self.sources_path, {})
        save_json(self.repos_path, {})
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
                SOURCES_JSON_PATH=self.sources_path,
                REPOS_JSON_PATH=self.repos_path,
                CUSTOM_JSON_PATH=self.custom_path,
                BUNDLES_JSON_PATH=self.public_path,
                STATE_PATH=self.state_path,
            )
        )
        self.patch_context.enter_context(patch.object(catalog_module, "OFFICIAL_BUNDLES_PATH", self.official_path))
        self.patch_context.enter_context(patch.object(local_data, "PATCHES_DIR", self.patches_dir))
        self.fetch_repo = self.patch_context.enter_context(
            patch.object(
                repository_api,
                "fetch_repository",
                side_effect=AssertionError("Update must not request repository metadata"),
            )
        )
        self.fetch_app = self.patch_context.enter_context(
            patch.object(gplay_scrape, "_fetch_app_details", return_value=(None, False, None))
        )
        self.patch_context.enter_context(patch.object(bundle_update, "append_step_summary"))

    def add_target(
        self,
        repo: str = "owner/alpha",
        source: str = "github",
        branch: str = "main",
        timestamp: int = BUNDLE_TIME_MS,
        patches: list | None = None,
        manifest_hash: str | None = "downloaded-sha",
        version: str = "1.0.0",
    ) -> Path:
        sources = load_json(self.sources_path)
        repos = load_json(self.repos_path)
        repository_id = repo_key(repo, source)
        url = str(repositories.build_repo_url(source, repo)).lower()
        sources.setdefault(url, {"id": repository_id})
        repos.setdefault(repository_id, {"repo": repo}).setdefault("branches", {})[branch] = (
            {
                "hash": manifest_hash,
                "name": "",
                "updatedAt": timestamp,
                "version": version,
            }
            if manifest_hash is not None
            else None
        )
        save_json(self.sources_path, sources)
        save_json(self.repos_path, repos)
        prefix = repositories.bundle_file_stem(source, repo, branch)
        patch_path = self.patches_dir / f"{prefix}.json"
        save_json(patch_path, {"patches": patches if patches is not None else [self.app_patch()]})
        return patch_path

    def app_patch(self, name: str = "Patch", package_name: str = "com.test.app") -> dict:
        return {
            "name": name,
            "compatiblePackages": [{"packageName": package_name, "targets": [{"version": "1.0"}]}],
        }

    def save_repos(self, repos: dict) -> None:
        save_json(self.repos_path, repos)

    def save_history(self, history: dict) -> None:
        state = load_json(self.state_path)
        state["history"] = history
        save_json(self.state_path, state)

    def run_update(self, mode: str = "default") -> dict:
        previous_state = load_json(self.state_path)
        previous_sources = load_json(self.sources_path)
        with patch("time.time", return_value=CURRENT_TIME_SECONDS):
            bundle_update.run(mode == "daily")
        state = load_json(self.state_path)
        assert load_json(self.sources_path) == previous_sources
        assert state["lastDaily"] == previous_state["lastDaily"]
        return load_json(self.public_path)

    def test_update_reuses_catalog_without_temp_patch_files(self) -> None:
        patch_path = self.add_target()
        catalog = self.run_update()
        patch_path.unlink()
        assert self.run_update() == catalog

    def test_disabled_source_identity_cannot_be_published_through_another_alias(self) -> None:
        self.add_target()
        sources = load_json(self.sources_path)
        disabled_url = "https://github.com/owner/old-name"
        sources[disabled_url] = {"id": repo_key("owner/alpha"), "disabled": True}
        save_json(self.sources_path, sources)
        assert self.run_update()["bundles"] == []

    def test_custom_disable_and_unblock_apply_without_discovery(self) -> None:
        self.add_target()
        save_json(self.custom_path, {"https://github.com/owner/alpha": {"disabled": True}})
        assert self.run_update()["bundles"] == []
        save_json(self.custom_path, {})
        assert len(self.run_update()["bundles"]) == 1

    def test_custom_revanced_stars_subtract_without_mutating_sources(self) -> None:
        self.add_target()
        repos = load_json(self.repos_path)
        repos[repo_key("owner/alpha")]["stars"] = 50
        repos[repo_key("owner/alpha")]["branches"]["main"]["name"] = "Available bundle"
        self.save_repos(repos)
        save_json(self.custom_path, {"https://github.com/owner/alpha": {"revancedStars": 12}})
        catalog = self.run_update()
        assert len(catalog["bundles"]) == 1
        assert catalog["bundles"][0]["stars"] == 38
        assert catalog["bundles"][0]["name"] == "Available bundle"
        assert "signingKey" not in catalog["bundles"][0]
        assert catalog["bundles"][0]["patches"][0]["name"] == "Patch"

    @pytest.mark.parametrize("mode", ("default", "daily"))
    def test_bundle_colors_refresh_when_needed_and_daily(self, mode) -> None:
        neutral_avatar_url = "https://avatars.githubusercontent.com/u/1?u=avatar-hash&v=4"
        for repo in ("owner/alpha", "owner/beta", "owner/saved", "owner/removed"):
            self.add_target(repo=repo)
        repos = load_json(self.repos_path)
        repos[repo_key("owner/alpha")].update(
            imageHash="image-hash", avatarUrl="https://example.org/owner.png", accentColor="#dc3c28"
        )
        repos[repo_key("owner/beta")].update(avatarUrl="https://example.org/beta.png", accentColor="#518cfc")
        repos[repo_key("owner/saved")].update(
            imageHash="image-v2", avatarUrl="https://example.org/saved.png", accentColor="#dc3c28"
        )
        repos[repo_key("owner/removed")].update(avatarUrl=neutral_avatar_url)
        self.save_repos(repos)
        saved_image_url = repositories.build_raw_url("github", "owner/saved", "main", "patches-bundle.png")
        save_json(
            self.public_path,
            {
                "bundles": [
                    {
                        "id": repo_key("owner/beta"),
                        "avatarUrl": "https://example.org/beta.png",
                        "accentColor": "#518cfc",
                    },
                    {"id": repo_key("owner/saved"), "avatarUrl": saved_image_url, "accentColor": "#518cfc"},
                    {"id": repo_key("owner/removed"), "avatarUrl": neutral_avatar_url},
                ]
            },
        )
        alpha_image_url = repositories.build_raw_url("github", "owner/alpha", "main", "patches-bundle.png")
        requested = []

        def colors(urls):
            urls = list(urls)
            requested.extend(urls)
            return {url: "#dc3c28" if url in (alpha_image_url, saved_image_url) else None for url in urls}

        with patch.object(bundle_update, "fetch_icon_colors", side_effect=colors):
            catalog = self.run_update(mode)
        expected_urls = (
            ["https://example.org/beta.png", neutral_avatar_url] if mode == "daily" else [neutral_avatar_url]
        )
        assert requested == expected_urls
        bundles = {bundle["id"]: bundle for bundle in catalog["bundles"]}
        saved_repos = load_json(self.repos_path)
        fields = list(saved_repos[repo_key("owner/removed")])
        assert fields.index("accentColor") == fields.index("avatarUrl") + 1
        assert bundles[repo_key("owner/alpha")].get("accentColor") == "#dc3c28"
        assert saved_repos[repo_key("owner/alpha")].get("accentColor") == "#dc3c28"
        assert bundles[repo_key("owner/saved")].get("accentColor") == "#dc3c28"
        assert saved_repos[repo_key("owner/saved")].get("accentColor") == "#dc3c28"
        assert bundles[repo_key("owner/beta")].get("accentColor") == (None if mode == "daily" else "#518cfc")
        assert saved_repos[repo_key("owner/beta")].get("accentColor") == (None if mode == "daily" else "#518cfc")
        assert bundles[repo_key("owner/removed")].get("accentColor") is None

    def test_self_hosted_bundle_uses_id_links_and_drops_inactive_store(self) -> None:
        self.add_target(source="gitea")
        inactive = {"name": "Manual app", "iconUrl": "https://example.org/icon.png", "updatedAt": 123}
        save_json(self.public_path, {"store": {"com.old.app": inactive}})
        data = self.run_update("daily")
        bundle = data["bundles"][0]
        assert bundle["id"] == "gitea:1"
        assert "source" not in bundle and "repo" not in bundle
        assert bundle["repoUrl"] == "https://gitea.com/owner/alpha"
        assert bundle["deepLink"] == repositories.build_raw_url("gitea", "owner/alpha", "main", "patches-bundle.json")
        assert "com.old.app" not in data["store"]
        assert all(call.args[0] != "com.old.app" for call in self.fetch_app.call_args_list)
        assert load_json(self.changelog_path)[0]["bundles"]["gitea:1"]["repoUrl"] == bundle["repoUrl"]
        assert "bundle=gitea%3A1" in self.markdown_path.read_text(encoding="utf-8")

    @pytest.mark.parametrize(
        "branch,cache_filename",
        (("rvx-latest", "github~owner~alpha~rvx-latest.json"), ("feat/abc", "github~owner~alpha~feat%2Fabc.json")),
    )
    def test_default_branch_only_bundle_is_prerelease_and_keeps_cache(self, branch, cache_filename) -> None:
        self.add_target(branch=branch)
        repos = load_json(self.repos_path)
        repos[repo_key("owner/alpha")]["defaultBranch"] = branch
        self.save_repos(repos)
        bundle = self.run_update()["bundles"][0]
        assert bundle["branch"] == branch
        assert bundle["isPreRelease"] is True
        assert bundle["deepLink"] == f"https://morphe.software/add-source?github=owner/alpha/tree/{branch}"
        assert bundle["changelogUrl"] == repositories.build_raw_url("github", "owner/alpha", branch, "CHANGELOG.md")
        assert (self.patches_dir / cache_filename).is_file()

    @pytest.mark.parametrize(
        "rejected",
        (
            {"name": " "},
            {"name": "Patch", "options": [{"key": 42}]},
            {"name": "Patch", "compatiblePackages": [{"packageName": "com.test.app", "targets": "1.0"}]},
        ),
    )
    def test_rejected_patch_does_not_change_app_hash_or_updates(self, rejected) -> None:
        valid_patch = self.app_patch()
        self.add_target(patches=[valid_patch])
        baseline = self.run_update()
        baseline_hashes = load_json(self.state_path)["appHashes"]
        self.add_target(
            manifest_hash="next-sha",
            patches=[valid_patch, {"compatiblePackages": valid_patch["compatiblePackages"], **rejected}],
        )
        assert self.run_update() == baseline
        assert load_json(self.state_path)["appHashes"] == baseline_hashes

    @pytest.mark.parametrize(
        "field,value",
        (
            ("description", "Changed description"),
            ("options", [{"key": "setting", "title": "Changed option"}]),
            ("compatiblePackages", [{"packageName": "com.test.app", "targets": [{"version": "2.0"}]}]),
        ),
    )
    def test_accepted_patch_content_still_changes_app_hash(self, field, value) -> None:
        valid_patch = self.app_patch()
        self.add_target(patches=[valid_patch])
        self.run_update()
        previous_hashes = load_json(self.state_path)["appHashes"]
        self.add_target(manifest_hash="next-sha", patches=[{**valid_patch, field: value}], timestamp=BUNDLE_TIME_MS + 1)
        catalog = self.run_update()
        assert load_json(self.state_path)["appHashes"] != previous_hashes
        assert catalog["bundles"][0]["appUpdates"]["com.test.app"] == BUNDLE_TIME_MS + 1

    @pytest.mark.parametrize("invalid_kind", ("missing-file", "invalid-json", "template-only"))
    def test_unusable_patch_list_does_not_publish_stale_catalog(self, invalid_kind) -> None:
        path = self.add_target()
        if invalid_kind == "missing-file":
            path.unlink()
        elif invalid_kind == "invalid-json":
            path.write_bytes(b"{broken")
        else:
            save_json(path, {"patches": [self.app_patch(package_name="com.example.app")]})
        save_json(
            self.public_path,
            {
                "bundles": [{"id": repo_key("owner/alpha"), "source": "github", "repo": "owner/alpha", "patches": []}],
                "store": {"com.old.app": {"name": "Old app"}},
            },
        )
        catalog = self.run_update()
        assert catalog["bundles"] == []
        assert catalog["store"] == {}
        assert catalog["compatibilities"] == []

    def test_newer_dev_is_selected_and_only_dev_patches_are_prerelease(self) -> None:
        self.add_target(patches=[self.app_patch("Stable patch")])
        dev_patch = {**self.app_patch("Dev patch"), "category": "Media", "default": False}
        self.add_target(
            branch="dev",
            timestamp=BUNDLE_TIME_MS - 1,
            version="1.1.0-dev.1",
            patches=[{**self.app_patch("Stable patch"), "category": None}, dev_patch],
        )
        repos = load_json(self.repos_path)
        branches = repos[repo_key("owner/alpha")]["branches"]
        branches["main"].update(name="Stable bundle", signingKey="abcd ef01 2345 6789")
        branches["dev"].update(name="Dev bundle", signingKey="ed33 f353 1409 3731")
        save_json(self.repos_path, repos)
        catalog = self.run_update()
        bundle = catalog["bundles"][0]
        assert bundle["branch"] == "dev"
        assert bundle["name"] == "Dev bundle"
        assert bundle["signingKey"] == "ed33 f353 1409 3731"
        assert "isPreRelease" not in bundle
        patches = {patch["name"]: patch for patch in bundle["patches"]}
        assert "isPreRelease" not in patches["Stable patch"]
        assert "category" not in patches["Stable patch"]
        assert patches["Stable patch"]["default"] is True
        assert patches["Dev patch"]["isPreRelease"]
        assert patches["Dev patch"]["category"] == "Media"
        assert "default" not in patches["Dev patch"]
        assert "isPreRelease" not in catalog["store"]["com.test.app"]

    @pytest.mark.parametrize("valid_branch", ("main", "dev"))
    def test_valid_branch_remains_available_when_other_branch_is_unavailable(self, valid_branch) -> None:
        invalid_branch = "dev" if valid_branch == "main" else "main"
        self.add_target(branch=invalid_branch, manifest_hash=None)
        self.add_target(branch=valid_branch, patches=[self.app_patch("Valid patch")])
        catalog = self.run_update()
        bundle = catalog["bundles"][0]
        assert bundle["patches"][0]["name"] == "Valid patch"
        assert bool(bundle.get("isPreRelease")) == (valid_branch == "dev")
        assert bool(catalog["store"]["com.test.app"].get("isPreRelease")) == (valid_branch == "dev")

    def test_main_patches_track_prerelease_per_package_across_dev_and_main_updates(self) -> None:
        main_path = self.add_target(
            manifest_hash="main-1",
            version="1.0.0",
            patches=[self.app_patch("Patch A"), self.app_patch("Patch B")],
        )
        self.run_update()
        assert load_json(self.state_path)["mainPatches"] == {}

        main_path.unlink()
        self.add_target(
            branch="dev",
            manifest_hash="dev-1",
            version="1.1.0-dev.1",
            patches=[
                self.app_patch("Patch A"),
                self.app_patch("Patch A", package_name="com.other.app"),
                self.app_patch("Patch C"),
            ],
        )
        catalog = self.run_update()
        compatibilities = catalog["compatibilities"]
        patches = {
            (compatibilities[patch["compatiblePackagesKey"]][0]["packageName"], patch["name"]): patch
            for patch in catalog["bundles"][0]["patches"]
        }
        assert "isPreRelease" not in patches[("com.test.app", "Patch A")]
        assert patches[("com.other.app", "Patch A")]["isPreRelease"]
        assert patches[("com.test.app", "Patch C")]["isPreRelease"]
        assert "isPreRelease" not in catalog["store"]["com.test.app"]
        assert catalog["store"]["com.other.app"]["isPreRelease"]
        assert load_json(self.state_path)["mainPatches"] == {
            repo_key("owner/alpha"): {"com.test.app": ["Patch A", "Patch B"]}
        }

        self.add_target(
            branch="dev",
            manifest_hash="dev-2",
            version="1.1.0-dev.2",
            patches=[
                self.app_patch("Patch A"),
                self.app_patch("Patch A", package_name="com.other.app"),
                self.app_patch("Patch B"),
                self.app_patch("Patch C"),
            ],
        )
        catalog = self.run_update()
        compatibilities = catalog["compatibilities"]
        patches = {
            (compatibilities[patch["compatiblePackagesKey"]][0]["packageName"], patch["name"]): patch
            for patch in catalog["bundles"][0]["patches"]
        }
        assert "isPreRelease" not in patches[("com.test.app", "Patch B")]
        assert patches[("com.other.app", "Patch A")]["isPreRelease"]
        assert patches[("com.test.app", "Patch C")]["isPreRelease"]

        (self.patches_dir / "github~owner~alpha~dev.json").unlink()
        self.add_target(
            manifest_hash="main-2",
            version="1.0.1",
            patches=[
                self.app_patch("Patch A"),
                self.app_patch("Patch A", package_name="com.other.app"),
                self.app_patch("Patch B"),
                self.app_patch("Patch C"),
            ],
        )
        catalog = self.run_update()
        compatibilities = catalog["compatibilities"]
        patches = {
            (compatibilities[patch["compatiblePackagesKey"]][0]["packageName"], patch["name"]): patch
            for patch in catalog["bundles"][0]["patches"]
        }
        assert "isPreRelease" not in patches[("com.other.app", "Patch A")]
        assert "isPreRelease" not in patches[("com.test.app", "Patch C")]

        self.add_target(
            manifest_hash="main-3",
            version="1.1.0",
            patches=[
                self.app_patch("Patch A"),
                self.app_patch("Patch A", package_name="com.other.app"),
                self.app_patch("Patch B"),
                self.app_patch("Patch C"),
            ],
        )
        catalog = self.run_update()
        assert "branch" not in catalog["bundles"][0]
        assert load_json(self.state_path)["mainPatches"] == {}

    def test_unconfirmed_branch_cannot_restore_stale_patches(self) -> None:
        self.add_target(branch="main", patches=[])
        self.add_target(branch="dev", manifest_hash=None)
        assert self.run_update()["bundles"] == []

    @pytest.mark.parametrize(
        "main_version,dev_version,expected_branch",
        (
            ("1.0.0", "1.0.0", "main"),
            ("1.0.0", "1.0.0-dev.1", "main"),
            ("1.2.0", "1.1.0-dev.5", "main"),
            ("1.0.0", "1.1.0-dev.1", "dev"),
        ),
    )
    def test_selects_dev_branch_only_when_newer_than_main(self, main_version, dev_version, expected_branch) -> None:
        main = self.app_patch("Main patch")
        main["compatiblePackages"][0]["name"] = "Stable app"
        dev = self.app_patch("Dev patch")
        dev["compatiblePackages"][0]["name"] = "Dev app"
        self.add_target(version=main_version, patches=[main])
        self.add_target(branch="dev", timestamp=BUNDLE_TIME_MS + 1, version=dev_version, patches=[dev])
        catalog = self.run_update()
        bundle = catalog["bundles"][0]
        expected_patch, expected_app = (
            ("Main patch", "Stable app") if expected_branch == "main" else ("Dev patch", "Dev app")
        )
        assert bundle.get("branch", "main") == expected_branch
        assert bundle["patches"][0]["name"] == expected_patch
        assert catalog["store"]["com.test.app"]["name"] == expected_app

    def test_compatibility_is_deduplicated_once_without_changing_public_schema(self) -> None:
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
        self.fetch_app.reset_mock()
        with patch.object(bundle_update, "fetch_icon_colors", return_value={}):
            catalog = self.run_update(mode)
        assert self.fetch_app.call_count == (1 if mode == "daily" else 0)
        assert catalog["store"]["com.test.app"]["name"] == "Official app"
        assert catalog["bundles"][0]["firstSeen"] == FIRST_SEEN_MS
        assert catalog["bundles"][0]["isOfficial"]

    def test_repository_rename_keeps_id_cache_and_first_seen(self) -> None:
        self.add_target()
        save_json(self.official_path, {"bundles": [{"source": "github", "repo": "owner/alpha", "hotRank": 0}]})
        original = self.run_update()
        saved_bundle = original["bundles"][0]
        repos = load_json(self.repos_path)
        repos[repo_key("owner/alpha")]["repo"] = "owner/renamed"
        self.save_repos(repos)
        renamed = self.run_update()["bundles"][0]
        assert renamed["id"] == saved_bundle["id"]
        assert renamed["repo"] == "owner/renamed"
        for field in ("firstSeen", "appFirstSeen", "appUpdates", "patches", "hotRank", "isOfficial"):
            assert renamed[field] == saved_bundle[field]

    def test_hot_ranks_follow_official_and_activity_priority_without_gaps(self) -> None:
        now_ms = CURRENT_TIME_SECONDS * 1000
        targets = (
            ("owner/official-a", BUNDLE_TIME_MS, 0),
            ("owner/official-b", now_ms, 1000),
            ("owner/recent-popular", now_ms - 2, 30),
            ("owner/recent-newer", now_ms - 1, 10),
            ("owner/old-newer", now_ms - catalog_module.HOT_RANK_ACTIVE_MS - 1, 1),
            ("owner/old-popular", now_ms - catalog_module.HOT_RANK_ACTIVE_MS - 2, 100),
            ("MorpheApp/morphe-patches", BUNDLE_TIME_MS, 0),
        )
        for repo, timestamp, _stars in targets:
            self.add_target(repo=repo, timestamp=timestamp)
        self.add_target(repo="owner/invalid", patches=[])
        repos = load_json(self.repos_path)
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
        assert {bundle["repo"]: bundle["hotRank"] for bundle in catalog["bundles"]} == {
            repo: rank for rank, repo in enumerate(expected_order)
        }

    @pytest.mark.parametrize("has_current_name", (True, False))
    def test_official_aliases_prefer_current_name_then_best_rank(self, has_current_name) -> None:
        self.add_target("owner/renamed")
        self.add_target(repo="owner/beta")
        sources = load_json(self.sources_path)
        sources["https://github.com/owner/alpha"] = {"id": repo_key("owner/renamed")}
        sources["https://github.com/owner/older"] = {"id": repo_key("owner/renamed")}
        save_json(self.sources_path, sources)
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

    @pytest.mark.parametrize("official_state", ("missing", "empty", "invalid"))
    def test_missing_or_empty_official_catalog_stops_without_saved_catalog(self, official_state) -> None:
        self.add_target()
        if official_state == "missing":
            self.official_path.unlink()
        elif official_state == "empty":
            save_json(self.official_path, {})
        else:
            self.official_path.write_bytes(b"{broken")
        with pytest.raises(ValueError):
            bundle_update.run()
        assert load_json(self.public_path) == {}

    def test_missing_official_catalog_preserves_saved_official_metadata(self) -> None:
        self.add_target("owner/official-a")
        self.add_target("owner/beta")
        repos = load_json(self.repos_path)
        repos[repo_key("owner/beta")]["stars"] = 50
        self.save_repos(repos)
        save_json(
            self.official_path,
            {
                "bundles": [
                    {
                        "source": "github",
                        "repo": "owner/official-a",
                        "hotRank": 1,
                        "donate": "https://ko-fi.com/official",
                    }
                ]
            },
        )
        initial = {bundle["repo"]: bundle for bundle in self.run_update()["bundles"]}
        assert initial["owner/official-a"]["isOfficial"]

        self.official_path.unlink()
        fallback = self.run_update()
        bundles = {bundle["repo"]: bundle for bundle in fallback["bundles"]}
        assert bundles["owner/official-a"]["isOfficial"]
        assert bundles["owner/official-a"]["hotRank"] == 0
        assert bundles["owner/official-a"]["donate"] == "https://ko-fi.com/official"
        assert "isOfficial" not in bundles["owner/beta"]
        assert bundles["owner/beta"]["hotRank"] == 1

    def test_normal_update_preserves_daily_history_baseline(self) -> None:
        self.add_target()
        self.run_update()
        assert load_json(self.state_path)["history"] == {}
        assert load_json(self.changelog_path) == []
        self.run_update("daily")
        assert load_json(self.state_path)["history"] == {repo_key("owner/alpha"): {"com.test.app": ["Patch"]}}
        assert load_json(self.changelog_path)[0]["bundles"][repo_key("owner/alpha")]["isNew"]
        assert self.markdown_path.is_file()

    def test_unavailable_and_invalid_bundles_keep_history_without_being_published(self) -> None:
        saved_history = {
            repo_key("owner/unavailable"): {"com.old.app": ["Old patch"]},
            repo_key("owner/invalid"): {"com.invalid.app": ["Old patch"]},
            repo_key("owner/removed"): {"com.removed.app": ["Old patch"]},
        }
        self.save_history(saved_history)
        self.add_target(repo="owner/unavailable", manifest_hash=None)
        self.add_target(repo="owner/invalid", patches=[])
        self.add_target(repo="owner/template", patches=[self.app_patch(package_name="com.example.app")])
        catalog = self.run_update("daily")
        assert catalog["bundles"] == []
        assert load_json(self.state_path)["history"] == {
            repo_key("owner/unavailable"): {"com.old.app": ["Old patch"]},
            repo_key("owner/invalid"): {"com.invalid.app": ["Old patch"]},
        }
        assert load_json(self.changelog_path) == []

    def test_returning_bundle_only_announces_added_patches(self) -> None:
        self.save_history({repo_key("owner/alpha"): {"com.test.app": ["Patch"]}})
        self.add_target(manifest_hash=None)
        self.run_update("daily")
        self.add_target()
        self.run_update("daily")
        assert load_json(self.changelog_path) == []
        self.add_target(manifest_hash="next-sha", patches=[self.app_patch(), self.app_patch(name="Added patch")])
        self.run_update("daily")
        changes = load_json(self.changelog_path)[0]["bundles"][repo_key("owner/alpha")]
        assert "isNew" not in changes
        assert changes["apps"] == {"com.test.app": {"patches": ["Added patch"]}}

    def test_known_app_in_new_bundle_is_not_a_new_app_in_telegram(self) -> None:
        old_id = repo_key("owner/unavailable")
        self.save_history({old_id: {"com.test.app": ["Patch"]}})
        self.add_target(repo="owner/unavailable", manifest_hash=None)
        self.add_target()
        self.run_update("daily")
        assert old_id in load_json(self.state_path)["history"]
        markdown = self.markdown_path.read_text(encoding="utf-8")
        assert "owner/alpha" in markdown
        assert "com.test.app" not in markdown

    def test_known_app_added_to_existing_bundle_is_not_announced(self) -> None:
        self.save_history(
            {
                repo_key("owner/unavailable"): {"com.test.app": ["Patch"]},
                repo_key("owner/alpha"): {"com.other.app": ["Other patch"]},
            }
        )
        self.add_target(repo="owner/unavailable", manifest_hash=None)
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

    def test_same_day_skip_preserves_baseline_and_removes_stale_notification(self) -> None:
        self.clock.now.return_value = datetime(2026, 11, 15, 23, 30, tzinfo=UTC)
        self.add_target()
        self.run_update("daily")
        assert load_json(self.changelog_path)[0]["date"] == "November 15, 2026"
        history = load_json(self.state_path)["history"]
        changelog = self.changelog_path.read_bytes()
        self.add_target(manifest_hash="next-sha", patches=[self.app_patch(name="Next patch")])
        self.run_update("daily")
        assert load_json(self.state_path)["history"] == history
        assert self.changelog_path.read_bytes() == changelog
        assert not self.markdown_path.exists()
        self.clock.now.return_value += timedelta(days=1)
        self.run_update("daily")
        assert load_json(self.changelog_path)[0]["date"] == "November 16, 2026"
        assert load_json(self.changelog_path)[0]["bundles"][repo_key("owner/alpha")]["apps"] == {
            "com.test.app": {"patches": ["Next patch"]}
        }

    def test_official_status_and_metadata_do_not_leak_across_hosts(self) -> None:
        self.add_target()
        self.add_target(source="gitlab")
        self.add_target(repo="owner/beta")
        repos = load_json(self.repos_path)
        repos[repo_key("owner/alpha")].update(
            {
                "stars": 100,
                "description": "GitHub",
                "isArchived": True,
                "donate": "https://ko-fi.com/alpha",
            }
        )
        repos[repo_key("owner/alpha", "gitlab")].update({"stars": 5, "description": "GitLab"})
        self.save_repos(repos)
        save_json(
            self.official_path,
            {
                "bundles": [
                    {
                        "id": repo_key("owner/alpha"),
                        "source": "github",
                        "repo": "owner/alpha",
                        "hotRank": 0,
                        "donate": "https://buymeacoffee.com/fallback",
                    },
                    {
                        "id": repo_key("owner/beta"),
                        "source": "github",
                        "repo": "owner/beta",
                        "hotRank": 1,
                        "donate": "https://buymeacoffee.com/beta",
                    },
                ]
            },
        )
        bundles = {(bundle["source"], bundle["repo"]): bundle for bundle in self.run_update()["bundles"]}
        assert bundles[("github", "owner/alpha")]["isOfficial"]
        assert bundles[("github", "owner/alpha")]["donate"] == "https://ko-fi.com/alpha"
        assert bundles[("github", "owner/beta")]["donate"] == "https://buymeacoffee.com/beta"
        assert "signingKey" not in bundles[("github", "owner/beta")]
        assert "isOfficial" not in bundles[("gitlab", "owner/alpha")]
        assert "donate" not in bundles[("gitlab", "owner/alpha")]
        assert "signingKey" not in bundles[("gitlab", "owner/alpha")]
        assert bundles[("github", "owner/alpha")]["stars"] == 100
        assert bundles[("gitlab", "owner/alpha")]["stars"] == 5
        assert bundles[("github", "owner/alpha")]["isArchived"]
        assert "isArchived" not in bundles[("gitlab", "owner/alpha")]

    @pytest.mark.parametrize("mode", ("default", "daily"))
    def test_update_prunes_history_for_removed_and_source_disabled_repos(self, mode: str) -> None:
        self.add_target("owner/alpha")
        active_id = repo_key("owner/alpha")
        unavailable_id = repo_key("owner/unavailable")
        custom_disabled_id = repo_key("owner/beta")
        source_disabled_id = repo_key("owner/invalid")
        removed_id = repo_key("owner/removed")

        sources = load_json(self.sources_path)
        sources["https://github.com/owner/unavailable"] = {"id": unavailable_id}
        sources["https://github.com/owner/beta"] = {"id": custom_disabled_id}
        sources["https://github.com/owner/invalid"] = {"id": source_disabled_id}
        sources["https://github.com/owner/invalid-alias"] = {"id": source_disabled_id, "disabled": True}
        save_json(self.sources_path, sources)
        save_json(self.custom_path, {"https://github.com/owner/beta": {"disabled": True}})

        state = load_json(self.state_path)
        state["history"] = {
            active_id: {"com.test.app": ["Patch A"]},
            unavailable_id: {"com.test.unavailable": ["Patch U"]},
            custom_disabled_id: {"com.test.custom": ["Patch C"]},
            source_disabled_id: {"com.test.source": ["Patch S"]},
            removed_id: {"com.test.removed": ["Patch R"]},
        }
        save_json(self.state_path, state)

        self.run_update(mode)

        saved_history = load_json(self.state_path)["history"]
        assert set(saved_history) == {active_id, unavailable_id, custom_disabled_id}
        assert saved_history[unavailable_id] == {"com.test.unavailable": ["Patch U"]}
        assert saved_history[custom_disabled_id] == {"com.test.custom": ["Patch C"]}


def test_google_play_failure_preserves_saved_app_and_updates_other_apps() -> None:
    saved_app = {"name": "Saved app", "installs": 100, "category": "Tools"}
    apps = {"com.test.failed": dict(saved_app), "com.test.working": {}}

    def fetch_app(package_name: str, **_kwargs: object) -> dict:
        if package_name == "com.test.failed":
            raise ExtraHTTPError("HTTP 503")
        return {"title": "Working app", "realInstalls": 1234}

    errors: list[str] = []
    with patch.object(gplay_scrape, "gplay_app", side_effect=fetch_app):
        gplay_scrape.process(apps, {}, True, errors)
    assert apps["com.test.failed"] == saved_app
    assert apps["com.test.working"]["name"] == "Working app"
    assert apps["com.test.working"]["installs"] == 1200
    assert errors == ["`com.test.failed`: HTTP 503"]


@pytest.mark.parametrize(
    "raw,expected",
    (
        (0, 0),
        (950, 950),
        (1_234, 1_200),
        (123_456, 123_500),
        (12_345_678, 12_300_000),
        (1_234_567_890, 1_200_000_000),
    ),
)
def test_round_installs_matches_compact_display_precision(raw: int, expected: int) -> None:
    assert gplay_scrape._round_installs(raw) == expected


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
    with patch.object(gplay_scrape, "_fetch_app_details", return_value=({"name": "Real app"}, False, None)) as request:
        gplay_scrape.process(apps, official["store"], mode == "daily")
    request.assert_called_once_with("com.test.app")
    assert apps[PACKAGE_UNIVERSAL] == official["store"][PACKAGE_UNIVERSAL]
    assert apps["com.test.app"]["name"] == "Real app"


@pytest.mark.parametrize("daily", (False, True))
def test_app_colors_retry_missing_daily_and_skip_saved_unchanged_urls(daily) -> None:
    apps = {
        "changed": {"iconUrl": "https://example.org/new.png", "accentColor": "#123456"},
        "saved": {"iconUrl": "https://example.org/saved.png", "accentColor": "#518cfc"},
        "missing": {"iconUrl": "https://example.org/missing.png"},
        "failed": {"iconUrl": "https://example.org/failed.png"},
    }
    previous = {
        "changed": "https://example.org/old.png",
        "saved": apps["saved"]["iconUrl"],
        "missing": apps["missing"]["iconUrl"],
        "failed": apps["failed"]["iconUrl"],
    }
    requested = []

    def colors(urls):
        requested.extend(urls)
        return {
            url: "#dc3c28" if url.endswith("missing.png") else None
            for url in requested
            if not url.endswith("failed.png")
        }

    with patch.object(bundle_update, "fetch_icon_colors", side_effect=colors):
        bundle_update._refresh_app_colors(apps, previous, daily)
    assert requested == [
        "https://example.org/new.png",
        *([f"https://example.org/{name}.png" for name in ("missing", "failed")] if daily else []),
    ]
    assert "accentColor" not in apps["changed"]
    assert apps["saved"]["accentColor"] == "#518cfc"
    assert apps["missing"].get("accentColor") == ("#dc3c28" if daily else None)
    assert "accentColor" not in apps["failed"]


def test_bundle_color_download_failure_keeps_saved_color() -> None:
    bundles = {
        "github:1": {"avatarUrl": "https://example.org/avatar.png", "accentColor": "#518cfc"},
        "github:2": {"avatarUrl": "https://example.org/bundle.png", "accentColor": "#dc3c28"},
    }
    repos = {repo_id: dict(metadata) for repo_id, metadata in bundles.items()}
    repos["github:2"]["imageHash"] = "unchanged-hash"
    with patch.object(bundle_update, "fetch_icon_colors", return_value={}) as colors:
        assert not bundle_update._refresh_bundle_colors(bundles, repos, True)
    assert list(colors.call_args.args[0]) == ["https://example.org/avatar.png"]
    assert bundles["github:1"]["accentColor"] == repos["github:1"]["accentColor"] == "#518cfc"
    assert bundles["github:2"]["accentColor"] == repos["github:2"]["accentColor"] == "#dc3c28"


@pytest.mark.parametrize(
    "url,versioned",
    (
        ("https://avatars.githubusercontent.com/u/1?u=avatar-hash&v=4", True),
        ("https://avatars.githubusercontent.com/u/1?v=4", False),
        ("https://gitlab.com/uploads/-/system/user/avatar/1/avatar.png?v=123", True),
        ("https://gitlab.com/uploads/-/system/user/avatar/1/avatar.png", False),
        ("https://secure.gravatar.com/avatar/email-hash?s=128", False),
    ),
)
def test_daily_avatar_refresh_uses_url_version(url, versioned):
    bundles = {"github:1": {"avatarUrl": url}}
    repos = {"github:1": {"accentColor": None}}
    with patch.object(bundle_update, "fetch_icon_colors", return_value={url: None}) as colors:
        bundle_update._refresh_bundle_colors(bundles, repos, True)
        assert list(colors.call_args.args[0]) == ([] if versioned else [url])
    assert repos["github:1"]["accentColor"] is None


@pytest.mark.parametrize(
    "source,branch,target",
    (
        ("github", "main", "https://morphe.software/add-source?github=owner/patches"),
        ("github", "rvx-latest", "https://morphe.software/add-source?github=owner/patches/tree/rvx-latest"),
        ("github", "fix/v1", "https://morphe.software/add-source?github=owner/patches/tree/fix/v1"),
        ("gitlab", "dev", "https://morphe.software/add-source?gitlab=owner/patches/-/tree/dev"),
        ("gitlab", "fix/v1", "https://morphe.software/add-source?gitlab=owner/patches/-/tree/fix/v1"),
        ("codeberg", "dev", "https://morphe.software/add-source?codeberg=owner/patches/src/branch/dev"),
        ("codeberg", "fix/v1", "https://morphe.software/add-source?codeberg=owner/patches/src/branch/fix/v1"),
        ("gitea", "dev", "https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev"),
        ("gitea", "fix/v1", "https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=fix%2Fv1"),
        ("gitdab", "dev", "https://gitdab.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev"),
        ("gitdab", "fix/v1", "https://gitdab.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=fix%2Fv1"),
    ),
)
def test_source_links_use_morphe_only_for_configured_platforms(source, branch, target):
    links = catalog_module._build_source_links(source, "owner/patches", branch)
    assert links["deepLink"] == target
    assert links["repoUrl"] == repositories.build_repo_url(source, "owner/patches")
    if source in ("gitea", "gitdab"):
        assert "source" not in links and "repo" not in links
        assert repositories.parse_repo_url(target) == (source, "owner/patches")
    else:
        assert links["source"] == source
        assert links["repo"] == "owner/patches"
