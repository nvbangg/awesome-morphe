"use client";

import dynamic from "next/dynamic";
import {
	CloseButton,
	CustomModal,
	ModalBody,
	ModalHeader,
} from "@/components/common/CustomModal";
import { useCatalog } from "./api";
import { resolveRepoParam, useModalParams } from "./params";

const CatalogDetails = dynamic(
	() => import("./CatalogDetails").then((module) => module.CatalogDetails),
	{ loading: CatalogDetailsLoading },
);

function CatalogDetailsLoading() {
	return (
		<>
			<ModalHeader>
				<div className="flex items-center justify-between gap-3">
					<h2 className="text-xl font-bold text-foreground">Loading details</h2>
					<CloseButton />
				</div>
			</ModalHeader>
			<ModalBody>
				<p role="status" className="text-sm text-foreground-muted">
					Loading details...
				</p>
			</ModalBody>
		</>
	);
}

export function CatalogDialog({ isWhatsNew }: { isWhatsNew: boolean }) {
	const { data } = useCatalog();
	const { params, setPatchQuery, closeModal } = useModalParams();
	const {
		app: appParam,
		bundle: bundleParam,
		github,
		gitlab,
		codeberg,
		patch,
		"test-bundle": testBundle,
	} = params;
	if (!data || testBundle !== null) return null;

	const repoParam = resolveRepoParam({ github, gitlab, codeberg });
	const isOpen = Boolean(appParam || bundleParam || repoParam);
	const app =
		isOpen && Object.hasOwn(data.appBundlesMap, appParam) ? appParam : "";
	const selected = isOpen
		? bundleParam
			? Object.hasOwn(data.bundleMap, bundleParam)
				? data.bundleMap[bundleParam]
				: undefined
			: repoParam
				? data.bundles.find(
						(bundle) =>
							bundle.source === repoParam.source &&
							bundle.repo?.toLowerCase() === repoParam.repo.toLowerCase(),
					)
				: undefined
		: undefined;
	const bundle = selected?.id ?? "";

	return (
		<CustomModal
			focusPopup
			isOpen={isOpen}
			onClose={closeModal}
			label={
				app
					? ((Object.hasOwn(data.namesMap, app)
							? data.namesMap[app]?.name
							: undefined) ?? app)
					: ((Object.hasOwn(data.bundleMap, bundle)
							? data.bundleMap[bundle]?.name
							: undefined) ?? "Details")
			}
		>
			{isOpen && (app || bundle) ? (
				<CatalogDetails
					app={app}
					bundle={bundle}
					activeData={data}
					searchQuery={patch}
					onSearchChange={setPatchQuery}
					isWhatsNew={isWhatsNew}
				/>
			) : isOpen ? (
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
			) : null}
		</CustomModal>
	);
}
