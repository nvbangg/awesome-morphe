import type { RepositorySource } from "@/constants";

export interface PatchOption {
	key: string;
	title: string;
	description: string;
}

export interface VersionItem {
	version: string;
	isExperimental?: boolean;
}

export interface AppNameMeta {
	name?: string;
	iconUrl?: string;
	accentColor?: string;
	description?: string;
	installs?: number;
	category?: string;
	firstSeen: number;
	updatedAt?: number;
	isPreRelease?: boolean;
}

export interface CategoryOption {
	value: string;
	label: string;
}

export interface Bundle {
	id: string;
	repoUrl: string;
	name: string;
	source?: RepositorySource;
	repo?: string;
	deepLink: string;
	accentColor?: string;
	releasesUrl: string;
	isOfficial?: boolean;
	isArchived?: boolean;
	isPreRelease?: boolean;
	hotRank: number;
	firstSeen: number;
	updatedAt: number;
	repoDescription: string;
	avatarUrl: string;
	stars: number;
	patchCount: number;
	appCount: number;
	appPatchCounts: Record<string, number>;
	patchesUrl: string;
}

export type PatchesByApp = ReadonlyMap<string, readonly RowItem[]>;

export interface BundlePatches {
	patchesByApp: PatchesByApp;
	appFirstSeen: Record<string, number>;
	appUpdates?: Record<string, number>;
}

export interface RowItem {
	id: string;
	bundleId: string;
	patchName: string;
	patchDesc: string;
	packageName: string;
	isPatchPreRelease: boolean;
	versions: VersionItem[];
	searchPatchesText: string;
	options?: PatchOption[];
	default?: boolean;
	firstSeen?: number;
}

export interface AppItem {
	packageName: string;
	appName: string;
	appIcon: string;
	accentColor?: string;
	description: string;
	installs: number;
	category: string;
	firstSeen: number;
	updatedAt: number;
	patchCount: number;
	categorySlug: string;
	isPreRelease: boolean;
	isOnGooglePlay: boolean;
}

export interface ActiveStats {
	bundlesCount: number;
	appsCount: number;
	categoryAppsCount: Record<string, number>;
	categoryBundlesCount: Record<string, number>;
}

export interface ActiveData {
	bundles: Bundle[];
	appItems: AppItem[];
	categories: CategoryOption[];
	bundleMap: Record<string, Bundle>;
	namesMap: Record<string, AppNameMeta>;
	appBundlesMap: Record<string, Bundle[]>;
	stats: ActiveStats;
}
