import { useDeferredValue, useMemo } from "react";
import { CardGrid, EmptyState } from "@/components/common/CardGrid";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { BundleCard } from "./BundleCard";
import { useCatalogContext } from "./CatalogShell";
import { useModalParams } from "./params";
import { getBundleItems } from "./search";

export function BundlesView() {
	const { data, search, sort, category } = useCatalogContext();
	const { openBundle, setTestBundle } = useModalParams();
	const deferredSearch = useDeferredValue(search);
	const bundles = useMemo(
		() => getBundleItems(data.bundles, deferredSearch, sort, category),
		[data, deferredSearch, sort, category],
	);
	const { visibleCount, loadMoreRef, hasMore } = useInfiniteScroll(
		bundles.length,
		bundles,
	);

	return (
		<>
			<div className="text-sm sm:text-base text-foreground-muted mb-4 px-1 text-right">
				Bundle not found?{" "}
				<button
					type="button"
					onClick={() => setTestBundle()}
					className="font-semibold text-primary hover:underline hover:opacity-80 transition-opacity cursor-pointer"
				>
					Test bundle
				</button>
				{" | "}
				<a
					href="https://github.com/nvbangg/awesome-morphe/issues/new?template=add-bundle.yml"
					target="_blank"
					className="font-semibold text-primary hover:underline hover:opacity-80 transition-opacity"
					rel="noopener"
				>
					Submit bundle
				</a>
			</div>
			{bundles.length ? (
				<CardGrid hasMore={hasMore} loadMoreRef={loadMoreRef}>
					{bundles.slice(0, visibleCount).map((bundle) => (
						<BundleCard
							key={bundle.id}
							bundleItem={bundle}
							onClick={openBundle}
						/>
					))}
				</CardGrid>
			) : (
				<EmptyState message="No bundles match your search" />
			)}
		</>
	);
}
