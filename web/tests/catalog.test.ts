import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PACKAGE_UNIVERSAL } from "../src/constants";
import { buildCatalog, buildPatchRows } from "../src/features/catalog/model";
import {
	bundleDetailsSchema,
	catalogSchema,
} from "../src/features/catalog/schema";
import {
	getAppBundleGroups,
	getAppItems,
	getBundleItems,
	groupPatchesByApp,
} from "../src/features/catalog/search";
import type { ActiveData } from "../src/features/catalog/types";
import { buildMorpheDeepLink } from "../src/lib/repositories";
import {
	ALPHA_PACKAGE,
	artifacts,
	BETA_PACKAGE,
	COMMUNITY_ID,
	CORE_ID,
	catalog,
	TEST_TIMESTAMP,
} from "./catalog";

function getBundlePatches(data: ActiveData) {
	return data.bundles.map((bundle) => {
		const details = bundleDetailsSchema.parse(
			JSON.parse(
				artifacts.details.get(bundle.patchesUrl.split("/").at(-1) ?? "") ??
					"null",
			),
		);
		return {
			bundle,
			result: { data: { details, rows: buildPatchRows(bundle, details) } },
		};
	});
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
		expect(
			data.appItems.find((app) => app.packageName === ALPHA_PACKAGE)
				?.isOnGooglePlay,
		).toBe(true);
		expect(
			data.appItems.find((app) => app.packageName === PACKAGE_UNIVERSAL)
				?.isOnGooglePlay,
		).toBe(false);
		expect(data.categories.map((item) => item.value)).toEqual([
			"all",
			"not-on-google-play",
			"books-reference",
			"video-players-editors",
		]);
		const rows = getBundlePatches(data).flatMap(
			({ result }) => result.data.rows,
		);
		expect(rows.filter((row) => row.bundleId === CORE_ID)).toHaveLength(4);
		expect(
			rows.find((patch) => patch.patchName === "Playback options")?.versions,
		).toEqual([{ version: "2.0", isExperimental: false }]);
		expect(
			rows.find((patch) => patch.patchName === "Theme controls")
				?.isPatchPreRelease,
		).toBe(true);
	});

	it("merges repeated package compatibility and versions into one patch row", () => {
		const data = buildCatalog(catalog);
		const details = bundleDetailsSchema.parse({
			appFirstSeen: {
				[ALPHA_PACKAGE]: TEST_TIMESTAMP,
				[BETA_PACKAGE]: TEST_TIMESTAMP,
			},
			patches: [{ name: "Patch", compatiblePackagesKey: 0 }],
			compatibilities: [
				[
					{
						packageName: ALPHA_PACKAGE,
						targets: [{ version: "1.0", isExperimental: true }],
					},
					{
						packageName: ALPHA_PACKAGE,
						targets: [
							{ version: "1.0" },
							{ version: "2.0" },
							{ version: null },
						],
					},
					{ packageName: BETA_PACKAGE },
					{ packageName: BETA_PACKAGE },
				],
			],
		});
		const original = structuredClone(details);
		const rows = buildPatchRows(data.bundleMap[CORE_ID], details);
		expect(rows).toHaveLength(2);
		expect(
			rows.find((row) => row.packageName === ALPHA_PACKAGE)?.versions,
		).toEqual([
			{ version: "2.0", isExperimental: false },
			{ version: "1.0", isExperimental: false },
		]);
		expect(
			rows.find((row) => row.packageName === BETA_PACKAGE)?.versions,
		).toEqual([]);
		expect(details).toEqual(original);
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
							installs: value,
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
				installs: 0,
				isOnGooglePlay: false,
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
			).map((bundle) => bundle.id),
		).toEqual([COMMUNITY_ID]);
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
		expect(getBundleItems(data.bundles).map((bundle) => bundle.id)).toEqual([
			CORE_ID,
			COMMUNITY_ID,
		]);
		expect(
			getBundleItems(data.bundles, "", "stars").map((bundle) => bundle.id),
		).toEqual([COMMUNITY_ID, CORE_ID]);
	});

	it("groups patches in both directions and searches options without losing totals", () => {
		const data = buildCatalog(catalog);
		const bundlePatches = getBundlePatches(data);
		const groups = getAppBundleGroups(
			bundlePatches,
			ALPHA_PACKAGE,
			"AUDIO language",
		);
		expect(
			getAppBundleGroups(bundlePatches, ALPHA_PACKAGE, "")[0].patches.map(
				(patch) => patch.patchName,
			),
		).toEqual(["Playback options", "Remove ads"]);
		expect(groups).toHaveLength(1);
		expect(groups[0]).toMatchObject({
			bundleId: CORE_ID,
			totalPatchCount: 2,
		});
		expect(groups[0].patches.map((patch) => patch.patchName)).toEqual([
			"Playback options",
		]);
		expect(
			groupPatchesByApp(
				bundlePatches[0].result.data.rows,
				data,
				"",
				undefined,
				data.bundleMap[CORE_ID].appPatchCounts,
			).map((group) => group.packageName),
		).toEqual([BETA_PACKAGE, ALPHA_PACKAGE, PACKAGE_UNIVERSAL]);
	});
});

it.each([false, true])(
	"builds the Codeberg preview Add URL for prerelease=%s",
	(isPreRelease) => {
		expect(buildMorpheDeepLink("codeberg", "owner/patches", isPreRelease)).toBe(
			`https://morphe.software/add-source?codeberg=owner/patches${isPreRelease ? "/src/branch/dev" : ""}`,
		);
	},
);
