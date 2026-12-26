import { TriangleAlert } from "lucide-react";
import { type ReactNode, Suspense, useState } from "react";
import { Outlet, useOutletContext } from "react-router";
import { SkeletonGrid } from "@/components/common/CardGrid";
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

export function useCatalogContext(): CatalogContextValue {
	return useOutletContext<CatalogContextValue>();
}

export function CatalogShell({ testBundle }: { testBundle?: ReactNode }) {
	const tab = useCatalogTab();
	const { isTestBundle } = useModalParams();

	return (
		<>
			<CatalogContent key={tab} tab={tab} />
			{isTestBundle ? (
				<Suspense fallback={null}>{testBundle}</Suspense>
			) : (
				<CatalogDialog />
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
