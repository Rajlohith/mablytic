import type {
  Ad, AdInventory, AdAnalyticsRow, AdBatchRequest, AdBatchResponse, AdInput, AdPlacement, Article, ArticleCard, ArticleInput, CategoryCount,
  AdPerformancePolicy, AdPerformanceResponse, Campaign, CampaignInput, Experiment, ExperimentInput, ExperimentStatus, HistoryRow, LoginResponse,
  Overview, Page, RecommendationEvaluation, RegisterInput, SectionGroup, Targeting, User,
} from "@/types";
import { request } from "./client";

export const authApi = {
  login: (username: string, password: string) =>
    request<LoginResponse>("/auth/login", { method: "POST", body: { username, password }, auth: false }),
  register: (input: RegisterInput) =>
    request<{ id: number; username: string }>("/auth/register", { method: "POST", body: input, auth: false }),
  me: (signal?: AbortSignal) => request<User>("/auth/me", { signal }),
  updatePreferences: (preferences: string) =>
    request<User>("/auth/preferences", { method: "PUT", body: { preferences } }),
  changePassword: (current_password: string, new_password: string) =>
    request<{ message: string }>("/auth/change-password", { method: "POST", body: { current_password, new_password } }),
};

export const articlesApi = {
  list: (q: { category?: string; q?: string; featured?: boolean; media?: "image" | "video" | "text"; page?: number; page_size?: number }, signal?: AbortSignal) =>
    request<Page<ArticleCard>>("/articles", { query: q, auth: false, signal }),
  sections: (perSection: number, signal?: AbortSignal, media?: "image" | "video" | "text") =>
    request<SectionGroup[]>("/articles/sections", { query: { per_section: perSection, media }, auth: false, signal }),
  categories: (signal?: AbortSignal) => request<CategoryCount[]>("/articles/categories", { auth: false, signal }),
  get: (slug: string, signal?: AbortSignal) => request<Article>(`/articles/${encodeURIComponent(slug)}`, { auth: false, signal }),
  related: (slug: string, limit = 4, signal?: AbortSignal) =>
    request<ArticleCard[]>(`/articles/${encodeURIComponent(slug)}/related`, { query: { limit }, auth: false, signal }),
  forYou: (q: { page?: number; page_size?: number }, signal?: AbortSignal) =>
    request<Page<ArticleCard>>("/articles/for-you", { query: q, signal }),
};

export const adsApi = {
  /** Anonymous delivery (homepage, public article pages). */
  publicAds: (count: number, placement: AdPlacement, excludeIds: number[], signal?: AbortSignal) =>
    request<Ad[]>("/public/ads", {
      query: { count, placement, exclude_ids: excludeIds.join(",") },
      auth: false,
      signal,
    }),
  /** Anonymous multi-placement delivery for homepage ad pools. */
  publicAdsBatch: (body: AdBatchRequest, signal?: AbortSignal) =>
    request<AdBatchResponse>("/public/ads/batch", { method: "POST", body, auth: false, signal }),
  /** Personalized delivery for a signed-in user. */
  personalized: (userId: number, count: number, placement: AdPlacement, excludeIds: number[], signal?: AbortSignal) =>
    request<Ad[]>(`/serve-ads/${userId}`, { query: { count, placement, exclude_ids: excludeIds.join(",") }, signal }),
  /** Personalized multi-placement delivery for homepage ad pools. */
  personalizedBatch: (userId: number, body: AdBatchRequest, signal?: AbortSignal) =>
    request<AdBatchResponse>(`/serve-ads/${userId}/batch`, { method: "POST", body, signal }),
  recordImpression: (decisionId: string, adId: number, signal?: AbortSignal) =>
    request<{ impression_id: string }>("/impressions/", {
      method: "POST", body: { decision_id: decisionId, ad_id: adId }, signal,
    }),
  recordClick: (impressionId: string, adId: number, signal?: AbortSignal) =>
    request<{ click_id: number }>("/clicks/", {
      method: "POST", body: { impression_id: impressionId, ad_id: adId }, signal,
    }),
  /** Legacy interaction API retained for older clients. */
  logInteraction: (userId: number, adId: number, type: "view" | "click", signal?: AbortSignal) =>
    request<{ id: number }>("/interactions/", { method: "POST", body: { user_id: userId, ad_id: adId, interaction_type: type }, signal }),
};

