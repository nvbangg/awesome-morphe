import { useMemo } from "react";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import { getBundleAppGroups } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { useBundlePatches } from "./api";
import { BundleAppGroupsBody } from "./BundleAppGroupsBody";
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

	return (
		<>
			<BundleModalHeader bundleMeta={bundleMeta} />
			<BundleAppGroupsBody
				appGroups={appGroups}
				appCount={bundleMeta.appCount}
				searchQuery={searchQuery}
				onSearchChange={onSearchChange}
				bundleMeta={bundleMeta}
				appFirstSeen={result.data?.details.appFirstSeen}
				statusSlot={
					<PatchLoadState
						isPending={result.isPending}
						error={result.error}
						onRetry={() => void result.refetch()}
					/>
				}
			/>
		</>
	);
}
