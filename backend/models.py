from database import Base
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func


DEMO_CAMPAIGN_PREFIX = "[DEMO]"


class User(Base):
    __tablename__ = "users"
    ad_preference = relationship("UserAdPreference", uselist=False, lazy="joined", cascade="all, delete-orphan")

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    first_name = Column(String, default="")
    last_name = Column(String, default="")
    email = Column(String, unique=True, default="")
    gender = Column(
        String, default=""
    )  # male / female / non-binary / prefer-not-to-say
    age = Column(Integer, default=0)
    preferences = Column(String, default="")  # comma-separated e.g. "tech,gaming"
    is_admin = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)  # account status (added in v4)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    interactions = relationship("Interaction", back_populates="user")


class Campaign(Base):
    """A grouping of ads with a schedule and optional budget (added in v4)."""

    __tablename__ = "campaigns"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    status = Column(String, default="active")  # active / paused / draft / ended
    budget = Column(Float, nullable=True)
    start_date = Column(DateTime(timezone=True), nullable=True)
    end_date = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    ads = relationship("Ad", back_populates="campaign")


class Experiment(Base):
    """Configuration for a controlled recommendation model comparison."""

    __tablename__ = "recommendation_experiments"
    __table_args__ = (
        Index("ix_recommendation_experiments_status", "status"),
        Index(
            "uq_recommendation_experiments_one_active",
            "status",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    experiment_id = Column(String(100), unique=True, index=True, nullable=False)
    name = Column(String(200), nullable=False)
    status = Column(String(20), nullable=False, default="scheduled")
    assignment_scope = Column(String(20), nullable=False, default="actor")
    start_date = Column(DateTime(timezone=True), nullable=True)
    end_date = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now())

    variants = relationship(
        "ExperimentVariant",
        back_populates="experiment",
        cascade="all, delete-orphan",
        order_by="ExperimentVariant.id",
    )


class ExperimentVariant(Base):
    """One traffic allocation and model configuration within an experiment."""

    __tablename__ = "recommendation_experiment_variants"
    __table_args__ = (
        UniqueConstraint("experiment_id", "variant_id", name="uq_experiment_variant"),
        Index("ix_experiment_variants_experiment", "experiment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    experiment_id = Column(
        Integer, ForeignKey("recommendation_experiments.id"), nullable=False
    )
    variant_id = Column(String(100), nullable=False)
    allocation = Column(Float, nullable=False)
    model_name = Column(String(100), nullable=False)
    model_version = Column(String(50), nullable=False)
    configuration = Column(JSON, nullable=True)

    experiment = relationship("Experiment", back_populates="variants")


class ExperimentAssignment(Base):
    """Persisted stable assignment keyed by a one-way actor hash."""

    __tablename__ = "recommendation_experiment_assignments"
    __table_args__ = (
        UniqueConstraint(
            "experiment_id",
            "actor_key_hash",
            "placement",
            name="uq_experiment_assignment",
        ),
        Index("ix_experiment_assignments_experiment", "experiment_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    experiment_id = Column(
        Integer, ForeignKey("recommendation_experiments.id"), nullable=False
    )
    actor_key_hash = Column(String(64), nullable=False)
    placement = Column(String(50), nullable=False, default="")
    variant_id = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    experiment = relationship("Experiment")


class Ad(Base):
    __tablename__ = "ads"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True)
    content = Column(String)
    category = Column(String, index=True)  # e.g. "tech", "gaming"
    variant = Column(String)  # "A" or "B" only — no C
    image_url = Column(String, default="")
    media_url = Column(String, default="")  # video or GIF; image_url is its still
    media_type = Column(String, default="image")
    call_to_action = Column(String, default="")

    # ── Added in v4 (all optional / defaulted so old rows stay valid) ─────────
    advertiser = Column(String, default="")
    destination_url = Column(String, default="")
    placement = Column(String, default="any")  # any / feed / sidebar / inline / banner
    status = Column(String, default="active")  # active / paused / draft
    start_date = Column(DateTime(timezone=True), nullable=True)
    end_date = Column(DateTime(timezone=True), nullable=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id"), nullable=True)

    interactions = relationship("Interaction", back_populates="ad")
    campaign = relationship("Campaign", back_populates="ads")

    @property
    def is_demo(self) -> bool:
        """Synthetic demonstration record: belongs to a campaign named with the [DEMO] prefix."""
        campaign = self.campaign
        return bool(campaign is not None and (campaign.name or "").startswith(DEMO_CAMPAIGN_PREFIX))


class Interaction(Base):
    __tablename__ = "interactions"
    __table_args__ = (
        Index("ix_interactions_ad_type", "ad_id", "interaction_type"),
        UniqueConstraint(
            "impression_id", "interaction_type", name="uq_interactions_impression_type"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    ad_id = Column(Integer, ForeignKey("ads.id"))
    interaction_type = Column(String)  # "view" or "click"
    timestamp = Column(DateTime(timezone=True), server_default=func.now())
    impression_id = Column(String(36), nullable=True)
    anonymous_session_id = Column(String(255), nullable=True)
    placement = Column(String, nullable=True)
    # NULL means historical data predating attribution instrumentation.
    attribution_source = Column(String(20), nullable=True)

    user = relationship("User", back_populates="interactions")
    ad = relationship("Ad", back_populates="interactions")


class RecommendationDecision(Base):
    """One selected advertisement in one recommendation response."""

    __tablename__ = "recommendation_decisions"
    __table_args__ = (
        Index("ix_recommendation_decisions_ad", "ad_id"),
        Index("ix_recommendation_decisions_user", "user_id"),
        Index("ix_recommendation_decisions_session", "anonymous_session_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(String(36), unique=True, index=True, nullable=False)
    model_name = Column(String(100), nullable=False)
    model_version = Column(String(50), nullable=False)
    experiment_id = Column(String(100), nullable=True)
    experiment_variant = Column(String(100), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    anonymous_session_id = Column(String(255), nullable=True)
    ad_id = Column(Integer, ForeignKey("ads.id"), nullable=False)
    placement = Column(String, nullable=False)
    position = Column(Integer, nullable=False)
    # Additive Phase 2 logging. Nullable so historical decisions remain valid.
    candidate_set_snapshot = Column(JSON, nullable=True)
    context_snapshot = Column(JSON, nullable=True)
    feature_schema_version = Column(String(50), nullable=True)
    model_diagnostic = Column(JSON, nullable=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())


class AdImpression(Base):
    """A rendered/visible advertisement attributed to a decision."""

    __tablename__ = "ad_impressions"
    __table_args__ = (
        UniqueConstraint("decision_id", name="uq_ad_impressions_decision"),
        Index("ix_ad_impressions_ad", "ad_id"),
        Index("ix_ad_impressions_user", "user_id"),
        Index("ix_ad_impressions_session", "anonymous_session_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    impression_id = Column(String(36), unique=True, index=True, nullable=False)
    decision_id = Column(
        String(36), ForeignKey("recommendation_decisions.decision_id"), nullable=False
    )
    ad_id = Column(Integer, ForeignKey("ads.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    anonymous_session_id = Column(String(255), nullable=True)
    placement = Column(String, nullable=False)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AdPerformancePolicy(Base):
    """Configurable evidence policy for automated advertisement guardrails."""

    __tablename__ = "ad_performance_policies"

    id = Column(Integer, primary_key=True)
    min_impressions = Column(Integer, nullable=False, default=100)
    ctr_threshold = Column(Float, nullable=False, default=0.02)
    confidence_level = Column(Float, nullable=False, default=0.95)
    evaluation_window_days = Column(Integer, nullable=False, default=30)
    exclusion_evaluations = Column(Integer, nullable=False, default=2)
    recovery_evaluations = Column(Integer, nullable=False, default=2)
    exclusion_cooldown_hours = Column(Integer, nullable=False, default=24)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AdPerformanceEvaluation(Base):
    """Latest attributed evidence and state for one advertisement."""

    __tablename__ = "ad_performance_evaluations"
    __table_args__ = (
        UniqueConstraint("ad_id", name="uq_ad_performance_evaluation_ad"),
        Index("ix_ad_performance_evaluations_status", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    ad_id = Column(Integer, ForeignKey("ads.id"), nullable=False)
    status = Column(String(32), nullable=False, default="insufficient_data")
    evaluated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    window_start = Column(DateTime(timezone=True), nullable=False)
    window_end = Column(DateTime(timezone=True), nullable=False)
    impressions = Column(Integer, nullable=False, default=0)
    clicks = Column(Integer, nullable=False, default=0)
    ctr = Column(Float, nullable=False, default=0)
    ctr_lower = Column(Float, nullable=False, default=0)
    ctr_upper = Column(Float, nullable=False, default=0)
    min_impressions = Column(Integer, nullable=False)
    ctr_threshold = Column(Float, nullable=False)
    confidence_level = Column(Float, nullable=False)
    underperformance_streak = Column(Integer, nullable=False, default=0)
    recovery_streak = Column(Integer, nullable=False, default=0)
    last_transition_at = Column(DateTime(timezone=True), nullable=True)
    evaluation_signature = Column(String(160), nullable=True)
    exclusion_reason = Column(String(500), nullable=True)
    alternative_candidate_ids = Column(JSON, nullable=True)
    alternative_delivered = Column(Boolean, nullable=False, default=False)
    manual_override = Column(String(20), nullable=True)  # include / exclude

    ad = relationship("Ad")


class ContextualBanditState(Base):
    """Persistent sufficient statistics for one contextual model/ad/version."""

    __tablename__ = "contextual_bandit_states"
    __table_args__ = (
        UniqueConstraint("model_name", "model_version", "ad_id", name="uq_contextual_state_model_ad"),
        Index("ix_contextual_states_model", "model_name", "model_version"),
    )

    id = Column(Integer, primary_key=True, index=True)
    model_name = Column(String(100), nullable=False)
    model_version = Column(String(50), nullable=False)
    ad_id = Column(Integer, ForeignKey("ads.id"), nullable=False)
    feature_dimension = Column(Integer, nullable=False)
    regularization = Column(Float, nullable=False)
    a_matrix = Column(JSON, nullable=False)
    b_vector = Column(JSON, nullable=False)
    update_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    ad = relationship("Ad")


class ContextualFeedback(Base):
    """Idempotency record for matured contextual recommendation feedback."""

    __tablename__ = "contextual_feedback"
    __table_args__ = (
        UniqueConstraint("impression_id", name="uq_contextual_feedback_impression"),
        Index("ix_contextual_feedback_model", "model_name", "model_version"),
    )

    id = Column(Integer, primary_key=True, index=True)
    impression_id = Column(String(36), nullable=False)
    model_name = Column(String(100), nullable=False)
    model_version = Column(String(50), nullable=False)
    reward = Column(Float, nullable=False)
    processed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Article(Base):
    """News article. Rows pulled from RSS/APIs have is_external=True and link back
    to the publisher via source_url; fictional demo rows (legacy) use is_demo=True."""

    __tablename__ = "articles"

    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String, unique=True, index=True, nullable=False)
    title = Column(String, nullable=False)
    summary = Column(String, default="")
    body = Column(Text, default="")  # paragraphs separated by blank lines
    category = Column(String, index=True, nullable=False)
    author = Column(String, default="")
    image_url = Column(String, default="")
    image_alt = Column(String, default="")
    image_credit = Column(String, default="")
    # Video metadata supplied by an RSS feed / API provider. Nullable: older rows stay valid and
    # media_type (image / video / text) is derived from these plus image_url, never stored.
    video_url = Column(String, nullable=True)
    video_thumbnail_url = Column(String, nullable=True)
    video_mime_type = Column(String, nullable=True)
    read_minutes = Column(Integer, default=4)
    is_featured = Column(Boolean, default=False)
    is_demo = Column(Boolean, default=False)
    is_external = Column(Boolean, default=False)  # ingested from an RSS feed / news API
    source_name = Column(String, default="")  # e.g. "BBC News"
    source_url = Column(String, default="", index=True)  # canonical link to the original story
    status = Column(String, default="published")  # published / draft
    fetched_at = Column(DateTime(timezone=True))
    ingest_method = Column(String, default="")  # rss / api
    ingest_provider = Column(String, default="")
    published_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


class RSSFeed(Base):
    """Persistent HTTP validator and last-fetch state for a code-configured feed."""

    __tablename__ = "rss_feeds"

    id = Column(Integer, primary_key=True, index=True)
    feed_url = Column(String, unique=True, index=True, nullable=False)
    etag = Column(String, nullable=True)
    last_modified = Column(String, nullable=True)
    last_attempted_at = Column(DateTime(timezone=True), nullable=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    last_status_code = Column(Integer, nullable=True)


class NewsProviderState(Base):
    __tablename__ = "news_provider_state"

    provider = Column(String, primary_key=True)
    runs = Column(Integer, default=0)
    last_attempt_at = Column(DateTime(timezone=True))
    last_success_at = Column(DateTime(timezone=True))
    last_added = Column(Integer)
    last_error = Column(String, default="")
    next_eligible_fetch_at = Column(DateTime(timezone=True))
    last_request_at = Column(DateTime(timezone=True))
    last_status_code = Column(Integer)
    consecutive_failures = Column(Integer, default=0)


class NewsProviderRequest(Base):
    """One row per real outbound HTTP request to a news API (usage monitoring and quota guard)."""

    __tablename__ = "news_provider_requests"

    id = Column(Integer, primary_key=True)
    provider = Column(String, index=True, nullable=False)
    requested_at = Column(DateTime(timezone=True), index=True, nullable=False)
    status_code = Column(Integer)
    points = Column(Float, default=0.0)
    outcome = Column(String, default="")


class UserAdPreference(Base):
    """Opt-in advertising choices; a row exists only while consent is given."""

    __tablename__ = "user_ad_preferences"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    ad_categories = Column(String, default="")
    disliked_categories = Column(String, default="")
    preferred_language = Column(String, default="")
    content_types = Column(String, default="")


class SyntheticPersona(Base):
    __tablename__ = "synthetic_personas"

    id = Column(Integer, primary_key=True)
    profile = Column(JSON, nullable=False)


class AdEvaluation(Base):
    __tablename__ = "ad_evaluations"

    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    report = Column(JSON, nullable=False)


class MediaAsset(Base):
    """LEGACY: metadata for former Cloudinary uploads. No code writes to this table any more.
    Kept (not dropped) so existing production rows stay intact."""

    __tablename__ = "media_assets"

    id = Column(Integer, primary_key=True)
    url = Column(String, nullable=False)
    public_id = Column(String, default="")
    kind = Column(String, nullable=False)
    thumbnail_url = Column(String, default="")
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    duration = Column(Float, nullable=True)
    bytes = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
