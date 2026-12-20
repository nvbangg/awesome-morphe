import { createHash } from "node:crypto";
import { mkdir, readdir, readFile, unlink, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { PACKAGE_UNIVERSAL, REPOSITORY_HOSTS } from "../src/constants/index.ts";
import {
	appMetadataSchema,
	bundleDetailsSchema,
	type CatalogArtifact,
	catalogSchema,
} from "../src/features/catalog/schema.ts";
import { historySchema } from "../src/features/whats-new/schema.ts";

const DATA_DIR = fileURLToPath(new URL("../../data/", import.meta.url));
const PUBLIC_DIR = fileURLToPath(new URL("../public/", import.meta.url));
const PATCH_HASH_LENGTH = 12;
const GENERATED_PATCH_FILE = new RegExp(
	`^[a-z0-9]+(?:-[a-z0-9]+)*-\\d+-[a-f0-9]{${PATCH_HASH_LENGTH}}\\.json$`,
);
const REPOSITORY_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*:[1-9]\d*$/;

const GIT_HOSTS = {
	github: { host: REPOSITORY_HOSTS.github, api: "github" },
	gitlab: { host: REPOSITORY_HOSTS.gitlab, api: "gitlab" },
	codeberg: { host: REPOSITORY_HOSTS.codeberg, api: "gitea" },
	gitea: { host: "gitea.com", api: "gitea" },
	gitdab: { host: "gitdab.com", api: "gitea" },
} as const;
const BUNDLE_NAME_SUFFIX =
	/(?: for use with morphe| for morphe|['’]s morphe patches|['’]s patches| morphe| patches| patch)+$/i;
const branchSchema = z.object({
	name: z.string(),
	version: z.string(),
	updatedAt: z.number(),
	signingKey: z.string().optional(),
});
export const sourceSchema = z.object({
	repos: z.record(
		z.string().regex(REPOSITORY_ID),
		z.object({
			repo: z.string().min(1),
			description: z.string().optional(),
			avatarUrl: z.string().optional(),
			imageHash: z.string().nullable().optional(),
			accentColor: z.string().nullable().optional(),
			stars: z.number().optional(),
			donate: z.string().optional(),
			isArchived: z.boolean().optional(),
			branches: z.record(z.string(), branchSchema.nullable()).optional(),
		}),
	),
	bundles: z.record(
		z.string().regex(REPOSITORY_ID),
		z.object({
			branch: z.string().optional(),
			donate: z.string().optional(),
			stars: z.number().optional(),
			isOfficial: z.boolean().optional(),
			isPreRelease: z.boolean().optional(),
			hotRank: z.number(),
			firstSeen: z.number(),
			appFirstSeen: bundleDetailsSchema.shape.appFirstSeen,
			appUpdates: bundleDetailsSchema.shape.appUpdates,
			patches: bundleDetailsSchema.shape.patches,
			compatibilities: bundleDetailsSchema.shape.compatibilities,
		}),
	),
	apps: z.record(z.string(), z.looseObject({ firstSeen: z.number() })),
});

function omitUndefined<T extends Record<string, unknown>>(record: T): T {
	return Object.fromEntries(
		Object.entries(record).filter(([, value]) => value !== undefined),
	) as T;
}

function buildRawUrl(
	source: keyof typeof GIT_HOSTS,
	repo: string,
	branch: string,
	file: string,
) {
	const { host, api } = GIT_HOSTS[source];
	if (api === "github")
		return `https://raw.githubusercontent.com/${repo}/${branch}/${file}`;
	if (api === "gitea")
		return `https://${host}/api/v1/repos/${repo}/raw/${file}?ref=${encodeURIComponent(branch)}`;
	return `https://${host}/api/v4/projects/${encodeURIComponent(repo)}/repository/files/${encodeURIComponent(file)}/raw?ref=${encodeURIComponent(branch)}`;
}

function expandBundle(
	id: string,
	snapshot: z.infer<typeof sourceSchema>["bundles"][string],
	repos: z.infer<typeof sourceSchema>["repos"],
) {
	const repo = repos[id];
	const branch = snapshot.branch ?? "main";
	const metadata = repo?.branches?.[branch];
	const source = id.split(":")[0] as keyof typeof GIT_HOSTS;
	if (!repo || !metadata || !Object.hasOwn(GIT_HOSTS, source))
		throw new Error(`Invalid repository branch: ${id}/${branch}`);
	const { host, api } = GIT_HOSTS[source];
	const repoUrl = `https://${host}/${repo.repo}`;
	const supported =
		source === "github" || source === "gitlab" || source === "codeberg";
	const linkBranch = snapshot.isPreRelease ? branch : "main";
	const branchPath = { github: "tree", gitlab: "-/tree", gitea: "src/branch" }[
		api
	];
	const target =
		linkBranch === "main"
			? repo.repo
			: `${repo.repo}/${branchPath}/${linkBranch}`;
	const rawName =
		metadata.name.toLowerCase() === "morphe patches"
			? ""
			: metadata.name
					.replace(BUNDLE_NAME_SUFFIX, "")
					.replace(/^[- ]+|[- ]+$/g, "");
	const avatarUrl = repo.imageHash
		? buildRawUrl(source, repo.repo, "main", "patches-bundle.png")
		: repo.avatarUrl || "";
	const donate = snapshot.donate ?? repo.donate;
	return omitUndefined({
		id,
		repoUrl,
		name: rawName || repo.repo.split("/")[0],
		repoDescription: repo.description || "",
		version: metadata.version,
		source: supported ? source : undefined,
		repo: supported ? repo.repo : undefined,
		branch: branch !== "main" ? branch : undefined,
		deepLink: supported
			? `https://morphe.software/add-source?${source}=${target}`
			: buildRawUrl(source, repo.repo, linkBranch, "patches-bundle.json"),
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

export function createCatalogArtifacts(input: unknown) {
	sourceSchema.parse(input);
	const inputData = input as z.infer<typeof sourceSchema>;
	const fullBundles = Object.entries(inputData.bundles).map(([id, snapshot]) =>
		expandBundle(id, snapshot, inputData.repos),
	);
	fullBundles.sort(
		(left, right) =>
			left.firstSeen - right.firstSeen ||
			(left.repoUrl.toLowerCase() < right.repoUrl.toLowerCase()
				? -1
				: left.repoUrl.toLowerCase() > right.repoUrl.toLowerCase()
					? 1
					: 0),
	);
	const globalCompatibilities: z.infer<
		typeof bundleDetailsSchema
	>["compatibilities"] = [];
	const globalKeys = new Map<string, number>();
	const appPrerelease = new Map<string, boolean>();
	const appUpdates = new Map<string, number>();
	const publicCatalog = {
		bundles: fullBundles,
		compatibilities: globalCompatibilities,
		store: {} as Record<string, Record<string, unknown>>,
	};
	for (const bundle of publicCatalog.bundles) {
		const snapshot = inputData.bundles[bundle.id];
		for (const [packageName, updatedAt] of Object.entries(
			snapshot.appUpdates ?? {},
		)) {
			appUpdates.set(
				packageName,
				Math.max(appUpdates.get(packageName) ?? 0, updatedAt),
			);
		}
		bundle.patches = snapshot.patches.map((patch) => {
			const key = patch.compatiblePackagesKey;
			const packages =
				key === undefined ? undefined : snapshot.compatibilities[key];
			if (key !== undefined && !packages)
				throw new Error(`Invalid compatibility reference in ${bundle.id}`);
			const isPrerelease = !!(bundle.isPreRelease || patch.isPreRelease);
			const packageNames = packages?.length
				? packages.map((item) => item.packageName).filter(Boolean)
				: [PACKAGE_UNIVERSAL];
			for (const packageName of packageNames)
				appPrerelease.set(
					packageName,
					(appPrerelease.get(packageName) ?? true) && isPrerelease,
				);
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
	}
	for (const [packageName, metadata] of Object.entries(inputData.apps)) {
		if (!appPrerelease.has(packageName)) continue;
		publicCatalog.store[packageName] = {
			...metadata,
			updatedAt: appUpdates.get(packageName) ?? 0,
			...(appPrerelease.get(packageName) ? { isPreRelease: true } : {}),
		};
	}
	for (const packageName of appPrerelease.keys()) {
		if (!Object.hasOwn(publicCatalog.store, packageName))
			throw new Error(`Missing app metadata: ${packageName}`);
	}
	const details = new Map<string, string>();
	const bundles = publicCatalog.bundles.map(
		({
			patches,
			changelogUrl,
			donate,
			signingKey,
			appFirstSeen,
			appUpdates,
			repoDescription,
			avatarUrl,
			stars,
			...bundle
		}) => {
			const snapshot = inputData.bundles[bundle.id];
			const appPatchCounts: Record<string, number> = {};
			for (const patch of snapshot.patches) {
				const packages =
					patch.compatiblePackagesKey === undefined
						? []
						: snapshot.compatibilities[patch.compatiblePackagesKey].filter(
								(item) => item.packageName,
							);
				for (const packageName of new Set(
					packages.length
						? packages.map((item) => item.packageName)
						: [PACKAGE_UNIVERSAL],
				)) {
					appPatchCounts[packageName] = (appPatchCounts[packageName] ?? 0) + 1;
				}
			}
			const appUpdateEntries = Object.entries(appUpdates ?? {}).filter(
				([, updatedAt]) => updatedAt !== bundle.updatedAt,
			);
			const detailPayload = bundleDetailsSchema.parse(
				omitUndefined({
					changelogUrl,
					donate,
					signingKey,
					appFirstSeen,
					appUpdates: appUpdateEntries.length
						? Object.fromEntries(appUpdateEntries)
						: undefined,
					patches: snapshot.patches,
					compatibilities: snapshot.compatibilities,
				}),
			);
			const content = JSON.stringify(detailPayload);
			const hash = createHash("sha256")
				.update(content)
				.digest("hex")
				.slice(0, PATCH_HASH_LENGTH);
			const filename = `${bundle.id.replace(":", "-")}-${hash}.json`;
			details.set(filename, content);
			return omitUndefined({
				...bundle,
				repoDescription: repoDescription || undefined,
				avatarUrl: avatarUrl || undefined,
				stars: stars > 0 ? stars : undefined,
				patchCount: patches.length,
				appCount: Object.keys(appPatchCounts).length,
				appPatchCounts,
				patchesUrl: `/patches/${filename}`,
			});
		},
	);
	const store = Object.fromEntries(
		Object.entries(publicCatalog.store).map(([packageName, metadata]) => [
			packageName,
			omitUndefined(appMetadataSchema.parse(metadata)),
		]),
	);
	const catalog: CatalogArtifact = catalogSchema.parse({ bundles, store });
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
