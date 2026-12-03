import { SearchX } from "lucide-react";
import type { ReactNode, Ref } from "react";
import { ITEMS_PER_PAGE } from "@/constants";

const SKELETON_KEYS = Array.from(
	{ length: ITEMS_PER_PAGE },
	(_, skeletonId) => `skeleton-${skeletonId}`,
);

interface CardGridProps {
	children: ReactNode;
	hasMore?: boolean;
	loadMoreRef?: Ref<HTMLDivElement>;
	className?: string;
}

export function CardGrid({
	children,
	hasMore,
	loadMoreRef,
	className = "",
}: CardGridProps) {
	return (
		<>
			<div
				className={`grid grid-cols-[repeat(auto-fill,minmax(min(300px,100%),1fr))] gap-5 my-6 ${className}`}
			>
				{children}
			</div>
			{hasMore && <div ref={loadMoreRef} className="h-px w-full" />}
		</>
	);
}

export function SkeletonGrid() {
	return (
		<CardGrid>
			{SKELETON_KEYS.map((skeletonId) => (
				<div
					key={skeletonId}
					className="p-5 md:p-4 border border-divider rounded-2xl bg-card flex flex-col gap-4 md:gap-3"
				>
					<div className="flex items-center gap-3.5">
						<div className="size-14 rounded-2xl shrink-0 bg-divider animate-pulse" />
						<div className="flex flex-col gap-0.5 flex-1 justify-center">
							<div className="h-6 w-3/4 rounded bg-divider animate-pulse" />
							<div className="h-6 w-1/2 rounded bg-divider animate-pulse" />
						</div>
					</div>
					<div className="h-[2lh] text-sm leading-relaxed rounded bg-divider animate-pulse" />
					<div className="flex items-center justify-between gap-2 mt-auto">
						<div className="h-5 w-1/3 rounded-full bg-divider animate-pulse" />
						<div className="h-7 w-28 rounded-lg bg-divider animate-pulse" />
					</div>
				</div>
			))}
		</CardGrid>
	);
}

interface EmptyStateProps {
	message: string;
}

export function EmptyState({ message }: EmptyStateProps) {
	return (
		<div className="flex flex-col items-center justify-center py-16 text-center border border-dashed border-divider rounded-2xl my-6">
			<SearchX className="size-10 text-foreground-subtle mb-3" />
			<p className="text-foreground-muted font-medium">{message}</p>
		</div>
	);
}
