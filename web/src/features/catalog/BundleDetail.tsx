import { useMemo } from "react";
import { ModalBody } from "@/components/common/CustomModal";
import { ModalSearchBar } from "@/components/common/ModalSearchBar";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import { getBundleAppGroups } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { useCopy } from "@/hooks/useCopy";
import { useExpandedKeys } from "@/hooks/useExpandedKeys";
import { useBundlePatches } from "./api";
import { BundleAppGroup } from "./BundleAppGroup";
import { BundleModalHeader } from "./BundleModalHeader";

interface BundleDetailProps {
	bundleId: string;
	activeData: ActiveData;
	searchQuery: string;
	onSearchChange: (searchValue: string) => void;
	isWhatsNew?: boolean;
}

export function BundleDetail({
	bundleId,
	activeData,
	searchQuery,
	onSearchChange,
	isWhatsNew,
}: BundleDetailProps) {
	const { copiedText, copyToClipboard } = useCopy();

	const bundleMeta = activeData.bundleMap[bundleId];
	const bundles = useMemo(() => [bundleMeta], [bundleMeta]);
	const [result] = useBundlePatches(bundles);

	const appGroups = useMemo(
		() =>
			getBundleAppGroups(
				activeData,
				bundleId,
				searchQuery,
				result.data?.rows ?? [],
				isWhatsNew,
				result.data?.details.appFirstSeen,
			),
		[bundleId, activeData, searchQuery, result.data, isWhatsNew],
	);

	const appKeys = appGroups.map((group) => group.packageName);

	const { expandedKeys, toggleKey: toggleAppGroup } = useExpandedKeys(
		true,
		appKeys,
		searchQuery,
	);

	return (
		<>
			<BundleModalHeader bundleMeta={bundleMeta} />

			<ModalBody>
				<ModalSearchBar
					value={searchQuery}
					onChange={onSearchChange}
					count={bundleMeta.appCount}
					label="app"
				/>
				<PatchLoadState
					isPending={result.isPending}
					error={result.error}
					onRetry={() => void result.refetch()}
				/>

				<div className="flex flex-col gap-3 pr-1">
					{appGroups.length === 0 ? (
						<div className="py-12 text-center text-foreground-subtle text-sm font-medium">
							No patches found
						</div>
					) : (
						appGroups.map((group) => {
							const isExpanded = expandedKeys.has(group.packageName);
							return (
								<BundleAppGroup
									key={group.packageName}
									group={group}
									bundleMeta={bundleMeta}
									appFirstSeen={result.data?.details.appFirstSeen}
									isExpanded={isExpanded}
									toggleAppGroup={toggleAppGroup}
									copiedText={copiedText}
									copyToClipboard={copyToClipboard}
								/>
							);
						})
					)}
				</div>
			</ModalBody>
		</>
	);
}
