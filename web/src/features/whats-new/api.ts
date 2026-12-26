import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { fetchJson } from "@/lib/http";
import type { WhatsNewHistoryItem } from "./types";

const historyQuery = queryOptions({
	queryKey: ["whats-new"],
	queryFn: async ({ signal }) => {
		const history = await fetchJson("/whats-new.json", signal);
		if (!Array.isArray(history)) throw new Error("Invalid history artifact");
		return history as WhatsNewHistoryItem[];
	},
	staleTime: Infinity,
	gcTime: Infinity,
});

export function useWhatsNewHistory() {
	return useQuery(historyQuery);
}

export function usePrefetchWhatsNewHistory(enabled: boolean) {
	const client = useQueryClient();
	useEffect(() => {
		if (enabled) void client.prefetchQuery(historyQuery);
	}, [client, enabled]);
}
