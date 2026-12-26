import { useMemo, useState } from "react";
import { CustomModal } from "@/components/common/CustomModal";
import type { PreviewBranch } from "@/constants";
import { BundleAppGroupsBody } from "@/features/catalog/BundleAppGroupsBody";
import { groupPatchesByApp } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import {
	getPreviewDeepLink,
	resolvePreviewBranch,
	type TestBundleData,
} from "./model";
import { TestBundleViewModalHeader } from "./TestBundleViewModalHeader";

interface TestBundleViewModalProps {
	onClose: () => void;
	data: TestBundleData;
	activeData: ActiveData;
}

export function TestBundleViewModal({
	onClose,
	data,
	activeData,
}: TestBundleViewModalProps) {
	const [searchQuery, setSearchQuery] = useState("");
	const [selectedBranch, setSelectedBranch] = useState<PreviewBranch | null>(
		null,
	);

	const currentBranch = resolvePreviewBranch(
		data.availableBranches,
		selectedBranch,
	);

	const currentRows = data.branches[currentBranch] ?? [];
	const deepLink = getPreviewDeepLink(data, currentBranch);

	const appGroups = useMemo(
		() => groupPatchesByApp(currentRows, activeData, searchQuery),
		[currentRows, activeData, searchQuery],
	);

	const uniqueAppCount = useMemo(
		() => new Set(currentRows.map((row) => row.packageName)).size,
		[currentRows],
	);

	return (
		<CustomModal
			isOpen
			onClose={onClose}
			maxWidth="max-w-4xl"
			label={data.repoUrl}
			focusPopup
		>
			<TestBundleViewModalHeader
				repoUrl={data.repoUrl}
				availableBranches={data.availableBranches}
				currentBranch={currentBranch}
				setCurrentBranch={setSelectedBranch}
				deepLink={deepLink}
			/>
			<BundleAppGroupsBody
				key={currentBranch}
				appGroups={appGroups}
				appCount={uniqueAppCount}
				searchQuery={searchQuery}
				onSearchChange={setSearchQuery}
			/>
		</CustomModal>
	);
}
