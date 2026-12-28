import { useCallback, useState } from "react";

const EMPTY_KEYS = new Set<string>();

export function useExpandedKeys(groupCount: number, searchKey: string) {
	const defaultExpanded = searchKey.length > 0 || groupCount === 1;
	const scope = `${searchKey}\0${defaultExpanded}`;
	const [toggledState, setToggledState] = useState<{
		scope: string;
		keys: Set<string>;
	}>({ scope: "", keys: EMPTY_KEYS });

	const userToggled =
		toggledState.scope === scope ? toggledState.keys : EMPTY_KEYS;
	const isExpanded = (key: string) => defaultExpanded !== userToggled.has(key);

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

	return { isExpanded, toggleKey };
}
