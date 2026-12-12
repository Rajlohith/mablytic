from datetime import datetime

from typing import Literal
from pydantic import BaseModel, Field, computed_field, field_validator

import article_media

# ── Auth ──────────────────────────────────────────────────────────────────────


class UserRegister(BaseModel):
    username: str  # letters + numbers only, validated on frontend too
    password: str  # 6-8 chars, letters + numbers only
    first_name: str
    last_name: str
    email: str
    gender: str  # male / female / non-binary / prefer-not-to-say
    age: int
    preferences: str  # comma-separated category list


class UserLogin(BaseModel):
    username: str
    password: str


# ── Legacy (kept for /users/ POST backward-compat) ────────────────────────────


class UserCreate(BaseModel):
    preferences: str


# ── Responses ─────────────────────────────────────────────────────────────────


class UserResponse(BaseModel):
    id: int
    username: str
    first_name: str
    last_name: str
    email: str
    gender: str
    age: int
    preferences: str
    is_admin: bool
    is_active: bool | None = True
    created_at: datetime

    class Config:
        from_attributes = True


class UserPublic(BaseModel):
    """Slim version returned to the frontend after login."""

    id: int
    username: str
    first_name: str
    is_admin: bool

    class Config:
        from_attributes = True


# ── Ads ───────────────────────────────────────────────────────────────────────


class AdCreate(BaseModel):
    title: str
    content: str
    category: str
    variant: str  # "A" or "B"
    call_to_action: str | None = Field("", max_length=60)
    image_url: str | None = ""
    media_url: str | None = ""
    # v4 optional fields — omitted by old clients, defaults keep them working.
    advertiser: str | None = ""
    destination_url: str | None = ""
    placement: str | None = "any"
    status: str | None = "active"
    start_date: datetime | None = None
    end_date: datetime | None = None
    campaign_id: int | None = None


class AdResponse(BaseModel):
    id: int
    title: str
    content: str
    category: str
    variant: str
    call_to_action: str | None = ""
    image_url: str | None = ""
    media_url: str | None = ""
    media_type: str | None = "image"
    advertiser: str | None = ""
    destination_url: str | None = ""
    placement: str | None = "any"
    status: str | None = "active"
    start_date: datetime | None = None
    end_date: datetime | None = None
    campaign_id: int | None = None
    decision_id: str | None = None
    recommendation_model: str | None = None
    recommendation_model_version: str | None = None
    # Admin lists read this from the ORM; delivery payloads are plain dicts and never set it.
    is_demo: bool = False

    class Config:
        from_attributes = True


class AdBatchPlacement(BaseModel):
    """One placement request in a multi-placement ad delivery request."""

    count: int = Field(ge=1, le=12)
    exclude_ids: list[int] = Field(default_factory=list)

    @field_validator("exclude_ids")
    @classmethod
    def positive_exclude_ids(cls, values: list[int]) -> list[int]:
        if any(value <= 0 for value in values):
            raise ValueError("exclude_ids must contain positive integer IDs.")
        return values


class AdBatchRequest(BaseModel):
    """Placement-specific counts and exclusions for batch ad delivery."""

    placements: dict[str, AdBatchPlacement]
    article_slug: str | None = None  # enables contextual targeting
    context_category: str | None = Field(None, max_length=60)  # section pages: the section being viewed

    @field_validator("placements")
    @classmethod
    def non_empty_placements(cls, values: dict[str, AdBatchPlacement]) -> dict[str, AdBatchPlacement]:
        if not values:
            raise ValueError("placements must contain at least one placement.")
        return values


class AdBatchResponse(BaseModel):
    placements: dict[str, list[AdResponse]]


class ExperimentVariantCreate(BaseModel):
    variant_id: str = Field(min_length=1, max_length=100)
    allocation: float = Field(ge=0, le=100)
    model_name: str = Field(min_length=1, max_length=100)
    model_version: str = Field(min_length=1, max_length=50)
    configuration: dict = Field(default_factory=dict)


class ExperimentCreate(BaseModel):
    experiment_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    status: str = "scheduled"
    assignment_scope: str = "actor"
    start_date: datetime | None = None
    end_date: datetime | None = None
    variants: list[ExperimentVariantCreate] = Field(min_length=1)


class ExperimentStatusUpdate(BaseModel):
    status: str


class ExperimentVariantResponse(BaseModel):
    variant_id: str
    allocation: float
    model_name: str
    model_version: str
    configuration: dict | None = None


class ExperimentResponse(BaseModel):
    experiment_id: str
    name: str
    status: str
    assignment_scope: str
    start_date: datetime | None = None
    end_date: datetime | None = None
    variants: list[ExperimentVariantResponse]

    class Config:
        from_attributes = True


class AdPerformancePolicyUpdate(BaseModel):
    min_impressions: int = Field(ge=1, le=10_000_000)
    ctr_threshold: float = Field(ge=0, le=1)
    confidence_level: float = Field(ge=0.5, lt=1)
    evaluation_window_days: int = Field(ge=1, le=3650)
    exclusion_evaluations: int = Field(ge=1, le=100)
    recovery_evaluations: int = Field(ge=1, le=100)
    exclusion_cooldown_hours: int = Field(ge=0, le=8760)


class AdPerformanceEvaluateRequest(BaseModel):
    ad_ids: list[int] | None = None


class AdPerformanceOverride(BaseModel):
    action: str = Field(pattern="^(include|exclude|clear)$")


