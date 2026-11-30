export class HttpError extends Error {
	constructor(
		url: string,
		public status: number,
	) {
		super(`Failed to load ${url}: ${status}`);
	}
}

export async function fetchJson(
	url: string,
	signal?: AbortSignal,
): Promise<unknown> {
	const response = await fetch(url, { signal });
	if (!response.ok) throw new HttpError(url, response.status);
	return response.json();
}
