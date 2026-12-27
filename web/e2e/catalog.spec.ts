import AxeBuilder from "@axe-core/playwright";
import { expect, type Locator, test } from "@playwright/test";
import { createCatalogArtifacts } from "../scripts/generate-catalog";
import { ITEMS_PER_PAGE, POPUP_ITEMS_PER_PAGE } from "../src/constants";
import {
	ALPHA_PACKAGE,
	artifacts,
	CORE_ID,
	catalog,
	data,
	previewDev,
	previewMain,
	source,
} from "../tests/catalog";

const GROUP_TOGGLE_POSITION = { x: 8, y: 8 };
const NARROW_VIEWPORT = { width: 320, height: 600 };

async function loadMoreItems(items: Locator, totalCount: number) {
	await expect
		.poll(async () => {
			const count = await items.count();
			return (
				count >= POPUP_ITEMS_PER_PAGE &&
				count < totalCount &&
				count % POPUP_ITEMS_PER_PAGE === 0
			);
		})
		.toBe(true);
	const initialCount = await items.count();
	await items.last().scrollIntoViewIfNeeded();
	await expect
		.poll(async () => {
			const count = await items.count();
			return (
				count > initialCount &&
				count <= totalCount &&
				(count === totalCount || count % POPUP_ITEMS_PER_PAGE === 0)
			);
		})
		.toBe(true);
	return items.count();
}

test.beforeEach(async ({ page, baseURL }) => {
	await page.route("**/*", (route) => {
		const url = new URL(route.request().url());
		if (url.origin === baseURL) {
			if (url.pathname === "/catalog.json")
				return route.fulfill({ json: catalog });
			if (url.pathname.startsWith("/patches/")) {
				const content = artifacts.details.get(
					url.pathname.split("/").at(-1) ?? "",
				);
				return content
					? route.fulfill({ contentType: "application/json", body: content })
					: route.fulfill({ status: 404 });
			}
			if (url.pathname === "/whats-new.json")
				return route.fulfill({
					json: [
						{
							date: "2026-01-15",
							bundles: {
								[CORE_ID]: {
									repoUrl: "https://github.com/Example/old-core",
									apps: { [ALPHA_PACKAGE]: { patches: ["Playback options"] } },
								},
							},
						},
					],
				});
			return route.continue();
		}
		if (
			url.hostname === "raw.githubusercontent.com" &&
			url.pathname.startsWith("/example/preview/")
		)
			return route.fulfill({
				json: url.pathname.includes("/main/") ? previewMain : previewDev,
			});
		return route.abort();
	});
});

test("loads the catalog with the filters from the URL", async ({ page }) => {
	await page.goto("/?sort=updated&category=books-reference");
	await expect(
		page.getByRole("button", { name: "Beta Reader", exact: true }),
	).toBeVisible();
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toHaveCount(0);
});

test("follows the system theme until a choice is saved and synced across tabs", async ({
	page,
	context,
}) => {
	await page.emulateMedia({ colorScheme: "light" });
	await page.goto("/");
	const documentRoot = page.locator("html");
	await expect(documentRoot).toHaveCSS("color-scheme", "light");
	await page.emulateMedia({ colorScheme: "dark" });
	await expect(documentRoot).toHaveCSS("color-scheme", "dark");

	const otherTab = await context.newPage();
	await otherTab.route("https://**/*", (route) => route.abort());
	await otherTab.emulateMedia({ colorScheme: "dark" });
	await otherTab.goto("/");
	await expect(otherTab.locator("html")).toHaveCSS("color-scheme", "dark");
	await page.locator("#theme-toggle").click();
	await expect(otherTab.locator("html")).toHaveCSS("color-scheme", "light");
	await page.reload();
	await expect(documentRoot).toHaveCSS("color-scheme", "light");
});

test("preserves the Add to Morphe referrer and isolates its opener", async ({
	page,
	context,
	baseURL,
}) => {
	await page.goto(`/?github=${source.bundles[0].repo}`);
	await context.route("https://morphe.software/**", (route) =>
		route.fulfill({
			contentType: "text/html",
			body: "<!doctype html><title>Morphe</title>",
		}),
	);
	const popupPromise = context.waitForEvent("page");
	await page
		.getByRole("dialog")
		.locator('a[href^="https://morphe.software/add-source?"]')
		.filter({ visible: true })
		.click();
	const popup = await popupPromise;
	await popup.waitForLoadState("domcontentloaded");
	expect(await popup.evaluate(() => document.referrer)).toBe(
		`${new URL(baseURL ?? "").origin}/`,
	);
	expect(await popup.evaluate(() => window.opener)).toBeNull();
	await popup.close();
});

