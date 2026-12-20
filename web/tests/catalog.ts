import type { z } from "zod";
import {
	createCatalogArtifacts,
	type sourceSchema,
} from "../scripts/generate-catalog";

export const ALPHA_PACKAGE = "com.example.alpha";
export const BETA_PACKAGE = "com.example.beta";
export const CORE_ID = "github:1";
export const COMMUNITY_ID = "gitlab:1";
export const TEST_TIMESTAMP = Date.UTC(2026, 0, 15);

export const data: z.infer<typeof sourceSchema> = {
	repos: {
		[CORE_ID]: {
			repo: "Example/core",
			description: "Core patch bundle",
			stars: 100,
			branches: {
				main: {
					name: "Core patches",
					version: "1.0.0",
					updatedAt: TEST_TIMESTAMP,
				},
			},
		},
		[COMMUNITY_ID]: {
			repo: "group/community",
			description: "Community patch bundle",
			stars: 500,
			branches: {
				dev: {
					name: "Community patches",
					version: "2.0.0-dev",
					updatedAt: TEST_TIMESTAMP,
				},
			},
		},
	},
	bundles: {
		[CORE_ID]: {
			firstSeen: TEST_TIMESTAMP,
			hotRank: 0,
			isOfficial: true,
			appFirstSeen: {
				[ALPHA_PACKAGE]: TEST_TIMESTAMP,
				[BETA_PACKAGE]: TEST_TIMESTAMP,
			},
			appUpdates: {
				[ALPHA_PACKAGE]: TEST_TIMESTAMP,
				[BETA_PACKAGE]: TEST_TIMESTAMP,
			},
			patches: [
				{
					name: "Remove ads",
					description: "Remove advertising",
					default: true,
					compatiblePackagesKey: 0,
				},
				{
					name: "Playback options",
					description: "Configure playback",
					firstSeen: TEST_TIMESTAMP,
					default: true,
					compatiblePackagesKey: 1,
					options: [
						{
							key: "audio",
							title: "Audio language",
							description: "Select language",
						},
					],
				},
				{
					name: "Universal patch",
					description: "Applies to any package",
					default: true,
				},
			],
			compatibilities: [
				[{ packageName: ALPHA_PACKAGE }, { packageName: BETA_PACKAGE }],
				[
					{
						packageName: ALPHA_PACKAGE,
						targets: [{ version: null }, { version: "2.0" }],
					},
				],
			],
		},
		[COMMUNITY_ID]: {
			branch: "dev",
			firstSeen: TEST_TIMESTAMP,
			hotRank: 1,
			isPreRelease: true,
			appFirstSeen: { [ALPHA_PACKAGE]: TEST_TIMESTAMP },
			appUpdates: { [ALPHA_PACKAGE]: TEST_TIMESTAMP },
			patches: [
				{
					name: "Theme controls",
					description: "Custom themes",
					default: true,
					compatiblePackagesKey: 0,
				},
			],
			compatibilities: [
				[
					{
						packageName: ALPHA_PACKAGE,
						targets: [{ version: null }, { version: "2.0" }],
					},
				],
			],
		},
	},
	apps: {
		[ALPHA_PACKAGE]: {
			name: "Alpha Player",
			iconUrl: "",
			description: "Video playback",
			installs: 1000,
			category: "Video Players & Editors",
			firstSeen: TEST_TIMESTAMP,
		},
		[BETA_PACKAGE]: {
			name: "Beta Reader",
			iconUrl: "",
			description: "Đọc sách ngoại tuyến",
			installs: 5000,
			category: "Books & Reference",
			firstSeen: TEST_TIMESTAMP,
		},
		__universal__: { firstSeen: TEST_TIMESTAMP },
	},
};

export const artifacts = createCatalogArtifacts(data);
export const source = artifacts.publicCatalog;
export const catalog = artifacts.catalog;

export const previewMain = {
	patches: [
		{
			name: "Unlock premium",
			compatiblePackages: { [ALPHA_PACKAGE]: ["2.0"] },
			use: false,
		},
	],
};

export const previewDev = {
	patches: [
		...previewMain.patches,
		{
			name: "New controls",
			compatiblePackages: [
				{
					packageName: ALPHA_PACKAGE,
					targets: [{ version: "3.0", experimental: true }],
				},
			],
		},
	],
};
