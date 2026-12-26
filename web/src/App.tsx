import { lazy, Suspense } from "react";
import {
	Link,
	Navigate,
	Outlet,
	Route,
	Routes,
	useLocation,
} from "react-router";
import { SkeletonGrid } from "@/components/common/CardGrid";
import { Footer } from "@/components/layout/Footer";
import { Header } from "@/components/layout/Header";
import { AppsView } from "@/features/catalog/AppsView";
import { useCatalog } from "@/features/catalog/api";
import { CatalogShell, PopupLoadError } from "@/features/catalog/CatalogShell";
import { useCatalogTab, useModalParams } from "@/features/catalog/params";
import { usePrefetchWhatsNewHistory } from "@/features/whats-new/api";

const BundlesView = lazy(() =>
	import("@/features/catalog/BundlesView").then((module) => ({
		default: module.BundlesView,
	})),
);
const WhatsNewView = lazy(() =>
	import("@/features/whats-new/WhatsNewView").then((module) => ({
		default: module.WhatsNewView,
	})),
);
const TestBundleController = lazy(() =>
	import("@/features/test-bundle/TestBundleController").then(
		(module) => ({ default: module.TestBundleController }),
		() => ({ default: TestBundleLoadError }),
	),
);

function TestBundleLoadError() {
	const { setTestBundle } = useModalParams();
	return (
		<PopupLoadError label="Test Bundle" onClose={() => setTestBundle(null)} />
	);
}

function CatalogRoute() {
	const tab = useCatalogTab();
	const { data } = useCatalog();
	usePrefetchWhatsNewHistory(tab === "whats-new" && !data);
	return <CatalogShell testBundle={<TestBundleController />} />;
}

function AppLayout() {
	return (
		<div className="min-h-screen bg-background text-foreground transition-colors duration-300">
			<Header />
			<Outlet />
			<Footer />
		</div>
	);
}

function AppsRedirect() {
	const { search, hash } = useLocation();
	return <Navigate to={{ pathname: "/", search, hash }} replace />;
}

function NotFoundView() {
	return (
		<main className="flex min-h-[65vh] flex-col items-center justify-center gap-3 px-6 text-center">
			<h1 className="text-4xl font-bold">404</h1>
			<p className="text-foreground-muted">Page not found.</p>
			<Link to="/" className="font-semibold text-primary hover:underline">
				Apps
			</Link>
		</main>
	);
}

export function App() {
	return (
		<Routes>
			<Route element={<AppLayout />}>
				<Route element={<CatalogRoute />}>
					<Route index element={<AppsView />} />
					<Route
						path="bundles"
						element={
							<Suspense fallback={<SkeletonGrid />}>
								<BundlesView />
							</Suspense>
						}
					/>
					<Route
						path="whats-new"
						element={
							<Suspense fallback={<SkeletonGrid />}>
								<WhatsNewView />
							</Suspense>
						}
					/>
				</Route>
				<Route path="apps" element={<AppsRedirect />} />
				<Route path="*" element={<NotFoundView />} />
			</Route>
		</Routes>
	);
}
