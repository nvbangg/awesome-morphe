import { useDeferredValue, useMemo } from "react";
import { CardGrid, EmptyState } from "@/components/common/CardGrid";
import { getAppItems } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { AppCard } from "./AppCard";

interface AppGridProps {
	activeData: ActiveData;
	sortOrder: string;
	selectedCategory?: string;
	globalSearch: string;
	onAppClick: (packageName: string) => void;
}

export function AppGrid({
	activeData,
	sortOrder,
	selectedCategory = "all",
	globalSearch,
	onAppClick,
}: AppGridProps) {
	const deferredSearch = useDeferredValue(globalSearch);

	const appList = useMemo(
		() =>
			getAppItems(
				activeData.appItems,
				deferredSearch,
				sortOrder,
				selectedCategory,
			),
		[activeData, sortOrder, selectedCategory, deferredSearch],
	);

	const { visibleCount, loadMoreRef, hasMore } = useInfiniteScroll(
		appList.length,
		appList,
	);

	if (appList.length === 0) {
		return <EmptyState message="No apps match your search" />;
	}

	return (
		<CardGrid hasMore={hasMore} loadMoreRef={loadMoreRef}>
			{appList.slice(0, visibleCount).map((appItem) => (
				<AppCard
					key={appItem.packageName}
					appItem={appItem}
					onClick={onAppClick}
				/>
			))}
		</CardGrid>
	);
}
