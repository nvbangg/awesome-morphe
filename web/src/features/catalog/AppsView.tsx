import { useDeferredValue, useMemo } from "react";
import { CardGrid, EmptyState } from "@/components/common/CardGrid";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { AppCard } from "./AppCard";
import { useCatalogContext } from "./CatalogShell";
import { useModalParams } from "./params";
import { getAppItems } from "./search";

export function AppsView() {
	const { data, search, sort, category } = useCatalogContext();
	const { openApp } = useModalParams();
	const deferredSearch = useDeferredValue(search);
	const apps = useMemo(
		() => getAppItems(data.appItems, deferredSearch, sort, category),
		[data, deferredSearch, sort, category],
	);
	const { visibleCount, loadMoreRef, hasMore } = useInfiniteScroll(
		apps.length,
		apps,
	);

	if (!apps.length) return <EmptyState message="No apps match your search" />;

	return (
		<CardGrid hasMore={hasMore} loadMoreRef={loadMoreRef}>
			{apps.slice(0, visibleCount).map((app) => (
				<AppCard key={app.packageName} appItem={app} onClick={openApp} />
			))}
		</CardGrid>
	);
}
