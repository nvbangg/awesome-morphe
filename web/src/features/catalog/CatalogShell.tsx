import { useQueryClient } from "@tanstack/react-query";
import { TriangleAlert, X } from "lucide-react";
import { lazy, type ReactNode, Suspense, useEffect, useState } from "react";
import { Outlet, useOutletContext } from "react-router";
import { SkeletonGrid } from "@/components/common/CardGrid";
import { historyQuery } from "@/features/whats-new/api";
import { useCatalog } from "./api";
import { ControlBar, ControlBarSkeleton } from "./ControlBar";
import {
	type CatalogTab,
	useBrowseParams,
	useCatalogTab,
	useModalParams,
} from "./params";
import type { ActiveData } from "./types";

const BUNDLE_CATEGORY_OPTIONS = [
	{ value: "all", label: "All categories" },
	{ value: "official", label: "Official bundles" },
	{ value: "unofficial", label: "Unofficial" },
];

interface CatalogContextValue {
	data: ActiveData;
	search: string;
	sort: string;
	category: string;
}

const CatalogDialog = lazy(() =>
	import("./CatalogDialog").then(
		(module) => ({ default: module.CatalogDialog }),
		() => ({ default: CatalogDialogLoadError }),
	),
);

const TestBundleController = lazy(() =>
	import("@/features/test-bundle/TestBundleController").then(
		(module) => ({ default: module.TestBundleController }),
		() => ({ default: TestBundleLoadError }),
	),
);

function PopupLoadError({
	label,
	onClose,
}: {
	label: string;
	onClose: () => void;
}) {
	return (
		<div className="fixed inset-0 z-50 bg-overlay backdrop-blur-sm flex items-center justify-center p-4">
			<div
				role="dialog"
				aria-modal="true"
				aria-label={label}
				className="rounded-3xl w-full max-w-md overflow-hidden shadow-modal bg-background"
			>
				<div className="px-6 pt-5 pb-3 border-b border-divider flex items-center justify-between gap-3">
					<h2 className="text-xl font-bold text-foreground">
						Could not load popup
					</h2>
					<button
						type="button"
						aria-label="Close modal"
						onClick={onClose}
						className="rounded-xl shrink-0 border border-divider text-foreground-muted hover:text-foreground bg-card hover:bg-divider size-8 flex items-center justify-center transition-all cursor-pointer outline-none active:scale-95 shadow-2xs"
					>
						<X className="size-4" />
					</button>
				</div>
				<div className="px-6 py-5">
					<p role="alert" className="text-sm text-foreground-muted">
						<button
							type="button"
							className="font-semibold underline cursor-pointer"
							onClick={() => window.location.reload()}
						>
							Reload the page
						</button>{" "}
						to try again.
					</p>
				</div>
			</div>
		</div>
	);
}

function CatalogDialogLoadError() {
	const { closeModal } = useModalParams();
	return <PopupLoadError label="Details" onClose={closeModal} />;
}

function TestBundleLoadError() {
	const { setTestBundle } = useModalParams();
	return (
		<PopupLoadError label="Test Bundle" onClose={() => setTestBundle(null)} />
	);
}

export function useCatalogContext(): CatalogContextValue {
	return useOutletContext<CatalogContextValue>();
}

export function CatalogShell() {
	const tab = useCatalogTab();
	const { app, bundle, repository, isTestBundle } = useModalParams();
	const hasModal = !isTestBundle && Boolean(app || bundle || repository);
	const [isDialogMounted, setIsDialogMounted] = useState(hasModal);
	if (hasModal && !isDialogMounted) setIsDialogMounted(true);

	return (
		<>
			<CatalogContent key={tab} tab={tab} />
			{isTestBundle ? (
				<Suspense fallback={null}>
					<TestBundleController />
				</Suspense>
			) : isDialogMounted ? (
				<Suspense fallback={null}>
					<CatalogDialog isWhatsNew={tab === "whats-new"} />
				</Suspense>
			) : null}
		</>
	);
}

function CatalogFrame({ children }: { children: ReactNode }) {
	return (
		<main className="pt-1 pb-4" aria-label="Catalog">
			<div className="container mx-auto px-6 max-w-300">{children}</div>
		</main>
	);
}

function CatalogContent({ tab }: { tab: CatalogTab }) {
	const { data, error } = useCatalog();
	const client = useQueryClient();
	useEffect(() => {
		if (tab === "whats-new" && !data) void client.prefetchQuery(historyQuery);
	}, [tab, data, client]);
	const {
		sort,
		category: requestedCategory,
		setSort,
		setCategory,
	} = useBrowseParams(tab);
	const [search, setSearch] = useState("");
	if (!data) {
		return (
			<CatalogFrame>
				{error ? (
					<div
						role="alert"
						className="my-8 p-4 rounded-xl border border-warning/30 bg-card flex items-start gap-3 text-warning"
					>
						<TriangleAlert className="size-5 shrink-0 mt-0.5" />
						<div>
							<h3 className="font-bold text-sm text-foreground">Error</h3>
							<p className="text-sm text-foreground-muted">{error.message}</p>
						</div>
					</div>
				) : (
					<>
						<ControlBarSkeleton activeTab={tab} />
						<p role="status" className="sr-only">
							Loading catalog...
						</p>
						<SkeletonGrid />
					</>
				)}
			</CatalogFrame>
		);
	}
	const categories =
		tab === "bundles" ? BUNDLE_CATEGORY_OPTIONS : data.categories;
	const category = categories.some(
		(option) => option.value === requestedCategory,
	)
		? requestedCategory
		: "all";
	return (
		<CatalogFrame>
			<ControlBar
				activeTab={tab}
				globalSearchQuery={search}
				onSearchQueryChange={setSearch}
				sortOrder={sort}
				onSortOrderChange={setSort}
				selectedCategory={category}
				onCategoryChange={setCategory}
				categories={categories}
				stats={data.stats}
			/>
			<Outlet
				context={{ data, search, sort, category } satisfies CatalogContextValue}
			/>
		</CatalogFrame>
	);
}
