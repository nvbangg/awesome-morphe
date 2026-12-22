import { Calendar, Loader2, Sparkles } from "lucide-react";
import { useMemo } from "react";
import type { ActiveData } from "@/features/catalog/types";
import type { WhatsNewHistoryItem } from "@/features/whats-new/schema";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { WhatsNewBundleCard } from "./WhatsNewBundleCard";

interface WhatsNewListProps {
	history: WhatsNewHistoryItem[];
	isLoading: boolean;
	activeData: ActiveData;
	onBundleClick: (bundleId: string) => void;
	onAppClick: (packageName: string) => void;
	onPatchClick: (packageName: string, patchName: string) => void;
}

export function WhatsNewList({
	history,
	isLoading,
	activeData,
	onBundleClick,
	onAppClick,
	onPatchClick,
}: WhatsNewListProps) {
	const entries = useMemo(
		() =>
			history.flatMap(({ date, bundles }) =>
				Object.entries(bundles).flatMap(([bundleId, bundleData]) => {
					const bundle = Object.hasOwn(activeData.bundleMap, bundleId)
						? activeData.bundleMap[bundleId]
						: undefined;
					if (!bundle) return [];
					const appEntries = Object.entries(bundleData.apps ?? {}).filter(
						([packageName]) =>
							Object.hasOwn(bundle.appPatchCounts, packageName),
					);
					return bundleData.isNew || appEntries.length
						? [{ date, bundle, bundleData, appEntries }]
						: [];
				}),
			),
		[history, activeData],
	);
	const { visibleItems, loadMoreRef, hasMore } = useInfiniteScroll(entries);

	if (isLoading) {
		return (
			<div className="py-12 flex flex-col items-center justify-center text-center gap-3">
				<Loader2 className="size-8 animate-spin text-warning shrink-0" />
				<p className="text-sm font-medium text-foreground-muted">
					Loading What's New data...
				</p>
			</div>
		);
	}

	if (entries.length === 0) {
		return (
			<div className="py-12 flex flex-col items-center justify-center text-center text-foreground-subtle gap-2">
				<Sparkles className="size-8" />
				<p className="text-sm font-medium">No changes recorded.</p>
			</div>
		);
	}

	const days = Map.groupBy(visibleItems, (entry) => entry.date);

	return (
		<div className="flex flex-col gap-6">
			{[...days].map(([date, bundles]) => (
				<div key={date} className="flex flex-col gap-3">
					<div className="sticky top-16 z-10 bg-background-translucent backdrop-blur-xs py-2 flex items-center gap-2 text-xs font-bold text-primary dark:text-secondary uppercase tracking-wider border-b border-divider mb-1.5">
						<Calendar className="size-3.5" />
						<span>{date}</span>
					</div>

					<div className="flex flex-col gap-3">
						{bundles.map(({ bundle, bundleData, appEntries }) => (
							<WhatsNewBundleCard
								key={bundle.id}
								bundle={bundle}
								bundleData={bundleData}
								appEntries={appEntries}
								namesMap={activeData.namesMap}
								onBundleClick={onBundleClick}
								onAppClick={onAppClick}
								onPatchClick={onPatchClick}
							/>
						))}
					</div>
				</div>
			))}
			{hasMore && <div ref={loadMoreRef} className="h-px w-full mt-4" />}
		</div>
	);
}
