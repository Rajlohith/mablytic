import { useMemo } from "react";
import { adsApi } from "@/api/services";
import { useAuth } from "@/context/AuthContext";
import { useAsync } from "./useAsync";
import type { Ad, AdBatchRequest, AdPlacement } from "@/types";

export type PlacementCounts = Partial<Record<Exclude<AdPlacement, "any">, number>>;

export interface AdPool {
  loading: boolean;
  error: string | null;
  /** Ad for the i-th slot of a placement, or null when none is available. */
  get: (placement: Exclude<AdPlacement, "any">, index: number) => Ad | null;
  /** Whether delivery includes attribution IDs for impression/click tracking. */
  tracked: boolean;
}

const ORDER: Exclude<AdPlacement, "any">[] = ["banner", "sidebar", "inline", "feed"];

/**
 * Load every ad a page needs in one backend batch request, using the
 * backend's delivery rules (status, schedule, campaign, bandit; plus the
 * user's preferences when signed in). Creatives are deduplicated across the
 * page's slots in deterministic placement priority order.
 */
export interface AdPoolContext {
  /** Article page: contextual targeting from the article. */
  articleSlug?: string;
  /** Section page: the section being viewed. */
  section?: string;
}

export function useAdPool(counts: PlacementCounts, key: string, context: AdPoolContext | string = {}): AdPool {
  // A bare string is the article slug (the original signature).
  const ctx: AdPoolContext = typeof context === "string" ? { articleSlug: context } : context;
  const { articleSlug, section } = ctx;
  const { user } = useAuth();
  const userId = user && !user.is_admin ? user.id : null;
  const { data, error, loading } = useAsync<Record<string, Ad[]>>(async (signal) => {
    const out: Record<string, Ad[]> = {};
    const seen = new Set<number>();
    const placements: AdBatchRequest["placements"] = {};
    // Only defined context keys are sent (exact optional property types).
    const body: Pick<AdBatchRequest, "article_slug" | "context_category"> = {};
    if (articleSlug) body.article_slug = articleSlug;
    if (section) body.context_category = section;
    for (const placement of ORDER) {
      const count = counts[placement] ?? 0;
      if (count > 0) placements[placement] = { count, exclude_ids: [] };
    }
    const response = userId
      ? await adsApi.personalizedBatch(userId, { placements, ...body }, signal)
      : await adsApi.publicAdsBatch({ placements, ...body }, signal);
    for (const placement of ORDER) {
      const ads = response.placements[placement] ?? [];
      out[placement] = ads.filter((candidate) => {
        if (seen.has(candidate.id)) return false;
        seen.add(candidate.id);
        return true;
      });
    }
    return out;
  }, [key, userId]);

  return useMemo<AdPool>(
    () => ({
      loading,
      error,
      tracked: true,
      // Do not expose the previous pool while a new key or user identity is loading.
      get: (placement, index) => loading ? null : data?.[placement]?.[index] ?? null,
    }),
    [data, loading, error, userId],
  );
}
