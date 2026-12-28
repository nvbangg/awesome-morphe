import { useEffect, useRef, useState } from "react";

const UI_COPY_TIMEOUT_MS = 1500;

export function useCopy() {
	const [copiedText, setCopiedText] = useState<string | null>(null);
	const timeoutRef = useRef<number | undefined>(undefined);

	async function copyToClipboard(text: string) {
		if (!text) return;

		try {
			await navigator.clipboard.writeText(text);
			setCopiedText(text);

			window.clearTimeout(timeoutRef.current);

			timeoutRef.current = window.setTimeout(() => {
				setCopiedText(null);
				timeoutRef.current = undefined;
			}, UI_COPY_TIMEOUT_MS);
		} catch (copyError) {
			console.error("Failed to copy text to clipboard:", copyError);
		}
	}

	useEffect(() => {
		return () => window.clearTimeout(timeoutRef.current);
	}, []);

	return { copiedText, copyToClipboard };
}
