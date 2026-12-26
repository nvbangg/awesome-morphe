import { useQuery } from "@tanstack/react-query";
import { PREVIEW_BRANCHES, type PreviewBranch } from "@/constants";
import { buildNormalizedPatchRows } from "@/features/catalog/model";
import type { RowItem } from "@/features/catalog/types";
import { buildRawUrl } from "@/lib/repositories";
import { buildPreview, parseRepository, type TestBundleData } from "./model";
import { type TestBundleArtifact, testBundleSchema } from "./schema";

const FETCH_TIMEOUT_MS = 30_000;

async function fetchBranch(
	repository: ReturnType<typeof parseRepository>,
	branch: PreviewBranch,
	signal?: AbortSignal,
) {
	const { source, repoName } = repository;
	const primaryUrl = buildRawUrl(source, repoName, branch, "patches-list.json");
	const urls =
		source === "gitlab"
			? [
					primaryUrl,
					`https://gitlab.com/${repoName}/-/raw/${branch}/patches-list.json`,
				]
			: [primaryUrl];
	for (const url of urls) {
		const timeoutSignal = AbortSignal.timeout(FETCH_TIMEOUT_MS);
		const requestSignal = signal
			? AbortSignal.any([signal, timeoutSignal])
			: timeoutSignal;
		try {
			const response = await fetch(url, {
				cache: "no-store",
				signal: requestSignal,
			});
			if (!response.ok) continue;
			const parsed = testBundleSchema.safeParse(await response.json());
			if (parsed.success) return parsed.data;
		} catch (error) {
			if (signal?.aborted) throw error;
		}
	}
	return null;
}

function buildTestRows(data: TestBundleArtifact, bundleId: string) {
	return buildNormalizedPatchRows(
		bundleId,
		data.patches.map((patch) => ({
			...patch,
			isPatchPreRelease: false,
		})),
	);
}

export async function fetchTestBundle(
	input: string,
	signal?: AbortSignal,
): Promise<TestBundleData> {
	const repository = parseRepository(input);
	const artifacts = await Promise.all(
		PREVIEW_BRANCHES.map(
			async (branch) =>
				[branch, await fetchBranch(repository, branch, signal)] as const,
		),
	);
	if (artifacts.every(([, artifact]) => !artifact))
		throw new Error(
			"Could not find valid patches-list.json data in the repository.",
		);

	const previewId = `test-${repository.repoName}`;
	const branchRows: Partial<Record<PreviewBranch, RowItem[]>> = {};
	for (const [branch, artifact] of artifacts) {
		if (artifact) {
			branchRows[branch] = buildTestRows(artifact, `${previewId}-${branch}`);
		}
	}
	return buildPreview(repository, branchRows);
}

export function useTestBundle(link: string) {
	return useQuery({
		queryKey: ["test-bundle", link],
		queryFn: ({ signal }) => fetchTestBundle(link, signal),
		enabled: Boolean(link),
		retry: false,
		refetchOnWindowFocus: false,
		refetchOnReconnect: false,
	});
}
