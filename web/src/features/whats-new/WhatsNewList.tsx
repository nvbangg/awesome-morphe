import { Calendar, Sparkles } from "lucide-react";
import { useMemo } from "react";
import { useInfiniteScroll } from "@/hooks/useInfiniteScroll";
import { takeWhatsNewApps } from "./model";
import type { WhatsNewBundle, WhatsNewEntry } from "./types";
import { WhatsNewBundleCard } from "./WhatsNewBundleCard";

interface WhatsNewListProps {
	entries: WhatsNewEntry[];
	onBundleClick: (bundle: WhatsNewBundle) => void;
	onAppClick: (packageName: string) => void;
	onPatchClick: (packageName: string, patchName: string) => void;
}

export function WhatsNewList({
	entries,
	onBundleClick,
	onAppClick,
	onPatchClick,
}: WhatsNewListProps) {
	const appCount = useMemo(
		() => entries.reduce((count, entry) => count + (entry.app ? 1 : 0), 0),
		[entries],
	);
	const { visibleCount, loadMoreRef, hasMore } = useInfiniteScroll(
		appCount,
		entries,
	);

	if (entries.length === 0) {
		return (
			<div className="py-12 flex flex-col items-center justify-center text-center text-foreground-subtle gap-2">
				<Sparkles className="size-8" />
				<p className="text-sm font-medium">No changes recorded.</p>
			</div>
		);
	}

	const days = Map.groupBy(
		takeWhatsNewApps(entries, visibleCount),
		(entry) => entry.date,
	);

	return (
		<div className="flex flex-col gap-6">
			{[...days].map(([date, dayEntries]) => (
				<div key={date} className="flex flex-col gap-3">
					<div className="sticky top-16 z-10 bg-background-translucent backdrop-blur-xs py-2 flex items-center gap-2 text-xs font-bold text-primary dark:text-secondary uppercase tracking-wider border-b border-divider mb-1.5">
						<Calendar className="size-3.5" />
						<span>{date}</span>
					</div>

					<div className="flex flex-col gap-3">
						{[...Map.groupBy(dayEntries, (entry) => entry.bundle.id)].map(
							([bundleId, bundleEntries]) => (
								<WhatsNewBundleCard
									key={bundleId}
									bundle={bundleEntries[0].bundle}
									isBundleNew={bundleEntries[0].isBundleNew}
									appEntries={bundleEntries.flatMap((entry) =>
										entry.app ? [entry.app] : [],
									)}
									onBundleClick={onBundleClick}
									onAppClick={onAppClick}
									onPatchClick={onPatchClick}
								/>
							),
						)}
					</div>
				</div>
			))}
			{hasMore && (
				<div
					ref={loadMoreRef}
					className="h-px w-full mt-4 [overflow-anchor:none]"
				/>
			)}
		</div>
	);
}