export const adminApi = {
  overview: (signal?: AbortSignal) => request<Overview>("/admin/overview", { signal }),
  targeting: (signal?: AbortSignal) => request<Targeting>("/admin/targeting", { signal }),
  analytics: (signal?: AbortSignal) => request<AdAnalyticsRow[]>("/admin/analytics", { signal }),
  history: (limit = 50, signal?: AbortSignal) => request<HistoryRow[]>("/admin/history", { query: { limit }, signal }),

  ads: (signal?: AbortSignal) => request<Ad[]>("/admin/ads", { signal }),
  adInventory: (signal?: AbortSignal) => request<AdInventory>("/admin/ads/inventory", { signal }),
  ad: (id: number, signal?: AbortSignal) => request<Ad>(`/ads/${id}`, { auth: false, signal }),
  createAd: (input: AdInput) => request<Ad>("/admin/ads", { method: "POST", body: input }),
  updateAd: (id: number, input: Partial<AdInput> & { clear_schedule?: boolean }) =>
    request<Ad>(`/admin/ads/${id}`, { method: "PUT", body: input }),
  deleteAd: (id: number) => request<{ message: string }>(`/ads/${id}`, { method: "DELETE" }),
  generateAdCopy: (body: { product: string; category: string; audience?: string; tone?: string; key_points?: string; variant?: "A" | "B" }) =>
    request<Record<string, unknown>>("/admin/ads/generate", { method: "POST", body }),

  campaigns: (signal?: AbortSignal) => request<Campaign[]>("/admin/campaigns", { signal }),
  createCampaign: (input: CampaignInput) => request<Campaign>("/admin/campaigns", { method: "POST", body: input }),
  updateCampaign: (id: number, input: Partial<CampaignInput>) =>
    request<Campaign>(`/admin/campaigns/${id}`, { method: "PUT", body: input }),
  deleteCampaign: (id: number) => request<{ message: string }>(`/admin/campaigns/${id}`, { method: "DELETE" }),

  users: (signal?: AbortSignal) => request<User[]>("/admin/users", { signal }),
  updateUser: (id: number, input: { is_admin?: boolean; is_active?: boolean; preferences?: string }) =>
    request<User>(`/admin/users/${id}`, { method: "PUT", body: input }),
  deleteUser: (id: number) => request<{ message: string }>(`/users/${id}`, { method: "DELETE" }),

  articles: (q: { q?: string; category?: string; status?: string; source?: string; method?: string; published_from?: string; published_to?: string; sort?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    request<Page<ArticleCard>>("/admin/articles", { query: q, signal }),
  article: (id: number, signal?: AbortSignal) => request<Article>(`/admin/articles/${id}`, { signal }),
  createArticle: (input: ArticleInput) => request<Article>("/admin/articles", { method: "POST", body: input }),
  updateArticle: (id: number, input: Partial<ArticleInput>) =>
    request<Article>(`/admin/articles/${id}`, { method: "PUT", body: input }),
  deleteArticle: (id: number) => request<{ message: string }>(`/admin/articles/${id}`, { method: "DELETE" }),

  /** Start a live-news refresh in the background (RSS feeds + free APIs). */
  refreshNews: () => request<{ started: boolean; message: string }>("/admin/news/refresh", { method: "POST" }),

  experiments: (signal?: AbortSignal) => request<Experiment[]>("/admin/experiments", { signal }),
  createExperiment: (input: ExperimentInput) =>
    request<Experiment>("/admin/experiments", { method: "POST", body: input }),
  experiment: (id: string, signal?: AbortSignal) =>
    request<Experiment>(`/admin/experiments/${encodeURIComponent(id)}`, { signal }),
  updateExperimentStatus: (id: string, status: ExperimentStatus) =>
    request<Experiment>(`/admin/experiments/${encodeURIComponent(id)}/status`, { method: "PUT", body: { status } }),
  recommendationEvaluation: (query: { start_date?: string; end_date?: string }, signal?: AbortSignal) =>
    request<RecommendationEvaluation>("/admin/analytics/recommendations", { query, signal }),
  adPerformance: (signal?: AbortSignal) => request<AdPerformanceResponse>("/admin/ad-performance", { signal }),
  updateAdPerformancePolicy: (input: AdPerformancePolicy) =>
    request<{ policy: AdPerformancePolicy }>("/admin/ad-performance/policy", { method: "PUT", body: input }),
  evaluateAdPerformance: (ad_ids?: number[]) =>
    request<{ evaluations: AdPerformanceResponse["advertisements"] }>("/admin/ad-performance/evaluate", { method: "POST", body: { ad_ids: ad_ids ?? null } }),
  overrideAdPerformance: (id: number, action: "include" | "exclude" | "clear") =>
    request<AdPerformanceResponse["advertisements"][number]>(`/admin/ad-performance/${id}/override`, { method: "POST", body: { action } }),
};
