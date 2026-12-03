"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { NuqsAdapter } from "nuqs/adapters/next/app";
import { useState } from "react";
import { preload } from "react-dom";

export function Providers({ children }: { children: React.ReactNode }) {
	preload("/catalog.json", { as: "fetch", crossOrigin: "anonymous" });
	const [queryClient] = useState(() => new QueryClient());
	return (
		<QueryClientProvider client={queryClient}>
			<NuqsAdapter>
				<ThemeProvider attribute="class" disableTransitionOnChange>
					{children}
				</ThemeProvider>
			</NuqsAdapter>
		</QueryClientProvider>
	);
}
