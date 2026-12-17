import {
	CATEGORY_LABEL_UNIVERSAL,
	CATEGORY_UNIVERSAL,
	PACKAGE_UNIVERSAL,
	UI_NEW_BADGE_MS,
} from "@/constants";
import { type AppMeta, getAppMeta } from "@/features/catalog/helpers";
import type { BundleDetailsArtifact } from "@/features/catalog/schema";
import type {
	ActiveData,
	AppItem,
	Bundle,
	RowItem,
} from "@/features/catalog/types";
import { isNew } from "@/lib/formatters";
import { simplifyString } from "@/lib/stringUtils";

function parseSearchQuery(query: string): string[] {
	return query.trim().split(/\s+/).map(simplifyString).filter(Boolean);
}

function compareUniversalApp(
	appItemA: { packageName?: string },
	appItemB: { packageName?: string },
): number {
	if (
		appItemA.packageName &&
		appItemB.packageName &&
		(appItemA.packageName === PACKAGE_UNIVERSAL) !==
			(appItemB.packageName === PACKAGE_UNIVERSAL)
	) {
		return appItemA.packageName === PACKAGE_UNIVERSAL ? 1 : -1;
	}
	return 0;
}

function compareDefaultApp(
	appItemA: {
		packageName?: string;
		installs: number;
		appName: string;
		patchCount?: number;
	},
	appItemB: {
		packageName?: string;
		installs: number;
		appName: string;
		patchCount?: number;
	},
): number {
	return (
		compareUniversalApp(appItemA, appItemB) ||
		appItemB.installs - appItemA.installs ||
		(appItemB.patchCount ?? 0) - (appItemA.patchCount ?? 0) ||
		appItemA.appName.localeCompare(appItemB.appName) ||
		(appItemA.packageName || "").localeCompare(appItemB.packageName || "")
	);
}

function compareDefaultBundle(
	bundleItemA: Bundle,
	bundleItemB: Bundle,
): number {
	return bundleItemA.hotRank - bundleItemB.hotRank;
}

function comparePatches(patchA: RowItem, patchB: RowItem): number {
	const isNewA = isNew(patchA.firstSeen);
	const isNewB = isNew(patchB.firstSeen);
	if (isNewA !== isNewB) {
		return isNewA ? -1 : 1;
	}
	if (isNewA && isNewB) {
		const diffFirstSeen = (patchB.firstSeen || 0) - (patchA.firstSeen || 0);
		if (diffFirstSeen !== 0) return diffFirstSeen;
	}
	return 0;
}

const BUNDLE_SORT_KEY_MAP: Record<string, (bundle: Bundle) => number> = {
	new: (bundle) => -bundle.firstSeen,
	updated: (bundle) => -bundle.updatedAt,
	stars: (bundle) => -bundle.stars,
	apps: (bundle) => -bundle.appCount,
	patches: (bundle) => -bundle.patchCount,
};

const APP_SORT_KEY_MAP: Record<string, (app: AppItem) => number> = {
	new: (app) => -app.firstSeen,
	updated: (app) => -app.updatedAt,
	patches: (app) => -app.patchCount,
};

export function getAppItems(
	appItems: AppItem[],
	searchQuery = "",
	sortOrder = "default",
	categoryFilter = "all",
): AppItem[] {
	let appList: AppItem[];

	const queryWords = parseSearchQuery(searchQuery);
	const hasCategoryFilter = categoryFilter !== "all";
	if (hasCategoryFilter || queryWords.length > 0) {
		appList = appItems.filter((appItem) => {
			if (hasCategoryFilter && appItem.categorySlug !== categoryFilter) {
				return false;
			}
			return queryWords.every((word) => appItem.searchableText.includes(word));
		});
	} else {
		appList = [...appItems];
	}

	const appSortKeySelector = APP_SORT_KEY_MAP[sortOrder];
	appList.sort((appItemA, appItemB) => {
		const universalDiff = compareUniversalApp(appItemA, appItemB);
		if (universalDiff !== 0) return universalDiff;

		if (appSortKeySelector) {
			return (
				appSortKeySelector(appItemA) - appSortKeySelector(appItemB) ||
				compareDefaultApp(appItemA, appItemB)
			);
		}
		if (sortOrder === "alpha") {
			return (
				appItemA.appName.localeCompare(appItemB.appName) ||
				compareDefaultApp(appItemA, appItemB)
			);
		}
		return compareDefaultApp(appItemA, appItemB);
	});

	return appList;
}

