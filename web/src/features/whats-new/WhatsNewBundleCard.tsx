import { Badge } from "@/components/common/Badge";
import { BundleAvatar } from "@/components/common/ItemAvatar";
import { RepositoryIcon } from "@/components/common/icons/RepositoryIcon";
import { getAppMeta } from "@/features/catalog/helpers";
import type { ActiveData } from "@/features/catalog/types";
import type {
	WhatsNewAppChange,
	WhatsNewBundleChange,
} from "@/features/whats-new/schema";
import { WhatsNewAppCard } from "./WhatsNewAppCard";

interface WhatsNewBundleCardProps {
	bundleId: string;
	bundleData: WhatsNewBundleChange;
	appEntries: [string, WhatsNewAppChange][];
	activeData: ActiveData | null;
	onBundleClick: (bundleId: string) => void;
	onAppClick: (packageName: string) => void;
	onPatchClick: (packageName: string, patchName: string) => void;
}

export function WhatsNewBundleCard({
	bundleId,
	bundleData,
	appEntries,
	activeData,
	onBundleClick,
	onAppClick,
	onPatchClick,
}: WhatsNewBundleCardProps) {
	const bundle = activeData?.bundleMap[bundleId];
	const repoUrl = bundle?.repoUrl ?? bundleData.repoUrl;
	const repositoryPath = new URL(repoUrl).pathname.slice(1);
	const source = bundle?.source;

	const displayName =
		bundle?.name || repositoryPath.split("/").at(-1) || repositoryPath;
	const isBundleNew = !!bundleData.isNew;

	return (
		<div className="border border-divider rounded-2xl overflow-hidden shadow-2xs bg-background">
			<button
				type="button"
				onClick={() => onBundleClick(bundleId)}
				className="w-full flex items-center justify-between gap-3 p-3 bg-primary/5 dark:bg-primary/10 border-b border-primary/10 dark:border-primary/20 text-left outline-none transition-colors group cursor-pointer"
				title="Open bundle details"
			>
				<div className="flex items-center gap-2.5 min-w-0">
					<BundleAvatar src={bundle?.avatarUrl} size="md" />
					<div className="flex flex-col min-w-0">
						<div className="flex items-center gap-2 text-base font-semibold text-foreground group-hover:text-primary transition-colors min-w-0">
							<span className="truncate">{displayName}</span>
							{isBundleNew && <Badge variant="new" />}
						</div>
						<span className="inline-flex items-center gap-1.5 text-xs font-medium text-primary dark:text-secondary truncate">
							{source && (
								<RepositoryIcon source={source} className="size-3.5 shrink-0" />
							)}
							<span className="truncate">
								{source ? repositoryPath : repoUrl.replace(/^https?:\/\//, "")}
							</span>
						</span>
					</div>
				</div>
			</button>

			{appEntries.length > 0 && (
				<div className="p-2.5 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5">
					{appEntries.map(([packageName, appData]) => {
						const meta = activeData
							? getAppMeta(packageName, activeData.namesMap)
							: null;
						const icon = meta?.appIcon || null;
						const appName = appData.appName || meta?.appName || packageName;
						const isAppNew = !isBundleNew && !!appData.isNew;

						return (
							<WhatsNewAppCard
								key={packageName}
								packageName={packageName}
								appData={appData}
								appName={appName}
								icon={icon}
								isAppNew={isAppNew}
								onAppClick={onAppClick}
								onPatchClick={onPatchClick}
							/>
						);
					})}
				</div>
			)}
		</div>
	);
}
