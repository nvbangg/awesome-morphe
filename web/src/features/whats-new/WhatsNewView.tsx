import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { SkeletonGrid } from "@/components/common/CardGrid";
import { useCatalogContext } from "@/features/catalog/CatalogShell";
import { useModalParams } from "@/features/catalog/params";
import { historyQuery } from "./api";
import { getWhatsNewEntries } from "./model";
import { WhatsNewHeader } from "./WhatsNewHeader";
import { WhatsNewList } from "./WhatsNewList";

export function WhatsNewView() {
	const { data: catalog } = useCatalogContext();
	const { data: history, error } = useQuery(historyQuery);
	const entries = useMemo(
		() => (history ? getWhatsNewEntries(history, catalog) : null),
		[history, catalog],
	);
	const { openApp, openBundle, openPatch } = useModalParams();
	if (error)
		return (
			<p role="alert" className="py-12 text-center text-warning">
				Failed to load What's New. Please try again.
			</p>
		);
	return (
		<div className="my-3" aria-busy={!entries}>
			<WhatsNewHeader />
			{entries ? (
				<WhatsNewList
					entries={entries}
					onAppClick={openApp}
					onBundleClick={openBundle}
					onPatchClick={openPatch}
				/>
			) : (
				<SkeletonGrid />
			)}
		</div>
	);
}
