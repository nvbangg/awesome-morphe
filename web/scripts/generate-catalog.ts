import { createHash } from "node:crypto";
import { mkdir, readdir, readFile, unlink, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { PACKAGE_UNIVERSAL } from "../src/constants/index.ts";
import {
	appMetadataSchema,
	bundleDetailsSchema,
	bundleMetadataSchema,
	type CatalogArtifact,
	catalogSchema,
} from "../src/features/catalog/schema.ts";

const PUBLIC_DIR = fileURLToPath(new URL("../public/", import.meta.url));
export const PATCH_HASH_LENGTH = 12;
const GENERATED_PATCH_FILE = new RegExp(
	`^[a-z0-9]+(?:-[a-z0-9]+)*-\\d+-[a-f0-9]{${PATCH_HASH_LENGTH}}\\.json$`,
);
const REPOSITORY_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*:[1-9]\d*$/;

function omitUndefined<T extends Record<string, unknown>>(record: T): T {
	return Object.fromEntries(
		Object.entries(record).filter(([, value]) => value !== undefined),
	) as T;
}

export const sourceSchema = z.object({
	bundles: z.array(
		bundleMetadataSchema.extend({ patches: bundleDetailsSchema.shape.patches }),
	),
	compatibilities: bundleDetailsSchema.shape.compatibilities,
	store: z.record(z.string(), z.looseObject({})),
});

export function createCatalogArtifacts(input: unknown) {
	const source = sourceSchema.parse(input);
	const details = new Map<string, string>();
	const ids = new Set<string>();
	const bundles = source.bundles.map(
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
			if (!REPOSITORY_ID.test(bundle.id) || ids.has(bundle.id)) {
				throw new Error(`Invalid or duplicate bundle ID: ${bundle.id}`);
			}
			ids.add(bundle.id);
			const compatibilities: typeof source.compatibilities = [];
			const localKeys = new Map<number, number>();
			const appPatchCounts: Record<string, number> = {};
			const localPatches = patches.map((patch) => {
				const originalKey = patch.compatiblePackagesKey;
				let packages =
					originalKey === undefined ? [] : source.compatibilities[originalKey];
				if (!packages)
					throw new Error(`Invalid compatibility reference in ${bundle.id}`);
				packages = packages.filter((item) => item.packageName);
				for (const packageName of new Set(
					packages.length
						? packages.map((item) => item.packageName)
						: [PACKAGE_UNIVERSAL],
				)) {
					appPatchCounts[packageName] = (appPatchCounts[packageName] ?? 0) + 1;
				}
				if (originalKey === undefined) return patch;
				let localKey = localKeys.get(originalKey);
				if (localKey === undefined) {
					localKey = compatibilities.length;
					localKeys.set(originalKey, localKey);
					compatibilities.push(source.compatibilities[originalKey]);
				}
				return { ...patch, compatiblePackagesKey: localKey };
			});
			const deduplicatedAppUpdates = appUpdates
				? Object.fromEntries(
						Object.entries(appUpdates).filter(
							([, updatedAt]) => updatedAt !== bundle.updatedAt,
						),
					)
				: undefined;
			const detailPayload = bundleDetailsSchema.parse(
				omitUndefined({
					changelogUrl,
					donate,
					signingKey,
					appFirstSeen,
					appUpdates:
						deduplicatedAppUpdates &&
						Object.keys(deduplicatedAppUpdates).length > 0
							? deduplicatedAppUpdates
							: undefined,
					patches: localPatches,
					compatibilities,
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
	const activeApps = new Set(
		bundles.flatMap((bundle) => Object.keys(bundle.appPatchCounts)),
	);
	const store = Object.fromEntries(
		Object.entries(source.store)
			.filter(([packageName]) => activeApps.has(packageName))
			.map(([packageName, metadata]) => [
				packageName,
				omitUndefined(appMetadataSchema.parse(metadata)),
			]),
	);
	const catalog: CatalogArtifact = catalogSchema.parse({ bundles, store });
	return { catalog, details };
}

export async function generateCatalog(publicDir = PUBLIC_DIR) {
	const artifacts = createCatalogArtifacts(
		JSON.parse(await readFile(join(publicDir, "bundles.json"), "utf8")),
	);
	const patchesDir = join(publicDir, "patches");
	await mkdir(patchesDir, { recursive: true });
	await Promise.all(
		[...artifacts.details].map(([filename, content]) =>
			writeFile(join(patchesDir, filename), content),
		),
	);
	const files = await readdir(patchesDir, { withFileTypes: true });
	await Promise.all(
		files
			.filter(
				(file) =>
					file.isFile() &&
					GENERATED_PATCH_FILE.test(file.name) &&
					!artifacts.details.has(file.name),
			)
			.map((file) => unlink(join(patchesDir, file.name))),
	);
	await writeFile(
		join(publicDir, "catalog.json"),
		JSON.stringify(artifacts.catalog),
	);
}

if (
	process.argv[1] &&
	resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
	await generateCatalog();
}
