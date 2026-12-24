import { useMemo } from "react";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import { groupPatchesByApp } from "@/features/catalog/search";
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
	const { appPatchCounts } = bundleMeta;
	const bundles = useMemo(() => [bundleMeta], [bundleMeta]);
	const [{ data: details, error, isPending, refetch }] =
		useBundlePatches(bundles);
	const appFirstSeen = details?.details.appFirstSeen;

	const appGroups = useMemo(() => {
		if (!details && (isWhatsNew || searchQuery.trim())) return;
		return groupPatchesByApp(
			details?.rows ?? [],
			activeData,
			searchQuery,
			isWhatsNew ? appFirstSeen : undefined,
			appPatchCounts,
		);
	}, [
		activeData,
		appFirstSeen,
		appPatchCounts,
		details,
		isWhatsNew,
		searchQuery,
	]);

	return (
		<>
			<BundleModalHeader bundleMeta={bundleMeta} />
			<BundleAppGroupsBody
				appGroups={appGroups}
				appCount={bundleMeta.appCount}
				searchQuery={searchQuery}
				onSearchChange={onSearchChange}
				bundleMeta={bundleMeta}
				appFirstSeen={appFirstSeen}
				isLoadingPatches={isPending}
				statusSlot={
					<PatchLoadState error={error} onRetry={() => void refetch()} />
				}
			/>
		</>
	);
}
