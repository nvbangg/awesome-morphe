import { useCallback, useState } from "react";

const EMPTY_KEYS = new Set<string>();

export function useExpandedKeys(keys: string[], searchQuery: string = "") {
	const trimmedQuery = searchQuery.trim();
	const defaultExpanded = trimmedQuery.length > 0 || keys.length === 1;
	const scope = `${trimmedQuery}\0${defaultExpanded}`;
	const [toggledState, setToggledState] = useState<{
		scope: string;
		keys: Set<string>;
	}>({ scope: "", keys: EMPTY_KEYS });

	const userToggled =
		toggledState.scope === scope ? toggledState.keys : EMPTY_KEYS;
	const expandedKeys = defaultExpanded
		? new Set(keys.filter((key) => !userToggled.has(key)))
		: userToggled;

	const toggleKey = useCallback(
		(key: string) => {
			setToggledState((prev) => {
				const next = new Set(prev.scope === scope ? prev.keys : EMPTY_KEYS);
				if (next.has(key)) next.delete(key);
				else next.add(key);
				return { scope, keys: next };
			});
		},
		[scope],
	);

	return { expandedKeys, toggleKey };
}
