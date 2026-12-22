import { createHash } from "node:crypto";
import { mkdir, readdir, readFile, unlink, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { PACKAGE_UNIVERSAL } from "../src/constants/index.ts";
import {
	accentColorSchema,
	appMetadataSchema,
	bundleDetailsSchema,
	type CatalogArtifact,
	catalogSchema,
	compatibilitySchema,
	optionalHttpsUrlSchema,
} from "../src/features/catalog/schema.ts";
import { historySchema } from "../src/features/whats-new/schema.ts";
import {
	buildMorpheDeepLink,
	buildRawUrl,
	GIT_HOSTS,
	type GitHostKey,
	isSupportedSource,
} from "../src/lib/repositories.ts";

const DATA_DIR = fileURLToPath(new URL("../../data/", import.meta.url));
const PUBLIC_DIR = fileURLToPath(new URL("../public/", import.meta.url));
const PATCH_HASH_LENGTH = 12;
const GENERATED_PATCH_FILE = new RegExp(
	`^[a-z0-9]+(?:-[a-z0-9]+)*-\\d+-[a-f0-9]{${PATCH_HASH_LENGTH}}\\.json$`,
);
const REPOSITORY_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*:[1-9]\d*$/;
const BUNDLE_NAME_SUFFIXES = [
	" for use with morphe",
	" for morphe",
	"'s morphe patches",
	"’s morphe patches",
	"'s patches",
	"’s patches",
	" morphe",
	" patches",
	" patch",
];

function stripBundleNameSuffixes(name: string): string {
	let result = name;
	while (true) {
		const lower = result.toLowerCase();
		const suffix = BUNDLE_NAME_SUFFIXES.find((item) => lower.endsWith(item));
		if (!suffix) return result;
		result = result.slice(0, result.length - suffix.length);
	}
}

const branchSchema = z.object({
	name: z.string(),
	version: z.string(),
	updatedAt: z.number(),
	signingKey: z.string().optional(),
});

const sourceOptionSchema = z.object({
	key: z.string(),
	title: z.string().optional(),
	description: z.string().optional(),
});

const sourcePatchSchema = z.object({
	name: z.string(),
	description: z.string().optional(),
	category: z.string().optional(),
	default: z.boolean().optional(),
	options: z.array(sourceOptionSchema).optional(),
	isPreRelease: z.boolean().optional(),
	firstSeen: z.number().optional(),
	compatiblePackagesKey: z.int().nonnegative().optional(),
});

export const sourceSchema = z.object({
	repos: z.record(
		z.string().regex(REPOSITORY_ID),
		z.object({
			repo: z.string().min(1),
			description: z.string().optional(),
			avatarUrl: optionalHttpsUrlSchema,
			imageHash: z.string().nullable().optional(),
			accentColor: accentColorSchema,
			stars: z.number().optional(),
			donate: optionalHttpsUrlSchema,
			isArchived: z.boolean().optional(),
			branches: z.record(z.string(), branchSchema.nullable()).optional(),
		}),
	),
	bundles: z.record(
		z.string().regex(REPOSITORY_ID),
		z.object({
			branch: z.string().optional(),
			donate: optionalHttpsUrlSchema,
			stars: z.number().optional(),
			isOfficial: z.boolean().optional(),
			isPreRelease: z.boolean().optional(),
			hotRank: z.number(),
			firstSeen: z.number(),
			appFirstSeen: bundleDetailsSchema.shape.appFirstSeen,
			appUpdates: bundleDetailsSchema.shape.appUpdates,
			patches: z.array(sourcePatchSchema),
			compatibilities: z.array(z.array(compatibilitySchema)),
		}),
	),
	apps: z.record(
		z.string(),
		z.looseObject({
			firstSeen: z.number(),
			iconUrl: optionalHttpsUrlSchema,
			accentColor: accentColorSchema,
		}),
	),
});

type SourceInput = z.infer<typeof sourceSchema>;
type SourcePatch = z.infer<typeof sourcePatchSchema>;

function omitUndefined<T extends Record<string, unknown>>(record: T): T {
	return Object.fromEntries(
		Object.entries(record).filter(([, value]) => value !== undefined),
	) as T;
}

function buildPublicBundle(
	id: string,
	snapshot: SourceInput["bundles"][string],
	repos: SourceInput["repos"],
) {
	const repo = repos[id];
	const branch = snapshot.branch ?? "main";
	const metadata =
		repo?.branches && Object.hasOwn(repo.branches, branch)
			? repo.branches[branch]
			: undefined;
	const source = id.split(":")[0] as GitHostKey;
	if (!repo || !metadata || !Object.hasOwn(GIT_HOSTS, source))
		throw new Error(`Invalid repository branch: ${id}/${branch}`);
	const { host, api } = GIT_HOSTS[source];
	const repoUrl = `https://${host}/${repo.repo}`;
	const supported = isSupportedSource(source);
	const linkBranch = snapshot.isPreRelease ? branch : "main";
	const rawName =
		metadata.name.toLowerCase() === "morphe patches"
			? ""
			: stripBundleNameSuffixes(metadata.name).replace(/^[- ]+|[- ]+$/g, "");
	const avatarUrl = repo.imageHash
		? buildRawUrl(source, repo.repo, "main", "patches-bundle.png")
		: (repo.avatarUrl ?? "");
	const donate = snapshot.donate ?? repo.donate;
	const deepLink = supported
		? buildMorpheDeepLink(source, repo.repo, snapshot.isPreRelease, branch)
		: buildRawUrl(source, repo.repo, linkBranch, "patches-bundle.json");
	return omitUndefined({
		id,
		repoUrl,
		name: rawName || repo.repo.split("/")[0],
		repoDescription: repo.description || "",
		version: metadata.version,
		source: supported ? source : undefined,
		repo: supported ? repo.repo : undefined,
		branch: branch !== "main" ? branch : undefined,
		deepLink,
		avatarUrl,
		accentColor: avatarUrl && repo.accentColor ? repo.accentColor : undefined,
		releasesUrl: `${repoUrl}/${api === "gitlab" ? "-/releases" : "releases"}`,
		changelogUrl: buildRawUrl(source, repo.repo, branch, "CHANGELOG.md"),
		donate: donate || undefined,
		signingKey: metadata.signingKey || undefined,
		isOfficial: snapshot.isOfficial || undefined,
		isArchived: repo.isArchived || undefined,
		isPreRelease: snapshot.isPreRelease || undefined,
		stars: snapshot.stars ?? repo.stars ?? 0,
		hotRank: snapshot.hotRank,
		firstSeen: snapshot.firstSeen,
		updatedAt: metadata.updatedAt,
		appFirstSeen: snapshot.appFirstSeen,
		appUpdates: snapshot.appUpdates ?? {},
		patches: snapshot.patches,
	});
}

function stripPatchCategory(patch: SourcePatch): Omit<SourcePatch, "category"> {
	if (!("category" in patch)) return patch;
	const { category: _, ...rest } = patch;
	return rest;
}

export function createCatalogArtifacts(input: unknown) {
	const inputData = sourceSchema.parse(input);
	const expanded = Object.entries(inputData.bundles)
		.map(([id, snapshot]) => ({
			snapshot,
			publicBundle: buildPublicBundle(id, snapshot, inputData.repos),
		}))
		.sort(
			(left, right) =>
				left.publicBundle.firstSeen - right.publicBundle.firstSeen ||
				(left.publicBundle.repoUrl.toLowerCase() <
				right.publicBundle.repoUrl.toLowerCase()
					? -1
					: left.publicBundle.repoUrl.toLowerCase() >
							right.publicBundle.repoUrl.toLowerCase()
						? 1
						: 0),
		);

	const globalCompatibilities: z.infer<
		typeof bundleDetailsSchema
	>["compatibilities"] = [];
	const globalKeys = new Map<string, number>();
	const appPrerelease = new Map<string, boolean>();
	const appUpdates = new Map<string, number>();
	const details = new Map<string, string>();
	const publicBundles: ReturnType<typeof buildPublicBundle>[] = [];
	const catalogBundles: CatalogArtifact["bundles"] = [];

	for (const { snapshot, publicBundle } of expanded) {
		for (const [packageName, updatedAt] of Object.entries(
			snapshot.appUpdates ?? {},
		)) {
			appUpdates.set(
				packageName,
				Math.max(appUpdates.get(packageName) ?? 0, updatedAt),
			);
		}
		const appPatchCountsMap = new Map<string, number>();
		const publicPatches = snapshot.patches.map((patch) => {
			const key = patch.compatiblePackagesKey;
			const packages =
				key === undefined ? undefined : snapshot.compatibilities[key];
			if (key !== undefined && !packages)
				throw new Error(
					`Invalid compatibility reference in ${publicBundle.id}`,
				);
			const isPrerelease = !!(publicBundle.isPreRelease || patch.isPreRelease);
			const validPackages =
				packages?.map((item) => item.packageName).filter(Boolean) ?? [];
			const uniquePackages = new Set(
				validPackages.length ? validPackages : [PACKAGE_UNIVERSAL],
			);
			for (const packageName of uniquePackages) {
				appPrerelease.set(
					packageName,
					(appPrerelease.get(packageName) ?? true) && isPrerelease,
				);
				appPatchCountsMap.set(
					packageName,
					(appPatchCountsMap.get(packageName) ?? 0) + 1,
				);
			}
			if (!packages) return patch;
			const identity = JSON.stringify(packages);
			let globalKey = globalKeys.get(identity);
			if (globalKey === undefined) {
				globalKey = globalCompatibilities.length;
				globalKeys.set(identity, globalKey);
				globalCompatibilities.push(packages);
			}
			return { ...patch, compatiblePackagesKey: globalKey };
		});

		publicBundles.push({ ...publicBundle, patches: publicPatches });

		const appUpdateEntries = Object.entries(
			publicBundle.appUpdates ?? {},
		).filter(([, updatedAt]) => updatedAt !== publicBundle.updatedAt);
		const detailPayload = bundleDetailsSchema.parse(
			omitUndefined({
				appFirstSeen: publicBundle.appFirstSeen,
				appUpdates: appUpdateEntries.length
					? Object.fromEntries(appUpdateEntries)
					: undefined,
				patches: snapshot.patches.map(stripPatchCategory),
				compatibilities: snapshot.compatibilities,
			}),
		);
		const content = JSON.stringify(detailPayload);
		const hash = createHash("sha256")
			.update(content)
			.digest("hex")
			.slice(0, PATCH_HASH_LENGTH);
		const filename = `${publicBundle.id.replace(":", "-")}-${hash}.json`;
		details.set(filename, content);

		const appPatchCounts = Object.fromEntries(appPatchCountsMap);
		catalogBundles.push(
			omitUndefined({
				id: publicBundle.id,
				repoUrl: publicBundle.repoUrl,
				name: publicBundle.name,
				source: publicBundle.source,
				repo: publicBundle.repo,
				deepLink: publicBundle.deepLink,
				accentColor: publicBundle.accentColor,
				releasesUrl: publicBundle.releasesUrl,
				isOfficial: publicBundle.isOfficial,
				isArchived: publicBundle.isArchived,
				isPreRelease: publicBundle.isPreRelease,
				hotRank: publicBundle.hotRank,
				firstSeen: publicBundle.firstSeen,
				updatedAt: publicBundle.updatedAt,
				repoDescription: publicBundle.repoDescription || undefined,
				avatarUrl: publicBundle.avatarUrl || undefined,
				stars: publicBundle.stars > 0 ? publicBundle.stars : undefined,
				patchCount: snapshot.patches.length,
				appCount: appPatchCountsMap.size,
				appPatchCounts,
				patchesUrl: `/patches/${filename}`,
			}),
		);
	}

	const storeEntries = new Map<string, Record<string, unknown>>();
	for (const [packageName, metadata] of Object.entries(inputData.apps)) {
		if (!appPrerelease.has(packageName)) continue;
		storeEntries.set(
			packageName,
			omitUndefined({
				...metadata,
				updatedAt: appUpdates.get(packageName) ?? 0,
				...(appPrerelease.get(packageName) ? { isPreRelease: true } : {}),
			}),
		);
	}
	for (const packageName of appPrerelease.keys()) {
		if (!storeEntries.has(packageName))
			throw new Error(`Missing app metadata: ${packageName}`);
	}

	const publicCatalog = {
		bundles: publicBundles,
		compatibilities: globalCompatibilities,
		store: Object.fromEntries(storeEntries),
	};
	const store = Object.fromEntries(
		[...storeEntries].map(([packageName, metadata]) => [
			packageName,
			omitUndefined(appMetadataSchema.parse(metadata)),
		]),
	);
	const catalog: CatalogArtifact = catalogSchema.parse({
		bundles: catalogBundles,
		store,
	});
	return { catalog, details, publicCatalog };
}

export async function generateCatalog(
	dataDir = DATA_DIR,
	publicDir = PUBLIC_DIR,
) {
	const [repos, bundles, apps, history] = await Promise.all(
		["repos.json", "bundles.json", "apps.json", "whats-new.json"].map(
			async (name) => JSON.parse(await readFile(join(dataDir, name), "utf8")),
		),
	);
	const validatedHistory = historySchema.parse(history);
	const artifacts = createCatalogArtifacts({ repos, bundles, apps });
	const patchesDir = join(publicDir, "patches");
	await mkdir(patchesDir, { recursive: true });
	const existingFiles = new Set(
		(await readdir(patchesDir, { withFileTypes: true }))
			.filter((entry) => entry.isFile())
			.map((entry) => entry.name),
	);
	await Promise.all(
		[...artifacts.details]
			.filter(([filename]) => !existingFiles.has(filename))
			.map(([filename, content]) =>
				writeFile(join(patchesDir, filename), content),
			),
	);
	await Promise.all(
		[...existingFiles]
			.filter(
				(name) =>
					GENERATED_PATCH_FILE.test(name) && !artifacts.details.has(name),
			)
			.map((name) => unlink(join(patchesDir, name))),
	);
	await Promise.all(
		Object.entries({
			"catalog.json": artifacts.catalog,
			"bundles.json": artifacts.publicCatalog,
			"whats-new.json": validatedHistory,
		}).map(([name, payload]) =>
			writeFile(join(publicDir, name), JSON.stringify(payload)),
		),
	);
}

if (
	process.argv[1] &&
	resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
	await generateCatalog();
}
