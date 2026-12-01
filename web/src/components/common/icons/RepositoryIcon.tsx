import { CodebergIcon } from "./CodebergIcon";
import { GitHubIcon } from "./GitHubIcon";
import { GitLabIcon } from "./GitLabIcon";

export function RepositoryIcon({
	source,
	className = "",
}: {
	source?: string;
	className?: string;
}) {
	const Icon =
		source === "gitlab"
			? GitLabIcon
			: source === "codeberg"
				? CodebergIcon
				: GitHubIcon;
	return (
		<Icon
			className={`${source === "gitlab" ? "text-warning" : "text-foreground"} ${className}`}
		/>
	);
}
