"use client";

import { TriangleAlert } from "lucide-react";
import dynamic from "next/dynamic";
import {
	createContext,
	type ReactNode,
	useContext,
	useMemo,
	useState,
} from "react";
import { SkeletonGrid } from "@/components/common/CardGrid";
import { useCatalog } from "./api";
import { CatalogDialog } from "./CatalogDialog";
import { ControlBar, ControlBarSkeleton } from "./ControlBar";
import {
	type CatalogTab,
	useBrowseParams,
	useCatalogTab,
	useIsTestBundleOpen,
	useModalParams,
} from "./params";
import type { ActiveData, Bundle } from "./types";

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

interface ModalActions {
	openApp: (app: string) => void;
	openPatch: (app: string, patch: string) => void;
	openBundle: (bundle: Pick<Bundle, "id" | "source" | "repo">) => void;
}

const CatalogContext = createContext<CatalogContextValue | null>(null);
const ModalActionsContext = createContext<ModalActions | null>(null);
const TestBundleController = dynamic(() =>
	import("@/features/test-bundle/TestBundleController").then(
		(module) => module.TestBundleController,
	),
);

export function useCatalogContext(): CatalogContextValue {
	const context = useContext(CatalogContext);
	if (!context) {
		throw new Error("useCatalogContext must be used inside CatalogShell");
	}
	return context;
}

export function useModalActions(): ModalActions {
	const context = useContext(ModalActionsContext);
	if (!context) {
		throw new Error("useModalActions must be used inside CatalogShell");
	}
	return context;
}

function ModalActionsProvider({ children }: { children: ReactNode }) {
	const { openApp, openBundle, openPatch } = useModalParams();
	const actions = useMemo(
		() => ({ openApp, openBundle, openPatch }),
		[openApp, openBundle, openPatch],
	);
	return (
		<ModalActionsContext.Provider value={actions}>
			{children}
		</ModalActionsContext.Provider>
	);
}

export function CatalogShell({ children }: { children: React.ReactNode }) {
	const tab = useCatalogTab();
	const isTestBundleOpen = useIsTestBundleOpen();
	return (
		<ModalActionsProvider>
			<CatalogContent key={tab} tab={tab}>
				{children}
			</CatalogContent>
			<CatalogDialog isWhatsNew={tab === "whats-new"} />
			{isTestBundleOpen && <TestBundleController />}
		</ModalActionsProvider>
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
	const [params, setParams] = useBrowseParams();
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
		tab === "bundles" ? BUNDLE_CATEGORY_OPTIONS : data.categories;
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
				onCategoryChange={(nextCategory) =>
					setParams({ category: nextCategory })
				}
				categories={categories}
				stats={data.stats}
			/>
			<CatalogContext.Provider
				value={{ data, search, sort: params.sort, category }}
			>
				{children}
			</CatalogContext.Provider>
		</CatalogFrame>
	);
}
