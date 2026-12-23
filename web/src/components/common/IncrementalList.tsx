import type { ReactNode } from "react";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";

interface IncrementalListProps<T> {
	items: T[];
	chunkSize: number;
	resetKey?: unknown;
	children: (item: T) => ReactNode;
}

export function IncrementalList<T>({
	items,
	chunkSize,
	resetKey = items,
	children,
}: IncrementalListProps<T>) {
	const { visibleItems, hasMore, loadMoreRef } = useInfiniteScroll(
		items,
		chunkSize,
		resetKey,
	);
	return (
		<>
			{visibleItems.map(children)}
			{hasMore && <div ref={loadMoreRef} className="h-px w-full shrink-0" />}
		</>
	);
}
