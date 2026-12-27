import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchTestBundle } from "../src/features/test-bundle/api";
import { parseRepository } from "../src/features/test-bundle/model";
import { ALPHA_PACKAGE, previewDev, previewMain } from "./catalog";

afterEach(() => vi.unstubAllGlobals());

describe("repository input and preview conversion", () => {
	it("normalizes GitHub URLs and preserves nested GitLab project paths", () => {
		expect(
			parseRepository(" https://github.com/Example/core.git/tree/dev ").repoUrl,
		).toBe("https://github.com/Example/core");
		expect(
			parseRepository("https://codeberg.org/Example/core/src/branch/dev"),
		).toMatchObject({
			source: "codeberg",
			repoName: "Example/core",
			repoUrl: "https://codeberg.org/Example/core",
		});
		expect(
			parseRepository("https://gitlab.com/group/subgroup/project/-/tree/dev"),
		).toMatchObject({ source: "gitlab", repoName: "group/subgroup/project" });
	});

	it("rejects unsupported hosts, credentials and incomplete repository URLs", () => {
		for (const input of [
			"http://github.com/owner/repo",
			"https://github.com.evil.test/owner/repo",
			"https://user:password@github.com/owner/repo",
			"https://github.com/owner",
			"https://github.com/owner/repo&extra=1",
			"https://codeberg.org/../users",
			"invalid",
		])
			expect(() => parseRepository(input)).toThrow();
	});

	it.each(["github", "codeberg"])(
		"validates %s main/dev artifacts while marking only new dev patches",
		async (source) => {
			vi.stubGlobal(
				"fetch",
				vi.fn(async (input: string) =>
					Response.json(
						input.includes("/main/") || input.endsWith("ref=main")
							? previewMain
							: previewDev,
					),
				),
			);
			const data = await fetchTestBundle(
				`https://${source === "codeberg" ? "codeberg.org" : "github.com"}/example/preview`,
			);
			if (source === "codeberg") {
				expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([
					"https://codeberg.org/api/v1/repos/example/preview/raw/patches-list.json?ref=main",
					"https://codeberg.org/api/v1/repos/example/preview/raw/patches-list.json?ref=dev",
				]);
			}
			expect(data.availableBranches).toEqual(["main", "dev"]);
			const mainRows = data.branches.main?.get(ALPHA_PACKAGE) ?? [];
			const devRows = data.branches.dev?.get(ALPHA_PACKAGE) ?? [];
			expect(mainRows[0]).toMatchObject({
				packageName: ALPHA_PACKAGE,
				default: false,
				isPatchPreRelease: false,
			});
			expect(
				devRows.map((patch) => [patch.patchName, patch.isPatchPreRelease]),
			).toEqual([
				["Unlock premium", false],
				["New controls", true],
			]);
			expect(devRows[1].versions).toEqual([
				{ version: "3.0", isExperimental: true },
			]);
		},
	);

	it("normalizes versions, merges duplicate packages, and indexes options in preview rows", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: string) =>
				input.includes("/main/")
					? Response.json({
							patches: [
								{
									name: "Duplicate patch",
									description: "Audio tweak",
									options: [
										{
											key: "audioCodec",
											title: "Audio Codec",
											description: "Select Opus stream",
										},
									],
									compatiblePackages: [
										{
											packageName: ALPHA_PACKAGE,
											targets: [
												{ version: "1.0", isExperimental: true },
												{ version: "2.0" },
											],
										},
										{
											packageName: ALPHA_PACKAGE,
											targets: [{ version: "1.0" }],
										},
									],
								},
								{
									name: "Duplicate patch",
									description: "Second entry",
									compatiblePackages: [{ packageName: ALPHA_PACKAGE }],
								},
							],
						})
					: new Response(null, { status: 404 }),
			),
		);
		const data = await fetchTestBundle("https://github.com/example/preview");
		const mainRows = data.branches.main?.get(ALPHA_PACKAGE) ?? [];
		expect(mainRows).toHaveLength(2);
		expect(mainRows[0].id).not.toBe(mainRows[1].id);
		expect(mainRows[0].versions).toEqual([
			{ version: "2.0", isExperimental: false },
			{ version: "1.0", isExperimental: false },
		]);
		expect(mainRows[0].searchPatchesText).toContain("opus");
	});

	it("rejects malformed external artifacts instead of treating them as an empty preview", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async () => Response.json({ patches: [{ name: 42 }] })),
		);
		await expect(
			fetchTestBundle("https://github.com/example/preview"),
		).rejects.toThrow();
	});
});
