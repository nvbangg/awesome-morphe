import { PACKAGE_UNIVERSAL, UI_NEW_BADGE_MS } from "@/constants";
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

const searchableTextCache = new WeakMap<AppItem | Bundle, string>();

function getAppSearchableText(appItem: AppItem): string {
	let text = searchableTextCache.get(appItem);
	if (text === undefined) {
		text = simplifyString(
			`${appItem.appName} ${appItem.packageName} ${appItem.description}`,
		);
		searchableTextCache.set(appItem, text);
	}
	return text;
}

function getBundleSearchableText(bundle: Bundle): string {
	let text = searchableTextCache.get(bundle);
	if (text === undefined) {
		text = simplifyString(
			`${bundle.name} ${bundle.source ?? ""} ${bundle.repo ?? bundle.repoUrl}`,
		);
		searchableTextCache.set(bundle, text);
	}
	return text;
}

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

export function compareDefaultApp(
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

export function compareDefaultBundle(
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

export function getAppItems(
	appItems: AppItem[],
	searchQuery = "",
	sortOrder = "default",
	categoryFilter = "all",
): AppItem[] {
	const queryWords = parseSearchQuery(searchQuery);
	const hasCategoryFilter = categoryFilter !== "all";
	const filtered = hasCategoryFilter || queryWords.length > 0;
	const appList = filtered
		? appItems.filter((appItem) => {
				if (hasCategoryFilter && appItem.categorySlug !== categoryFilter) {
					return false;
				}
				if (queryWords.length === 0) return true;
				const text = getAppSearchableText(appItem);
				return queryWords.every((word) => text.includes(word));
			})
		: appItems;

	const appSortKeySelector = APP_SORT_KEY_MAP[sortOrder];
	if (!appSortKeySelector && sortOrder !== "alpha") {
		return appList;
	}

	const sorted = filtered ? appList : [...appList];
	sorted.sort((appItemA, appItemB) => {
		const universalDiff = compareUniversalApp(appItemA, appItemB);
		if (universalDiff !== 0) return universalDiff;

		if (appSortKeySelector) {
			return (
				appSortKeySelector(appItemA) - appSortKeySelector(appItemB) ||
				compareDefaultApp(appItemA, appItemB)
			);
		}
		return (
			appItemA.appName.localeCompare(appItemB.appName) ||
			compareDefaultApp(appItemA, appItemB)
		);
	});

	return sorted;
}

export function getBundleItems(
	bundles: Bundle[],
	searchQuery = "",
	sortOrder = "default",
	categoryFilter = "all",
): Bundle[] {
	const queryWords = parseSearchQuery(searchQuery);
	const isOfficialFilter = categoryFilter === "official";
	const isUnofficialFilter = categoryFilter === "unofficial";
	const hasCategoryFilter = isOfficialFilter || isUnofficialFilter;
	const filtered = hasCategoryFilter || queryWords.length > 0;
	const bundleList = filtered
		? bundles.filter((bundleItem) => {
				if (isOfficialFilter && !bundleItem.isOfficial) return false;
				if (isUnofficialFilter && bundleItem.isOfficial) return false;

				if (queryWords.length === 0) return true;
				const text = getBundleSearchableText(bundleItem);
				return queryWords.every((word) => text.includes(word));
			})
		: bundles;

	const bundleSortKeySelector = BUNDLE_SORT_KEY_MAP[sortOrder];
	if (!bundleSortKeySelector && sortOrder !== "alpha") {
		return bundleList;
	}

	const sorted = filtered ? bundleList : [...bundleList];
	if (bundleSortKeySelector) {
		sorted.sort(
			(bundleA, bundleB) =>
				bundleSortKeySelector(bundleA) - bundleSortKeySelector(bundleB) ||
				compareDefaultBundle(bundleA, bundleB),
		);
	} else {
		sorted.sort(
			(bundleA, bundleB) =>
				bundleA.name.localeCompare(bundleB.name) ||
				compareDefaultBundle(bundleA, bundleB),
		);
	}

	return sorted;
}

function filterGroupPatches(
	patches: RowItem[],
	queryWords: string[],
	headerFields: string[],
): RowItem[] {
	if (queryWords.length === 0) return patches;
	const cleanFields = headerFields.map(simplifyString);
	const isHeaderMatched = queryWords.every((word) =>
		cleanFields.some((field) => field.includes(word)),
	);
	if (isHeaderMatched) return patches;
	return patches.filter((patchItem) =>
		queryWords.every((word) => patchItem.searchPatchesText.includes(word)),
	);
}

export interface BundleGroupData {
	bundleId: string;
	bundleMeta: Bundle;
	bundleDetails?: BundleDetailsArtifact;
	patches: RowItem[];
	totalPatchCount: number;
}

export function getAppBundleGroups<
	PatchResult extends {
		data?: { details: BundleDetailsArtifact; rows: RowItem[] };
	},
>(
	bundlePatches: { bundle: Bundle; result: PatchResult }[],
	packageName: string,
	searchQuery: string,
	sortByUpdated: boolean = false,
) {
	const queryWords = parseSearchQuery(searchQuery);
	const groups: (BundleGroupData & { patchResult: PatchResult })[] = [];

	for (const { bundle, result } of bundlePatches) {
		const bundleDetails = result.data?.details;
		const appPatches =
			result.data?.rows.filter((patch) => patch.packageName === packageName) ??
			[];
		const filteredPatches = filterGroupPatches(appPatches, queryWords, [
			bundle.name,
			bundle.repo ?? bundle.repoUrl,
		]);

		if (
			filteredPatches.length > 0 ||
			(appPatches.length === 0 && (queryWords.length === 0 || !bundleDetails))
		) {
			groups.push({
				bundleId: bundle.id,
				bundleMeta: bundle,
				bundleDetails,
				patches: filteredPatches.slice().sort(comparePatches),
				totalPatchCount: bundle.appPatchCounts[packageName],
				patchResult: result,
			});
		}
	}

	const now = Date.now();

	return groups.sort((groupA, groupB) => {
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
		const filteredPatches = filterGroupPatches(group.patches, queryWords, [
			group.appMeta.appName,
			packageName,
		]);

		if (filteredPatches.length > 0 || queryWords.length === 0) {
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
