import type { NextConfig } from "next";

const nextConfig: NextConfig = {
	output: "export",
	reactCompiler: true,
	typedRoutes: true,
	experimental: {
		turbopackRustReactCompiler: true,
	},
};

export default nextConfig;
