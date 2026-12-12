export type AdStatus = "active" | "paused" | "draft";
export type AdPlacement = "any" | "feed" | "sidebar" | "inline" | "banner";
export type CampaignStatus = "active" | "paused" | "draft" | "ended";
export type ArticleStatus = "published" | "draft";
export type ExperimentStatus = "scheduled" | "active" | "paused" | "completed";
export type ExperimentAssignmentScope = "actor" | "placement";
export type RecommendationModel = "thompson_sampling" | "epsilon_greedy" | "ucb" | "linucb" | "contextual_thompson_sampling";

export interface ArticleCard {
  fetched_at?: string | null;
  ingest_method?: string | null;
  ingest_provider?: string | null;
  id: number;
  slug: string;
  title: string;
  summary: string;
  category: string;
  author: string;
  image_url: string;
  image_alt: string;
  image_credit: string;
  read_minutes: number;
  is_featured: boolean;
  is_demo: boolean;
  /** Pulled from an RSS feed / news API; links back to the publisher. */
  is_external: boolean;
  source_name: string;
  source_url: string;
  status: ArticleStatus;
  published_at: string | null;
  /** Optional video metadata supplied by the feed/provider (null when none). */
  video_url?: string | null;
  video_thumbnail_url?: string | null;
  video_mime_type?: string | null;
  /** Derived by the API: image, video or text. The UI re-derives it from the fields (lib/media). */
  media_type?: "image" | "video" | "text";
}

