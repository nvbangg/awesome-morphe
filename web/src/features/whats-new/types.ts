import type { Bundle } from "@/features/catalog/types";

export interface WhatsNewAppChange {
	patches: string[];
	isNew?: boolean;
}

export interface WhatsNewHistoryItem {
	date: string;
	bundles: Record<
		string,
		{
			repoUrl: string;
			apps?: Record<string, WhatsNewAppChange>;
			isNew?: boolean;
		}
	>;
}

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