test("navigates between tabs and recovers from a 404", async ({ page }) => {
	await page.goto("/");
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toBeVisible();
	await page.getByRole("link", { name: "Bundles", exact: true }).click();
	await expect(
		page.getByRole("button", { name: "Core", exact: true }),
	).toBeVisible();
	await page.getByRole("link", { name: "What's New", exact: true }).click();
	await expect(
		page.getByRole("button", { name: "Playback options", exact: true }),
	).toBeVisible();
	const changedBundle = page.getByTitle("Open bundle details");
	await expect(changedBundle).toContainText("Example/core");
	await expect(changedBundle).not.toContainText("Example/old-core");
	await changedBundle.click();
	await expect(page.getByRole("dialog", { name: "Core" })).toBeVisible();
	await expect(page).toHaveURL(
		(url) => url.searchParams.get("github") === "Example/core",
	);
	await page.getByRole("button", { name: "Close modal" }).click();
	await page.goto("/missing-page");
	await expect(
		page.getByRole("heading", { name: "404", exact: true }),
	).toBeVisible();
	await page.getByRole("link", { name: "Apps", exact: true }).click();
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toBeVisible();
	await expect(page).toHaveURL("/");
});

test("resets to the top and renders long daily histories incrementally after reloading What's New", async ({
	page,
}) => {
	const packages = Array.from(
		{ length: ITEMS_PER_PAGE * 2 + 1 },
		(_, index) => `com.example.update${index}`,
	);
	const patches = Array.from(
		{ length: 6 },
		(_, index) => `Updated playback setting number ${index}`,
	);
	const change = {
		repoUrl: catalog.bundles[0].repoUrl,
		apps: Object.fromEntries(
			packages.map((packageName) => [packageName, { patches }]),
		),
	};
	let historyRequests = 0;
	await page.route("**/catalog.json", (route) =>
		route.fulfill({
			json: {
				...catalog,
				store: {
					...catalog.store,
					...Object.fromEntries(
						packages.map((packageName, index) => [
							packageName,
							{ ...catalog.store[ALPHA_PACKAGE], name: `Updated app ${index}` },
						]),
					),
				},
				bundles: catalog.bundles.map((bundle) =>
					bundle.id === CORE_ID
						? {
								...bundle,
								appPatchCounts: {
									...bundle.appPatchCounts,
									...Object.fromEntries(
										packages.map((packageName) => [packageName, 1]),
									),
								},
							}
						: bundle,
				),
			},
		}),
	);
	await page.route("**/whats-new.json", (route) => {
		historyRequests++;
		return route.fulfill({
			json: [
				{
					date: "2026-01-15",
					bundles: Object.fromEntries([
						...Array.from({ length: ITEMS_PER_PAGE }, (_, index) => [
							`github:removed-${index}`,
							change,
						]),
						[
							catalog.bundles[1].id,
							{ repoUrl: catalog.bundles[1].repoUrl, isNew: true },
						],
						[CORE_ID, change],
					]),
				},
				{
					date: "2026-01-14",
					bundles: {
						[CORE_ID]: { ...change, apps: { [ALPHA_PACKAGE]: { patches } } },
					},
				},
			],
		});
	});
	await page.goto("/whats-new");
	const bundleLinks = page.getByTitle("Open bundle details");
	const scrollTop = page.getByRole("button", { name: "Scroll to top" });
	await expect(scrollTop).toBeDisabled();
	const appCards = page.locator("main button[aria-label]");
	await expect(appCards).toHaveCount(ITEMS_PER_PAGE);
	await expect(bundleLinks).toHaveCount(2);
	await appCards.last().scrollIntoViewIfNeeded();
	await expect(appCards).toHaveCount(ITEMS_PER_PAGE * 2);
	await expect(bundleLinks).toHaveCount(2);
	await appCards.nth(ITEMS_PER_PAGE).evaluate((card) => {
		card.scrollIntoView({ block: "start", behavior: "instant" });
	});
	expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
	await expect(scrollTop).toBeEnabled();
	await page.reload();
	await expect(appCards).toHaveCount(ITEMS_PER_PAGE);
	await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
	await appCards.last().scrollIntoViewIfNeeded();
	await expect(appCards).toHaveCount(ITEMS_PER_PAGE * 2);
	await expect(bundleLinks).toHaveCount(2);
	await appCards.last().scrollIntoViewIfNeeded();
	await expect(appCards).toHaveCount(packages.length + 1);
	await expect(bundleLinks).toHaveCount(3);
	await expect(page.getByText("2026-01-15", { exact: true })).toHaveCount(1);
	await expect(page.getByText("2026-01-14", { exact: true })).toHaveCount(1);
	await page.getByRole("link", { name: "Apps", exact: true }).click();
	await expect(page).toHaveURL("/");
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toBeVisible();
	await page.getByRole("link", { name: "What's New", exact: true }).click();
	await expect(appCards).toHaveCount(ITEMS_PER_PAGE);
	expect(historyRequests).toBe(2);
});

