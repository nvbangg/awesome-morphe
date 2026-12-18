import {
	CATEGORY_LABEL_UNIVERSAL,
	REPOSITORY_HOSTS,
	type RepositorySource,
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

export function isAllPatchesPreRelease(patches: RowItem[]): boolean {
	return (
		patches.length > 0 &&
		patches.every((patchItem) => patchItem.isPatchPreRelease)
	);
}

export function extractVersions(
	rawVersions: { version: string | null; isExperimental?: boolean }[] = [],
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

export function getRepositorySource(
	hostname: string,
): RepositorySource | undefined {
	return (Object.keys(REPOSITORY_HOSTS) as RepositorySource[]).find(
		(source) => REPOSITORY_HOSTS[source] === hostname,
	);
}

export function buildMorpheDeepLink(
	source: RepositorySource,
	repo: string,
	isPreRelease: boolean | undefined,
): string {
	if (!repo) return "";
	const deepLinkRepo = isPreRelease
		? source === "gitlab"
			? `${repo}/-/tree/dev`
			: source === "codeberg"
				? `${repo}/src/branch/dev`
				: `${repo}/tree/dev`
		: repo;
	return `https://morphe.software/add-source?${source}=${deepLinkRepo}`;
}

export function getAppMeta(
	packageName: string,
	appNamesMap: Record<string, AppNameMeta>,
) {
	const appMeta = appNamesMap[packageName];
	const category = appMeta?.category || CATEGORY_LABEL_UNIVERSAL;
	return {
		packageName,
		appName: appMeta?.name || packageName,
		appIcon: appMeta?.iconUrl || "",
		accentColor: appMeta?.accentColor,
		description: appMeta?.description || "",
		installs: appMeta?.installs || 0,
		category,
		categorySlug: slugifyCategory(category),
		firstSeen: appMeta?.firstSeen || 0,
		updatedAt: appMeta?.updatedAt || 0,
		isPreRelease: Boolean(appMeta?.isPreRelease),
	};
}

export type AppMeta = ReturnType<typeof getAppMeta>;
