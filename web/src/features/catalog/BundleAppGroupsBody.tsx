import { type ReactNode, useMemo } from "react";
import { ModalBody } from "@/components/common/CustomModal";
import { IncrementalList } from "@/components/common/IncrementalList";
import { ModalSearchBar } from "@/components/common/ModalSearchBar";
import { POPUP_ITEMS_PER_PAGE } from "@/constants";
import {
	getBundleAppGroups,
	parseSearchQuery,
} from "@/features/catalog/search";
import type {
	ActiveData,
	Bundle,
	PatchesByApp,
} from "@/features/catalog/types";
import { useExpandedKeys } from "@/hooks/useExpandedKeys";
import { BundleAppGroup } from "./BundleAppGroup";

interface BundleAppGroupsBodyProps {
	activeData: ActiveData;
	patchesByApp: PatchesByApp | undefined;
	searchQuery: string;
	onSearchChange: (value: string) => void;
	bundleMeta?: Bundle;
	appFirstSeen?: Record<string, number>;
	statusSlot?: ReactNode;
	isLoadingPatches?: boolean;
}

export function BundleAppGroupsBody({
	activeData,
	patchesByApp,
	searchQuery,
	onSearchChange,
	bundleMeta,
	appFirstSeen,
	statusSlot,
	isLoadingPatches,
}: BundleAppGroupsBodyProps) {
	const queryWords = useMemo(
		() => parseSearchQuery(searchQuery),
		[searchQuery],
	);
	const searchKey = queryWords.join(" ");
	const appGroups = useMemo(() => {
		if (!patchesByApp && queryWords.length) return;
		return getBundleAppGroups(
			patchesByApp,
			activeData,
			queryWords,
			bundleMeta?.appPatchCounts,
		);
	}, [patchesByApp, activeData, queryWords, bundleMeta]);
	const appKeys = appGroups?.map((group) => group.packageName) ?? [];
	const { expandedKeys, toggleKey: toggleAppGroup } = useExpandedKeys(
		appKeys,
		searchKey,
	);

	return (
		<ModalBody>
			<ModalSearchBar
				value={searchQuery}
				onChange={onSearchChange}
				count={bundleMeta?.appCount ?? patchesByApp?.size ?? 0}
				label="app"
				isLoadingPatches={isLoadingPatches}
			/>
			{statusSlot}

			{appGroups && (
				<div className="flex flex-col gap-3 pr-1">
					{appGroups.length === 0 ? (
						<div className="py-12 text-center text-foreground-subtle text-sm font-medium">
							No patches found
						</div>
					) : (
						<IncrementalList
							items={appGroups}
							chunkSize={POPUP_ITEMS_PER_PAGE}
							resetKey={`${searchKey}:${appKeys.join(",")}`}
						>
							{(group) => (
								<BundleAppGroup
									key={group.packageName}
									group={group}
									bundleMeta={bundleMeta}
									appFirstSeen={appFirstSeen}
									isExpanded={expandedKeys.has(group.packageName)}
									toggleAppGroup={toggleAppGroup}
								/>
							)}
						</IncrementalList>
					)}
				</div>
			)}
		</ModalBody>
	);
}
