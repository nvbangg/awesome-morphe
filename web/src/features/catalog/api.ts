import {
	queryOptions,
	useQueries,
	useQuery,
	useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { fetchJson, HttpError } from "@/lib/http";
import { buildCatalog, buildPatchRows } from "./model";
import { bundleDetailsSchema, catalogSchema } from "./schema";
import type { Bundle } from "./types";

const catalogQuery = queryOptions({
	queryKey: ["catalog"],
	queryFn: async ({ signal }) =>
		buildCatalog(catalogSchema.parse(await fetchJson("/catalog.json", signal))),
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
						bundleDetailsSchema.parse(
							await fetchJson(bundle.patchesUrl, signal),
						),
					select: (details) => buildPatchRows(bundle, details),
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
