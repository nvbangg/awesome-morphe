import { useMemo } from "react";
import { ModalBody } from "@/components/common/CustomModal";
import { IncrementalList } from "@/components/common/IncrementalList";
import { ModalSearchBar } from "@/components/common/ModalSearchBar";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import { POPUP_ITEMS_PER_PAGE } from "@/constants";
import { getAppMeta } from "@/features/catalog/helpers";
import {
	type BundleGroupData,
	getAppBundleGroups,
} from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { useExpandedKeys } from "@/hooks/useExpandedKeys";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { isNew } from "@/lib/formatters";
import { AppBundleGroup } from "./AppBundleGroup";
import { AppModalHeader } from "./AppModalHeader";
import { useBundlePatches } from "./api";

interface AppDetailProps {
	packageName: string;
	activeData: ActiveData;
	searchQuery: string;
	onSearchChange: (searchValue: string) => void;
}

export function AppDetail({
	packageName,
	activeData,
	searchQuery,
	onSearchChange,
}: AppDetailProps) {
	const appMeta = getAppMeta(packageName, activeData.namesMap);
	const bundles = activeData.appBundlesMap[packageName];
	const hasSearch = Boolean(searchQuery.trim());
	const { visibleCount, hasMore, loadMoreRef } = useInfiniteScroll(
		bundles.length,
		`${packageName}:${hasSearch}`,
		POPUP_ITEMS_PER_PAGE,
	);
	const loadedBundles = useMemo(
		() => (hasSearch ? bundles : bundles.slice(0, visibleCount)),
		[bundles, hasSearch, visibleCount],
	);
	const results = useBundlePatches(loadedBundles);
	const isLoadingList = hasSearch && results.some((result) => result.isPending);
	const hasFailedDetails = results.some((result) => result.isError);

	const bundleGroups = isLoadingList
		? []
		: getAppBundleGroups(
				loadedBundles.map((bundle, index) => ({
					bundle,
					data: results[index].data,
				})),
				packageName,
				searchQuery,
			);

	const bundleIds = bundleGroups.map((group) => group.bundleId);

	const { expandedKeys, toggleKey: toggleBundleGroup } = useExpandedKeys(
		bundleIds,
		searchQuery,
	);

	const renderBundleGroup = (group: BundleGroupData) => {
		const isExpanded = expandedKeys.has(group.bundleId);
		const patchResult = results[group.bundleIndex];
		return (
			<AppBundleGroup
				key={group.bundleId}
				group={group}
				displayPackage={packageName}
				isExpanded={isExpanded}
				toggleBundleGroup={toggleBundleGroup}
				isAppNew={isNew(appMeta.firstSeen)}
				isAppPreRelease={appMeta.isPreRelease}
			>
				<PatchLoadState
					isPending={patchResult.isPending}
					error={patchResult.error}
					onRetry={() => void patchResult.refetch()}
				/>
			</AppBundleGroup>
		);
	};

	return (
		<>
			<AppModalHeader appMeta={appMeta} packageName={packageName} />

			<ModalBody>
				<ModalSearchBar
					value={searchQuery}
					onChange={onSearchChange}
					count={bundles.length}
					label="bundle"
					isLoadingPatches={isLoadingList}
				/>
				{hasSearch && !isLoadingList && hasFailedDetails && (
					<p role="status" className="mb-3 text-sm text-foreground-muted">
						Some bundles could not be searched.
					</p>
				)}

				{!isLoadingList && (
					<div className="flex flex-col gap-3 pr-1">
						{bundleGroups.length === 0 ? (
							<div className="py-12 text-center text-foreground-subtle text-sm font-medium">
								No patches found
							</div>
						) : hasSearch ? (
							<IncrementalList
								items={bundleGroups}
								chunkSize={POPUP_ITEMS_PER_PAGE}
								resetKey={`${searchQuery}:${bundleIds.join(",")}`}
							>
								{renderBundleGroup}
							</IncrementalList>
						) : (
							<>
								{bundleGroups.map(renderBundleGroup)}
								{hasMore && (
									<div ref={loadMoreRef} className="h-px w-full shrink-0" />
								)}
							</>
						)}
					</div>
				)}
			</ModalBody>
		</>
	);
}
