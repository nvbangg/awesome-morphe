import { z } from "zod";
import type { WhatsNewHistoryItem } from "./types.ts";

const appChangeSchema = z.object({
	patches: z.array(z.string()),
	isNew: z.boolean().optional(),
});
const bundleChangeSchema = z.object({
	repoUrl: z.url({ protocol: /^https$/ }),
	apps: z.record(z.string(), appChangeSchema).optional(),
	isNew: z.boolean().optional(),
});

export const historySchema = z.array(
	z.object({
		date: z.string(),
		bundles: z.record(z.string(), bundleChangeSchema),
	}),
) satisfies z.ZodType<WhatsNewHistoryItem[]>;
