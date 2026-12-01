import { z } from "zod";

export const versionSchema = z.object({
	version: z.string(),
	isExperimental: z.boolean().optional(),
});

export const optionSchema = z.object({
	key: z.string(),
	title: z.string().default(""),
	description: z.string().default(""),
});

const patchSchema = z.object({
	name: z.string(),
	description: z.string().default(""),
	default: z.boolean().optional(),
	options: z.array(optionSchema).optional(),
	isPreRelease: z.boolean().optional(),
	firstSeen: z.number().optional(),
	compatiblePackagesKey: z.number().int().nonnegative().optional(),
});

export const compatibilitySchema = z.object({
	packageName: z.string(),
	targets: z
		.array(versionSchema.extend({ version: z.string().nullable() }))
		.optional(),
});

export const appMetadataSchema = z.object({
	name: z.string().catch(""),
	iconUrl: z.string().catch(""),
	description: z.string().catch(""),
	minInstalls: z.number().catch(0),
	category: z.string().catch(""),
	firstSeen: z.number(),
	updatedAt: z.number().optional(),
	isPreRelease: z.boolean().optional(),
});

export const bundleMetadataSchema = z.object({
	id: z.string(),
	source: z.enum(["github", "gitlab", "codeberg"]),
	repo: z.string(),
	name: z.string(),
	repoDescription: z.string(),
	avatarUrl: z.string(),
	stars: z.number(),
	updatedAt: z.number(),
	firstSeen: z.number(),
	hotRank: z.number(),
	isPreRelease: z.boolean().optional(),
	isArchived: z.boolean().optional(),
	isOfficial: z.boolean().optional(),
	appFirstSeen: z.record(z.string(), z.number()),
	appUpdates: z.record(z.string(), z.number()).optional(),
});

export const bundleDetailsSchema = z
	.object({
		patches: z.array(patchSchema),
		compatibilities: z.array(z.array(compatibilitySchema)),
	})
	.refine(
		(data) =>
			data.patches.every(
				(patch) =>
					patch.compatiblePackagesKey === undefined ||
					patch.compatiblePackagesKey < data.compatibilities.length,
			),
		"Invalid patch compatibility reference",
	);

export const catalogBundleSchema = bundleMetadataSchema.extend({
	patchCount: z.number().int().nonnegative(),
	patchesUrl: z.string(),
	appPatchCounts: z.record(z.string(), z.number().int().positive()),
});

export const catalogSchema = z.object({
	bundles: z.array(catalogBundleSchema),
	store: z.record(z.string(), appMetadataSchema),
});

export type CatalogArtifact = z.infer<typeof catalogSchema>;
export type BundleDetailsArtifact = z.infer<typeof bundleDetailsSchema>;
