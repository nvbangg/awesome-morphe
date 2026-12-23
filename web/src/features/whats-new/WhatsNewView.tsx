"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import {
	useCatalogContext,
	useModalActions,
} from "@/features/catalog/CatalogShell";
import { historyQuery } from "./api";
import { getWhatsNewEntries } from "./model";
import { WhatsNewHeader } from "./WhatsNewHeader";
import { WhatsNewList } from "./WhatsNewList";

export function WhatsNewView() {
	const { data: catalog, whatsNewPreview } = useCatalogContext();
	const { data: history, error } = useQuery(historyQuery);
	const entries = useMemo(
		() => (history ? getWhatsNewEntries(history, catalog) : whatsNewPreview),
		[history, catalog, whatsNewPreview],
	);
	const { openApp, openBundle, openPatch } = useModalActions();
	if (error)
		return (
			<p role="alert" className="py-12 text-center text-warning">
				Failed to load What's New. Please try again.
			</p>
		);
	return (
		<div className="my-3" aria-busy={!history}>
			<WhatsNewHeader />
			<WhatsNewList
				entries={entries}
				onAppClick={history ? openApp : undefined}
				onBundleClick={
					history
						? (bundleId) => {
								const bundle = Object.hasOwn(catalog.bundleMap, bundleId)
									? catalog.bundleMap[bundleId]
									: undefined;
								if (bundle) openBundle(bundle);
							}
						: undefined
				}
				onPatchClick={history ? openPatch : undefined}
			/>
		</div>
	);
}