export interface Article extends ArticleCard {
  body: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface CategoryCount {
  name: string;
  count: number;
}

export interface SectionGroup {
  name: string;
  count: number;
  items: ArticleCard[];
}

export interface Ad {
  media_url?: string | null;
  call_to_action?: string | null;
  media_type?: string | null;
  id: number;
  title: string;
  content: string;
  category: string;
  variant: "A" | "B";
  image_url: string | null;
  advertiser: string | null;
  destination_url: string | null;
  placement: AdPlacement | null;
  status: AdStatus | null;
  start_date: string | null;
  end_date: string | null;
  campaign_id: number | null;
  decision_id?: string | null;
  recommendation_model?: string | null;
  recommendation_model_version?: string | null;
  /** Admin lists only: synthetic demonstration record ([DEMO] campaign). */
  is_demo?: boolean;
}

export interface AdBatchPlacementRequest {
  count: number;
  exclude_ids: number[];
}

export interface AdBatchRequest {
  article_slug?: string;
  /** Section pages: the section being viewed (contextual relevance without an article). */
  context_category?: string;
  placements: Partial<Record<Exclude<AdPlacement, "any">, AdBatchPlacementRequest>>;
}

export interface AdBatchResponse {
  placements: Partial<Record<AdPlacement, Ad[]>>;
}

export interface AdInput {
  media_url?: string | null;
  call_to_action?: string | null;
  title: string;
  content: string;
  category: string;
  variant: "A" | "B";
  image_url: string;
  advertiser: string;
  destination_url: string;
  placement: AdPlacement;
  status: AdStatus;
  start_date: string | null;
  end_date: string | null;
  campaign_id: number | null;
}

export interface User {
  id: number;
  username: string;
  first_name: string;
  last_name: string;
  email: string;
  gender: string;
  age: number;
  preferences: string;
  is_admin: boolean;
  is_active: boolean | null;
  created_at: string;
}

export interface SessionUser {
  id: number;
  username: string;
  first_name: string;
  last_name: string;
  is_admin: boolean;
  preferences: string;
}

export interface LoginResponse extends SessionUser {
  access_token: string;
  token_type: string;
}

export interface RegisterInput {
  username: string;
  password: string;
  first_name: string;
  last_name: string;
  email: string;
  gender: string;
  age: number;
  preferences: string;
}

export interface Campaign {
  id: number;
  name: string;
  status: CampaignStatus;
  budget: number | null;
  start_date: string | null;
  end_date: string | null;
  created_at: string | null;
  ad_count: number;
  views: number;
  clicks: number;
  ctr: number;
}

export interface CampaignInput {
  name: string;
  status: CampaignStatus;
  budget: number | null;
  start_date: string | null;
  end_date: string | null;
}

export interface Overview {
  totals: {
    users: number; admins: number; ads: number; active_ads: number;
    campaigns: number; active_campaigns: number; articles: number;
    published_articles: number; views: number; clicks: number; ctr: number;
  };
  daily: { date: string; views: number; clicks: number }[];
  top_ads: { ad_id: number; title: string; views: number; clicks: number; ctr: number }[];
  campaigns: Campaign[];
  system: { database: string; server_time: string };
}

export interface TargetingCategory {
  category: string; news_categories: string[]; ads: number; active_ads: number;
  users: number; views: number; clicks: number; ctr: number;
}

export interface Targeting {
  categories: TargetingCategory[];
  criteria: { supported: string[]; not_supported: string[] };
}

export interface AdAnalyticsRow {
  ad_id: number; title: string; category: string; variant: string;
  views: number; clicks: number; ctr_percentage: number;
}

export interface HistoryRow {
  log_id: number; timestamp: string; user_id: number; username: string;
  user_prefs: string; ad_title: string; variant: string; type: "view" | "click";
}

export interface ArticleInput {
  title: string; summary: string; body: string; category: string; author: string;
  image_url: string; image_alt: string; image_credit: string; read_minutes: number;
  is_featured: boolean; status: ArticleStatus;
}

export interface ExperimentVariant {
  variant_id: string;
  allocation: number;
  model_name: RecommendationModel;
  model_version: string;
  configuration: Record<string, unknown> | null;
}

export interface Experiment {
  experiment_id: string;
  name: string;
  status: ExperimentStatus;
  assignment_scope: ExperimentAssignmentScope;
  start_date: string | null;
  end_date: string | null;
  variants: ExperimentVariant[];
}

export interface ExperimentVariantInput {
  variant_id: string;
  allocation: number;
  model_name: RecommendationModel;
  model_version: string;
  configuration: Record<string, unknown>;
}

export interface ExperimentInput {
  experiment_id: string;
  name: string;
  status: ExperimentStatus;
  assignment_scope: ExperimentAssignmentScope;
  start_date: string | null;
  end_date: string | null;
  variants: ExperimentVariantInput[];
}

export interface EvaluationRow {
  impressions: number;
  clicks: number;
  ctr: number;
  ctr_confidence_interval_95?: [number, number];
  metric_population: "attributed";
  model_name?: string | null;
  model_version?: string | null;
  experiment_id?: string | null;
  experiment_variant?: string | null;
  placement?: string | null;
  actor_type?: "authenticated" | "anonymous" | string;
  campaign_id?: number | null;
  campaign_name?: string | null;
  date?: string | null;
  unique_authenticated_users?: number;
  unique_anonymous_sessions?: number;
  unique_ads?: number;
  candidate_coverage?: number;
  recommendation_diversity?: number;
}

export interface RecommendationEvaluation {
  metric_population: "attributed";
  date_filter: {
    start_date: string | null;
    end_date: string | null;
    timestamp_basis: string;
  };
  model_version: EvaluationRow[];
  experiment: EvaluationRow[];
  placement: EvaluationRow[];
  actor_type: EvaluationRow[];
  campaign: EvaluationRow[];
  daily: EvaluationRow[];
}

export type AdPerformanceStatus = "insufficient_data" | "performing_adequately" | "underperforming" | "temporarily_excluded" | "recovered_performance";

export interface AdPerformancePolicy {
  min_impressions: number;
  ctr_threshold: number;
  confidence_level: number;
  evaluation_window_days: number;
  exclusion_evaluations: number;
  recovery_evaluations: number;
  exclusion_cooldown_hours: number;
}

export interface AdPerformanceEvaluation {
  ad_id: number;
  title?: string;
  category?: string;
  placement?: AdPlacement | null;
  campaign_id?: number | null;
  status: AdPerformanceStatus;
  evaluated_at: string | null;
  window_start: string | null;
  window_end: string | null;
  impressions: number;
  clicks: number;
  ctr: number;
  ctr_lower: number;
  ctr_upper: number;
  min_impressions: number;
  ctr_threshold: number;
  confidence_level: number;
  underperformance_streak: number;
  recovery_streak: number;
  exclusion_reason: string | null;
  alternative_candidate_ids: number[];
  alternative_delivered: boolean;
  manual_override: "include" | "exclude" | null;
  effective_excluded: boolean;
}

export interface AdPerformanceResponse {
  policy: AdPerformancePolicy;
  advertisements: AdPerformanceEvaluation[];
}

/** Preference keys the backend understands (ad + user preference categories). */
export const PREFERENCE_OPTIONS = [
  "tech", "gaming", "fitness", "health", "food", "travel", "sports", "books", "education",
] as const;

/** Admin overview of the advertisement inventory (GET /admin/ads/inventory). */
export interface AdInventory {
  total: number;
  valid: number;
  with_destination: number;
  demo: number;
  production: number;
  eligible_now: number | null;
  by_status: Record<string, number>;
  by_category: Record<string, number>;
  by_placement: Record<string, number>;
}
