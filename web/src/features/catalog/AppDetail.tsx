import { ModalBody } from "@/components/common/CustomModal";
import { IncrementalList } from "@/components/common/IncrementalList";
import { ModalSearchBar } from "@/components/common/ModalSearchBar";
import { PatchLoadState } from "@/components/common/PatchLoadState";
import { POPUP_ITEMS_PER_PAGE } from "@/constants";
import { getAppMeta } from "@/features/catalog/helpers";
import type { BundleDetailsArtifact } from "@/features/catalog/schema";
import { getAppBundleGroups } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { useCopy } from "@/hooks/useCopy";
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
	isWhatsNew?: boolean;
}

export function AppDetail({
	packageName,
	activeData,
	searchQuery,
	onSearchChange,
	isWhatsNew,
}: AppDetailProps) {
	const { copiedText, copyToClipboard } = useCopy();

	const appMeta = getAppMeta(packageName, activeData.namesMap);
	const bundles = activeData.appBundlesMap[packageName];
	const results = useBundlePatches(bundles);
	const incomplete = results.some(
		(result) => result.isPending || result.isError,
	);
	const detailsMap = new Map<string, BundleDetailsArtifact>();
	for (const [index, bundle] of bundles.entries()) {
		const details = results[index]?.data?.details;
		if (details) detailsMap.set(bundle.id, details);
	}

	const bundleGroups = getAppBundleGroups(
		activeData,
		packageName,
		searchQuery,
		results.flatMap((result) => result.data?.rows ?? []),
		isWhatsNew,
		detailsMap,
	);

	const bundleIds = bundleGroups.map((group) => group.bundleId);

	const { expandedKeys, toggleKey: toggleBundleGroup } = useExpandedKeys(
		bundleIds,
		searchQuery,
	);

	const resultMap = new Map(
		bundles.map((bundle, index) => [bundle.id, results[index]]),
	);

	return (
		<>
			<AppModalHeader
				appMeta={appMeta}
				packageName={packageName}
				copiedText={copiedText}
				copyToClipboard={copyToClipboard}
			/>

			<ModalBody>
				<ModalSearchBar
					value={searchQuery}
					onChange={onSearchChange}
					count={bundles.length}
					label="bundle"
				/>
				{searchQuery.trim() && incomplete && (
					<p role="status" className="mb-3 text-sm text-foreground-muted">
						Search results are incomplete until all patch details are available.
					</p>
				)}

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
								const result = resultMap.get(group.bundleId);
								return (
									<AppBundleGroup
										key={group.bundleId}
										group={group}
										displayPackage={packageName}
										isExpanded={isExpanded}
										toggleBundleGroup={toggleBundleGroup}
										copiedText={copiedText}
										copyToClipboard={copyToClipboard}
										isAppNew={isNew(appMeta.firstSeen)}
										isAppPreRelease={appMeta.isPreRelease}
									>
										{result && (
											<PatchLoadState
												isPending={result.isPending}
												error={result.error}
												onRetry={() => void result.refetch()}
											/>
										)}
									</AppBundleGroup>
								);
							}}
						</IncrementalList>
					)}
				</div>
			</ModalBody>
		</>
	);
}
