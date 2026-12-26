export const REPOSITORY_HOSTS = {
	github: "github.com",
	gitlab: "gitlab.com",
	codeberg: "codeberg.org",
} as const;
export type RepositorySource = keyof typeof REPOSITORY_HOSTS;

export const PREVIEW_BRANCHES = ["main", "dev"] as const;
export type PreviewBranch = (typeof PREVIEW_BRANCHES)[number];

export const PACKAGE_UNIVERSAL = "__universal__";
export const CATEGORY_UNIVERSAL = "not-on-google-play";
export const CATEGORY_LABEL_UNIVERSAL = "Not on Google Play";
export const ITEMS_PER_PAGE = 18;
export const POPUP_ITEMS_PER_PAGE = 10;
const UI_NEW_BADGE_DAYS = 7;
export const UI_NEW_BADGE_MS = UI_NEW_BADGE_DAYS * 24 * 60 * 60 * 1000;
