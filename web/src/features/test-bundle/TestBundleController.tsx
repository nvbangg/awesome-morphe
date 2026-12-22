"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { REPOSITORY_HOSTS } from "@/constants";
import { useCatalog } from "@/features/catalog/api";
import {
	resolveRepoParam,
	setTestBundle,
	useModalParams,
} from "@/features/catalog/params";
import { fetchTestBundle, parseRepository } from "./api";
import { TestBundleInputModal } from "./TestBundleInputModal";
import { TestBundleViewModal } from "./TestBundleViewModal";

export function TestBundleController() {
	const { data: catalog } = useCatalog();
	const { params } = useModalParams();
	const [inputError, setInputError] = useState("");
	const repoParam = resolveRepoParam(params);
	const link = repoParam
		? `https://${REPOSITORY_HOSTS[repoParam.source]}/${repoParam.repo}`
		: "";
	const query = useQuery({
		queryKey: ["test-bundle", link],
		queryFn: ({ signal }) => fetchTestBundle(link, signal),
		enabled: Boolean(link),
		retry: false,
		refetchOnWindowFocus: false,
		refetchOnReconnect: false,
	});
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
