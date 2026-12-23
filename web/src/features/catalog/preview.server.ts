import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { ITEMS_PER_PAGE } from "@/constants";
import {
	getWhatsNewEntries,
	takeWhatsNewApps,
} from "@/features/whats-new/model";
import type { WhatsNewHistoryItem } from "@/features/whats-new/schema";
import { buildCatalog } from "./model";
import type { CatalogArtifact } from "./schema";
import type { CatalogPreviewData } from "./types";

export async function getCatalogPreview(): Promise<CatalogPreviewData> {
	const source = JSON.parse(
		await readFile(join(process.cwd(), "public/catalog.json"), "utf8"),
	) as CatalogArtifact;
	const data = buildCatalog(source);
	const history = JSON.parse(
		await readFile(join(process.cwd(), "public/whats-new.json"), "utf8"),
	) as WhatsNewHistoryItem[];
	return {
		generatedAt: Date.now(),
		whatsNew: takeWhatsNewApps(
			getWhatsNewEntries(history, data),
			ITEMS_PER_PAGE,
		),
		appItems: data.appItems.slice(0, ITEMS_PER_PAGE),
		bundles: data.bundles.slice(0, ITEMS_PER_PAGE).map((bundle) => {
			const {
				appPatchCounts: _appPatchCounts,
				searchableText: _searchableText,
				...card
			} = bundle;
			return card;
		}),
		stats: {
			appsCount: data.stats.appsCount,
			bundlesCount: data.stats.bundlesCount,
		},
	};
}
