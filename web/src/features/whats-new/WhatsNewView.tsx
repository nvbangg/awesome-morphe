"use client";

import { useQuery } from "@tanstack/react-query";
import {
	useCatalogContext,
	useModalActions,
} from "@/features/catalog/CatalogShell";
import { historyQuery } from "./api";
import { WhatsNewHeader } from "./WhatsNewHeader";
import { WhatsNewList } from "./WhatsNewList";

export function WhatsNewView() {
	const { data: catalog } = useCatalogContext();
	const { data: history, isPending, error } = useQuery(historyQuery);
	const { openApp, openBundle, openPatch } = useModalActions();
	if (error)
		return (
			<p role="alert" className="py-12 text-center text-warning">
				Failed to load What's New. Please try again.
			</p>
		);
	return (
		<div className="my-3">
			<WhatsNewHeader />
			<WhatsNewList
				history={history ?? []}
				isLoading={isPending}
				activeData={catalog}
				onAppClick={openApp}
				onBundleClick={(bundleId) => {
					const bundle = Object.hasOwn(catalog.bundleMap, bundleId)
						? catalog.bundleMap[bundleId]
						: undefined;
					if (bundle) openBundle(bundle);
				}}
				onPatchClick={openPatch}
			/>
		</div>
	);
}
