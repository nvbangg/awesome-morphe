import { PACKAGE_UNIVERSAL } from "@/constants";
import { simplifyString } from "@/lib/stringUtils";
import { extractVersions, getAppMeta } from "./helpers";
import type { BundleDetailsArtifact, CatalogArtifact } from "./schema";
import type {
	ActiveData,
	ActiveStats,
	AppItem,
	Bundle,
	RowItem,
} from "./types";

const UNIVERSAL_TARGET = [{ packageName: PACKAGE_UNIVERSAL, targets: [] }];

export function buildPatchRows(
	bundle: Bundle,
	details: BundleDetailsArtifact,
): RowItem[] {
	const compatibilities = details.compatibilities.map((compatiblePackages) => {
		const packageTargets = new Map<
			string,
			NonNullable<(typeof compatiblePackages)[number]["targets"]>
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
	});
	return details.patches.flatMap((patch, patchIndex) => {
		const packages =
			patch.compatiblePackagesKey === undefined
				? UNIVERSAL_TARGET
				: compatibilities[patch.compatiblePackagesKey];
		const searchParts = [patch.name, patch.description];
		for (const option of patch.options ?? [])
			searchParts.push(option.title, option.key, option.description);
		const searchPatchesText = simplifyString(
			searchParts.filter(Boolean).join(" "),
		);
		return packages.map((target, targetIndex) => ({
			id: `${bundle.id}:${patchIndex}:${targetIndex}`,
			bundleId: bundle.id,
			patchName: patch.name,
			patchDesc: patch.description,
			packageName: target.packageName,
			isPatchPreRelease: Boolean(bundle.isPreRelease || patch.isPreRelease),
			versions: target.targets,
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
		repoDescription: bundle.repoDescription ?? "",
		avatarUrl: bundle.avatarUrl ?? "",
		stars: bundle.stars ?? 0,
		searchableText: simplifyString(
			`${bundle.name} ${bundle.source ?? ""} ${bundle.repo ?? bundle.repoUrl}`,
		),
	}));
	const bundleMap: Record<string, Bundle> = {};
	const appBundlesMap: Record<string, Bundle[]> = {};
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
				const appMeta = getAppMeta(packageName, source.store);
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
