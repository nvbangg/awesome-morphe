interface PatchLoadStateProps {
	isPending?: boolean;
	error: Error | null;
	onRetry: () => void;
}

export function PatchLoadState({
	isPending,
	error,
	onRetry,
}: PatchLoadStateProps) {
	if (isPending)
		return (
			<p role="status" className="p-4 text-sm text-foreground-muted">
				Loading patches...
			</p>
		);
	if (!error) return null;
	return (
		<div role="alert" className="p-4 text-sm text-warning">
			Could not load patches.{" "}
			<button
				type="button"
				onClick={onRetry}
				className="font-semibold underline cursor-pointer"
			>
				Retry
			</button>
		</div>
	);
}
