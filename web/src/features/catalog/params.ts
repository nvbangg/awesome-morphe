import {
	useLocation,
	useMatch,
	useNavigate,
	useSearchParams,
} from "react-router";
import { REPOSITORY_HOSTS, type RepositorySource } from "@/constants";
import type { Bundle } from "./types";

const DEFAULT_SORT = "default";
const ALL_CATEGORIES = "all";
const REPOSITORY_SOURCES = Object.keys(REPOSITORY_HOSTS) as RepositorySource[];
const COMMON_SORT_OPTIONS = {
	newest: { value: "new", label: "New" },
	updated: { value: "updated", label: "Recently updated" },
	patches: { value: "patches", label: "Most patches" },
	alphabetical: { value: "alpha", label: "Alphabetical" },
};
const APP_SORT_OPTIONS = [
	{ value: DEFAULT_SORT, label: "Most downloads" },
	...Object.values(COMMON_SORT_OPTIONS),
];
const BUNDLE_SORT_OPTIONS = [
	{ value: DEFAULT_SORT, label: "Hot" },
	COMMON_SORT_OPTIONS.newest,
	COMMON_SORT_OPTIONS.updated,
	{ value: "stars", label: "Most stars" },
	{ value: "apps", label: "Most apps" },
	COMMON_SORT_OPTIONS.patches,
	COMMON_SORT_OPTIONS.alphabetical,
];
const TEST_BUNDLE_PARAM = "test-bundle";
const CLEARED_MODAL_PARAMS = {
	bundle: null,
	app: null,
	github: null,
	gitlab: null,
	codeberg: null,
	patch: null,
};

export type CatalogTab = "apps" | "bundles" | "whats-new";

export function getSortOptions(tab: CatalogTab) {
	return tab === "bundles" ? BUNDLE_SORT_OPTIONS : APP_SORT_OPTIONS;
}

export function useCatalogTab(): CatalogTab {
	const bundles = useMatch("/bundles");
	const whatsNew = useMatch("/whats-new");
	return bundles ? "bundles" : whatsNew ? "whats-new" : "apps";
}

function useCatalogSearchParams() {
	const [searchParams] = useSearchParams();
	const { pathname, hash } = useLocation();
	const navigate = useNavigate();
	function updateParams(
		updates: Record<string, string | null>,
		replace = false,
	) {
		const nextParams = new URLSearchParams(searchParams);
		for (const [key, value] of Object.entries(updates)) {
			if (value === null) nextParams.delete(key);
			else nextParams.set(key, value);
		}
		const query = nextParams.toString();
		if (query === searchParams.toString()) return;
		const search = query.replace(/(^|&)test-bundle=(?=&|$)/, "$1test-bundle");
		void navigate({ pathname, search, hash }, { replace });
	}
	return [searchParams, updateParams] as const;
}

function getBundleParams({
	id,
	source,
	repo,
}: Pick<Bundle, "id" | "source" | "repo">) {
	return source && repo
		? { ...CLEARED_MODAL_PARAMS, [source]: repo }
		: { ...CLEARED_MODAL_PARAMS, bundle: id || null };
}

export function useBrowseParams(tab: CatalogTab) {
	const [searchParams, updateParams] = useCatalogSearchParams();
	const sort = searchParams.get("sort") ?? DEFAULT_SORT;
	const category = searchParams.get("category") ?? ALL_CATEGORIES;
	return {
		sort: getSortOptions(tab).some((option) => option.value === sort)
			? sort
			: DEFAULT_SORT,
		category,
		setSort: (value: string) =>
			updateParams({ sort: value === DEFAULT_SORT ? null : value }),
		setCategory: (value: string) =>
			updateParams({ category: value === ALL_CATEGORIES ? null : value }),
	};
}

export function useModalParams() {
	const [searchParams, updateParams] = useCatalogSearchParams();
	let repository: { source: RepositorySource; repo: string } | null = null;
	for (const source of REPOSITORY_SOURCES) {
		const repo = searchParams.get(source);
		if (repo) {
			repository = { source, repo };
			break;
		}
	}
	return {
		bundle: searchParams.get("bundle") ?? "",
		app: searchParams.get("app") ?? "",
		patch: searchParams.get("patch") ?? "",
		repository,
		isTestBundle: searchParams.has(TEST_BUNDLE_PARAM),
		openApp: (app: string) => updateParams({ ...CLEARED_MODAL_PARAMS, app }),
		openPatch: (app: string, patch: string) =>
			updateParams({ ...CLEARED_MODAL_PARAMS, app, patch: patch || null }),
		openBundle: (bundle: Pick<Bundle, "id" | "source" | "repo">) =>
			updateParams(getBundleParams(bundle)),
		setPatchQuery: (patch: string) =>
			updateParams({ patch: patch || null }, true),
		closeModal: () => updateParams(CLEARED_MODAL_PARAMS),
		setTestBundle: (
			nextRepository?: { source: RepositorySource; repoName: string } | null,
		) =>
			updateParams(
				{
					...getBundleParams({
						id: "",
						source: nextRepository?.source,
						repo: nextRepository?.repoName,
					}),
					[TEST_BUNDLE_PARAM]: nextRepository === null ? null : "",
				},
				true,
			),
	};
}
