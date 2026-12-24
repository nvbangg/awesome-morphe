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
	const { visibleCount, hasMore, loadMoreRef } = useInfiniteScroll(
		items.length,
		resetKey,
		chunkSize,
	);
	return (
		<>
			{items.slice(0, visibleCount).map(children)}
			{hasMore && <div ref={loadMoreRef} className="h-px w-full shrink-0" />}
		</>
	);
}
