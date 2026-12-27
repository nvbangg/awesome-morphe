import { useState } from "react";
import { CustomModal } from "@/components/common/CustomModal";
import type { PreviewBranch } from "@/constants";
import { BundleAppGroupsBody } from "@/features/catalog/BundleAppGroupsBody";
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

	const deepLink = getPreviewDeepLink(data, currentBranch);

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
				activeData={activeData}
				patchesByApp={data.branches[currentBranch]}
				searchQuery={searchQuery}
				onSearchChange={setSearchQuery}
			/>
		</CustomModal>
	);
}
