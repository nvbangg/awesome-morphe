import { AppDetail } from "./AppDetail";
import { BundleDetail } from "./BundleDetail";
import type { ActiveData } from "./types";

interface CatalogDetailsProps {
	app: string;
	bundle: string;
	activeData: ActiveData;
	searchQuery: string;
	onSearchChange: (query: string) => void;
	isWhatsNew: boolean;
}

export function CatalogDetails({ app, bundle, ...props }: CatalogDetailsProps) {
	return app ? (
		<AppDetail key={app} packageName={app} {...props} />
	) : (
		<BundleDetail key={bundle} bundleId={bundle} {...props} />
	);
}