# ── Interactions ──────────────────────────────────────────────────────────────


class InteractionCreate(BaseModel):
    user_id: int | None = None
    ad_id: int
    interaction_type: str  # "view" or "click"
    impression_id: str | None = None


class ImpressionCreate(BaseModel):
    decision_id: str
    ad_id: int


class ImpressionResponse(BaseModel):
    impression_id: str
    decision_id: str
    ad_id: int
    user_id: int | None = None
    placement: str
    timestamp: datetime


class ClickCreate(BaseModel):
    impression_id: str
    ad_id: int


class ClickResponse(BaseModel):
    click_id: int
    impression_id: str
    ad_id: int
    timestamp: datetime


class InteractionResponse(BaseModel):
    id: int
    user_id: int
    ad_id: int
    interaction_type: str
    timestamp: datetime

    class Config:
        from_attributes = True


class AdUpdate(BaseModel):
    """Partial update — only supplied fields change."""

    title: str | None = None
    content: str | None = None
    category: str | None = None
    variant: str | None = None
    call_to_action: str | None = Field(None, max_length=60)
    image_url: str | None = None
    media_url: str | None = None
    advertiser: str | None = None
    destination_url: str | None = None
    placement: str | None = None
    status: str | None = None
    start_date: datetime | None = None
    end_date: datetime | None = None
    campaign_id: int | None = None
    clear_schedule: bool = False  # set True to remove start/end dates


# ── Campaigns ─────────────────────────────────────────────────────────────────


class CampaignCreate(BaseModel):
    name: str
    status: str = "active"  # active / paused / draft / ended
    budget: float | None = None
    start_date: datetime | None = None
    end_date: datetime | None = None


class CampaignUpdate(BaseModel):
    name: str | None = None
    status: str | None = None
    budget: float | None = None
    start_date: datetime | None = None
    end_date: datetime | None = None


class CampaignResponse(BaseModel):
    id: int
    name: str
    status: str
    budget: float | None = None
    start_date: datetime | None = None
    end_date: datetime | None = None
    created_at: datetime | None = None
    ad_count: int = 0
    views: int = 0
    clicks: int = 0
    ctr: float = 0
    attributed_impressions: int = 0
    attributed_clicks: int = 0
    metric_population: str = "attributed"


# ── Articles ──────────────────────────────────────────────────────────────────


class ArticleBase(BaseModel):
    title: str
    summary: str = ""
    body: str = ""
    category: str
    author: str = ""
    image_url: str = ""
    image_alt: str = ""
    image_credit: str = ""
    read_minutes: int = 4
    is_featured: bool = False
    status: str = "published"  # published / draft


class ArticleCreate(ArticleBase):
    slug: str | None = None  # generated from the title when omitted


class ArticleUpdate(BaseModel):
    title: str | None = None
    summary: str | None = None
    body: str | None = None
    category: str | None = None
    author: str | None = None
    image_url: str | None = None
    image_alt: str | None = None
    image_credit: str | None = None
    read_minutes: int | None = None
    is_featured: bool | None = None
    status: str | None = None


class ArticleCard(BaseModel):
    """List representation — no body, to keep feed payloads small."""

    id: int
    slug: str
    title: str
    summary: str
    category: str
    author: str
    image_url: str
    image_alt: str
    image_credit: str
    read_minutes: int
    is_featured: bool
    is_demo: bool
    is_external: bool = False
    source_name: str = ""
    source_url: str = ""
    status: str
    published_at: datetime | None = None
    # Optional video metadata (NULL on every row that predates it or has no video).
    video_url: str | None = None
    video_thumbnail_url: str | None = None
    video_mime_type: str | None = None

    @field_validator("video_url", "video_thumbnail_url", mode="before")
    @classmethod
    def _clean_video_urls(cls, v):
        """Blank, whitespace-only and invalid URLs are unavailable media -> None."""
        return article_media.clean_url(v) or None

    @field_validator("video_mime_type", mode="before")
    @classmethod
    def _clean_mime(cls, v):
        return v.strip().lower() or None if isinstance(v, str) else None

    @computed_field  # derived presentation category; never stored
    @property
    def media_type(self) -> Literal["image", "video", "text"]:
        return article_media.classify(self.image_url, self.video_url)

    # Rows that predate these columns may hold NULLs.
    @field_validator("source_name", "source_url", mode="before")
    @classmethod
    def _none_to_empty(cls, v):
        return v or ""

    @field_validator("is_external", "is_demo", mode="before")
    @classmethod
    def _none_to_false(cls, v):
        return bool(v)

    class Config:
        from_attributes = True


class ArticleDetail(ArticleCard):
    body: str


class ArticlePage(BaseModel):
    items: list[ArticleCard]
    total: int
    page: int
    page_size: int


class AdminArticleCard(ArticleCard):
    fetched_at: datetime | None = None
    ingest_method: str | None = None
    ingest_provider: str | None = None


class AdminArticlePage(ArticlePage):
    items: list[AdminArticleCard]


class AdPreferences(BaseModel):
    consent: bool = False
    ad_categories: list[str] = []
    disliked_categories: list[str] = []
    preferred_language: Literal["", "en", "hi", "kn"] = ""
    content_types: list[Literal["image", "video", "gif"]] = []


# ── Admin helpers ─────────────────────────────────────────────────────────────


class AdminUserUpdate(BaseModel):
    is_admin: bool | None = None
    is_active: bool | None = None
    preferences: str | None = None