test("paginates popup groups and patches while searching all data", async ({
	page,
}) => {
	const itemCount = POPUP_ITEMS_PER_PAGE * 3;
	const lastItemSuffix = (itemCount - 1).toString().padStart(2, "0");
	const lastPatchName = `Paged patch ${lastItemSuffix}`;
	const lastExclusivePatch = `Exclusive patch ${itemCount - 1}`;
	const packages = Array.from(
		{ length: itemCount },
		(_, index) => `com.example.paged${index.toString().padStart(2, "0")}`,
	);
	const input = structuredClone(data);
	const core = input.bundles[CORE_ID];
	const appFirstSeen = Object.fromEntries(
		packages.map((packageName) => [packageName, core.firstSeen]),
	);
	input.apps = Object.fromEntries(
		packages.map((packageName, index) => [
			packageName,
			{
				...data.apps[ALPHA_PACKAGE],
				name: `Paged app ${index.toString().padStart(2, "0")}`,
			},
		]),
	);
	input.repos = { [CORE_ID]: data.repos[CORE_ID] };
	input.bundles = {
		[CORE_ID]: {
			...core,
			appFirstSeen,
			appUpdates: appFirstSeen,
			patches: Array.from({ length: itemCount }, (_, index) => ({
				name: `Paged patch ${index.toString().padStart(2, "0")}`,
				description:
					"Patch details for testing incremental rendering and searching across the complete bundle. ".repeat(
						4,
					),
				default: true,
				compatiblePackagesKey: 0,
			})),
			compatibilities: [packages.map((packageName) => ({ packageName }))],
		},
	};
	for (let index = 1; index < itemCount; index++) {
		const id = `github:${index + 1}`;
		input.repos[id] = {
			...data.repos[CORE_ID],
			repo: `Example/paged-${index}`,
			branches: {
				main: {
					name: `Paged bundle ${index}`,
					version: "1.0.0",
					updatedAt: core.firstSeen,
				},
			},
		};
		input.bundles[id] = {
			...input.bundles[CORE_ID],
			hotRank: index,
			patches: [
				{
					...input.bundles[CORE_ID].patches[0],
					name: `Exclusive patch ${index}`,
				},
			],
			compatibilities: [[{ packageName: packages[0] }]],
			appFirstSeen: { [packages[0]]: core.firstSeen },
		};
	}
	const generated = createCatalogArtifacts(input);
	await page.route("**/catalog.json", (route) =>
		route.fulfill({ json: generated.catalog }),
	);
	const { promise: detailsGate, resolve: releaseDetails } =
		Promise.withResolvers<void>();
	const requestedPatchFiles = new Set<string>();
	await page.route("**/patches/*.json", async (route) => {
		const filename =
			new URL(route.request().url()).pathname.split("/").at(-1) ?? "";
		requestedPatchFiles.add(filename);
		await detailsGate;
		await route.fulfill({
			contentType: "application/json",
			body: generated.details.get(filename),
		});
	});
	await page.goto(`/?github=${data.repos[CORE_ID].repo}`);
	let dialog = page.getByRole("dialog");
	let groups = dialog.locator("button[aria-expanded]");
	await expect(dialog.getByRole("status")).toBeVisible();
	const loadedAppCount = await loadMoreItems(groups, itemCount);
	releaseDetails();
	await expect(dialog.getByRole("status")).toBeHidden();
	await expect(groups).toHaveCount(loadedAppCount);
	await dialog.getByRole("textbox").fill(`Paged app ${lastItemSuffix}`);
	await expect(groups).toHaveCount(1);
	let patches = dialog.getByText(/^Paged patch \d+$/);
	await loadMoreItems(patches, itemCount);
	await dialog.getByRole("textbox").fill(lastPatchName);
	await expect(
		dialog.getByText(lastPatchName, { exact: true }).first(),
	).toBeVisible();
	await expect(
		dialog.getByText(`${itemCount} apps`, { exact: true }),
	).toBeVisible();
	await dialog.getByRole("button", { name: "Close modal" }).click();
	requestedPatchFiles.clear();
	await page.goto(`/?app=${packages[0]}&patch=...`);
	dialog = page.getByRole("dialog");
	groups = dialog.locator("button[aria-expanded]");
	await expect(
		dialog.getByText(`${itemCount} bundles`, { exact: true }),
	).toBeVisible();
	await expect(dialog.getByRole("textbox")).toHaveValue("...");
	await expect(groups.first()).toHaveAttribute("aria-expanded", "false");
	expect(requestedPatchFiles.size).toBeLessThan(itemCount);
	const loadedGroupCount = await loadMoreItems(groups, itemCount);
	await dialog
		.getByRole("button", { name: "Core", exact: true })
		.click({ position: GROUP_TOGGLE_POSITION });
	patches = dialog.getByText(/^Paged patch \d+$/);
	const loadedPatchCount = await loadMoreItems(patches, itemCount);
	await dialog
		.getByRole("button", { name: "Paged bundle 1", exact: true })
		.click({ position: GROUP_TOGGLE_POSITION });
	await expect(groups).toHaveCount(loadedGroupCount);
	await expect(patches).toHaveCount(loadedPatchCount);
	await dialog.getByRole("textbox").fill(lastExclusivePatch);
	await expect(
		dialog.getByText(lastExclusivePatch, { exact: true }),
	).toBeVisible();
	await expect(groups).toHaveCount(1);
	await dialog.getByRole("textbox").fill("Exclusive patch");
	await loadMoreItems(groups, itemCount - 1);
	await expect(
		dialog.getByText(`${itemCount} bundles`, { exact: true }),
	).toBeVisible();
});

