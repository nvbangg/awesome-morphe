"use client";

import { TriangleAlert } from "lucide-react";
import dynamic from "next/dynamic";
import { createContext, type ReactNode, useContext, useState } from "react";
import { SkeletonGrid } from "@/components/common/CardGrid";
import { BUNDLE_CATEGORY_OPTIONS } from "@/constants";
import { useCatalog } from "./api";
import { CatalogDialog } from "./CatalogDialog";
import { ControlBar, ControlBarSkeleton } from "./ControlBar";
import { type CatalogTab, useCatalogParams, useCatalogTab } from "./params";
import { getAvailableCategories } from "./search";

const SearchContext = createContext("");
const TestBundleController = dynamic(() =>
	import("@/features/test-bundle/TestBundleController").then(
		(module) => module.TestBundleController,
	),
);

export function useCatalogSearch() {
	return useContext(SearchContext);
}

export function CatalogShell({ children }: { children: React.ReactNode }) {
	const tab = useCatalogTab();
	const [params] = useCatalogParams();
	return (
		<>
			<CatalogContent key={tab} tab={tab}>
				{children}
			</CatalogContent>
			<CatalogDialog isWhatsNew={tab === "whats-new"} />
			{params["test-bundle"] !== null && <TestBundleController />}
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

export function CatalogLoading() {
	const tab = useCatalogTab();
	return (
		<CatalogFrame>
			<ControlBarSkeleton activeTab={tab} />
			<SkeletonGrid />
		</CatalogFrame>
	);
}

function CatalogContent({
	tab,
	children,
}: {
	tab: CatalogTab;
	children: React.ReactNode;
}) {
	const { data, error } = useCatalog();
	const [params, setParams] = useCatalogParams();
	const [search, setSearch] = useState("");
	if (!data) {
		return error ? (
			<CatalogFrame>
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
			</CatalogFrame>
		) : (
			<CatalogLoading />
		);
	}
	const categories =
		tab === "bundles"
			? BUNDLE_CATEGORY_OPTIONS
			: getAvailableCategories(data.appItems);
	const category = categories.some((option) => option.value === params.category)
		? params.category
		: "all";
	return (
		<CatalogFrame>
			<ControlBar
				activeTab={tab}
				globalSearchQuery={search}
				onSearchQueryChange={setSearch}
				sortOrder={params.sort}
				onSortOrderChange={(value) =>
					setParams({ sort: value as typeof params.sort })
				}
				selectedCategory={category}
				onCategoryChange={(category) => setParams({ category })}
				categories={categories}
				stats={data.stats}
			/>
			<SearchContext.Provider value={search}>{children}</SearchContext.Provider>
		</CatalogFrame>
	);
}
