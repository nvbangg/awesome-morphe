import { buildCatalogIndex, buildIndexedPatchRows } from "./model";
import type { BundleDetailsArtifact, CatalogArtifact } from "./schema";
import type { ActiveData, Bundle, BundlePatches } from "./types";

export function buildCatalog(source: CatalogArtifact): ActiveData {
	const bundles: Bundle[] = source.bundles.map((bundle) => ({
		...bundle,
		repoDescription: bundle.repoDescription ?? "",
		avatarUrl: bundle.avatarUrl ?? "",
		stars: bundle.stars ?? 0,
	}));
	return buildCatalogIndex(bundles, source.store);
}

export function mapBundlePatches(
	bundle: Bundle,
	details: BundleDetailsArtifact,
): BundlePatches {
	return {
		appFirstSeen: details.appFirstSeen,
		appUpdates: details.appUpdates,
		rows: buildIndexedPatchRows(
			bundle.id,
			details.patches.map(({ isPreRelease, ...patch }) => ({
				...patch,
				isPatchPreRelease: Boolean(bundle.isPreRelease || isPreRelease),
			})),
			details.compatibilities,
		),
	};
}
