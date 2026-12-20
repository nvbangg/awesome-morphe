import {
	mkdir,
	mkdtemp,
	readdir,
	readFile,
	rm,
	writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
	createCatalogArtifacts,
	generateCatalog,
} from "../scripts/generate-catalog";
import {
	bundleDetailsSchema,
	catalogSchema,
} from "../src/features/catalog/schema";
import {
	ALPHA_PACKAGE,
	BETA_PACKAGE,
	COMMUNITY_ID,
	CORE_ID,
	data as source,
	TEST_TIMESTAMP,
} from "./catalog";

describe("catalog artifacts", () => {
	it("preserves patches with local and global compatibility references without mutating snapshots", () => {
		const original = structuredClone(source);
		const output = createCatalogArtifacts(source);
		expect(catalogSchema.safeParse(output.catalog).success).toBe(true);
		for (const bundle of output.catalog.bundles) {
			const snapshot = source.bundles[bundle.id];
			const detail = bundleDetailsSchema.parse(
				JSON.parse(
					output.details.get(bundle.patchesUrl.split("/").at(-1) ?? "") ??
						"null",
				),
			);
			expect(detail.patches).toEqual(snapshot.patches);
			expect(detail.compatibilities).toEqual(snapshot.compatibilities);
			expect(bundle).not.toHaveProperty("patches");
			const publicBundle = output.publicCatalog.bundles.find(
				(item) => item.id === bundle.id,
			);
			if (!publicBundle) throw new Error("Missing public bundle");
			for (const [index, patch] of publicBundle.patches.entries()) {
				const localKey = snapshot.patches[index].compatiblePackagesKey;
				if (localKey !== undefined)
					expect(
						output.publicCatalog.compatibilities[
							patch.compatiblePackagesKey ?? -1
						],
					).toEqual(snapshot.compatibilities[localKey]);
			}
		}
		expect(source).toEqual(original);
	});

	it("derives metadata, overrides, app updates and prerelease status while excluding inactive apps", () => {
		const input = structuredClone(source);
		const main = input.repos[CORE_ID].branches?.main;
		if (!main) throw new Error("Missing test branch");
		main.name = "Owner’s Morphe patches";
		Object.assign(input.repos[CORE_ID], {
			description: "A &amp; B &#x1f600;",
			avatarUrl: "https://example.org/avatar.png",
			imageHash: "image-sha",
			accentColor: "#518cfc",
			donate: "https://example.org/repo",
		});
		main.signingKey = "public-key";
		Object.assign(input.bundles[CORE_ID], {
			stars: 0,
			donate: "https://example.org/override",
		});
		input.bundles[CORE_ID].appUpdates = {
			[ALPHA_PACKAGE]: TEST_TIMESTAMP,
			[BETA_PACKAGE]: TEST_TIMESTAMP - 1000,
		};
		input.apps["com.old.app"] = {
			name: "Cached app",
			firstSeen: TEST_TIMESTAMP,
		};
		const output = createCatalogArtifacts(input);
		expect(output.publicCatalog.bundles[0]).toMatchObject({
			name: "Owner",
			repoDescription: input.repos[CORE_ID].description,
			stars: 0,
			avatarUrl:
				"https://raw.githubusercontent.com/Example/core/main/patches-bundle.png",
			accentColor: "#518cfc",
			donate: "https://example.org/override",
			signingKey: "public-key",
		});
		expect(output.publicCatalog.store[ALPHA_PACKAGE].updatedAt).toBe(
			TEST_TIMESTAMP,
		);
		expect(output.publicCatalog.store[BETA_PACKAGE].updatedAt).toBe(
			TEST_TIMESTAMP - 1000,
		);
		expect(output.publicCatalog.store[BETA_PACKAGE]).not.toHaveProperty(
			"isPreRelease",
		);
		expect(output.publicCatalog.store[ALPHA_PACKAGE]).not.toHaveProperty(
			"isPreRelease",
		);
		delete input.bundles[CORE_ID];
		const preview = createCatalogArtifacts(input);
		expect(preview.publicCatalog.store[ALPHA_PACKAGE].isPreRelease).toBe(true);
		expect(output.catalog.store).not.toHaveProperty("com.old.app");
		expect(output.publicCatalog.store).not.toHaveProperty("com.old.app");
		expect(input.apps).toHaveProperty("com.old.app");
		expect(
			createCatalogArtifacts(source).publicCatalog.store.__universal__
				.updatedAt,
		).toBe(0);
	});

	it.each([
		[
			"github",
			"https://morphe.software/add-source?github=owner/patches/tree/dev",
		],
		[
			"gitlab",
			"https://morphe.software/add-source?gitlab=owner/patches/-/tree/dev",
		],
		[
			"codeberg",
			"https://morphe.software/add-source?codeberg=owner/patches/src/branch/dev",
		],
		[
			"gitea",
			"https://gitea.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev",
		],
		[
			"gitdab",
			"https://gitdab.com/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=dev",
		],
	])(
		"builds links for %s with stable and prerelease branch rules",
		(host, deepLink) => {
			const id = `${host}:123`;
			const input = structuredClone(source);
			input.repos = {
				[id]: {
					repo: "owner/patches",
					branches: {
						dev: {
							name: "Morphe patches",
							version: "1",
							updatedAt: TEST_TIMESTAMP,
						},
					},
				},
			};
			input.bundles = {
				[id]: { ...input.bundles[CORE_ID], branch: "dev", isPreRelease: true },
			};
			let bundle = createCatalogArtifacts(input).publicCatalog.bundles[0];
			expect(bundle.deepLink).toBe(deepLink);
			expect(bundle.name).toBe("owner");
			expect(bundle.source).toBe(
				["github", "gitlab", "codeberg"].includes(host) ? host : undefined,
			);
			input.bundles[id].isPreRelease = false;
			bundle = createCatalogArtifacts(input).publicCatalog.bundles[0];
			expect(bundle.deepLink).not.toContain("dev");
			expect(bundle.changelogUrl).toContain("dev");
		},
	);

	it("keeps detail URLs stable for metadata changes and changes only affected patch content", () => {
		const original = createCatalogArtifacts(source);
		const input = structuredClone(source);
		input.repos[CORE_ID].stars = 200;
		expect(createCatalogArtifacts(input).details).toEqual(original.details);
		input.bundles[CORE_ID].patches[0].description = "Updated";
		const updated = createCatalogArtifacts(input);
		expect(updated.catalog.bundles[0].patchesUrl).not.toBe(
			original.catalog.bundles[0].patchesUrl,
		);
		expect(updated.catalog.bundles[1].patchesUrl).toBe(
			original.catalog.bundles[1].patchesUrl,
		);
	});

	it("validates inputs before writing and removes only obsolete generated patch files", async () => {
		const root = await mkdtemp(join(tmpdir(), "morphe-catalog-"));
		const dataDir = join(root, "data");
		const publicDir = join(root, "public");
		await mkdir(dataDir);
		async function saveInput(input: typeof source) {
			for (const [name, value] of Object.entries(input))
				await writeFile(join(dataDir, `${name}.json`), JSON.stringify(value));
			await writeFile(join(dataDir, "whats-new.json"), "[]");
		}
		try {
			await saveInput(source);
			await generateCatalog(dataDir, publicDir);
			const patchesDir = join(publicDir, "patches");
			await writeFile(join(patchesDir, "keep.txt"), "unrelated");
			const saved = await readFile(join(publicDir, "catalog.json"), "utf8");
			for (const invalid of [
				{ ...source, repos: {} },
				{
					...source,
					bundles: {
						[CORE_ID]: { ...source.bundles[CORE_ID], compatibilities: [] },
					},
				},
			]) {
				await saveInput(invalid);
				await expect(generateCatalog(dataDir, publicDir)).rejects.toThrow();
				expect(await readFile(join(publicDir, "catalog.json"), "utf8")).toBe(
					saved,
				);
			}
			const changed = structuredClone(source);
			delete changed.bundles[COMMUNITY_ID];
			await saveInput(changed);
			await generateCatalog(dataDir, publicDir);
			expect(new Set(await readdir(patchesDir))).toEqual(
				new Set([
					...createCatalogArtifacts(changed).details.keys(),
					"keep.txt",
				]),
			);
			for (const filename of [
				"catalog.json",
				"bundles.json",
				"whats-new.json",
			]) {
				const text = await readFile(join(publicDir, filename), "utf8");
				expect(JSON.stringify(JSON.parse(text))).toBe(text);
			}
			await writeFile(join(dataDir, "whats-new.json"), "{}");
			await expect(generateCatalog(dataDir, publicDir)).rejects.toThrow();
		} finally {
			await rm(root, { recursive: true, force: true });
		}
	});
});