test("preserves filters and search through popup close and Back/Forward", async ({
	page,
}) => {
	const background = "/?sort=updated&category=video-players-editors";
	await page.goto(background);
	const search = page.locator("#search-input");
	await search.fill("alpha");
	const trigger = page.getByRole("button", {
		name: "Alpha Player",
		exact: true,
	});
	await trigger.click();
	await expect(
		page.getByRole("dialog", { name: "Alpha Player" }),
	).toBeVisible();
	await expect(page).toHaveURL(
		(url) => url.searchParams.get("app") === ALPHA_PACKAGE,
	);
	await page.keyboard.press("Escape");
	await expect(page.getByRole("dialog")).toBeHidden();
	await expect(trigger).toBeFocused();
	await expect(page).toHaveURL(background);
	await expect(search).toHaveValue("alpha");
	await page.goBack();
	await expect(
		page.getByRole("dialog", { name: "Alpha Player" }),
	).toBeVisible();
	await page.goForward();
	await expect(page.getByRole("dialog")).toBeHidden();
	await page.getByRole("link", { name: "Bundles", exact: true }).click();
	await expect(page).toHaveURL("/bundles");
});

test("loads popup icons without CORS or Referer and falls back when icons fail", async ({
	page,
}) => {
	const okIconUrl = "https://icons.example/core.svg";
	const brokenIconUrl = "https://icons.example/alpha.svg";
	let corsOrRefererLoads = 0;
	await page.route("**/catalog.json", (route) =>
		route.fulfill({
			json: {
				...catalog,
				bundles: catalog.bundles.map((bundle) =>
					bundle.id === CORE_ID
						? { ...bundle, avatarUrl: okIconUrl, accentColor: "#dc3c28" }
						: bundle,
				),
				store: {
					...catalog.store,
					[ALPHA_PACKAGE]: {
						...catalog.store[ALPHA_PACKAGE],
						iconUrl: brokenIconUrl,
						accentColor: "#dc3c28",
					},
				},
			},
		}),
	);
	await page.route("https://icons.example/*", (route) => {
		const headers = route.request().headers();
		if (headers.origin || headers.referer) {
			corsOrRefererLoads++;
			return route.fulfill({ status: 403 });
		}
		if (route.request().url() === brokenIconUrl)
			return route.fulfill({ status: 429 });
		return route.fulfill({
			contentType: "image/svg+xml",
			body: '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="rgb(220,60,40)"/></svg>',
		});
	});
	await page.goto("/");
	await page.getByRole("button", { name: "Alpha Player", exact: true }).click();
	const appDialog = page.getByRole("dialog", { name: "Alpha Player" });
	await expect(appDialog).toBeVisible();
	await expect(appDialog.locator(`img[src="${brokenIconUrl}"]`)).toHaveCount(0);
	await appDialog.getByRole("button", { name: "Close modal" }).click();
	await page.goto("/bundles");
	await page.getByRole("button", { name: "Core", exact: true }).click();
	const bundleDialog = page.getByRole("dialog", { name: "Core" });
	await expect(bundleDialog).toBeVisible();
	await expect
		.poll(() =>
			bundleDialog
				.locator(`img[src="${okIconUrl}"]`)
				.evaluate((image: HTMLImageElement) => image.naturalWidth),
		)
		.toBeGreaterThan(0);
	await bundleDialog.getByRole("button", { name: "Close modal" }).click();
	expect(corsOrRefererLoads).toBe(0);
});