export function getAvailableCategories(
	appItems: AppItem[],
): { value: string; label: string }[] {
	const categoriesMap = new Map<string, string>();
	let hasNotOnGooglePlay = false;

	for (const appItem of appItems) {
		if (appItem.categorySlug === CATEGORY_UNIVERSAL) {
			hasNotOnGooglePlay = true;
		} else if (appItem.category) {
			categoriesMap.set(appItem.categorySlug, appItem.category);
		}
	}

	const sortedCategories = Array.from(categoriesMap.entries())
		.sort(([, labelA], [, labelB]) => labelA.localeCompare(labelB))
		.map(([value, label]) => ({ value, label }));

	return [
		{ value: "all", label: "All categories" },
		...(hasNotOnGooglePlay
			? [{ value: CATEGORY_UNIVERSAL, label: CATEGORY_LABEL_UNIVERSAL }]
			: []),
		...sortedCategories,
	];
}

export function getBundleItems(
	bundles: Bundle[],
	searchQuery = "",
	sortOrder = "default",
	categoryFilter = "all",
): Bundle[] {
	let bundleList: Bundle[];

	const queryWords = parseSearchQuery(searchQuery);
	const isOfficialFilter = categoryFilter === "official";
	const isUnofficialFilter = categoryFilter === "unofficial";
	const hasCategoryFilter = isOfficialFilter || isUnofficialFilter;
	if (hasCategoryFilter || queryWords.length > 0) {
		bundleList = bundles.filter((bundleItem) => {
			if (isOfficialFilter && !bundleItem.isOfficial) return false;
			if (isUnofficialFilter && bundleItem.isOfficial) return false;

			return queryWords.every((word) =>
				bundleItem.searchableText.includes(word),
			);
		});
	} else {
		bundleList = [...bundles];
	}

	const bundleSortKeySelector = BUNDLE_SORT_KEY_MAP[sortOrder];
	if (bundleSortKeySelector) {
		bundleList.sort(
			(bundleA, bundleB) =>
				bundleSortKeySelector(bundleA) - bundleSortKeySelector(bundleB) ||
				compareDefaultBundle(bundleA, bundleB),
		);
	} else if (sortOrder === "alpha") {
		bundleList.sort(
			(bundleA, bundleB) =>
				bundleA.name.localeCompare(bundleB.name) ||
				compareDefaultBundle(bundleA, bundleB),
		);
	} else {
		bundleList.sort(compareDefaultBundle);
	}

	return bundleList;
}

export interface BundleGroupData {
	bundleId: string;
	bundleMeta: Bundle;
	bundleDetails?: BundleDetailsArtifact;
	patches: RowItem[];
	totalPatchCount: number;
}

export function getAppBundleGroups(
	activeData: ActiveData,
	packageName: string,
	searchQuery: string,
	patches: RowItem[],
	sortByUpdated: boolean = false,
	bundleDetailsMap?: ReadonlyMap<string, BundleDetailsArtifact>,
): BundleGroupData[] {
	const rawBundlesMap = new Map<
		string,
		{ patches: RowItem[]; bundleMeta: Bundle }
	>();
	for (const bundle of activeData.appBundlesMap[packageName] ?? []) {
		rawBundlesMap.set(bundle.id, {
			patches: [],
			bundleMeta: bundle,
		});
	}
	for (const patchItem of patches) {
		if (patchItem.packageName !== packageName) continue;
		rawBundlesMap.get(patchItem.bundleId)?.patches.push(patchItem);
	}

	const queryWords = parseSearchQuery(searchQuery);
	const result: BundleGroupData[] = [];

	for (const [bundleId, group] of rawBundlesMap.entries()) {
		const totalPatchCount = group.bundleMeta.appPatchCounts[packageName];
		let filteredPatches = group.patches;

		if (queryWords.length > 0) {
			const bundleNameClean = simplifyString(group.bundleMeta.name);
			const bundleRepoClean = simplifyString(
				group.bundleMeta.repo ?? group.bundleMeta.repoUrl,
			);
			const isBundleMatched = queryWords.every(
				(word) =>
					bundleNameClean.includes(word) || bundleRepoClean.includes(word),
			);

			if (!isBundleMatched) {
				filteredPatches = group.patches.filter((patchItem) =>
					queryWords.every((word) =>
						patchItem.searchPatchesText.includes(word),
					),
				);
			}
		}

		if (filteredPatches.length > 0 || group.patches.length === 0) {
			result.push({
				bundleId,
				bundleMeta: group.bundleMeta,
				bundleDetails: bundleDetailsMap?.get(bundleId),
				patches: filteredPatches.slice().sort(comparePatches),
				totalPatchCount,
			});
		}
	}

	const now = Date.now();

	return result.sort((groupA, groupB) => {
		if (sortByUpdated) {
			const updatedA =
				groupA.bundleDetails?.appUpdates?.[packageName] ??
				groupA.bundleMeta.updatedAt;
			const updatedB =
				groupB.bundleDetails?.appUpdates?.[packageName] ??
				groupB.bundleMeta.updatedAt;

			const isRecentA = now - updatedA <= UI_NEW_BADGE_MS;
			const isRecentB = now - updatedB <= UI_NEW_BADGE_MS;

			if (isRecentA !== isRecentB) {
				return isRecentA ? -1 : 1;
			}

			if (isRecentA && isRecentB) {
				const diffUpdated = updatedB - updatedA;
				if (diffUpdated !== 0) return diffUpdated;
			}
		}
		return compareDefaultBundle(groupA.bundleMeta, groupB.bundleMeta);
	});
}

