import { copyFileSync } from "node:fs";
import { join } from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
	plugins: [
		react(),
		tailwindcss(),
		{
			name: "copy-404",
			apply: "build",
			closeBundle() {
				copyFileSync(
					join(import.meta.dirname, "dist/index.html"),
					join(import.meta.dirname, "dist/404.html"),
				);
			},
		},
	],
	resolve: { tsconfigPaths: true },
	build: { assetsDir: "static" },
	test: { include: ["tests/**/*.test.ts"] },
});
