import { useCallback, useState } from "react";

const EMPTY_KEYS = new Set<string>();

export function useExpandedKeys(keys: string[], searchQuery: string = "") {
	const trimmedQuery = searchQuery.trim();
	const hasSearch = trimmedQuery.length > 0;
	const [toggledState, setToggledState] = useState<{
		query: string;
		keys: Set<string>;
	}>({ query: "", keys: EMPTY_KEYS });
	const [collapsedSingle, setCollapsedSingle] = useState(false);
	const [prevHasSearch, setPrevHasSearch] = useState(hasSearch);

	if (prevHasSearch !== hasSearch) {
		setPrevHasSearch(hasSearch);
		if (collapsedSingle) setCollapsedSingle(false);
	}

	const userToggled =
		toggledState.query === trimmedQuery ? toggledState.keys : EMPTY_KEYS;
	const singleAutoExpanded =
		!hasSearch && keys.length === 1 && !collapsedSingle;
	const expandedKeys = hasSearch
		? new Set(keys.filter((key) => !userToggled.has(key)))
		: singleAutoExpanded
			? new Set(keys)
			: userToggled;

	const toggleKey = useCallback(
		(key: string) => {
			if (!hasSearch && keys.length === 1) {
				setCollapsedSingle((collapsed) => !collapsed);
				return;
			}
			setToggledState((prev) => {
				const next = new Set(
					prev.query === trimmedQuery ? prev.keys : EMPTY_KEYS,
				);
				if (next.has(key)) next.delete(key);
				else next.add(key);
				return { query: trimmedQuery, keys: next };
			});
		},
		[hasSearch, keys.length, trimmedQuery],
	);

	return { expandedKeys, toggleKey };
}
