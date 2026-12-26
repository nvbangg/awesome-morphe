import { useState } from "react";
import { REPOSITORY_HOSTS } from "@/constants";
import { useCatalog } from "@/features/catalog/api";
import { useModalParams } from "@/features/catalog/params";
import { useTestBundle } from "./api";
import { parseRepository } from "./model";
import { TestBundleInputModal } from "./TestBundleInputModal";
import { TestBundleViewModal } from "./TestBundleViewModal";

export function TestBundleController() {
	const { data: catalog } = useCatalog();
	const { repository, setTestBundle } = useModalParams();
	const [inputError, setInputError] = useState("");
	const link = repository
		? `https://${REPOSITORY_HOSTS[repository.source]}/${repository.repo}`
		: "";
	const query = useTestBundle(link);
	const close = () => {
		setInputError("");
		setTestBundle(null);
	};
	if (!catalog) return null;
	if (query.isSuccess && !query.isFetching) {
		return (
			<TestBundleViewModal
				key={query.data.repoUrl}
				data={query.data}
				activeData={catalog}
				onClose={close}
			/>
		);
	}
	return (
		<TestBundleInputModal
			isOpen
			onClose={close}
			isLoading={query.isFetching}
			error={inputError || query.error?.message || ""}
			onSubmit={async (value) => {
				try {
					const repository = parseRepository(value);
					setInputError("");
					if (repository.repoUrl === link) await query.refetch();
					else setTestBundle(repository);
				} catch (error) {
					setInputError(
						error instanceof Error ? error.message : "Invalid repository URL.",
					);
				}
			}}
		/>
	);
}
