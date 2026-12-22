"use client";

import { BundleGrid } from "./BundleGrid";
import { useCatalogContext, useModalActions } from "./CatalogShell";
import { setTestBundle } from "./params";

export function BundlesView() {
	const { data, search, sort, category } = useCatalogContext();
	const { openBundle } = useModalActions();
	return (
		<>
			<div className="text-sm sm:text-base text-foreground-muted mb-4 px-1 text-right">
				Bundle not found?{" "}
				<button
					type="button"
					onClick={() => setTestBundle()}
					className="font-semibold text-primary hover:underline hover:opacity-80 transition-opacity cursor-pointer"
				>
					Test bundle
				</button>
				{" | "}
				<a
					href="https://github.com/nvbangg/awesome-morphe/issues/new?template=add-bundle.yml"
					target="_blank"
					className="font-semibold text-primary hover:underline hover:opacity-80 transition-opacity"
					rel="noopener"
				>
					Submit bundle
				</a>
			</div>
			<BundleGrid
				activeData={data}
				sortOrder={sort}
				selectedCategory={category}
				globalSearch={search}
				onBundleClick={(bundleId) => {
					const bundle = Object.hasOwn(data.bundleMap, bundleId)
						? data.bundleMap[bundleId]
						: undefined;
					if (bundle) openBundle(bundle);
				}}
			/>
		</>
	);
}
