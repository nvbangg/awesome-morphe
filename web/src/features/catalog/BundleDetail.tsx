import { useMemo } from "react";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import type { ActiveData } from "@/features/catalog/types";
import { useBundlePatches } from "./api";
import { BundleAppGroupsBody } from "./BundleAppGroupsBody";
import { BundleModalHeader } from "./BundleModalHeader";

interface BundleDetailProps {
	bundleId: string;
	activeData: ActiveData;
	searchQuery: string;
	onSearchChange: (searchValue: string) => void;
}

export function BundleDetail({
	bundleId,
	activeData,
	searchQuery,
	onSearchChange,
}: BundleDetailProps) {
	const bundleMeta = activeData.bundleMap[bundleId];
	const bundles = useMemo(() => [bundleMeta], [bundleMeta]);
	const [{ data: details, error, isPending, refetch }] =
		useBundlePatches(bundles);

	return (
		<>
			<BundleModalHeader bundleMeta={bundleMeta} />
			<BundleAppGroupsBody
				activeData={activeData}
				patchesByApp={details?.patchesByApp}
				searchQuery={searchQuery}
				onSearchChange={onSearchChange}
				bundleMeta={bundleMeta}
				appFirstSeen={details?.appFirstSeen}
				isLoadingPatches={isPending}
				statusSlot={
					<PatchLoadState error={error} onRetry={() => void refetch()} />
				}
			/>
		</>
	);
}
