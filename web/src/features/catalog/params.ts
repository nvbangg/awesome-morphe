import { usePathname } from "next/navigation";
import {
	createSerializer,
	parseAsString,
	parseAsStringLiteral,
	useQueryState,
	useQueryStates,
} from "nuqs";
import { useCallback } from "react";
import type { RepositorySource } from "@/constants";
import type { Bundle } from "./types";

const APP_SORT_PARSER = parseAsStringLiteral([
	"default",
	"new",
	"updated",
	"patches",
	"alpha",
]).withDefault("default");
const BUNDLE_SORT_PARSER = parseAsStringLiteral([
	"default",
	"new",
	"updated",
	"stars",
	"apps",
	"patches",
	"alpha",
]).withDefault("default");
const APP_CATEGORY_PARSER = parseAsString.withDefault("all");
const BUNDLE_CATEGORY_PARSER = parseAsStringLiteral([
	"all",
	"official",
	"unofficial",
]).withDefault("all");
const modalParsers = {
	bundle: parseAsString.withDefault(""),
	app: parseAsString.withDefault(""),
	github: parseAsString.withDefault(""),
	gitlab: parseAsString.withDefault(""),
	codeberg: parseAsString.withDefault(""),
	patch: parseAsString.withDefault("").withOptions({ history: "replace" }),
	"test-bundle": parseAsString,
};
const serializeModalParams = createSerializer(modalParsers);
const CLEARED_MODAL_PARAMS = {
	bundle: "",
	app: "",
	github: "",
	gitlab: "",
	codeberg: "",
	patch: "",
} as const;

export type CatalogTab = "apps" | "bundles" | "whats-new";

export function useCatalogTab(): CatalogTab {
	const pathname = usePathname();
	return pathname === "/bundles"
		? "bundles"
		: pathname === "/whats-new"
			? "whats-new"
			: "apps";
}

function getBundleParams(bundle: Pick<Bundle, "id" | "source" | "repo">) {
	return {
		bundle: bundle.source && bundle.repo ? "" : bundle.id,
		github: bundle.source === "github" ? (bundle.repo ?? "") : "",
		gitlab: bundle.source === "gitlab" ? (bundle.repo ?? "") : "",
		codeberg: bundle.source === "codeberg" ? (bundle.repo ?? "") : "",
		app: "",
		patch: "",
	};
}

export function resolveRepoParam(params: {
	github: string;
	gitlab: string;
	codeberg: string;
}): { source: RepositorySource; repo: string } | null {
	if (params.github) return { source: "github", repo: params.github };
	if (params.gitlab) return { source: "gitlab", repo: params.gitlab };
	if (params.codeberg) return { source: "codeberg", repo: params.codeberg };
	return null;
}

export function useBrowseParams() {
	const isBundles = usePathname() === "/bundles";
	return useQueryStates(
		{
			sort: isBundles ? BUNDLE_SORT_PARSER : APP_SORT_PARSER,
			category: isBundles ? BUNDLE_CATEGORY_PARSER : APP_CATEGORY_PARSER,
		},
		{ history: "push" },
	);
}

export function useModalParams() {
	const [params, setParams] = useQueryStates(modalParsers, {
		history: "push",
	});
	const openApp = useCallback(
		(app: string) => setParams({ ...CLEARED_MODAL_PARAMS, app }),
		[setParams],
	);
	const openPatch = useCallback(
		(app: string, patch: string) =>
			setParams({ ...CLEARED_MODAL_PARAMS, app, patch }),
		[setParams],
	);
	const openBundle = useCallback(
		(bundle: Pick<Bundle, "id" | "source" | "repo">) =>
			setParams(getBundleParams(bundle)),
		[setParams],
	);
	const setPatchQuery = useCallback(
		(patch: string) => setParams({ patch }),
		[setParams],
	);
	const closeModal = useCallback(
		() => setParams(CLEARED_MODAL_PARAMS),
		[setParams],
	);
	return {
		params,
		openApp,
		openPatch,
		openBundle,
		setPatchQuery,
		closeModal,
	};
}

export function useIsTestBundleOpen(): boolean {
	const [param] = useQueryState("test-bundle", parseAsString);
	return param !== null;
}

export function setTestBundle(
	repository?: { source: RepositorySource; repoName: string } | null,
) {
	const href = serializeModalParams(
		`${window.location.pathname}${window.location.search}${window.location.hash}`,
		{
			...getBundleParams({
				id: "",
				source: repository?.source,
				repo: repository?.repoName,
			}),
			"test-bundle": repository === null ? null : "",
		},
	).replace(/([?&]test-bundle)=(?=&|#|$)/, "$1");
	window.history.replaceState(null, "", href);
}
