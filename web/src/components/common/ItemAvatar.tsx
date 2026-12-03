import { type LucideIcon, Package, Smartphone } from "lucide-react";
import { useState } from "react";

type AvatarSize = "sm" | "md" | "lg";

interface AvatarProps {
	src?: string | null;
	size?: AvatarSize;
	className?: string;
}

const sizeConfig: Record<AvatarSize, { container: string; icon: string }> = {
	sm: { container: "size-6 rounded-md", icon: "size-3" },
	md: { container: "size-10 rounded-xl", icon: "size-5" },
	lg: { container: "size-14 rounded-2xl", icon: "size-8" },
};

interface BaseAvatarProps extends AvatarProps {
	fallbackIcon: LucideIcon;
}

function BaseAvatar({
	src,
	size = "md",
	className = "",
	fallbackIcon: Icon,
}: BaseAvatarProps) {
	const [hasError, setHasError] = useState(false);
	const [prevSrc, setPrevSrc] = useState(src);

	if (src !== prevSrc) {
		setPrevSrc(src);
		setHasError(false);
	}

	const { container, icon } = sizeConfig[size];

	if (src && !hasError) {
		return (
			<img
				src={src}
				referrerPolicy="no-referrer"
				alt=""
				aria-hidden="true"
				onError={() => setHasError(true)}
				className={`${container} border border-divider bg-card object-cover shrink-0 select-none ${className}`}
				loading="lazy"
				decoding="async"
			/>
		);
	}

	return (
		<div
			className={`${container} border border-divider bg-card flex items-center justify-center shrink-0 select-none ${className}`}
			aria-hidden="true"
		>
			<Icon className={`${icon} text-foreground-subtle`} />
		</div>
	);
}

export function AppAvatar(props: AvatarProps) {
	return <BaseAvatar fallbackIcon={Smartphone} {...props} />;
}

export function BundleAvatar(props: AvatarProps) {
	return <BaseAvatar fallbackIcon={Package} {...props} />;
}
