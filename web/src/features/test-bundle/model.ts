import {
	PREVIEW_BRANCHES,
	type PreviewBranch,
	type RepositorySource,
} from "@/constants";
import { groupPatchRows } from "@/features/catalog/model";
import type { PatchesByApp, RowItem } from "@/features/catalog/types";
import { buildMorpheDeepLink, getRepositorySource } from "@/lib/repositories";

const DEFAULT_PREVIEW_BRANCH: PreviewBranch = "main";
const PRERELEASE_PREVIEW_BRANCH: PreviewBranch = "dev";
const REPOSITORY_PATH_SEGMENTS = 2;
const REPOSITORY_SEGMENT_PATTERN = /^[A-Za-z0-9._-]+$/;

export interface TestBundleData {
	repoName: string;
	source: RepositorySource;
	repoUrl: string;
	branches: Partial<Record<PreviewBranch, PatchesByApp>>;
	availableBranches: PreviewBranch[];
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

export function buildPreview(
	repository: ReturnType<typeof parseRepository>,
	rawBranches: Partial<Record<PreviewBranch, RowItem[]>>,
): TestBundleData {
	const mainRows = rawBranches[DEFAULT_PREVIEW_BRANCH] ?? [];
	const mainPatches = buildMainPatchesMap(mainRows);
	const branches: TestBundleData["branches"] = {};
	const availableBranches: PreviewBranch[] = [];
	for (const branch of PREVIEW_BRANCHES) {
		const rows = rawBranches[branch];
		if (!rows?.length) continue;
		branches[branch] = groupPatchRows(
			branch === PRERELEASE_PREVIEW_BRANCH
				? rows.map((row) => ({
						...row,
						isPatchPreRelease: !mainPatches
							.get(row.packageName)
							?.has(row.patchName),
					}))
				: rows,
		);
		availableBranches.push(branch);
	}
	if (!availableBranches.length)
		throw new Error(
			"Found patches-list.json, but no valid patches could be parsed.",
		);
	return { ...repository, branches, availableBranches };
}

export function resolvePreviewBranch(
	availableBranches: readonly PreviewBranch[],
	selectedBranch: PreviewBranch | null,
): PreviewBranch {
	if (selectedBranch && availableBranches.includes(selectedBranch)) {
		return selectedBranch;
	}
	if (availableBranches.includes(DEFAULT_PREVIEW_BRANCH)) {
		return DEFAULT_PREVIEW_BRANCH;
	}
	return availableBranches[0] ?? DEFAULT_PREVIEW_BRANCH;
}

export function getPreviewDeepLink(
	data: Pick<TestBundleData, "source" | "repoName">,
	branch: PreviewBranch,
): string {
	return buildMorpheDeepLink(
		data.source,
		data.repoName,
		branch === PRERELEASE_PREVIEW_BRANCH,
	);
}
