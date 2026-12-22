"use client";

import { AppGrid } from "./AppGrid";
import { useCatalogContext, useModalActions } from "./CatalogShell";

export function AppsView() {
	const { data, search, sort, category } = useCatalogContext();
	const { openApp } = useModalActions();
	return (
		<AppGrid
			activeData={data}
			sortOrder={sort}
			selectedCategory={category}
			globalSearch={search}
			onAppClick={openApp}
		/>
	);
}
