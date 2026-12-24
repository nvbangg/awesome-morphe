import { CustomModal, ModalMessage } from "@/components/common/CustomModal";
import { AppDetail } from "./AppDetail";
import { useCatalog } from "./api";
import { BundleDetail } from "./BundleDetail";
import { useModalParams } from "./params";
import type { Bundle } from "./types";

export function CatalogDialog({ isWhatsNew }: { isWhatsNew: boolean }) {
	const { data } = useCatalog();
	const {
		app: requestedApp,
		bundle: requestedBundle,
		patch,
		repository,
		setPatchQuery,
		closeModal,
	} = useModalParams();
	if (!data) return null;

	const isOpen = Boolean(requestedApp || requestedBundle || repository);
	const app = data.appBundlesMap[requestedApp] ? requestedApp : "";
	let bundle: Bundle | undefined;
	if (!app && requestedBundle) {
		bundle = data.bundleMap[requestedBundle];
	} else if (!app && repository) {
		const repo = repository.repo.toLowerCase();
		bundle = data.bundles.find(
			(candidate) =>
				candidate.source === repository.source &&
				candidate.repo?.toLowerCase() === repo,
		);
	}
	const label = app ? (data.namesMap[app]?.name ?? app) : bundle?.name;

	return (
		<CustomModal
			focusPopup
			fullHeight={Boolean(app || bundle)}
			isOpen={isOpen}
			onClose={closeModal}
			label={label}
		>
			{app ? (
				<AppDetail
					key={app}
					packageName={app}
					activeData={data}
					searchQuery={patch}
					onSearchChange={setPatchQuery}
					isWhatsNew={isWhatsNew}
				/>
			) : bundle ? (
				<BundleDetail
					key={bundle.id}
					bundleId={bundle.id}
					activeData={data}
					searchQuery={patch}
					onSearchChange={setPatchQuery}
					isWhatsNew={isWhatsNew}
				/>
			) : isOpen ? (
				<ModalMessage title="Details unavailable">
					This app or bundle is no longer available in the catalog.
				</ModalMessage>
			) : null}
		</CustomModal>
	);
}