test("opens deep links independently of the background tab", async ({
	page,
}) => {
	const codebergBundle = {
		...catalog.bundles[1],
		id: "codeberg:1",
		source: "codeberg" as const,
		repo: "Example/codeberg",
		name: "Codeberg patches",
		repoUrl: "https://codeberg.org/Example/codeberg",
		deepLink: "https://morphe.software/add-source?codeberg=Example/codeberg",
		releasesUrl: "https://codeberg.org/Example/codeberg/releases",
	};
	await page.route("**/catalog.json", (route) =>
		route.fulfill({
			json: { ...catalog, bundles: [...catalog.bundles, codebergBundle] },
		}),
	);
	for (const [href, title, background] of [
		["/?github=Example/core", "Core", "/"],
		[
			"/apps?gitlab=group/community&sort=updated",
			"Community",
			"/?sort=updated",
		],
		["/bundles?codeberg=Example/codeberg", "Codeberg patches", "/bundles"],
		[
			`/whats-new?app=${ALPHA_PACKAGE}&patch=audio`,
			"Alpha Player",
			"/whats-new",
		],
	]) {
		await page.goto(href);
		const dialog = page.getByRole("dialog", { name: title, exact: true });
		await expect(dialog).toBeVisible();
		if (href.startsWith("/apps")) {
			await expect(page).toHaveURL("/?gitlab=group/community&sort=updated");
		}
		if (href.includes("patch="))
			await expect(
				dialog.getByText("Playback options", { exact: true }),
			).toBeVisible();
		await dialog.getByRole("button", { name: "Close modal" }).click();
		await expect(page).toHaveURL(background);
	}
});

test("previews Test Bundle branches and fetches fresh data when checked again", async ({
	page,
}) => {
	await page.goto("/bundles?sort=stars");
	await page.getByRole("button", { name: "Test bundle", exact: true }).click();
	await expect(page).toHaveURL("/bundles?sort=stars&test-bundle");
	const input = page.getByRole("dialog").getByRole("textbox");
	await input.fill("https://example.com/owner/repo");
	await page.getByRole("button", { name: "OK", exact: true }).click();
	await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
	await input.fill("https://github.com/example/preview");
	await page.getByRole("button", { name: "OK", exact: true }).click();
	await expect(
		page.getByRole("dialog").getByText("Unlock premium", { exact: true }),
	).toBeVisible();
	await page.getByRole("button", { name: "dev", exact: true }).click();
	await expect(
		page.getByRole("dialog").getByText("New controls", { exact: true }),
	).toBeVisible();
	await page.getByRole("button", { name: "Close modal" }).click();
	await expect(page).toHaveURL("/bundles?sort=stars");
	await page.route(
		"https://raw.githubusercontent.com/example/preview/main/patches-list.json",
		(route) =>
			route.fulfill({
				json: {
					patches: [
						{
							name: "Refreshed preview",
							compatiblePackages: { [ALPHA_PACKAGE]: [] },
						},
					],
				},
			}),
	);
	await page.getByRole("button", { name: "Test bundle", exact: true }).click();
	await input.fill("https://github.com/example/preview");
	await page.getByRole("button", { name: "OK", exact: true }).click();
	await expect(
		page.getByRole("dialog").getByText("Refreshed preview", { exact: true }),
	).toBeVisible();
});

