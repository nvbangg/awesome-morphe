import type { RepositorySource } from "@/constants";
import { buildNormalizedPatchRows } from "@/features/catalog/model";
import type { RowItem } from "@/features/catalog/types";
import { buildRawUrl, getRepositorySource } from "@/lib/repositories";
import { type TestBundleArtifact, testBundleSchema } from "./schema";

const REPOSITORY_PATH_SEGMENTS = 2;
const REPOSITORY_SEGMENT_PATTERN = /^[A-Za-z0-9._-]+$/;
const FETCH_TIMEOUT_MS = 30_000;
export const BRANCHES = ["main", "dev"] as const;

export interface TestBundleData {
	repoName: string;
	source: RepositorySource;
	repoUrl: string;
	branches: Record<string, RowItem[]>;
	availableBranches: string[];
}

export function parseRepository(input: string) {
	const url = new URL(input.trim());
	const source = getRepositorySource(url.hostname);
	if (
		url.protocol !== "https:" ||
		url.username ||
		url.password ||
		url.port ||
		!source
	) {
		throw new Error(
			"Enter an HTTPS GitHub, GitLab or Codeberg repository URL.",
		);
	}
	const segments = url.pathname.split("/").filter(Boolean);
	const project =
		source !== "gitlab"
			? segments.slice(0, REPOSITORY_PATH_SEGMENTS)
			: segments.slice(
					0,
					segments.indexOf("-") < 0 ? undefined : segments.indexOf("-"),
				);
	if (project.length < REPOSITORY_PATH_SEGMENTS)
		throw new Error("Invalid repository link format.");
	const repoName = project.join("/").replace(/\.git$/, "");
	const validatedSegments = repoName.split("/");
	if (
		validatedSegments.length < REPOSITORY_PATH_SEGMENTS ||
		validatedSegments.some(
			(segment) =>
				segment === "." ||
				segment === ".." ||
				!REPOSITORY_SEGMENT_PATTERN.test(segment),
		)
	) {
		throw new Error("Invalid repository link format.");
	}
	return {
		source,
		repoName,
		repoUrl: `https://${url.hostname}/${repoName}`,
	} as const;
}

async function fetchBranch(
	repository: ReturnType<typeof parseRepository>,
	branch: string,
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

function buildMainPatchesMap(rows: RowItem[]) {
	const mainPatches = new Map<string, Set<string>>();
	for (const { packageName, patchName } of rows) {
		let names = mainPatches.get(packageName);
		if (!names) {
			names = new Set();
			mainPatches.set(packageName, names);
		}
		names.add(patchName);
	}
	return mainPatches;
}

function buildTestRows(data: TestBundleArtifact | null, bundleId: string) {
	return buildNormalizedPatchRows(
		bundleId,
		(data?.patches ?? []).map((patch) => ({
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
	const [mainArtifact, devArtifact] = await Promise.all(
		BRANCHES.map((branch) => fetchBranch(repository, branch, signal)),
	);
	if (!mainArtifact && !devArtifact)
		throw new Error(
			"Could not find valid patches-list.json data in the repository.",
		);

	const previewId = `test-${repository.repoName}`;
	const mainRows = buildTestRows(mainArtifact, `${previewId}-main`);
	const mainPatches = buildMainPatchesMap(mainRows);
	const devRows = buildTestRows(devArtifact, `${previewId}-dev`).map((row) => ({
		...row,
		isPatchPreRelease: !mainPatches.get(row.packageName)?.has(row.patchName),
	}));
	const branches: Record<string, RowItem[]> = {};
	if (mainRows.length) branches.main = mainRows;
	if (devRows.length) branches.dev = devRows;

	const availableBranches = Object.keys(branches);
	if (!availableBranches.length)
		throw new Error(
			"Found patches-list.json, but no valid patches could be parsed.",
		);
	return { ...repository, branches, availableBranches };
}
