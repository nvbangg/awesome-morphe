import { z } from "zod";

const accentColorSchema = z
	.string()
	.regex(/^#[0-9a-f]{6}$/i)
	.optional()
	.catch(undefined);

const optionalNonEmptyStringSchema = z
	.string()
	.min(1)
	.optional()
	.catch(undefined);

const optionalPositiveNumberSchema = z
	.number()
	.positive()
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
	name: optionalNonEmptyStringSchema,
	iconUrl: optionalNonEmptyStringSchema,
	accentColor: accentColorSchema,
	description: optionalNonEmptyStringSchema,
	installs: optionalPositiveNumberSchema,
	category: optionalNonEmptyStringSchema,
	firstSeen: z.number(),
	updatedAt: optionalPositiveNumberSchema,
	isPreRelease: z.boolean().optional(),
});

const baseBundleSchema = z.object({
	id: z.string(),
	repoUrl: z.url(),
	name: z.string(),
	version: z.string(),
	source: z.enum(["github", "gitlab", "codeberg"]).optional(),
	repo: z.string().optional(),
	branch: z.string().optional(),
	deepLink: z.url(),
	accentColor: accentColorSchema,
	releasesUrl: z.url(),
	isOfficial: z.boolean().optional(),
	isArchived: z.boolean().optional(),
	isPreRelease: z.boolean().optional(),
	hotRank: z.number(),
	firstSeen: z.number(),
	updatedAt: z.number(),
});

export const bundleMetadataSchema = baseBundleSchema.extend({
	repoDescription: z.string(),
	avatarUrl: z.string(),
	changelogUrl: z.url(),
	donate: z.url().optional(),
	signingKey: z.string().optional(),
	stars: z.number(),
	appFirstSeen: z.record(z.string(), z.number()),
	appUpdates: z.record(z.string(), z.number()).optional(),
});

export const bundleDetailsSchema = z
	.object({
		changelogUrl: z.url(),
		donate: z.url().optional(),
		signingKey: z.string().optional(),
		appFirstSeen: z.record(z.string(), z.number()),
		appUpdates: z.record(z.string(), z.number()).optional(),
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

export const catalogBundleSchema = baseBundleSchema.extend({
	repoDescription: optionalNonEmptyStringSchema,
	avatarUrl: optionalNonEmptyStringSchema,
	stars: optionalPositiveNumberSchema,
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
