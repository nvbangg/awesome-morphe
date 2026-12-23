import type { z } from "zod";
import type { WhatsNewEntry } from "@/features/whats-new/model";
import type {
	appMetadataSchema,
	catalogBundleSchema,
	optionSchema,
	versionSchema,
} from "./schema";

export type PatchOption = z.infer<typeof optionSchema>;
export type AppNameMeta = z.infer<typeof appMetadataSchema>;
export type VersionItem = z.infer<typeof versionSchema>;
type BundleArtifact = z.infer<typeof catalogBundleSchema>;

export interface CategoryOption {
	value: string;
	label: string;
}

export interface Bundle
	extends Omit<BundleArtifact, "repoDescription" | "avatarUrl" | "stars"> {
	repoDescription: string;
	avatarUrl: string;
	stars: number;
	searchableText: string;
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
	searchableText: string;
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

export type BundleCardItem = Omit<Bundle, "appPatchCounts" | "searchableText">;

export interface CatalogPreviewData {
	generatedAt: number;
	appItems: AppItem[];
	bundles: BundleCardItem[];
	whatsNew: WhatsNewEntry[];
	stats: Pick<ActiveStats, "appsCount" | "bundlesCount">;
}
