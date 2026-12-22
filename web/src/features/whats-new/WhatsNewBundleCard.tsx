import { Badge } from "@/components/common/Badge";
import { BundleAvatar } from "@/components/common/ItemAvatar";
import { RepositoryIcon } from "@/components/common/icons/RepositoryIcon";
import { getAppMeta } from "@/features/catalog/helpers";
import type { AppNameMeta, Bundle } from "@/features/catalog/types";
import type {
	WhatsNewAppChange,
	WhatsNewBundleChange,
} from "@/features/whats-new/schema";
import { WhatsNewAppCard } from "./WhatsNewAppCard";

interface WhatsNewBundleCardProps {
	bundle: Bundle;
	bundleData: WhatsNewBundleChange;
	appEntries: [string, WhatsNewAppChange][];
	namesMap: Record<string, AppNameMeta>;
	onBundleClick: (bundleId: string) => void;
	onAppClick: (packageName: string) => void;
	onPatchClick: (packageName: string, patchName: string) => void;
}

export function WhatsNewBundleCard({
	bundle,
	bundleData,
	appEntries,
	namesMap,
	onBundleClick,
	onAppClick,
	onPatchClick,
}: WhatsNewBundleCardProps) {
	const isBundleNew = !!bundleData.isNew;
	const repoLabel =
		bundle.source && bundle.repo
			? bundle.repo
			: bundle.repoUrl.replace(/^https?:\/\//, "");

	return (
		<div className="border border-divider rounded-2xl overflow-hidden shadow-2xs bg-background">
			<button
				type="button"
				onClick={() => onBundleClick(bundle.id)}
				className="w-full flex items-center justify-between gap-3 p-3 bg-primary/5 dark:bg-primary/10 border-b border-primary/10 dark:border-primary/20 text-left outline-none transition-colors group cursor-pointer"
				title="Open bundle details"
			>
				<div className="flex items-center gap-2.5 min-w-0">
					<BundleAvatar src={bundle.avatarUrl} size="md" />
					<div className="flex flex-col min-w-0">
						<div className="flex items-center gap-2 text-base font-semibold text-foreground group-hover:text-primary transition-colors min-w-0">
							<span className="truncate">{bundle.name}</span>
							{isBundleNew && <Badge variant="new" />}
						</div>
						<span className="inline-flex items-center gap-1.5 text-xs font-medium text-primary dark:text-secondary truncate">
							{bundle.source && (
								<RepositoryIcon
									source={bundle.source}
									className="size-3.5 shrink-0"
								/>
							)}
							<span className="truncate">{repoLabel}</span>
						</span>
					</div>
				</div>
			</button>

			{appEntries.length > 0 && (
				<div className="p-2.5 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5">
					{appEntries.map(([packageName, appData]) => {
						const meta = getAppMeta(packageName, namesMap);
						const isAppNew = !isBundleNew && !!appData.isNew;

						return (
							<WhatsNewAppCard
								key={packageName}
								packageName={packageName}
								appData={appData}
								appName={meta.appName}
								icon={meta.appIcon || null}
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
