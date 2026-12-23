import { useCallback, useState } from "react";
import { ITEMS_PER_PAGE } from "@/constants";

const UI_SCROLL_ROOT_MARGIN = "400px";

export function useInfiniteScroll<T>(
	items: T[],
	chunkSize = ITEMS_PER_PAGE,
	resetKey: unknown = items,
) {
	const [visibleCount, setVisibleCount] = useState(chunkSize);

	const [previousResetKey, setPreviousResetKey] = useState(resetKey);
	if (resetKey !== previousResetKey) {
		setPreviousResetKey(resetKey);
		setVisibleCount(chunkSize);
	}

	const loadMoreRef = useCallback(
		(element: HTMLDivElement | null) => {
			if (!element || visibleCount >= items.length) return;
			let root = element.parentElement;
			while (root && !/(auto|scroll)/.test(getComputedStyle(root).overflowY)) {
				root = root.parentElement;
			}

			const observer = new IntersectionObserver(
				([entry]) => {
					if (entry.isIntersecting) {
						setVisibleCount((previous) =>
							Math.min(previous + chunkSize, items.length),
						);
					}
				},
				{ root, rootMargin: UI_SCROLL_ROOT_MARGIN },
			);

			observer.observe(element);
			return () => observer.disconnect();
		},
		[chunkSize, items.length, visibleCount],
	);

	const visibleItems = items.slice(0, visibleCount);
	const hasMore = visibleCount < items.length;

	return { visibleItems, loadMoreRef, hasMore };
}
