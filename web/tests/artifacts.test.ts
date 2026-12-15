import { createHash } from "node:crypto";
import { mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
	createCatalogArtifacts,
	generateCatalog,
	PATCH_HASH_LENGTH,
} from "../scripts/generate-catalog";
import {
	bundleDetailsSchema,
	catalogSchema,
} from "../src/features/catalog/schema";
import { source } from "./catalog";

describe("catalog artifacts", () => {
	it("preserves full patches and compatibility while removing patch data from the catalog", () => {
		const original = structuredClone(source);
		const artifacts = createCatalogArtifacts(source);
		expect(catalogSchema.safeParse(artifacts.catalog).success).toBe(true);
		expect(artifacts.catalog).not.toHaveProperty("compatibilities");
		for (const [index, bundle] of artifacts.catalog.bundles.entries()) {
			expect(bundle).not.toHaveProperty("patches");
			const filename = bundle.patchesUrl.split("/").at(-1) ?? "";
			const content = artifacts.details.get(filename) ?? "";
			const expectedHash = createHash("sha256")
				.update(content)
				.digest("hex")
				.slice(0, PATCH_HASH_LENGTH);
			expect(filename).toBe(
				`${bundle.id.replace(":", "-")}-${expectedHash}.json`,
			);
			const details = bundleDetailsSchema.parse(JSON.parse(content));
			for (const [patchIndex, patch] of details.patches.entries()) {
				const oldPatch = source.bundles[index].patches[patchIndex];
				expect({
					...patch,
					compatiblePackagesKey: oldPatch.compatiblePackagesKey,
				}).toEqual(oldPatch);
				if (oldPatch.compatiblePackagesKey !== undefined) {
					expect(
						details.compatibilities[patch.compatiblePackagesKey as number],
					).toEqual(source.compatibilities[oldPatch.compatiblePackagesKey]);
				}
			}
		}
		expect(source).toEqual(original);
	});

	it("exports generic hosts and derives distinct app counts while retaining the full source store", () => {
		const input = structuredClone(source);
		const bundle = input.bundles[0];
		bundle.id = "example:123";
		delete bundle.source;
		delete bundle.repo;
		bundle.repoUrl = "https://git.example.org/owner/patches";
		bundle.deepLink =
			"https://git.example.org/api/v1/repos/owner/patches/raw/patches-bundle.json?ref=main";
		input.compatibilities[0].push({ packageName: "com.example.alpha" });
		input.store["com.old.app"] = {
			name: "Manual app",
			iconUrl: "https://example.org/icon.png",
			firstSeen: null,
		};
		const output = createCatalogArtifacts(input);
		expect(output.catalog.bundles[0]).toMatchObject({
			id: bundle.id,
			repoUrl: bundle.repoUrl,
			deepLink: bundle.deepLink,
			patchCount: 3,
			appCount: 3,
			appPatchCounts: {
				"com.example.alpha": 2,
				"com.example.beta": 1,
				__universal__: 1,
			},
		});
		expect(output.catalog.bundles[0]).not.toHaveProperty("source");
		expect(output.catalog.bundles[0].changelogUrl).toBe(bundle.changelogUrl);
		expect(output.catalog.store).not.toHaveProperty("com.old.app");
		expect(input.store["com.old.app"].iconUrl).toBe(
			"https://example.org/icon.png",
		);
	});

	it("changes only the affected detail URL and keeps it stable across metadata changes and repeated generation", () => {
		const original = createCatalogArtifacts(source);
		expect(createCatalogArtifacts(source)).toEqual(original);
		const renamed = structuredClone(source);
		renamed.bundles[0].repo = "Example/renamed";
		renamed.store["com.example.alpha"].iconUrl = "https://example.com/icon.png";
		Object.assign(renamed.bundles[0], { accentColor: "#dc3c28" });
		Object.assign(renamed.store["com.example.alpha"], {
			accentColor: "#518cfc",
		});
		const colored = createCatalogArtifacts(renamed);
		expect(colored.catalog.bundles[0].accentColor).toBe("#dc3c28");
		expect(colored.catalog.store["com.example.alpha"].accentColor).toBe(
			"#518cfc",
		);
		expect(colored.details).toEqual(original.details);
		const changed = structuredClone(source);
		changed.bundles[0].patches[0].description = "Updated description";
		const updated = createCatalogArtifacts(changed);
		expect(updated.catalog.bundles[0].patchesUrl).not.toBe(
			original.catalog.bundles[0].patchesUrl,
		);
		expect(updated.catalog.bundles[1].patchesUrl).toBe(
			original.catalog.bundles[1].patchesUrl,
		);
	});

	it("removes only obsolete generated files and leaves output intact when source validation fails", async () => {
		const directory = await mkdtemp(join(tmpdir(), "morphe-catalog-"));
		try {
			const sourcePath = join(directory, "bundles.json");
			const catalogPath = join(directory, "catalog.json");
			const patchesPath = join(directory, "patches");
			const codebergSource = structuredClone(source);
			codebergSource.bundles[0].source = "codeberg";
			codebergSource.bundles[0].id = "codeberg:123";
			const originalText = JSON.stringify(codebergSource);
			await writeFile(sourcePath, originalText);
			await generateCatalog(directory);
			await writeFile(join(patchesPath, "keep.txt"), "unrelated");
			const changed = structuredClone(source);
			changed.bundles.pop();
			await writeFile(sourcePath, JSON.stringify(changed));
			await generateCatalog(directory);
			const expectedFiles = [
				...createCatalogArtifacts(changed).details.keys(),
				"keep.txt",
			];
			expect(new Set(await readdir(patchesPath))).toEqual(
				new Set(expectedFiles),
			);
			expect(await readFile(join(patchesPath, "keep.txt"), "utf8")).toBe(
				"unrelated",
			);
			const saved = await readFile(catalogPath, "utf8");
			const savedFiles = await readdir(patchesPath);
			changed.bundles[0].patches[0].compatiblePackagesKey =
				source.compatibilities.length;
			await writeFile(sourcePath, JSON.stringify(changed));
			await expect(generateCatalog(directory)).rejects.toThrow();
			expect(await readFile(catalogPath, "utf8")).toBe(saved);
			expect(await readdir(patchesPath)).toEqual(savedFiles);
			await writeFile(sourcePath, originalText);
			await generateCatalog(directory);
			expect(await readFile(sourcePath, "utf8")).toBe(originalText);
		} finally {
			await rm(directory, { recursive: true, force: true });
		}
	});
});
