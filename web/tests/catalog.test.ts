import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PACKAGE_UNIVERSAL } from "../src/constants";
import { buildBundleUrls } from "../src/features/catalog/helpers";
import { buildCatalog, buildPatchRows } from "../src/features/catalog/model";
import {
	bundleDetailsSchema,
	catalogSchema,
} from "../src/features/catalog/schema";
import {
	getAppBundleGroups,
	getAppItems,
	getBundleAppGroups,
	getBundleItems,
} from "../src/features/catalog/search";
import type { ActiveData } from "../src/features/catalog/types";
import {
	ALPHA_PACKAGE,
	artifacts,
	BETA_PACKAGE,
	COMMUNITY_KEY,
	CORE_KEY,
	catalog,
	TEST_TIMESTAMP,
} from "./catalog";

function getRows(data: ActiveData) {
	return data.bundles.flatMap((bundle) =>
		buildPatchRows(
			bundle,
			bundleDetailsSchema.parse(
				JSON.parse(
					artifacts.details.get(bundle.patchesUrl.split("/").at(-1) ?? "") ??
						"null",
				),
			),
		),
	);
}

describe("catalog rules", () => {
	beforeEach(() => vi.useFakeTimers({ now: TEST_TIMESTAMP }));
	afterEach(() => vi.useRealTimers());

	it("builds consistent app, bundle and universal indexes from validated JSON", () => {
		const data = buildCatalog(catalogSchema.parse(catalog));
		expect(data.stats).toMatchObject({
			appsCount: 2,
			bundlesCount: 2,
			categoryBundlesCount: { official: 1, unofficial: 1 },
		});
		expect(
			data.appItems.find((app) => app.packageName === ALPHA_PACKAGE)
				?.patchCount,
		).toBe(3);
		expect(
			data.appItems.find((app) => app.packageName === PACKAGE_UNIVERSAL)
				?.patchCount,
		).toBe(1);
		const rows = getRows(data);
		expect(rows.filter((row) => row.bundleKey === CORE_KEY)).toHaveLength(4);
		expect(
			rows.find((patch) => patch.patchName === "Playback options")?.versions,
		).toEqual([{ version: "2.0", isExperimental: false }]);
		expect(
			rows.find((patch) => patch.patchName === "Theme controls")
				?.isPatchPreRelease,
		).toBe(true);
	});

	it.each([undefined, null, {}])(
		"keeps apps and patches available with unavailable display metadata (%j)",
		(value) => {
			const data = buildCatalog(
				catalogSchema.parse({
					...catalog,
					store: {
						...catalog.store,
						[ALPHA_PACKAGE]: {
							...catalog.store[ALPHA_PACKAGE],
							name: value,
							iconUrl: value,
							description: value,
							minInstalls: value,
							category: value,
						},
					},
				}),
			);
			expect(
				data.appItems.find((app) => app.packageName === ALPHA_PACKAGE),
			).toMatchObject({
				appName: ALPHA_PACKAGE,
				appIcon: "",
				description: "",
				minInstalls: 0,
			});
			expect(
				data.appItems.find((app) => app.packageName === BETA_PACKAGE),
			).toMatchObject({ appName: "Beta Reader" });
			expect(data.appBundlesMap[ALPHA_PACKAGE]).toHaveLength(2);
			expect(data.stats).toMatchObject({ appsCount: 2, bundlesCount: 2 });
		},
	);

	it("combines accent-insensitive multiword search with category filtering", () => {
		const data = buildCatalog(catalog);
		expect(
			getAppItems(data.appItems, "ĐỌC ngoai", "default", "books-reference").map(
				(app) => app.packageName,
			),
		).toEqual([BETA_PACKAGE]);
		expect(
			getAppItems(
				data.appItems,
				"ĐỌC ngoai",
				"default",
				"video-players-editors",
			),
		).toEqual([]);
		expect(
			getBundleItems(
				data.bundles,
				"GROUP COMMUNITY",
				"default",
				"unofficial",
			).map((bundle) => bundle.key),
		).toEqual([COMMUNITY_KEY]);
	});

	it("preserves default ranking, explicit sort order and universal-last placement", () => {
		const data = buildCatalog(catalog);
		expect(getAppItems(data.appItems).map((app) => app.packageName)).toEqual([
			BETA_PACKAGE,
			ALPHA_PACKAGE,
			PACKAGE_UNIVERSAL,
		]);
		expect(
			getAppItems(data.appItems, "", "patches").map((app) => app.packageName),
		).toEqual([ALPHA_PACKAGE, BETA_PACKAGE, PACKAGE_UNIVERSAL]);
		expect(getBundleItems(data.bundles).map((bundle) => bundle.key)).toEqual([
			CORE_KEY,
			COMMUNITY_KEY,
		]);
		expect(
			getBundleItems(data.bundles, "", "stars").map((bundle) => bundle.key),
		).toEqual([COMMUNITY_KEY, CORE_KEY]);
	});

	it("groups patches in both directions and searches options without losing totals", () => {
		const data = buildCatalog(catalog);
		const rows = getRows(data);
		const groups = getAppBundleGroups(
			data,
			ALPHA_PACKAGE,
			"AUDIO language",
			rows,
		);
		expect(
			getAppBundleGroups(data, ALPHA_PACKAGE, "", rows)[0].patches.map(
				(patch) => patch.patchName,
			),
		).toEqual(["Playback options", "Remove ads"]);
		expect(groups).toHaveLength(1);
		expect(groups[0]).toMatchObject({
			bundleKey: CORE_KEY.toLowerCase(),
			totalPatchCount: 2,
		});
		expect(groups[0].patches.map((patch) => patch.patchName)).toEqual([
			"Playback options",
		]);
		expect(
			getBundleAppGroups(
				data,
				CORE_KEY,
				"",
				rows.filter((row) => row.bundleKey === CORE_KEY),
			).map((group) => group.packageName),
		).toEqual([BETA_PACKAGE, ALPHA_PACKAGE, PACKAGE_UNIVERSAL]);
	});
});

it.each([false, true])(
	"builds Codeberg repo, release and Add URLs for prerelease=%s",
	(isPreRelease) => {
		expect(buildBundleUrls("codeberg", "owner/patches", isPreRelease)).toEqual({
			repoUrl: "https://codeberg.org/owner/patches",
			changelogUrl: "https://codeberg.org/owner/patches/releases",
			deepLink: `https://morphe.software/add-source?codeberg=owner/patches${isPreRelease ? "/src/branch/dev" : ""}`,
		});
	},
);
