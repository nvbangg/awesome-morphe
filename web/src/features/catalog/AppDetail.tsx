import { useMemo } from "react";
import { ModalBody } from "@/components/common/CustomModal";
import { IncrementalList } from "@/components/common/IncrementalList";
import { ModalSearchBar } from "@/components/common/ModalSearchBar";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import { POPUP_ITEMS_PER_PAGE } from "@/constants";
import { getAppMeta } from "@/features/catalog/helpers";
import { getAppBundleGroups } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { useExpandedKeys } from "@/hooks/useExpandedKeys";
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
	const results = useBundlePatches(bundles);
	const hasSearch = Boolean(searchQuery.trim());
	const isLoadingList = hasSearch && results.some((result) => result.isPending);
	const hasFailedDetails = results.some((result) => result.isError);

	const bundleGroups = useMemo(
		() =>
			isLoadingList
				? []
				: getAppBundleGroups(
						bundles.map((bundle, index) => ({
							bundle,
							data: results[index].data,
						})),
						packageName,
						searchQuery,
					),
		[bundles, isLoadingList, packageName, results, searchQuery],
	);

	const bundleIds = bundleGroups.map((group) => group.bundleId);

	const { expandedKeys, toggleKey: toggleBundleGroup } = useExpandedKeys(
		bundleIds,
		searchQuery,
	);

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
						) : (
							<IncrementalList
								items={bundleGroups}
								chunkSize={POPUP_ITEMS_PER_PAGE}
								resetKey={`${searchQuery}:${bundleIds.join(",")}`}
							>
								{(group) => {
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
								}}
							</IncrementalList>
						)}
					</div>
				)}
			</ModalBody>
		</>
	);
}
