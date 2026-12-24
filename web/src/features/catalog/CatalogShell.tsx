import { useQueryClient } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { lazy, type ReactNode, Suspense, useEffect, useState } from "react";
import { Outlet, useOutletContext } from "react-router";
import { SkeletonGrid } from "@/components/common/CardGrid";
import { CustomModal, ModalMessage } from "@/components/common/CustomModal";
import { historyQuery } from "@/features/whats-new/api";
import { useCatalog } from "./api";
import { CatalogDialog } from "./CatalogDialog";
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

const TestBundleController = lazy(() =>
	import("@/features/test-bundle/TestBundleController").then(
		(module) => ({ default: module.TestBundleController }),
		() => ({ default: TestBundleLoadError }),
	),
);

function TestBundleLoadError() {
	const { setTestBundle } = useModalParams();
	return (
		<CustomModal isOpen label="Test Bundle" onClose={() => setTestBundle(null)}>
			<ModalMessage title="Could not load popup" isError>
				<button
					type="button"
					className="font-semibold underline cursor-pointer"
					onClick={() => window.location.reload()}
				>
					Reload the page
				</button>{" "}
				to try again.
			</ModalMessage>
		</CustomModal>
	);
}

export function useCatalogContext(): CatalogContextValue {
	return useOutletContext<CatalogContextValue>();
}

export function CatalogShell() {
	const tab = useCatalogTab();
	const { isTestBundle } = useModalParams();
	return (
		<>
			<CatalogContent key={tab} tab={tab} />
			{isTestBundle ? (
				<Suspense fallback={null}>
					<TestBundleController />
				</Suspense>
			) : (
				<CatalogDialog isWhatsNew={tab === "whats-new"} />
			)}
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
