import { REPOSITORY_HOSTS, type RepositorySource } from "../constants/index.ts";

export const GIT_HOSTS = {
	github: {
		host: REPOSITORY_HOSTS.github,
		api: "github",
		branchPath: "tree",
	},
	gitlab: {
		host: REPOSITORY_HOSTS.gitlab,
		api: "gitlab",
		branchPath: "-/tree",
	},
	codeberg: {
		host: REPOSITORY_HOSTS.codeberg,
		api: "gitea",
		branchPath: "src/branch",
	},
	gitea: {
		host: "gitea.com",
		api: "gitea",
		branchPath: "src/branch",
	},
	gitdab: {
		host: "gitdab.com",
		api: "gitea",
		branchPath: "src/branch",
	},
} as const;

export type GitHostKey = keyof typeof GIT_HOSTS;

export function isSupportedSource(source: string): source is RepositorySource {
	return Object.hasOwn(REPOSITORY_HOSTS, source);
}

export function getRepositorySource(
	hostname: string,
): RepositorySource | undefined {
	return (Object.keys(REPOSITORY_HOSTS) as RepositorySource[]).find(
		(source) => REPOSITORY_HOSTS[source] === hostname,
	);
}

export function buildRawUrl(
	source: GitHostKey,
	repo: string,
	branch: string,
	file: string,
): string {
	const { host, api } = GIT_HOSTS[source];
	if (api === "github")
		return `https://raw.githubusercontent.com/${repo}/${branch}/${file}`;
	if (api === "gitea")
		return `https://${host}/api/v1/repos/${repo}/raw/${file}?ref=${encodeURIComponent(branch)}`;
	return `https://${host}/api/v4/projects/${encodeURIComponent(repo)}/repository/files/${encodeURIComponent(file)}/raw?ref=${encodeURIComponent(branch)}`;
}

export function buildMorpheDeepLink(
	source: RepositorySource,
	repo: string,
	isPreRelease: boolean | undefined,
	branch = "dev",
): string {
	if (!repo) return "";
	const target =
		isPreRelease && branch !== "main"
			? `${repo}/${GIT_HOSTS[source].branchPath}/${branch}`
			: repo;
	return `https://morphe.software/add-source?${source}=${target}`;
}
