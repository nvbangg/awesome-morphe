import type { ReactNode } from "react";
import { ModalBody } from "@/components/common/CustomModal";
import { IncrementalList } from "@/components/common/IncrementalList";
import { ModalSearchBar } from "@/components/common/ModalSearchBar";
import { POPUP_ITEMS_PER_PAGE } from "@/constants";
import type { AppGroupData } from "@/features/catalog/search";
import type { Bundle } from "@/features/catalog/types";
import { useCopy } from "@/hooks/useCopy";
import { useExpandedKeys } from "@/hooks/useExpandedKeys";
import { BundleAppGroup } from "./BundleAppGroup";

interface BundleAppGroupsBodyProps {
	appGroups: AppGroupData[];
	appCount: number;
	searchQuery: string;
	onSearchChange: (value: string) => void;
	bundleMeta?: Bundle;
	appFirstSeen?: Record<string, number>;
	statusSlot?: ReactNode;
}

export function BundleAppGroupsBody({
	appGroups,
	appCount,
	searchQuery,
	onSearchChange,
	bundleMeta,
	appFirstSeen,
	statusSlot,
}: BundleAppGroupsBodyProps) {
	const { copiedText, copyToClipboard } = useCopy();
	const appKeys = appGroups.map((group) => group.packageName);
	const { expandedKeys, toggleKey: toggleAppGroup } = useExpandedKeys(
		appKeys,
		searchQuery,
	);

	return (
		<ModalBody>
			<ModalSearchBar
				value={searchQuery}
				onChange={onSearchChange}
				count={appCount}
				label="app"
			/>
			{statusSlot}

			<div className="flex flex-col gap-3 pr-1">
				{appGroups.length === 0 ? (
					<div className="py-12 text-center text-foreground-subtle text-sm font-medium">
						No patches found
					</div>
				) : (
					<IncrementalList items={appGroups} chunkSize={POPUP_ITEMS_PER_PAGE}>
						{(group) => (
							<BundleAppGroup
								key={group.packageName}
								group={group}
								bundleMeta={bundleMeta}
								appFirstSeen={appFirstSeen}
								isExpanded={expandedKeys.has(group.packageName)}
								toggleAppGroup={toggleAppGroup}
								copiedText={copiedText}
								copyToClipboard={copyToClipboard}
							/>
						)}
					</IncrementalList>
				)}
			</div>
		</ModalBody>
	);
}
