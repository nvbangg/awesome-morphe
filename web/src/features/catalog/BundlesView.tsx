import { BundleGrid } from "./BundleGrid";
import { useCatalogContext } from "./CatalogShell";
import { useModalParams } from "./params";

export function BundlesView() {
	const { data, search, sort, category } = useCatalogContext();
	const { openBundle, setTestBundle } = useModalParams();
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
				onBundleClick={openBundle}
			/>
		</>
	);
}