export interface AppGroupData {
	packageName: string;
	appMeta: AppMeta;
	patches: RowItem[];
	totalPatchCount: number;
}

export function groupPatchesByApp(
	patches: RowItem[],
	activeData: ActiveData,
	searchQuery: string = "",
	appFirstSeen?: Record<string, number>,
	appPatchCounts?: Record<string, number>,
): AppGroupData[] {
	const rawAppsMap = new Map<
		string,
		{ patches: RowItem[]; appMeta: AppGroupData["appMeta"] }
	>();
	for (const packageName of Object.keys(appPatchCounts ?? {})) {
		rawAppsMap.set(packageName, {
			patches: [],
			appMeta: getAppMeta(packageName, activeData.namesMap),
		});
	}
	for (const patchItem of patches) {
		const packageName = patchItem.packageName;
		let group = rawAppsMap.get(packageName);
		if (!group) {
			group = {
				patches: [],
				appMeta: getAppMeta(packageName, activeData.namesMap),
			};
			rawAppsMap.set(packageName, group);
		}
		group.patches.push(patchItem);
	}

	const queryWords = parseSearchQuery(searchQuery);
	const result: AppGroupData[] = [];

	for (const [packageName, group] of rawAppsMap.entries()) {
		const totalPatchCount =
			appPatchCounts?.[packageName] ?? group.patches.length;
		let filteredPatches = group.patches;

		if (queryWords.length > 0) {
			const appNameClean = simplifyString(group.appMeta.appName);
			const packageNameClean = simplifyString(packageName);
			const isAppMatched = queryWords.every(
				(word) =>
					appNameClean.includes(word) || packageNameClean.includes(word),
			);

			if (!isAppMatched) {
				filteredPatches = group.patches.filter((patchItem) =>
					queryWords.every((word) =>
						patchItem.searchPatchesText.includes(word),
					),
				);
			}
		}

		if (filteredPatches.length > 0 || group.patches.length === 0) {
			result.push({
				packageName,
				appMeta: group.appMeta,
				patches: filteredPatches.slice().sort(comparePatches),
				totalPatchCount,
			});
		}
	}

	return result.sort((groupA, groupB) => {
		if (appFirstSeen) {
			const firstSeenA =
				appFirstSeen[groupA.packageName] ?? groupA.appMeta.firstSeen;
			const firstSeenB =
				appFirstSeen[groupB.packageName] ?? groupB.appMeta.firstSeen;
			if (firstSeenA !== firstSeenB) {
				return firstSeenB - firstSeenA;
			}
		}
		return compareDefaultApp(
			{ ...groupA.appMeta, patchCount: groupA.totalPatchCount },
			{ ...groupB.appMeta, patchCount: groupB.totalPatchCount },
		);
	});
}

export function getBundleAppGroups(
	activeData: ActiveData,
	bundleId: string,
	searchQuery: string,
	patches: RowItem[],
	sortByNewest: boolean = false,
	appFirstSeen?: Record<string, number>,
): AppGroupData[] {
	const bundle = activeData.bundleMap[bundleId];
	return groupPatchesByApp(
		patches,
		activeData,
		searchQuery,
		sortByNewest ? (appFirstSeen ?? {}) : undefined,
		bundle.appPatchCounts,
	);
}
