import { getAppMeta } from "@/features/catalog/helpers";
import type { ActiveData, Bundle } from "@/features/catalog/types";
import type { WhatsNewAppChange, WhatsNewHistoryItem } from "./schema";

export type WhatsNewBundle = Pick<
	Bundle,
	"id" | "name" | "avatarUrl" | "source" | "repo" | "repoUrl"
>;

export interface WhatsNewAppEntry {
	packageName: string;
	appData: WhatsNewAppChange;
	appName: string;
	icon: string | null;
}

export interface WhatsNewEntry {
	date: string;
	bundle: WhatsNewBundle;
	isBundleNew: boolean;
	app: WhatsNewAppEntry | null;
}

export function takeWhatsNewApps(entries: WhatsNewEntry[], appCount: number) {
	let count = 0;
	const end = entries.findIndex((entry) => entry.app && ++count > appCount);
	return end === -1 ? entries : entries.slice(0, end);
}

export function getWhatsNewEntries(
	history: WhatsNewHistoryItem[],
	activeData: ActiveData,
): WhatsNewEntry[] {
	return history.flatMap(({ date, bundles }) =>
		Object.entries(bundles).flatMap(
			([bundleId, bundleData]): WhatsNewEntry[] => {
				const bundle = Object.hasOwn(activeData.bundleMap, bundleId)
					? activeData.bundleMap[bundleId]
					: undefined;
				if (!bundle) return [];
				const { id, name, avatarUrl, source, repo, repoUrl } = bundle;
				const entry = {
					date,
					bundle: { id, name, avatarUrl, source, repo, repoUrl },
					isBundleNew: !!bundleData.isNew,
				};
				const apps = Object.entries(bundleData.apps ?? {}).filter(
					([packageName]) => Object.hasOwn(bundle.appPatchCounts, packageName),
				);
				if (!apps.length)
					return bundleData.isNew ? [{ ...entry, app: null }] : [];
				return apps.map(([packageName, appData]) => {
					const meta = getAppMeta(packageName, activeData.namesMap);
					return {
						...entry,
						app: {
							packageName,
							appData,
							appName: meta.appName,
							icon: meta.appIcon || null,
						},
					};
				});
			},
		),
	);
}
