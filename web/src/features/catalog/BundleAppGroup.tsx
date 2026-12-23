import { GooglePlayButton } from "@/components/common/ActionButtons";
import { Badge } from "@/components/common/Badge";
import { ExpandChevron } from "@/components/common/ExpandChevron";
import { IncrementalList } from "@/components/common/IncrementalList";
import { AppAvatar } from "@/components/common/ItemAvatar";
import { PackageNameCopy } from "@/components/common/PackageNameCopy";
import { POPUP_ITEMS_PER_PAGE } from "@/constants";
import { isAllPatchesPreRelease } from "@/features/catalog/helpers";
import { PatchItemRow } from "@/features/catalog/PatchItemRow";
import type { AppGroupData } from "@/features/catalog/search";
import type { Bundle } from "@/features/catalog/types";
import { isNew } from "@/lib/formatters";

interface BundleAppGroupProps {
	group: AppGroupData;
	bundleMeta?: Bundle;
	appFirstSeen?: Record<string, number>;
	isExpanded: boolean;
	toggleAppGroup: (packageName: string) => void;
	copiedText: string | null;
	copyToClipboard: (text: string) => void;
}

export function BundleAppGroup({
	group,
	bundleMeta,
	appFirstSeen,
	isExpanded,
	toggleAppGroup,
	copiedText,
	copyToClipboard,
}: BundleAppGroupProps) {
	const showGooglePlay = group.appMeta.isOnGooglePlay;

	const isBundleNew = Boolean(bundleMeta && isNew(bundleMeta.firstSeen));
	const isBundlePreRelease = Boolean(bundleMeta?.isPreRelease);

	const isAppNew = !isBundleNew && isNew(appFirstSeen?.[group.packageName]);
	const isAppPreRelease =
		!isBundlePreRelease && isAllPatchesPreRelease(group.patches);

	const hidePatchPreReleaseBadge = isBundlePreRelease || isAppPreRelease;
	const hidePatchNewBadge = isBundleNew || isAppNew;

	const patchBadge = <Badge variant="patches" value={group.totalPatchCount} />;

	return (
		<div className="border border-divider rounded-xl bg-card flex flex-col">
			<div
				className={`relative isolate flex flex-col gap-2 px-4 py-3 bg-card cursor-pointer rounded-t-xl ${isExpanded ? "border-b border-divider shadow-sm" : "rounded-b-xl"}`}
			>
				<button
					type="button"
					aria-label={group.appMeta.appName}
					aria-expanded={isExpanded}
					onClick={() => toggleAppGroup(group.packageName)}
					className="absolute inset-0 z-10 rounded-[inherit] cursor-pointer"
				/>
				<div className="flex items-center justify-between gap-3 w-full">
					<AppAvatar src={group.appMeta.appIcon} />

					<div className="flex-1 min-w-0 flex flex-col justify-center">
						<div className="flex items-center gap-2 min-w-0 flex-wrap">
							<div className="font-bold text-foreground text-sm truncate">
								{group.appMeta.appName}
							</div>
							{isAppNew && <Badge variant="new" />}
							{isAppPreRelease && <Badge variant="prerelease" />}
						</div>
						<PackageNameCopy
							className="relative z-20"
							packageName={group.packageName}
							copiedText={copiedText}
							copyToClipboard={copyToClipboard}
						/>
					</div>

					<div className="flex items-center gap-2 shrink-0">
						{showGooglePlay ? (
							<div className="hidden sm:flex items-center gap-2">
								{patchBadge}
								<GooglePlayButton
									className="relative z-20"
									packageName={group.packageName}
									appName={group.appMeta.appName}
									size="sm"
								/>
							</div>
						) : (
							patchBadge
						)}
						<ExpandChevron
							isExpanded={isExpanded}
							className="hidden sm:inline-flex"
						/>
					</div>
				</div>

				{showGooglePlay && (
					<div className="sm:hidden flex items-center justify-between gap-2 pt-1">
						{patchBadge}
						<GooglePlayButton
							className="relative z-20"
							packageName={group.packageName}
							appName={group.appMeta.appName}
							size="sm"
						/>
					</div>
				)}
			</div>

			{isExpanded && (
				<div className="flex flex-col max-h-[50dvh] overflow-y-auto pr-1">
					<IncrementalList
						items={group.patches}
						chunkSize={POPUP_ITEMS_PER_PAGE}
					>
						{(patchItem) => (
							<PatchItemRow
								key={patchItem.id}
								patchItem={patchItem}
								copiedText={copiedText}
								copyToClipboard={copyToClipboard}
								hidePreReleaseBadge={hidePatchPreReleaseBadge}
								hideNewBadge={hidePatchNewBadge}
							/>
						)}
					</IncrementalList>
				</div>
			)}
		</div>
	);
}
