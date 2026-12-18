import { queryOptions } from "@tanstack/react-query";
import { fetchJson } from "@/lib/http";
import type { WhatsNewHistoryItem } from "./schema";

export const historyQuery = queryOptions({
	queryKey: ["whats-new"],
	queryFn: async ({ signal }) => {
		const history = await fetchJson("/whats-new.json", signal);
		if (!Array.isArray(history)) throw new Error("Invalid history artifact");
		return history as WhatsNewHistoryItem[];
	},
	staleTime: Infinity,
	gcTime: Infinity,
});
