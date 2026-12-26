import { z } from "zod";
import type {
	AppNameMeta,
	Bundle,
	BundlePatches,
	PatchOption,
} from "./types.ts";

const httpsUrlSchema = z.url({ protocol: /^https$/ });

export const optionalHttpsUrlSchema = httpsUrlSchema
	.optional()
	.catch(undefined);

export const accentColorSchema = z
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

export const optionSchema = z.object({
	key: z.string(),
	title: z.string().default(""),
	description: z.string().default(""),
}) satisfies z.ZodType<PatchOption>;

const patchSchema = z.object({
	name: z.string(),
	description: z.string().default(""),
	default: z.boolean().optional(),
	options: z.array(optionSchema).optional(),
	isPreRelease: z.boolean().optional(),
	firstSeen: z.number().optional(),
	compatiblePackagesKey: z.int().nonnegative().optional(),
});

export const compatibilitySchema = z.object({
	packageName: z.string(),
	targets: z
		.array(
			z.object({
				version: z.string().nullable(),
				isExperimental: z.boolean().optional(),
			}),
		)
		.optional(),
});

export const appMetadataSchema = z.object({
	name: optionalNonEmptyStringSchema,
	iconUrl: optionalHttpsUrlSchema,
	accentColor: accentColorSchema,
	description: optionalNonEmptyStringSchema,
	installs: optionalPositiveNumberSchema,
	category: optionalNonEmptyStringSchema,
	firstSeen: z.number(),
	updatedAt: optionalPositiveNumberSchema,
	isPreRelease: z.boolean().optional(),
}) satisfies z.ZodType<AppNameMeta>;

export const bundleDetailsSchema = z
	.object({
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
	) satisfies z.ZodType<Pick<BundlePatches, "appFirstSeen" | "appUpdates">>;

type CatalogBundleWire = Omit<
	Bundle,
	"repoDescription" | "avatarUrl" | "stars"
> & {
	repoDescription?: string;
	avatarUrl?: string;
	stars?: number;
};

const catalogBundleSchema = z.object({
	id: z.string(),
	repoUrl: httpsUrlSchema,
	name: z.string(),
	source: z.enum(["github", "gitlab", "codeberg"]).optional(),
	repo: z.string().optional(),
	deepLink: httpsUrlSchema,
	accentColor: accentColorSchema,
	releasesUrl: httpsUrlSchema,
	isOfficial: z.boolean().optional(),
	isArchived: z.boolean().optional(),
	isPreRelease: z.boolean().optional(),
	hotRank: z.number(),
	firstSeen: z.number(),
	updatedAt: z.number(),
	repoDescription: optionalNonEmptyStringSchema,
	avatarUrl: optionalHttpsUrlSchema,
	stars: optionalPositiveNumberSchema,
	patchCount: z.int().nonnegative(),
	appCount: z.int().nonnegative(),
	appPatchCounts: z.record(z.string(), z.int().positive()),
	patchesUrl: z.string(),
}) satisfies z.ZodType<CatalogBundleWire>;

export const catalogSchema = z.object({
	bundles: z.array(catalogBundleSchema),
	store: z.record(z.string(), appMetadataSchema),
});

export type CatalogArtifact = z.infer<typeof catalogSchema>;
export type BundleDetailsArtifact = z.infer<typeof bundleDetailsSchema>;
