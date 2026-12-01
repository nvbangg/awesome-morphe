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
	const bundleKey = params.github
		? `github:${params.github}`
		: params.gitlab
			? `gitlab:${params.gitlab}`
			: params.codeberg
				? `codeberg:${params.codeberg}`
				: "";
	const bundle =
		data && Object.hasOwn(data.bundleMap, bundleKey.toLowerCase())
			? bundleKey
			: "";
	const close = () =>
		setParams({ app: "", github: "", gitlab: "", codeberg: "", patch: "" });
	if (!data || params["test-bundle"] !== null) return null;
	return (
		<CustomModal
			focusPopup
			isOpen={Boolean(params.app || bundleKey)}
			onClose={close}
			label={
				app
					? (data.namesMap[app]?.name ?? app)
					: (data.bundleMap[bundle.toLowerCase()]?.name ?? "Details")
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
					bundleKey={bundle}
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
