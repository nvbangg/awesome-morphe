import { RepositoryIcon } from "@/components/common/icons/RepositoryIcon";

interface RepoLinkProps {
	repo?: string;
	repoUrl?: string;
	source?: string;
	className?: string;
}

export function RepoLink({
	repo,
	repoUrl,
	source,
	className = "",
}: RepoLinkProps) {
	if (!repoUrl) return null;

	const tooltipTitle = source
		? `${source === "gitlab" ? "GitLab" : source === "codeberg" ? "Codeberg" : "GitHub"} Repository`
		: "Repository";

	return (
		<a
			href={repoUrl}
			target="_blank"
			title={tooltipTitle}
			onClick={(event) => event.stopPropagation()}
			className={`text-xs text-primary hover:underline font-medium dark:text-secondary inline-flex items-center gap-1.5 min-h-6 mt-0.5 max-w-full w-fit self-start ${className}`}
			rel="noopener"
		>
			{source && (
				<RepositoryIcon source={source} className="size-3.5 shrink-0" />
			)}
			<span className="break-all whitespace-normal min-w-0">
				{repo || repoUrl.replace(/^https?:\/\//, "")}
			</span>
		</a>
	);
}
