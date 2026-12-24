import { LoaderCircle } from "lucide-react";
import { Badge } from "@/components/common/Badge";
import { SearchInput } from "@/components/common/SearchInput";

interface ModalSearchBarProps {
	value: string;
	onChange: (value: string) => void;
	count: number;
	label: string;
	placeholder?: string;
	isLoadingPatches?: boolean;
}

export function ModalSearchBar({
	value,
	onChange,
	count,
	label,
	placeholder = "Search patches...",
	isLoadingPatches = false,
}: ModalSearchBarProps) {
	const pluralSuffix = count === 1 ? "" : label.endsWith("s") ? "es" : "s";
	const displayLabel = `${count} ${label}${pluralSuffix}`;

	return (
		<div className="flex items-center gap-3">
			<SearchInput
				id="patch-search"
				placeholder={placeholder}
				value={value}
				onChange={onChange}
				className="flex-1 min-w-0"
			/>
			<Badge variant="count" className="gap-1.5">
				{isLoadingPatches && (
					<span role="status">
						<LoaderCircle
							aria-hidden="true"
							className="size-3.5 motion-safe:animate-spin"
						/>
						<span className="sr-only">Loading patches...</span>
					</span>
				)}
				{displayLabel}
			</Badge>
		</div>
	);
}
