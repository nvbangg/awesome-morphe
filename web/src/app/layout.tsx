import type { Metadata } from "next";
import { Suspense } from "react";
import { preload } from "react-dom";
import { Footer } from "@/components/layout/Footer";
import { Header } from "@/components/layout/Header";
import { CatalogLoading, CatalogShell } from "@/features/catalog/CatalogShell";
import { Providers } from "./providers";
import "@/index.css";

const SITE_URL = "https://awesome-morphe.pages.dev";
const SITE_DESCRIPTION =
	"Explore all patches, resources and tools from the Morphe community.";

export const metadata: Metadata = {
	metadataBase: new URL(SITE_URL),
	title: "Awesome Morphe Website",
	description: SITE_DESCRIPTION,
	verification: {
		google: "WjiI6MpSYsaDdM-tDeur57tw30YeMCuBNWTDpOQ4tK4",
	},
	icons: { icon: "/assets/favicon.svg" },
	manifest: "/site.webmanifest",
	openGraph: {
		title: "Awesome Morphe Website",
		description: SITE_DESCRIPTION,
		type: "website",
		images: [
			{
				url: "/assets/og-image.png",
				width: 1200,
				height: 630,
				alt: "Awesome Morphe Website",
			},
		],
	},
	twitter: { card: "summary_large_image" },
};

export default function RootLayout({
	children,
}: {
	children: React.ReactNode;
}) {
	preload("/catalog.json", { as: "fetch", crossOrigin: "anonymous" });

	return (
		<html lang="en" className="scroll-smooth" suppressHydrationWarning>
			<body>
				<script type="application/ld+json">
					{JSON.stringify({
						"@context": "https://schema.org",
						"@type": "WebSite",
						name: "Awesome Morphe Website",
						url: SITE_URL,
						description: SITE_DESCRIPTION,
					})}
				</script>
				<Providers>
					<div className="min-h-screen bg-background text-foreground transition-colors duration-300">
						<Header />
						<Suspense fallback={<CatalogLoading />}>
							<CatalogShell>{children}</CatalogShell>
						</Suspense>
						<Footer />
					</div>
				</Providers>
			</body>
		</html>
	);
}
