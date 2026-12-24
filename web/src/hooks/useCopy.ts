import { useEffect, useRef, useState } from "react";

const UI_COPY_TIMEOUT_MS = 1500;

export function useCopy() {
	const [copiedText, setCopiedText] = useState<string | null>(null);
	const timeoutRef = useRef<number | null>(null);

	async function copyToClipboard(text: string) {
		if (!text) return;

		try {
			await navigator.clipboard.writeText(text);
			setCopiedText(text);

			if (timeoutRef.current) {
				clearTimeout(timeoutRef.current);
			}

			timeoutRef.current = window.setTimeout(() => {
				setCopiedText(null);
				timeoutRef.current = null;
			}, UI_COPY_TIMEOUT_MS);
		} catch (copyError) {
			console.error("Failed to copy text to clipboard:", copyError);
		}
	}

	useEffect(() => {
		return () => {
			if (timeoutRef.current) {
				clearTimeout(timeoutRef.current);
			}
		};
	}, []);

	return { copiedText, copyToClipboard };
}
