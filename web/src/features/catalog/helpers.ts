import {
	CATEGORY_LABEL_UNIVERSAL,
	CATEGORY_UNIVERSAL,
	PACKAGE_UNIVERSAL,
} from "@/constants";
import type {
	AppNameMeta,
	RowItem,
	VersionItem,
} from "@/features/catalog/types";
import { slugifyCategory } from "@/lib/stringUtils";

const VERSION_COLLATOR = new Intl.Collator(undefined, {
	numeric: true,
	sensitivity: "base",
});

export function isAllPatchesPreRelease(patches: readonly RowItem[]): boolean {
	return (
		patches.length > 0 &&
		patches.every((patchItem) => patchItem.isPatchPreRelease)
	);
}

export function extractVersions(
	rawVersions: readonly {
		version: string | null;
		isExperimental?: boolean;
	}[] = [],
): VersionItem[] {
	const versions = new Map<string, VersionItem>();
	for (const { version, isExperimental } of rawVersions) {
		if (!version) continue;
		const previous = versions.get(version);
		versions.set(version, {
			version,
			isExperimental:
				Boolean(isExperimental) && (!previous || !!previous.isExperimental),
		});
	}
	return [...versions.values()].sort((versionA, versionB) =>
		VERSION_COLLATOR.compare(versionB.version, versionA.version),
	);
}

export function getAppMeta(
	packageName: string,
	appNamesMap: Record<string, AppNameMeta>,
) {
	const appMeta = Object.hasOwn(appNamesMap, packageName)
		? appNamesMap[packageName]
		: undefined;
	const category = appMeta?.category || CATEGORY_LABEL_UNIVERSAL;
	const categorySlug = slugifyCategory(category);
	return {
		packageName,
		appName: appMeta?.name || packageName,
		appIcon: appMeta?.iconUrl || "",
		accentColor: appMeta?.accentColor,
		description: appMeta?.description || "",
		installs: appMeta?.installs || 0,
		category,
		categorySlug,
		firstSeen: appMeta?.firstSeen || 0,
		updatedAt: appMeta?.updatedAt || 0,
		isPreRelease: Boolean(appMeta?.isPreRelease),
		isOnGooglePlay:
			packageName !== PACKAGE_UNIVERSAL && categorySlug !== CATEGORY_UNIVERSAL,
	};
}

export type AppMeta = ReturnType<typeof getAppMeta>;