test("keeps the catalog and modal accessible without horizontal overflow", async ({
	page,
}) => {
	await page.emulateMedia({ reducedMotion: "reduce" });
	await page.goto("/");
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toBeVisible();
	expect(
		(
			await new AxeBuilder({ page })
				.withTags(["wcag2a", "wcag2aa", "wcag21aa"])
				.analyze()
		).violations,
	).toEqual([]);
	await page.emulateMedia({ reducedMotion: "no-preference" });
	await page.setViewportSize(NARROW_VIEWPORT);
	expect(
		await page
			.locator("html")
			.evaluate((element) => element.scrollWidth <= element.clientWidth),
	).toBe(true);
	await page.emulateMedia({ reducedMotion: "reduce" });
	await page.goto(`/?github=${source.bundles[0].repo}`);
	const dialog = page.getByRole("dialog", { name: "Core" });
	await expect(dialog).toBeVisible();
	expect(
		(
			await new AxeBuilder({ page })
				.withTags(["wcag2a", "wcag2aa", "wcag21aa"])
				.analyze()
		).violations,
	).toEqual([]);
	expect(
		await page
			.locator("html")
			.evaluate((element) => element.scrollWidth <= element.clientWidth),
	).toBe(true);
	expect(
		await dialog.evaluate(
			(element) => element.scrollWidth <= element.clientWidth,
		),
	).toBe(true);
	await page.keyboard.press("Escape");
	await expect(dialog).toBeHidden();
});

test("shows popup metadata immediately and loads bundle details independently", async ({
	page,
}) => {
	const requested: string[] = [];
	page.on("request", (request) =>
		requested.push(new URL(request.url()).pathname),
	);
	const coreUrl = catalog.bundles[0].patchesUrl;
	let releaseCore = () => {};
	const gate = new Promise<void>((resolve) => {
		releaseCore = resolve;
	});
	await page.route(`**${coreUrl}`, async (route) => {
		await gate;
		await route.fulfill({
			contentType: "application/json",
			body: artifacts.details.get(coreUrl.split("/").at(-1) ?? ""),
		});
	});
	await page.goto("/");
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toBeVisible();
	expect(
		requested.some(
			(url) => url.startsWith("/patches/") || url === "/bundles.json",
		),
	).toBe(false);
	expect(requested.filter((url) => url === "/catalog.json")).toHaveLength(1);
	await page.getByRole("button", { name: "Alpha Player", exact: true }).click();
	const dialog = page.getByRole("dialog", {
		name: "Alpha Player",
		exact: true,
	});
	await expect(dialog).toBeVisible();
	await dialog.getByRole("button", { name: "Core", exact: true }).click();
	await expect(dialog.getByRole("status")).toBeVisible();
	await dialog
		.getByRole("button", { name: "Community", exact: true })
		.click({ position: GROUP_TOGGLE_POSITION });
	await expect(
		dialog.getByText("Theme controls", { exact: true }),
	).toBeVisible();
	await dialog.getByRole("textbox").fill("audio language");
	await expect(dialog.getByRole("status")).toBeVisible();
	await expect(
		dialog.getByRole("button", { name: "Core", exact: true }),
	).toHaveCount(0);
	await expect(
		dialog.getByRole("button", { name: "Community", exact: true }),
	).toHaveCount(0);
	releaseCore();
	await expect(
		dialog.getByText("Playback options", { exact: true }),
	).toBeVisible();
	await expect(dialog.getByRole("status")).toHaveCount(0);
	await expect(
		dialog.getByRole("button", { name: "Community", exact: true }),
	).toHaveCount(0);
	expect(requested.filter((url) => url.startsWith("/patches/"))).toHaveLength(
		2,
	);
});

