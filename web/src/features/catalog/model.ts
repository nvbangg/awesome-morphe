import { PACKAGE_UNIVERSAL } from "@/constants";
import { simplifyString } from "@/lib/stringUtils";
import { buildBundleUrls, extractVersions, getAppMeta } from "./helpers";
import type { BundleDetailsArtifact, CatalogArtifact } from "./schema";
import type {
	ActiveData,
	ActiveStats,
	AppItem,
	Bundle,
	CompatibilityItem,
	RowItem,
} from "./types";

const UNIVERSAL_TARGET: CompatibilityItem[] = [
	{ packageName: PACKAGE_UNIVERSAL, targets: [] },
];

export function buildPatchRows(
	bundle: Bundle,
	details: BundleDetailsArtifact,
): RowItem[] {
	return details.patches.flatMap((patch, patchIndex) => {
		const compatiblePackages =
			patch.compatiblePackagesKey === undefined
				? []
				: details.compatibilities[patch.compatiblePackagesKey];
		let packages: CompatibilityItem[] = compatiblePackages
			.filter((item) => item.packageName)
			.map((item) => ({
				packageName: item.packageName,
				targets: extractVersions(item.targets),
			}));
		if (packages.length === 0) packages = UNIVERSAL_TARGET;
		const searchParts = [patch.name, patch.description];
		for (const option of patch.options ?? [])
			searchParts.push(option.title, option.key, option.description);
		const searchPatchesText = simplifyString(
			searchParts.filter(Boolean).join(" "),
		);
		return packages.map((target, targetIndex) => ({
			id: `${bundle.id}:${patchIndex}:${targetIndex}`,
			bundleKey: bundle.key,
			patchName: patch.name,
			patchDesc: patch.description,
			packageName: target.packageName,
			isPatchPreRelease: bundle.isPreRelease || !!patch.isPreRelease,
			versions: target.targets ?? [],
			searchPatchesText,
			options: patch.options,
			default: patch.default,
			firstSeen: patch.firstSeen,
		}));
	});
}

export function buildCatalog(source: CatalogArtifact): ActiveData {
	const bundles: Bundle[] = source.bundles.map((bundle) => ({
		...bundle,
		...buildBundleUrls(bundle.source, bundle.repo, bundle.isPreRelease),
		key: `${bundle.source}:${bundle.repo}`,
		isOfficial: !!bundle.isOfficial,
		isPreRelease: !!bundle.isPreRelease,
		isUnofficial: !bundle.isOfficial,
		isArchived: !!bundle.isArchived,
		appCount: Object.keys(bundle.appFirstSeen).length,
		searchableText: simplifyString(
			`${bundle.name} ${bundle.source} ${bundle.repo}`,
		),
	}));
	const bundleMap: Record<string, Bundle> = {};
	const appBundlesMap: Record<string, Bundle[]> = {};
	const appMap = new Map<string, AppItem>();
	for (const bundle of bundles) {
		bundleMap[bundle.key.toLowerCase()] = bundle;
		for (const [packageName, patchCount] of Object.entries(
			bundle.appPatchCounts,
		)) {
			appBundlesMap[packageName] ??= [];
			appBundlesMap[packageName].push(bundle);
			const updatedAt = bundle.appUpdates?.[packageName] ?? 0;
			const existingApp = appMap.get(packageName);
			if (existingApp) {
				existingApp.patchCount += patchCount;
				existingApp.updatedAt = Math.max(existingApp.updatedAt, updatedAt);
			} else {
				const appMeta = getAppMeta(packageName, source.store);
				appMap.set(packageName, {
					...appMeta,
					updatedAt: Math.max(appMeta.updatedAt, updatedAt),
					patchCount,
					searchableText: simplifyString(
						`${appMeta.appName} ${packageName} ${appMeta.description}`,
					),
				});
			}
		}
	}
	const appItems = [...appMap.values()];
	const categoryAppsCount: Record<string, number> = {};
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
		appBundlesMap,
		namesMap: source.store,
		stats,
	};
}
