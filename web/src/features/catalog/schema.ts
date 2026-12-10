import { z } from "zod";

const accentColorSchema = z
	.string()
	.regex(/^#[0-9a-f]{6}$/i)
	.optional()
	.catch(undefined);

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
	category: z.string().optional(),
	default: z.boolean().optional(),
	options: z.array(optionSchema).optional(),
	isPreRelease: z.boolean().optional(),
	firstSeen: z.number().optional(),
	compatiblePackagesKey: z.int().nonnegative().optional(),
});

const compatibilitySchema = z.object({
	packageName: z.string(),
	targets: z
		.array(versionSchema.extend({ version: z.string().nullable() }))
		.optional(),
});

export const appMetadataSchema = z.object({
	name: z.string().catch(""),
	iconUrl: z.string().catch(""),
	accentColor: accentColorSchema,
	description: z.string().catch(""),
	installs: z.number().catch(0),
	category: z.string().catch(""),
	firstSeen: z.number(),
	updatedAt: z.number().optional(),
	isPreRelease: z.boolean().optional(),
});

export const bundleMetadataSchema = z.object({
	id: z.string(),
	repoUrl: z.url(),
	name: z.string(),
	repoDescription: z.string(),
	version: z.string(),
	source: z.enum(["github", "gitlab", "codeberg"]).optional(),
	repo: z.string().optional(),
	branch: z.string().optional(),
	deepLink: z.url(),
	avatarUrl: z.string(),
	accentColor: accentColorSchema,
	releasesUrl: z.url(),
	changelogUrl: z.url(),
	donate: z.url().optional(),
	signingKey: z.string().optional(),
	signatureInvalid: z.boolean().optional(),
	isOfficial: z.boolean().optional(),
	isArchived: z.boolean().optional(),
	isPreRelease: z.boolean().optional(),
	stars: z.number(),
	hotRank: z.number(),
	firstSeen: z.number(),
	updatedAt: z.number(),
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
	patchCount: z.int().nonnegative(),
	appCount: z.int().nonnegative(),
	appPatchCounts: z.record(z.string(), z.int().positive()),
	patchesUrl: z.string(),
});

export const catalogSchema = z.object({
	bundles: z.array(catalogBundleSchema),
	store: z.record(z.string(), appMetadataSchema),
});

export type CatalogArtifact = z.infer<typeof catalogSchema>;
export type BundleDetailsArtifact = z.infer<typeof bundleDetailsSchema>;
