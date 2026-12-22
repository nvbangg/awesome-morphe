import { useMemo, useState } from "react";
import { CustomModal } from "@/components/common/CustomModal";
import { BundleAppGroupsBody } from "@/features/catalog/BundleAppGroupsBody";
import { groupPatchesByApp } from "@/features/catalog/search";
import type { ActiveData } from "@/features/catalog/types";
import { buildMorpheDeepLink } from "@/lib/repositories";
import { BRANCHES, type TestBundleData } from "./api";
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
	const [selectedBranch, setSelectedBranch] = useState<string | null>(null);

	const currentBranch =
		selectedBranch && data.availableBranches.includes(selectedBranch)
			? selectedBranch
			: data.availableBranches.includes("main")
				? "main"
				: data.availableBranches[0] || "main";

	const currentRows = data.branches[currentBranch] ?? [];
	const deepLink = buildMorpheDeepLink(
		data.source,
		data.repoName,
		currentBranch === "dev",
	);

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
				branches={BRANCHES}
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
