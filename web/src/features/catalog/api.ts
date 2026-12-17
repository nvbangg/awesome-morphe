import {
	queryOptions,
	useQueries,
	useQuery,
	useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { fetchJson, HttpError } from "@/lib/http";
import { buildCatalog, buildPatchRows } from "./model";
import type { BundleDetailsArtifact, CatalogArtifact } from "./schema";
import type { Bundle } from "./types";

function assertCatalogArtifact(data: unknown): CatalogArtifact {
	if (
		!data ||
		typeof data !== "object" ||
		!Array.isArray((data as CatalogArtifact).bundles) ||
		!(data as CatalogArtifact).store ||
		typeof (data as CatalogArtifact).store !== "object"
	) {
		throw new Error("Invalid catalog artifact");
	}
	return data as CatalogArtifact;
}

function assertBundleDetailsArtifact(data: unknown): BundleDetailsArtifact {
	if (
		!data ||
		typeof data !== "object" ||
		!Array.isArray((data as BundleDetailsArtifact).patches) ||
		!Array.isArray((data as BundleDetailsArtifact).compatibilities)
	) {
		throw new Error("Invalid bundle details artifact");
	}
	return data as BundleDetailsArtifact;
}

const catalogQuery = queryOptions({
	queryKey: ["catalog"],
	queryFn: async ({ signal }) =>
		buildCatalog(
			assertCatalogArtifact(await fetchJson("/catalog.json", signal)),
		),
	staleTime: Infinity,
	gcTime: Infinity,
});

export function useCatalog() {
	return useQuery(catalogQuery);
}

export function useBundlePatches(bundles: Bundle[]) {
	const client = useQueryClient();
	const recoveryAttempted = useRef(false);
	const queries = useMemo(
		() =>
			bundles.map((bundle) =>
				queryOptions({
					queryKey: ["bundle-patches", bundle.patchesUrl],
					queryFn: async ({ signal }) =>
						assertBundleDetailsArtifact(
							await fetchJson(bundle.patchesUrl, signal),
						),
					select: (details) => ({
						details,
						rows: buildPatchRows(bundle, details),
					}),
					staleTime: Infinity,
					retry: false,
				}),
			),
		[bundles],
	);
	const results = useQueries({ queries });
	const missingFile = results.some(
		(result) =>
			result.error instanceof HttpError && result.error.status === 404,
	);
	useEffect(() => {
		if (missingFile && !recoveryAttempted.current) {
			recoveryAttempted.current = true;
			void client.refetchQueries({
				queryKey: catalogQuery.queryKey,
				exact: true,
			});
		}
	}, [client, missingFile]);
	return results;
}