test("opens a linked patch with the filter applied once details are ready", async ({
	page,
}) => {
	const coreUrl = catalog.bundles[0].patchesUrl;
	const { promise: gate, resolve: releaseCore } = Promise.withResolvers<void>();
	await page.route(`**${coreUrl}`, async (route) => {
		await gate;
		await route.fulfill({
			contentType: "application/json",
			body: artifacts.details.get(coreUrl.split("/").at(-1) ?? ""),
		});
	});
	await page.goto("/whats-new");
	await page
		.getByRole("button", { name: "Playback options", exact: true })
		.click();
	const dialog = page.getByRole("dialog", {
		name: "Alpha Player",
		exact: true,
	});
	await expect(dialog.getByRole("status")).toBeVisible();
	await expect(dialog.getByRole("textbox")).toHaveValue("Playback options");
	await expect(dialog.locator("button[aria-expanded]")).toHaveCount(0);
	const height = await dialog.evaluate((element) => element.clientHeight);
	releaseCore();
	await expect(
		dialog.getByText("Playback options", { exact: true }),
	).toBeVisible();
	await expect(
		dialog.getByRole("button", { name: "Community", exact: true }),
	).toHaveCount(0);
	expect(await dialog.evaluate((element) => element.clientHeight)).toBe(height);
	const search = dialog.getByRole("textbox");
	await dialog.getByRole("button", { name: "Clear search" }).click();
	await expect(search).toHaveValue("");
	await search.pressSequentially("seen");
	await expect(search).toHaveValue("seen");
	await expect(page).toHaveURL(/patch=seen$/);
});

test("reuses detail queries across modal reopen", async ({ page }) => {
	const requested: string[] = [];
	page.on("request", (request) => {
		if (new URL(request.url()).pathname.startsWith("/patches/"))
			requested.push(request.url());
	});
	await page.goto(`/?github=${source.bundles[0].repo}`);
	const dialog = page.getByRole("dialog", {
		name: "Core",
		exact: true,
	});
	await dialog.getByRole("textbox").fill("audio language");
	await expect(
		dialog.getByText("Playback options", { exact: true }),
	).toBeVisible();
	await dialog.getByRole("button", { name: "Close modal" }).click();
	await expect(dialog).toBeHidden();
	await page.getByRole("link", { name: "Bundles", exact: true }).click();
	await page.getByRole("button", { name: "Core", exact: true }).click();
	await dialog.getByRole("textbox").fill("audio language");
	await expect(
		dialog.getByText("Playback options", { exact: true }),
	).toBeVisible();
	expect(requested).toHaveLength(1);
});

test("refreshes a stale catalog once when its hashed detail file is gone", async ({
	page,
}) => {
	const changed = structuredClone(data);
	changed.bundles[CORE_ID].patches[0].description =
		"Recovered details after a new deployment";
	const updated = createCatalogArtifacts(changed);
	let catalogRequests = 0;
	let oldRequests = 0;
	await page.route("**/catalog.json", (route) =>
		route.fulfill({
			json: ++catalogRequests === 1 ? catalog : updated.catalog,
		}),
	);
	await page.route(`**${catalog.bundles[0].patchesUrl}`, (route) => {
		oldRequests += 1;
		return route.fulfill({ status: 404 });
	});
	await page.route(`**${updated.catalog.bundles[0].patchesUrl}`, (route) =>
		route.fulfill({
			contentType: "application/json",
			body: updated.details.get(
				updated.catalog.bundles[0].patchesUrl.split("/").at(-1) ?? "",
			),
		}),
	);
	await page.goto(`/?github=${source.bundles[0].repo}`);
	const dialog = page.getByRole("dialog", {
		name: "Core",
		exact: true,
	});
	await dialog.getByRole("textbox").fill("Recovered details");
	await expect(
		dialog.getByText("Recovered details after a new deployment", {
			exact: true,
		}),
	).toHaveCount(2);
	await expect(
		dialog
			.getByText("Recovered details after a new deployment", { exact: true })
			.first(),
	).toBeVisible();
	expect(catalogRequests).toBe(2);
	expect(oldRequests).toBe(1);
});

