import { GooglePlayButton } from "@/components/common/ActionButtons";
import { Badge } from "@/components/common/Badge";
import { AppAvatar } from "@/components/common/ItemAvatar";
import { PackageNameCopy } from "@/components/common/PackageNameCopy";
import { MIN_DISPLAY_INSTALLS } from "@/constants";
import type { AppItem } from "@/features/catalog/types";
import { useCopy } from "@/hooks/useCopy";
import { isNew } from "@/lib/formatters";

interface AppCardProps {
	appItem: AppItem;
	onClick?: (packageName: string) => void;
	referenceTime?: number;
}

export function AppCard({ appItem, onClick, referenceTime }: AppCardProps) {
	const { copiedText, copyToClipboard } = useCopy();
	const showGooglePlay = appItem.isOnGooglePlay;

	return (
		<div className="relative isolate cursor-pointer p-5 md:p-4 flex flex-col gap-4 md:gap-3 border border-divider rounded-2xl transition-all hover:border-primary hover:shadow-md hover:-translate-y-0.5 h-full bg-card">
			<button
				type="button"
				aria-label={appItem.appName}
				disabled={!onClick}
				onClick={() => onClick?.(appItem.packageName)}
				className="absolute inset-0 z-10 rounded-[inherit] cursor-pointer"
			/>
			<div className="flex items-center gap-3.5">
				<AppAvatar src={appItem.appIcon} size="lg" />

				<div className="flex-1 min-w-0 flex flex-col justify-center">
					<div className="text-base font-bold text-foreground mb-0.5 whitespace-normal wrap-break-word">
						<span>{appItem.appName}</span>
						{isNew(appItem.firstSeen, referenceTime) && (
							<Badge variant="new" className="ml-1.5" />
						)}
						{appItem.isPreRelease && (
							<Badge variant="prerelease" className="ml-1.5" />
						)}
						{showGooglePlay && appItem.installs >= MIN_DISPLAY_INSTALLS && (
							<Badge
								variant="downloads"
								value={appItem.installs}
								className="ml-1.5"
							/>
						)}
					</div>
					<PackageNameCopy
						className="relative z-20"
						packageName={appItem.packageName}
						copiedText={copiedText}
						copyToClipboard={copyToClipboard}
					/>
				</div>
			</div>

			<div className="flex-1">
				<p className="text-sm text-foreground-muted leading-relaxed line-clamp-2">
					{appItem.description}
				</p>
			</div>

			<div className="flex flex-wrap items-center justify-between gap-2 mt-auto w-full">
				<Badge variant="category" className="truncate max-w-[60%]">
					{appItem.category}
				</Badge>

				{showGooglePlay && (
					<GooglePlayButton
						packageName={appItem.packageName}
						appName={appItem.appName}
						className="relative z-20 ml-auto"
					/>
				)}
			</div>
		</div>
	);
}
