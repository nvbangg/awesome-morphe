import {
	CATEGORY_LABEL_UNIVERSAL,
	CATEGORY_UNIVERSAL,
	PACKAGE_UNIVERSAL,
} from "@/constants";
import { simplifyString } from "@/lib/stringUtils";
import { extractVersions, getAppMeta } from "./helpers";
import type { BundleDetailsArtifact, CatalogArtifact } from "./schema";
import { compareDefaultApp, compareDefaultBundle } from "./search";
import type {
	ActiveData,
	ActiveStats,
	AppItem,
	Bundle,
	CategoryOption,
	PatchOption,
	RowItem,
	VersionItem,
} from "./types";

interface NormalizedTarget {
	packageName: string;
	targets: VersionItem[];
}

export interface RawPatchInput {
	name: string;
	description: string;
	isPatchPreRelease: boolean;
	compatiblePackages: readonly {
		packageName: string;
		targets?: readonly { version: string | null; isExperimental?: boolean }[];
	}[];
	options?: PatchOption[];
	default?: boolean;
	firstSeen?: number;
}

const UNIVERSAL_TARGET: NormalizedTarget[] = [
	{ packageName: PACKAGE_UNIVERSAL, targets: [] },
];

function normalizeCompatiblePackages(
	compatiblePackages: RawPatchInput["compatiblePackages"],
): NormalizedTarget[] {
	const packageTargets = new Map<
		string,
		{ version: string | null; isExperimental?: boolean }[]
	>();
	for (const { packageName, targets = [] } of compatiblePackages) {
		if (!packageName) continue;
		const existing = packageTargets.get(packageName);
		if (existing) existing.push(...targets);
		else packageTargets.set(packageName, [...targets]);
	}
	const packages = [...packageTargets].map(([packageName, targets]) => ({
		packageName,
		targets: extractVersions(targets),
	}));
	return packages.length ? packages : UNIVERSAL_TARGET;
}

function buildRowItemsForPatch(
	bundleId: string,
	patchIndex: number,
	patch: Omit<RawPatchInput, "compatiblePackages">,
	packages: readonly NormalizedTarget[],
): RowItem[] {
	const searchParts = [patch.name, patch.description];
	for (const option of patch.options ?? [])
		searchParts.push(option.title, option.key, option.description);
	const searchPatchesText = simplifyString(
		searchParts.filter(Boolean).join(" "),
	);
	return packages.map((target, targetIndex) => ({
		id: `${bundleId}:${patchIndex}:${targetIndex}`,
		bundleId,
		patchName: patch.name,
		patchDesc: patch.description,
		packageName: target.packageName,
		isPatchPreRelease: patch.isPatchPreRelease,
		versions: target.targets,
		searchPatchesText,
		options: patch.options,
		default: patch.default,
		firstSeen: patch.firstSeen,
	}));
}

export function buildNormalizedPatchRows(
	bundleId: string,
	patches: readonly RawPatchInput[],
): RowItem[] {
	return patches.flatMap((patch, patchIndex) =>
		buildRowItemsForPatch(
			bundleId,
			patchIndex,
			patch,
			normalizeCompatiblePackages(patch.compatiblePackages),
		),
	);
}

export function buildPatchRows(
	bundle: Bundle,
	details: BundleDetailsArtifact,
): RowItem[] {
	const compatibilities = details.compatibilities.map(
		normalizeCompatiblePackages,
	);
	return details.patches.flatMap((patch, patchIndex) =>
		buildRowItemsForPatch(
			bundle.id,
			patchIndex,
			{
				name: patch.name,
				description: patch.description,
				isPatchPreRelease: Boolean(bundle.isPreRelease || patch.isPreRelease),
				options: patch.options,
				default: patch.default,
				firstSeen: patch.firstSeen,
			},
			patch.compatiblePackagesKey === undefined
				? UNIVERSAL_TARGET
				: compatibilities[patch.compatiblePackagesKey],
		),
	);
}

function buildCategories(appItems: AppItem[]): CategoryOption[] {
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

export function buildCatalog(source: CatalogArtifact): ActiveData {
	const bundles: Bundle[] = source.bundles
		.map((bundle) => ({
			...bundle,
			repoDescription: bundle.repoDescription ?? "",
			avatarUrl: bundle.avatarUrl ?? "",
			stars: bundle.stars ?? 0,
			searchableText: simplifyString(
				`${bundle.name} ${bundle.source ?? ""} ${bundle.repo ?? bundle.repoUrl}`,
			),
		}))
		.sort(compareDefaultBundle);
	const bundleMap: Record<string, Bundle> = Object.create(null);
	const appBundlesMap: Record<string, Bundle[]> = Object.create(null);
	const namesMap: Record<string, (typeof source.store)[string]> = Object.assign(
		Object.create(null),
		source.store,
	);
	const appMap = new Map<string, AppItem>();
	for (const bundle of bundles) {
		bundleMap[bundle.id] = bundle;
		for (const [packageName, patchCount] of Object.entries(
			bundle.appPatchCounts,
		)) {
			appBundlesMap[packageName] ??= [];
			appBundlesMap[packageName].push(bundle);
			const existingApp = appMap.get(packageName);
			if (existingApp) {
				existingApp.patchCount += patchCount;
			} else {
				const appMeta = getAppMeta(packageName, namesMap);
				appMap.set(packageName, {
					...appMeta,
					patchCount,
					searchableText: simplifyString(
						`${appMeta.appName} ${packageName} ${appMeta.description}`,
					),
				});
			}
		}
	}
	const appItems = [...appMap.values()].sort(compareDefaultApp);
	const categories = buildCategories(appItems);
	const categoryAppsCount: Record<string, number> = Object.create(null);
	for (const app of appItems)
		categoryAppsCount[app.categorySlug] =
			(categoryAppsCount[app.categorySlug] ?? 0) + 1;
	const officialBundlesCount = bundles.filter(
		(bundle) => bundle.isOfficial,
	).length;
	const stats: ActiveStats = {
		bundlesCount: bundles.length,
		appsCount: appItems.filter((app) => app.packageName !== PACKAGE_UNIVERSAL)
			.length,
		categoryAppsCount,
		categoryBundlesCount: {
			official: officialBundlesCount,
			unofficial: bundles.length - officialBundlesCount,
		},
	};
	return {
		bundles,
		bundleMap,
		appItems,
		categories,
		appBundlesMap,
		namesMap,
		stats,
	};
}
