import { PACKAGE_UNIVERSAL } from "@/constants";
import { getAppMeta, isAllPatchesPreRelease } from "@/features/catalog/helpers";
import type {
	ActiveData,
	AppItem,
	Bundle,
	BundlePatches,
	PatchesByApp,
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

export function parseSearchQuery(query: string): string[] {
	return query.split(/\s+/).map(simplifyString).filter(Boolean);
}

function compareUniversalApp(appItemA: AppItem, appItemB: AppItem): number {
	if (!appItemA.packageName || !appItemB.packageName) return 0;
	return (
		Number(appItemB.packageName === PACKAGE_UNIVERSAL) -
		Number(appItemA.packageName === PACKAGE_UNIVERSAL)
	);
}

export function compareDefaultApp(
	appItemA: AppItem,
	appItemB: AppItem,
): number {
	return (
		compareUniversalApp(appItemA, appItemB) ||
		appItemB.installs - appItemA.installs ||
		appItemB.patchCount - appItemA.patchCount ||
		appItemA.appName.localeCompare(appItemB.appName) ||
		appItemA.packageName.localeCompare(appItemB.packageName)
	);
}

export function compareDefaultBundle(
	bundleItemA: Bundle,
	bundleItemB: Bundle,
): number {
	return bundleItemA.hotRank - bundleItemB.hotRank;
}

function newPatchTime({ firstSeen = 0 }: RowItem) {
	return isNew(firstSeen) ? firstSeen : 0;
}

function comparePatches(patchA: RowItem, patchB: RowItem) {
	return newPatchTime(patchB) - newPatchTime(patchA);
}

export function getAppItems(
	defaultOrderApps: AppItem[],
	searchQuery = "",
	sortOrder = "default",
	categoryFilter = "all",
): AppItem[] {
	const queryWords = parseSearchQuery(searchQuery);
	const hasCategoryFilter = categoryFilter !== "all";
	const filtered = hasCategoryFilter || queryWords.length > 0;
	const appList = filtered
		? defaultOrderApps.filter((appItem) => {
				if (hasCategoryFilter && appItem.categorySlug !== categoryFilter) {
					return false;
				}
				if (queryWords.length === 0) return true;
				const text = getAppSearchableText(appItem);
				return queryWords.every((word) => text.includes(word));
			})
		: defaultOrderApps;

	const appSortKeySelector = APP_SORT_KEY_MAP[sortOrder];
	if (!appSortKeySelector && sortOrder !== "alpha") {
		return appList;
	}

	const sorted = filtered ? appList : [...appList];
	sorted.sort((appItemA, appItemB) => {
		const universalDiff = compareUniversalApp(appItemA, appItemB);
		if (universalDiff !== 0) return universalDiff;

		return appSortKeySelector
			? appSortKeySelector(appItemA) - appSortKeySelector(appItemB)
			: appItemA.appName.localeCompare(appItemB.appName);
	});

	return sorted;
}

export function getBundleItems(
	defaultOrderBundles: Bundle[],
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
		? defaultOrderBundles.filter((bundleItem) => {
				if (isOfficialFilter && !bundleItem.isOfficial) return false;
				if (isUnofficialFilter && bundleItem.isOfficial) return false;

				if (queryWords.length === 0) return true;
				const text = getBundleSearchableText(bundleItem);
				return queryWords.every((word) => text.includes(word));
			})
		: defaultOrderBundles;

	const bundleSortKeySelector = BUNDLE_SORT_KEY_MAP[sortOrder];
	if (!bundleSortKeySelector && sortOrder !== "alpha") {
		return bundleList;
	}

	const sorted = filtered ? bundleList : [...bundleList];
	return sorted.sort((bundleA, bundleB) =>
		bundleSortKeySelector
			? bundleSortKeySelector(bundleA) - bundleSortKeySelector(bundleB)
			: bundleA.name.localeCompare(bundleB.name),
	);
}

function filterGroupPatches(
	patches: readonly RowItem[],
	queryWords: string[],
	headerFields: string[],
	combineFields: boolean,
): readonly RowItem[] {
	if (queryWords.length === 0) return patches;
	const cleanFields = headerFields.map(simplifyString);
	const remainingWords = combineFields
		? queryWords.filter(
				(word) => !cleanFields.some((field) => field.includes(word)),
			)
		: queryWords.every((word) =>
					cleanFields.some((field) => field.includes(word)),
				)
			? []
			: queryWords;
	if (remainingWords.length === 0) return patches;
	return patches.filter((patchItem) =>
		remainingWords.every((word) => patchItem.searchPatchesText.includes(word)),
	);
}

export interface BundleGroupData {
	bundleId: string;
	bundleMeta: Bundle;
	bundleDetails?: BundlePatches;
	bundleIndex: number;
	patches: RowItem[];
	totalPatchCount: number;
	isPreRelease: boolean;
}

export function getAppBundleGroups(
	bundlePatches: { bundle: Bundle; data?: BundlePatches }[],
	packageName: string,
	queryWords: string[],
) {
	const collect = (combineFields: boolean): BundleGroupData[] => {
		const groups: BundleGroupData[] = [];
		for (const [
			bundleIndex,
			{ bundle, data: bundleDetails },
		] of bundlePatches.entries()) {
			const appPatches = bundleDetails?.patchesByApp.get(packageName) ?? [];
			const filteredPatches = filterGroupPatches(
				appPatches,
				queryWords,
				[bundle.name, bundle.repo ?? bundle.repoUrl],
				combineFields,
			);

			if (
				filteredPatches.length > 0 ||
				(appPatches.length === 0 && (queryWords.length === 0 || !bundleDetails))
			) {
				groups.push({
					bundleId: bundle.id,
					bundleMeta: bundle,
					bundleDetails,
					patches: filteredPatches.toSorted(comparePatches),
					totalPatchCount: bundle.appPatchCounts[packageName],
					isPreRelease: isAllPatchesPreRelease(appPatches),
					bundleIndex,
				});
			}
		}
		return groups;
	};

	const groups = collect(false);
	return queryWords.length <= 1 ||
		groups.some((group) => group.patches.length > 0)
		? groups
		: collect(true);
}

export interface AppGroupData {
	packageName: string;
	appMeta: AppItem;
	patches: RowItem[];
	isPreRelease: boolean;
}

export function getBundleAppGroups(
	patchesByApp: PatchesByApp | undefined,
	activeData: ActiveData,
	queryWords: string[],
	appPatchCounts?: Record<string, number>,
): AppGroupData[] {
	const collect = (combineFields: boolean): AppGroupData[] => {
		const result: AppGroupData[] = [];
		for (const packageName of patchesByApp?.keys() ??
			Object.keys(appPatchCounts ?? {})) {
			const patches = patchesByApp?.get(packageName) ?? [];
			const appMeta = {
				...getAppMeta(packageName, activeData.namesMap),
				patchCount: appPatchCounts?.[packageName] ?? patches.length,
			};
			const filteredPatches = filterGroupPatches(
				patches,
				queryWords,
				[appMeta.appName, packageName],
				combineFields,
			);

			if (filteredPatches.length > 0 || queryWords.length === 0) {
				result.push({
					packageName,
					appMeta,
					patches: filteredPatches.toSorted(comparePatches),
					isPreRelease: isAllPatchesPreRelease(patches),
				});
			}
		}
		return result;
	};

	const result = collect(false);
	const matched =
		result.length > 0 || queryWords.length <= 1 ? result : collect(true);

	return matched.sort((groupA, groupB) =>
		compareDefaultApp(groupA.appMeta, groupB.appMeta),
	);
}
