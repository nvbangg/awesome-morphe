import { UI_NEW_BADGE_MS } from "@/constants";

const DAY_IN_MS = 24 * 60 * 60 * 1000;
const DAYS_PER_MONTH = 30;
const DAYS_PER_YEAR = 365;
const COMPACT_STAR_THRESHOLD = 1000;
const relativeDayFormatter = new Intl.RelativeTimeFormat("en", {
	numeric: "auto",
	style: "narrow",
});
const relativeDateFormatter = new Intl.RelativeTimeFormat("en", {
	numeric: "always",
	style: "narrow",
});
const compactFormatter = new Intl.NumberFormat("en-US", {
	notation: "compact",
	maximumFractionDigits: 1,
});
const standardFormatter = new Intl.NumberFormat("en-US");

export function formatNumberCompact(count: number | undefined | null): string {
	if (!count) return "0";
	return `${compactFormatter.format(count)}+`;
}

export function formatStarCount(count: number | undefined | null): string {
	if (!count) return "0";
	return count >= COMPACT_STAR_THRESHOLD
		? compactFormatter.format(count).replace("K", "k")
		: standardFormatter.format(count);
}

export function isNew(
	firstSeen: number | undefined | null,
	referenceTime = Date.now(),
): boolean {
	if (!firstSeen || firstSeen <= 0) return false;
	return referenceTime - firstSeen <= UI_NEW_BADGE_MS;
}

export function formatRelativeDate(
	timestamp: number | undefined | null,
	referenceTime = Date.now(),
): string {
	if (!timestamp || timestamp <= 0) return "";
	const daysAgo = Math.max(0, (referenceTime - timestamp) / DAY_IN_MS);
	if (daysAgo < DAYS_PER_MONTH)
		return relativeDayFormatter.format(-Math.floor(daysAgo), "day");
	if (daysAgo < DAYS_PER_YEAR)
		return relativeDateFormatter.format(
			-Math.floor(daysAgo / DAYS_PER_MONTH),
			"month",
		);
	return relativeDateFormatter.format(
		-Math.floor(daysAgo / DAYS_PER_YEAR),
		"year",
	);
}
