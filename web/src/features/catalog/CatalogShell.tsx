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
import { CardGrid, SkeletonGrid } from "@/components/common/CardGrid";
import { WhatsNewHeader } from "@/features/whats-new/WhatsNewHeader";
import { WhatsNewList } from "@/features/whats-new/WhatsNewList";
import { AppCard } from "./AppCard";
import { useCatalog } from "./api";
import { BundleCard } from "./BundleCard";
import { CatalogDialog } from "./CatalogDialog";
import { ControlBar, ControlBarSkeleton } from "./ControlBar";
import {
	type CatalogTab,
	useBrowseParams,
	useCatalogTab,
	useIsTestBundleOpen,
	useModalParams,
} from "./params";
import type { ActiveData, Bundle, CatalogPreviewData } from "./types";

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
	whatsNewPreview: CatalogPreviewData["whatsNew"];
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

export function CatalogShell({
	children,
	preview,
}: {
	children: React.ReactNode;
	preview: CatalogPreviewData;
}) {
	const tab = useCatalogTab();
	const isTestBundleOpen = useIsTestBundleOpen();
	return (
		<ModalActionsProvider>
			<CatalogContent key={tab} tab={tab} preview={preview}>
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

export function CatalogLoading({
	preview,
	filterAware = false,
}: {
	preview?: CatalogPreviewData;
	filterAware?: boolean;
}) {
	const tab = useCatalogTab();
	return (
		<CatalogFrame>
			<ControlBarSkeleton
				activeTab={tab}
				stats={preview?.stats}
				filterAware={filterAware}
			/>
			<p role="status" className="sr-only">
				Loading catalog...
			</p>
			{preview && tab === "whats-new" ? (
				<div className="my-3" aria-busy="true">
					<WhatsNewHeader />
					<WhatsNewList entries={preview.whatsNew} />
				</div>
			) : preview ? (
				<>
					<div
						aria-busy="true"
						className={filterAware ? "catalog-preview-default" : undefined}
					>
						<CardGrid>
							{tab === "apps"
								? preview.appItems.map((appItem) => (
										<AppCard
											key={appItem.packageName}
											appItem={appItem}
											referenceTime={preview.generatedAt}
										/>
									))
								: preview.bundles.map((bundleItem) => (
										<BundleCard
											key={bundleItem.id}
											bundleItem={bundleItem}
											referenceTime={preview.generatedAt}
										/>
									))}
						</CardGrid>
					</div>
					{filterAware && (
						<div className="catalog-preview-filtered">
							<SkeletonGrid />
						</div>
					)}
				</>
			) : (
				<SkeletonGrid />
			)}
		</CatalogFrame>
	);
}

function CatalogContent({
	tab,
	children,
	preview,
}: {
	tab: CatalogTab;
	children: React.ReactNode;
	preview: CatalogPreviewData;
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
			<CatalogLoading
				preview={
					tab === "whats-new" ||
					(params.sort === "default" && params.category === "all")
						? preview
						: undefined
				}
			/>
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
				value={{
					data,
					search,
					sort: params.sort,
					category,
					whatsNewPreview: preview.whatsNew,
				}}
			>
				{children}
			</CatalogContext.Provider>
		</CatalogFrame>
	);
}
