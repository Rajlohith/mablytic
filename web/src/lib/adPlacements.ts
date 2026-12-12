/**
 * Inventory of public-facing advertisement placements: how many slots of each kind every page asks the
 * backend for, and the context the backend uses to keep them relevant. Pages read their counts from here, so the
 * list below is the single description of where ads can appear (admin console, login/registration and error
 * pages deliberately carry none).
 */
export type PlacementKind = "banner" | "sidebar" | "inline" | "feed";

export interface PagePlacements {
  counts: Partial<Record<PlacementKind, number>>;
  /** What the backend matches against: the article, the section being viewed, or nothing (general delivery). */
  context: "article" | "section" | "none";
}

export const AD_PLACEMENTS_BY_PAGE = {
  home: { counts: { banner: 4, sidebar: 4, feed: 11 }, context: "none" },
  section: { counts: { banner: 2, sidebar: 3, feed: 3 }, context: "section" },
  article: { counts: { inline: 3, sidebar: 2, banner: 1 }, context: "article" },
  search: { counts: { banner: 1, sidebar: 2, feed: 1 }, context: "none" },
  accountFeed: { counts: { banner: 1, sidebar: 3, feed: 4 }, context: "none" },
} as const satisfies Record<string, PagePlacements>;

export type PublicPage = keyof typeof AD_PLACEMENTS_BY_PAGE;