test("isolates an invalid detail file and retries it without refetching the catalog", async ({
	page,
}) => {
	let catalogRequests = 0;
	await page.route("**/catalog.json", (route) => {
		catalogRequests += 1;
		return route.fulfill({ json: catalog });
	});
	const communityUrl = catalog.bundles[1].patchesUrl;
	await page.route(`**${communityUrl}`, (route) =>
		route.fulfill({ json: { patches: [{ name: 42 }] } }),
	);
	await page.goto(`/?app=${ALPHA_PACKAGE}&patch=audio`);
	const dialog = page.getByRole("dialog", {
		name: "Alpha Player",
		exact: true,
	});
	await expect(
		dialog.getByText("Playback options", { exact: true }),
	).toBeVisible();
	await expect(dialog.getByRole("alert")).toBeVisible();
	await expect(dialog.getByRole("status")).toBeVisible();
	await page.route(`**${communityUrl}`, (route) =>
		route.fulfill({
			contentType: "application/json",
			body: artifacts.details.get(communityUrl.split("/").at(-1) ?? ""),
		}),
	);
	await dialog.getByRole("button", { name: "Retry", exact: true }).click();
	await expect(dialog.getByRole("alert")).toBeHidden();
	await dialog.getByRole("textbox").fill("Theme controls");
	await expect(
		dialog.getByText("Theme controls", { exact: true }),
	).toBeVisible();
	expect(catalogRequests).toBe(1);
});

test("reports a removed bundle after a 404 without repeatedly refreshing the catalog", async ({
	page,
}) => {
	let catalogRequests = 0;
	await page.route("**/catalog.json", (route) =>
		route.fulfill({
			json:
				++catalogRequests === 1
					? catalog
					: { ...catalog, bundles: catalog.bundles.slice(1) },
		}),
	);
	await page.route(`**${catalog.bundles[0].patchesUrl}`, (route) =>
		route.fulfill({ status: 404 }),
	);
	await page.goto(`/?github=${source.bundles[0].repo}`);
	const dialog = page.getByRole("dialog");
	await expect.poll(() => catalogRequests).toBe(2);
	await expect(dialog.getByRole("status")).toBeVisible();
	await expect(dialog.getByRole("textbox")).toHaveCount(0);
	expect(catalogRequests).toBe(2);
	await dialog.getByRole("button", { name: "Close modal" }).click();
	await expect(dialog).toBeHidden();
	await expect(
		page.getByRole("button", { name: "Alpha Player", exact: true }),
	).toBeVisible();
});

test("opens a self-hosted bundle by ID and copies its manifest URL", async ({
	page,
	context,
}) => {
	const input = structuredClone(data);
	const id = "gitea:123";
	input.repos[id] = { ...input.repos[CORE_ID], repo: "owner/patches" };
	input.bundles[id] = input.bundles[CORE_ID];
	delete input.repos[CORE_ID];
	delete input.bundles[CORE_ID];
	const generated = createCatalogArtifacts(input);
	const bundle = generated.publicCatalog.bundles.find((item) => item.id === id);
	if (!bundle) throw new Error("Missing test bundle");
	await page.route("**/catalog.json", (route) =>
		route.fulfill({ json: generated.catalog }),
	);
	await page.route("**/patches/gitea-*.json", (route) =>
		route.fulfill({
			contentType: "application/json",
			body: generated.details.get(
				new URL(route.request().url()).pathname.split("/").at(-1) ?? "",
			),
		}),
	);
	await context.grantPermissions(["clipboard-read", "clipboard-write"]);
	await page.goto(`/bundles?bundle=${bundle.id}`);
	const dialog = page.getByRole("dialog", { name: bundle.name });
	await expect(dialog).toBeVisible();
	await expect(dialog.getByTitle("Repository")).toHaveAttribute(
		"href",
		bundle.repoUrl,
	);
	await expect(dialog.getByRole("link", { name: "Add to Morphe" })).toHaveCount(
		0,
	);
	await dialog
		.getByRole("button", { name: "Copy JSON URL", exact: true })
		.filter({ visible: true })
		.click();
	await expect
		.poll(() => page.evaluate(() => navigator.clipboard.readText()))
		.toBe(bundle.deepLink);
	await dialog.getByRole("button", { name: "Close modal" }).click();
	await expect(page).toHaveURL("/bundles");
	await page.getByRole("button", { name: bundle.name, exact: true }).click();
	await expect(page).toHaveURL(
		(url) => url.searchParams.get("bundle") === bundle.id,
	);
});
