"use client";

import {
	CloseButton,
	CustomModal,
	ModalBody,
	ModalHeader,
} from "@/components/common/CustomModal";
import { AppDetail } from "./AppDetail";
import { useCatalog } from "./api";
import { BundleDetail } from "./BundleDetail";
import { useCatalogParams } from "./params";

export function CatalogDialog({ isWhatsNew }: { isWhatsNew: boolean }) {
	const { data } = useCatalog();
	const [params, setParams] = useCatalogParams();
	const app =
		data && Object.hasOwn(data.appBundlesMap, params.app) ? params.app : "";
	const source = params.github
		? "github"
		: params.gitlab
			? "gitlab"
			: params.codeberg
				? "codeberg"
				: undefined;
	const repo = params.github || params.gitlab || params.codeberg;
	const selected =
		data &&
		(params.bundle
			? data.bundleMap[params.bundle]
			: data.bundles.find(
					(bundle) =>
						bundle.source === source &&
						bundle.repo?.toLowerCase() === repo.toLowerCase(),
				));
	const bundle = selected?.id ?? "";

	const close = () =>
		setParams({
			bundle: "",
			app: "",
			github: "",
			gitlab: "",
			codeberg: "",
			patch: "",
		});
	if (!data || params["test-bundle"] !== null) return null;
	return (
		<CustomModal
			focusPopup
			isOpen={Boolean(params.app || params.bundle || repo)}
			onClose={close}
			label={
				app
					? (data.namesMap[app]?.name ?? app)
					: (data.bundleMap[bundle]?.name ?? "Details")
			}
		>
			{app ? (
				<AppDetail
					key={app}
					packageName={app}
					activeData={data}
					searchQuery={params.patch}
					onSearchChange={(patch) => setParams({ patch })}
					isWhatsNew={isWhatsNew}
				/>
			) : bundle ? (
				<BundleDetail
					key={bundle}
					bundleId={bundle}
					activeData={data}
					searchQuery={params.patch}
					onSearchChange={(patch) => setParams({ patch })}
					isWhatsNew={isWhatsNew}
				/>
			) : (
				<>
					<ModalHeader>
						<div className="flex items-center justify-between gap-3">
							<h2 className="text-xl font-bold text-foreground">
								Details unavailable
							</h2>
							<CloseButton />
						</div>
					</ModalHeader>
					<ModalBody>
						<p role="status" className="text-sm text-foreground-muted">
							This app or bundle is no longer available in the catalog.
						</p>
					</ModalBody>
				</>
			)}
		</CustomModal>
	);
}
