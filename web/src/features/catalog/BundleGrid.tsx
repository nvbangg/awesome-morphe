import { useDeferredValue, useMemo } from "react";
import { CardGrid, EmptyState } from "@/components/common/CardGrid";
import { getBundleItems } from "@/features/catalog/search";
import type { ActiveData, Bundle } from "@/features/catalog/types";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { BundleCard } from "./BundleCard";

interface BundleGridProps {
	activeData: ActiveData;
	sortOrder: string;
	selectedCategory?: string;
	globalSearch: string;
	onBundleClick: (bundle: Bundle) => void;
}

export function BundleGrid({
	activeData,
	sortOrder,
	selectedCategory = "all",
	globalSearch,
	onBundleClick,
}: BundleGridProps) {
	const deferredSearch = useDeferredValue(globalSearch);

	const processedBundles = useMemo(
		() =>
			getBundleItems(
				activeData.bundles,
				deferredSearch,
				sortOrder,
				selectedCategory,
			),
		[activeData, sortOrder, selectedCategory, deferredSearch],
	);

	const { visibleCount, loadMoreRef, hasMore } = useInfiniteScroll(
		processedBundles.length,
		processedBundles,
	);

	if (processedBundles.length === 0) {
		return <EmptyState message="No bundles match your search" />;
	}

	return (
		<CardGrid hasMore={hasMore} loadMoreRef={loadMoreRef}>
			{processedBundles.slice(0, visibleCount).map((bundleItem) => (
				<BundleCard
					key={bundleItem.id}
					bundleItem={bundleItem}
					onClick={onBundleClick}
				/>
			))}
		</CardGrid>
	);
}
