import { useCallback, useState } from "react";
import { ITEMS_PER_PAGE } from "@/constants";

const UI_SCROLL_ROOT_MARGIN = "300px";

export function useInfiniteScroll(
	itemCount: number,
	resetKey: unknown,
	chunkSize = ITEMS_PER_PAGE,
) {
	const [visibleCount, setVisibleCount] = useState(chunkSize);

	const [previousResetKey, setPreviousResetKey] = useState(resetKey);
	if (resetKey !== previousResetKey) {
		setPreviousResetKey(resetKey);
		setVisibleCount(chunkSize);
	}

	const loadMoreRef = useCallback(
		(element: HTMLDivElement | null) => {
			if (!element || visibleCount >= itemCount) return;
			let root = element.parentElement;
			while (root && !/(auto|scroll)/.test(getComputedStyle(root).overflowY)) {
				root = root.parentElement;
			}

			const observer = new IntersectionObserver(
				([entry]) => {
					if (entry.isIntersecting) {
						setVisibleCount((previous) =>
							Math.min(previous + chunkSize, itemCount),
						);
					}
				},
				{ root, rootMargin: UI_SCROLL_ROOT_MARGIN },
			);

			observer.observe(element);
			return () => observer.disconnect();
		},
		[chunkSize, itemCount, visibleCount],
	);

	return { visibleCount, loadMoreRef, hasMore: visibleCount < itemCount };
}
