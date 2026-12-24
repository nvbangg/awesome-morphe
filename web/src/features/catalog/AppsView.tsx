import { AppGrid } from "./AppGrid";
import { useCatalogContext } from "./CatalogShell";
import { useModalParams } from "./params";

export function AppsView() {
	const { data, search, sort, category } = useCatalogContext();
	const { openApp } = useModalParams();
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
