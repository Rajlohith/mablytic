"""v4 API additions: articles, campaigns, ad management, targeting, overview.

Everything here is additive. Existing endpoints and their contracts live in
main.py and keep working; main.py only gains the `include_router` call, a
deliverability filter in /serve-ad, and a few small auth endpoints.
"""

import base64
import json
import hashlib
import hmac
import ipaddress
import logging
import os
import re
import secrets
import time
from typing import Literal
from uuid import uuid4
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlparse

import ad_rotation
import hybrid_delivery
import models
import news_ingest
import schemas
from ad_serving import ThompsonSamplingBandit, user_preference_categories
from auth import JWT_SECRET, get_current_user, get_optional_current_user, require_admin
from database import get_db
from evaluation_analytics import recommendation_evaluation_breakdowns
from contextual_bandits import update_from_feedback
from performance_guardrails import (
    evaluate_ads,
    get_policy,
    override_ad,
    serialize_evaluation,
    set_policy,
)
from experiments import (
    ASSIGNMENT_SCOPES,
    EXPERIMENT_STATUSES,
    SUPPORTED_MODELS,
    assignment_for,
    refresh_experiment_cache,
    validate_experiment_transition,
    validate_experiment_config,
)
from recommendation_models import select_ad
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import and_, desc, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

router = APIRouter()
log = logging.getLogger("mablytic.ads")

AD_STATUSES = ("active", "paused", "draft")
AD_PLACEMENTS = ("any", "feed", "sidebar", "inline", "banner")
CAMPAIGN_STATUSES = ("active", "paused", "draft", "ended")
ARTICLE_STATUSES = ("published", "draft")
RECOMMENDATION_MODEL = "thompson_sampling"
RECOMMENDATION_MODEL_VERSION = "1"
RECOMMENDATION_FEATURE_SCHEMA_VERSION = "1"
THOMPSON_SELECTION_POLICY = "thompson_sampling_v1"
PREFERENCE_FIRST_SELECTION_POLICY = "preference_first_thompson_sampling_v1"
PREFERENCE_FALLBACK_SELECTION_POLICY = "preference_fallback_thompson_sampling_v1"
ANONYMOUS_SESSION_COOKIE = "mablytic_anonymous_session"
ANONYMOUS_SESSION_MAX_AGE = 60 * 60 * 24 * 30
ANONYMOUS_TOKEN_CLOCK_SKEW = 5 * 60
ANONYMOUS_COOKIE_SAMESITE = os.getenv(
    "MABLYTIC_ANONYMOUS_COOKIE_SAMESITE", "none"
).lower()
ANONYMOUS_COOKIE_SECURE = os.getenv(
    "MABLYTIC_ANONYMOUS_COOKIE_SECURE", "1"
).lower() not in ("0", "false", "no")
if ANONYMOUS_COOKIE_SAMESITE not in ("lax", "strict", "none"):
    raise RuntimeError("MABLYTIC_ANONYMOUS_COOKIE_SAMESITE must be lax, strict, or none")
if ANONYMOUS_COOKIE_SAMESITE == "none" and not ANONYMOUS_COOKIE_SECURE:
    raise RuntimeError("SameSite=None anonymous cookies require Secure")
PRODUCTION_ALLOWED_ORIGINS = (
    "https://mablytic.web.app",
    "https://mablytic.firebaseapp.com",
)
DEVELOPMENT_ALLOWED_ORIGINS = PRODUCTION_ALLOWED_ORIGINS + (
    "http://127.0.0.1:8081",
    "http://localhost:8081",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:8001",
    "http://localhost:8001",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
)


def _parse_origin(value: str) -> str | None:
    """Return a canonical origin, rejecting URLs and opaque origins."""
    try:
        parsed = urlparse(value.strip())
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.params
            or parsed.query
            or parsed.fragment
            or parsed.hostname is None
        ):
            return None
        parsed.port
    except (ValueError, AttributeError):
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _parse_referer_origin(value: str) -> str | None:
    """Extract only the origin from an absolute HTTP(S) Referer URL."""
    try:
        parsed = urlparse(value.strip())
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.hostname is None
        ):
            return None
        parsed.port
    except (ValueError, AttributeError):
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _is_local_origin(origin: str) -> bool:
    """Identify localhost and IP loopback origins after canonical parsing."""
    hostname = urlparse(origin).hostname
    if hostname is None or hostname.lower() == "localhost":
        return hostname is not None
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _load_allowed_origins() -> frozenset[str]:
    raw = os.getenv("MABLYTIC_ALLOWED_ORIGINS")
    if raw is not None and not raw.strip():
        raw = None  # a blank value (e.g. from .env.example) means "use the defaults"
    environment = os.getenv("MABLYTIC_ENV", "production").strip().lower()
    if environment not in ("production", "development", "test"):
        raise RuntimeError("MABLYTIC_ENV must be production, development, or test")
    if raw is None:
        values = (
            PRODUCTION_ALLOWED_ORIGINS
            if environment == "production"
            else DEVELOPMENT_ALLOWED_ORIGINS
        )
    else:
        values = tuple(raw.split(","))
    origins = set()
    for value in values:
        origin = _parse_origin(value)
        if origin is None:
            raise RuntimeError(f"Invalid MABLYTIC_ALLOWED_ORIGINS value: {value!r}")
        if environment == "production" and _is_local_origin(origin):
            raise RuntimeError(
                f"Localhost or loopback origins are not allowed in production: {value!r}"
            )
        origins.add(origin)
    if not origins:
        raise RuntimeError("MABLYTIC_ALLOWED_ORIGINS must contain at least one origin")
    return frozenset(origins)


TRACKING_ALLOWED_ORIGINS = _load_allowed_origins()
if os.getenv("MABLYTIC_ENV", "production").strip().lower() == "development" and not any(
    _is_local_origin(origin) for origin in TRACKING_ALLOWED_ORIGINS
):
    logging.getLogger("uvicorn.error").warning(
        "MABLYTIC_ALLOWED_ORIGINS has no localhost origin: local ad impressions and clicks "
        "will be rejected with 403. Leave it blank for local development."
    )

# Ad/user preference categories -> news categories (used for personalization).
PREFERENCE_TO_ARTICLE_CATEGORIES: dict[str, list[str]] = {
    "tech": ["Technology", "Science"],
    "gaming": ["Technology", "Arts"],
    "fitness": ["Health", "Sports"],
    "health": ["Health", "Science"],
    "food": ["Health", "Business"],
    "travel": ["Travel", "World"],
    "sports": ["Sports"],
    "books": ["Arts", "Opinion"],
    "education": ["Education", "Science"],
}


# ── Helpers ───────────────────────────────────────────────────────────────────


def _utc(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat them as UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _in_window(start, end, now) -> bool:
    start, end = _utc(start), _utc(end)
    return (start is None or start <= now) and (end is None or now <= end)


def demo_delivery_allowed() -> bool:
    """Synthetic demonstration ads ([DEMO] campaigns) are delivered outside production, or anywhere when
    MABLYTIC_SERVE_DEMO_ADS is explicitly truthy. An explicit false always blocks them."""
    raw = os.getenv("MABLYTIC_SERVE_DEMO_ADS", "").strip().lower()
    if raw:
        return raw in {"1", "true", "yes", "on"}
    return os.getenv("MABLYTIC_ENV", "production").strip().lower() in {"development", "test"}


def is_ad_deliverable(ad: models.Ad, now: datetime | None = None) -> bool:
    """Delivery rules: active status, inside its schedule, campaign live, demo records only where allowed."""
    now = now or datetime.now(UTC)
    if ad.is_demo and not demo_delivery_allowed():
        return False
    if (ad.status or "active") != "active":
        return False
    if not _in_window(ad.start_date, ad.end_date, now):
        return False
    campaign = ad.campaign
    if campaign is not None:
        if (campaign.status or "active") != "active":
            return False
        if not _in_window(campaign.start_date, campaign.end_date, now):
            return False
    return True


def deliverable_ads(db: Session, placement: str | None = None) -> list[models.Ad]:
    # Avoid one lazy campaign query per advertisement while preserving the
    # existing Python eligibility rules and response ordering.
    ads = [
        a
        for a in db.query(models.Ad)
        .options(joinedload(models.Ad.campaign))
        .outerjoin(
            models.AdPerformanceEvaluation,
            models.AdPerformanceEvaluation.ad_id == models.Ad.id,
        )
        .filter(
            or_(
                models.AdPerformanceEvaluation.id.is_(None),
                models.AdPerformanceEvaluation.status != "temporarily_excluded",
                models.AdPerformanceEvaluation.manual_override == "include",
            )
        )
        .all()
        if is_ad_deliverable(a)
    ]
    if placement and placement != "any":
        # Ads configured for "any" fit everywhere; otherwise placement must match.
        ads = [a for a in ads if (a.placement or "any") in ("any", placement)]
    return ads


def _parse_ids(raw: str) -> set[int]:
    try:
        ids = {int(v.strip()) for v in raw.split(",") if v.strip()}
        if any(i <= 0 for i in ids):
            raise ValueError
        return ids
    except ValueError:
        raise HTTPException(
            status_code=422, detail="exclude_ids must contain positive integer IDs."
        )


def _anonymous_session(
    request: Request | None, response: Response | None
) -> str | None:
    """Get or issue a privacy-preserving first-party anonymous session token."""
    if request is None:
        return None
    session_id = request.cookies.get(ANONYMOUS_SESSION_COOKIE)
    if _valid_anonymous_session_id(session_id):
        return session_id
    session_id = _new_anonymous_session_id()
    if response is not None:
        response.set_cookie(
            ANONYMOUS_SESSION_COOKIE,
            session_id,
            max_age=ANONYMOUS_SESSION_MAX_AGE,
            httponly=True,
            secure=ANONYMOUS_COOKIE_SECURE,
            samesite=ANONYMOUS_COOKIE_SAMESITE,
            path="/",
        )
    return session_id


def _request_anonymous_session(request: Request | None) -> str | None:
    """Return an existing valid token without issuing or mutating cookies."""
    if request is None:
        return None
    value = request.cookies.get(ANONYMOUS_SESSION_COOKIE)
    return value if _valid_anonymous_session_id(value) else None


def _valid_anonymous_session_id(value: str | None) -> bool:
    """Accept only signed, non-expired random tokens."""
    if not value:
        return False
    try:
        random_part, issued_at_raw, expires_at_raw, signature = value.split(".", 3)
        for timestamp in (issued_at_raw, expires_at_raw):
            if not re.fullmatch(r"[0-9]+", timestamp):
                return False
            if len(timestamp) > 1 and timestamp.startswith("0"):
                return False
        issued_at = int(issued_at_raw)
        expires_at = int(expires_at_raw)
    except (ValueError, TypeError):
        return False
    if not re.fullmatch(r"[A-Za-z0-9_-]{32}", random_part):
        return False
    if expires_at <= issued_at:
        return False
    if expires_at - issued_at > ANONYMOUS_SESSION_MAX_AGE:
        return False
    now = int(time.time())
    if issued_at > now + ANONYMOUS_TOKEN_CLOCK_SKEW or expires_at <= now:
        return False
    payload = f"{random_part}.{issued_at}.{expires_at}"
    expected = _anonymous_session_signature(payload)
    return hmac.compare_digest(signature, expected)


def _anonymous_session_signature(payload: str) -> str:
    digest = hmac.new(
        JWT_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
    ).digest()[:16]
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _new_anonymous_session_id() -> str:
    random_part = secrets.token_urlsafe(24)
    issued_at = int(time.time())
    expires_at = issued_at + ANONYMOUS_SESSION_MAX_AGE
    payload = f"{random_part}.{issued_at}.{expires_at}"
    return f"{payload}.{_anonymous_session_signature(payload)}"


def _validate_tracking_origin(
    request: Request, current_user: models.User | None
) -> None:
    """Require an approved web origin for cookie-authenticated writes."""
    origin = request.headers.get("origin")
    cookie_present = ANONYMOUS_SESSION_COOKIE in request.cookies
    bearer_only = current_user is not None and not cookie_present
    if bearer_only and origin is None and request.headers.get("referer") is None:
        return

    if origin is not None:
        valid_origin = _parse_origin(origin) in TRACKING_ALLOWED_ORIGINS
    else:
        referer = request.headers.get("referer")
        valid_origin = (
            referer is not None
            and _parse_referer_origin(referer) in TRACKING_ALLOWED_ORIGINS
        )
    if not valid_origin:
        raise HTTPException(status_code=403, detail="Attribution origin is not allowed.")


def _ad_payload(ad: models.Ad, decision: models.RecommendationDecision) -> dict:
    payload = schemas.AdResponse.model_validate(ad).model_dump()
    payload.update(
        decision_id=decision.decision_id,
        recommendation_model=decision.model_name,
        recommendation_model_version=decision.model_version,
    )
    return payload


def record_recommendation_decisions(
    db: Session,
    selections: dict[str, list[models.Ad]],
    *,
    user_id: int | None = None,
    anonymous_session_id: str | None = None,
    decision_metadata: dict[tuple[str, int, int], dict] | None = None,
    commit: bool = True,
) -> dict[tuple[str, int, int], models.RecommendationDecision]:
    """Persist one decision per returned ad, preserving placement-local position."""
    decisions: dict[tuple[str, int, int], models.RecommendationDecision] = {}
    rows = []
    for placement, ads in selections.items():
        for position, ad in enumerate(ads):
            row = models.RecommendationDecision(
                decision_id=str(uuid4()),
                model_name=RECOMMENDATION_MODEL,
                model_version=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("model_version", RECOMMENDATION_MODEL_VERSION),
                experiment_id=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("experiment_id"),
                experiment_variant=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("experiment_variant"),
                user_id=user_id,
                anonymous_session_id=anonymous_session_id,
                ad_id=ad.id,
                placement=placement,
                position=position,
                candidate_set_snapshot=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("candidate_set"),
                context_snapshot=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("context"),
                feature_schema_version=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("feature_schema_version"),
                model_diagnostic=(decision_metadata or {}).get(
                    (placement, position, ad.id), {}
                ).get("model_diagnostic"),
            )
            row.model_name = (decision_metadata or {}).get(
                (placement, position, ad.id), {}
            ).get("model_name", RECOMMENDATION_MODEL)
            rows.append(row)
            decisions[(placement, position, ad.id)] = row
    if rows:
        db.add_all(rows)
        db.flush()
        if commit:
            db.commit()
    return decisions


def _delivery_result(
    selections: dict[str, list[models.Ad]],
    decisions: dict[tuple[str, int, int], models.RecommendationDecision],
    *,
    as_payload: bool,
) -> dict[str, list]:
    if not as_payload:
        return selections
    return {
        placement: [
            _ad_payload(ad, decisions[(placement, position, ad.id)])
            for position, ad in enumerate(ads)
        ]
        for placement, ads in selections.items()
    }


def _pick_distinct(
    db: Session,
    pool: list[models.Ad],
    count: int,
    excluded: set[int],
    bandit: ThompsonSamplingBandit | None = None,
    selection_trace: list[list[int]] | None = None,
    selection_state: list[dict] | None = None,
    selection_stage: str = "general",
    model_name: str = RECOMMENDATION_MODEL,
    model_configuration: dict | None = None,
    position_offset: int = 0,
    top_up: bool = False,
) -> list[models.Ad]:
    """Pick up to ``count`` ads, avoiding ``excluded`` while alternatives exist.

    With ``top_up`` a shortfall is filled from excluded ads (never repeating one
    already chosen for this slot) rather than returning fewer than requested.
    """
    bandit = bandit or ThompsonSamplingBandit(db)
    if model_name in {"linucb", "contextual_thompson_sampling"} and not db.info.get(
        "contextual_feedback_processed"
    ):
        update_from_feedback(db)
        db.info["contextual_feedback_processed"] = True
    bandit.load_stats(pool)
    remaining = [a for a in pool if a.id not in excluded] or list(pool)
    chosen: list[models.Ad] = []
    topped_up = False
    while len(chosen) < count:
        if not remaining:
            if top_up and not topped_up:
                topped_up = True
                taken = {a.id for a in chosen}
                remaining = [a for a in pool if a.id not in taken]
                continue
            break
        if selection_trace is not None:
            selection_trace.append([ad.id for ad in remaining])
        configuration = dict(model_configuration or {})
        if model_name in {"linucb", "contextual_thompson_sampling"}:
            context = dict(configuration.get("__context", {}))
            context["model_version"] = context.get("model_version", "1")
            configuration["__context"] = context
            configuration["__context_position"] = position_offset + len(chosen)
        ad, model_state = select_ad(model_name, remaining, bandit, configuration)
        if selection_state is not None:
            selection_state.append(
                {
                    **model_state,
                    "selection_stage": selection_stage,
                }
            )
        chosen.append(ad)
        remaining = [a for a in remaining if a.id != ad.id]
    return chosen


def _contextual_configuration(
    configuration: dict | None,
    *,
    user_id: int | None,
    preferences: set[str],
    placement: str,
    model_version: str,
) -> dict:
    values = dict(configuration or {})
    values["__context"] = {
        "authenticated": user_id is not None,
        "preferences": sorted(preferences),
        "placement": placement,
        "model_version": model_version,
    }
    return values


def _validate_batch_placements(
    request: schemas.AdBatchRequest,
) -> list[tuple[str, int, set[int]]]:
    unknown = sorted(set(request.placements) - set(AD_PLACEMENTS))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"placement must be one of {AD_PLACEMENTS}; invalid: {', '.join(unknown)}.",
        )
    return [
        (placement, options.count, set(options.exclude_ids))
        for placement, options in request.placements.items()
    ]


def _placement_pool(pool: list[models.Ad], placement: str) -> list[models.Ad]:
    """Filter one already-loaded deliverable pool without another query."""
    if placement == "any":
        return pool
    return [ad for ad in pool if (ad.placement or "any") in ("any", placement)]


def _shared_bandit(db: Session, pools: list[list[models.Ad]]) -> ThompsonSamplingBandit:
    """Load interaction statistics once for all placement candidate pools."""
    unique: list[models.Ad] = []
    seen: set[int] = set()
    for pool in pools:
        for ad in pool:
            if ad.id not in seen:
                seen.add(ad.id)
                unique.append(ad)
    bandit = ThompsonSamplingBandit(db)
    bandit.load_stats(unique)
    return bandit


def _select_personalized(
    db: Session,
    pool: list[models.Ad],
    count: int,
    excluded: set[int],
    preferences: set[str],
    bandit: ThompsonSamplingBandit,
    selection_trace: list[list[int]] | None = None,
    selection_state: list[dict] | None = None,
    model_name: str = RECOMMENDATION_MODEL,
    model_configuration: dict | None = None,
) -> list[models.Ad]:
    """Apply the existing preference-first selection rules to one placement."""
    if not preferences:
        return _pick_distinct(
            db,
            pool,
            count,
            excluded,
            bandit,
            selection_trace,
            selection_state,
            "general",
            model_name,
            model_configuration,
        )

    matching = [ad for ad in pool if (ad.category or "").lower() in preferences]
    others = [ad for ad in pool if ad not in matching]
    matching_trace: list[list[int]] = []
    others_trace: list[list[int]] = []
    matching_state: list[dict] = []
    others_state: list[dict] = []
    picked = (
        _pick_distinct(
            db,
            matching,
            count,
            excluded,
            bandit,
            matching_trace,
            matching_state,
            "preference_first",
            model_name,
            model_configuration,
        )
        if matching
        else []
    )
    if len(picked) < count and others:
        picked += _pick_distinct(
            db,
            others,
            count - len(picked),
            excluded | {ad.id for ad in picked},
            bandit,
            others_trace,
            others_state,
            "preference_fallback",
            model_name,
            model_configuration,
            position_offset=len(picked),
        )
    if selection_trace is not None:
        selection_trace.extend(matching_trace)
        selection_trace.extend(others_trace)
    if selection_state is not None:
        selection_state.extend(matching_state)
        selection_state.extend(others_state)
    return picked


def _selection_policy(preferences: set[str], matching: list[models.Ad]) -> tuple[str, bool]:
    """Describe the selection path without changing its selection behavior."""
    if not preferences:
        return THOMPSON_SELECTION_POLICY, False
    if matching:
        return PREFERENCE_FIRST_SELECTION_POLICY, True
    return PREFERENCE_FALLBACK_SELECTION_POLICY, False


def _selection_policy_for_model(policy: str, model_name: str, model_version: str) -> str:
    """Keep policy metadata descriptive when an experiment selects another model."""
    if model_name == RECOMMENDATION_MODEL:
        return policy
    stage = policy.rsplit("_thompson_sampling_v", 1)[0]
    if stage == policy:
        stage = "general"
    return f"{stage}_{model_name}_v{model_version}"


def _decision_metadata_for_selection(
    *,
    placement: str,
    eligible_pool: list[models.Ad],
    placement_pool: list[models.Ad],
    selected: list[models.Ad],
    excluded: set[int],
    selection_trace: list[list[int]],
    selection_state: list[dict],
    user_id: int | None,
    preferences: set[str],
    preference_match_applied: bool,
    selection_policy: str,
    model_name: str,
    model_version: str,
    experiment_id: str | None,
    experiment_variant: str | None,
) -> list[dict]:
    """Build serializable, decision-time metadata without resampling."""
    eligible_ids = [ad.id for ad in eligible_pool]
    placement_ids = [ad.id for ad in placement_pool]
    actor_type = "authenticated" if user_id is not None else "anonymous"
    base_context = {
        "actor_type": actor_type,
        "preference_categories": sorted(preferences),
        "preference_match_applied": preference_match_applied,
        "selection_policy": selection_policy,
    }
    metadata = []
    for position, ad in enumerate(selected):
        selection_pool = (
            selection_trace[position]
            if position < len(selection_trace)
            else [candidate.id for candidate in placement_pool]
        )
        state = (
            selection_state[position]
            if position < len(selection_state)
            else {
                "candidate_states": [],
                "selected_ad_id": ad.id,
                "selection_stage": "unknown",
            }
        )
        context = dict(base_context)
        if state.get("targeting_source"):
            context["targeting_source"] = state["targeting_source"]
        if state.get("feature_vector") is not None:
            context["feature_vector"] = state["feature_vector"]
            context["feature_names"] = state.get("feature_names")
            context["feature_schema_version"] = state.get(
                "feature_schema_version", RECOMMENDATION_FEATURE_SCHEMA_VERSION
            )
        metadata.append(
            {
                "candidate_set": {
                    # These arrays preserve the exact order supplied to the
                    # filtering/selection stages; they are not sorted.
                    "eligible_candidate_ids": eligible_ids,
                    "placement_candidate_ids": placement_ids,
                    "selection_pool_ids": selection_pool,
                    "excluded_candidate_ids": sorted(excluded),
                },
                "context": context,
                "feature_schema_version": state.get(
                    "feature_schema_version", RECOMMENDATION_FEATURE_SCHEMA_VERSION
                ),
                "model_name": model_name,
                "model_version": model_version,
                "experiment_id": experiment_id,
                "experiment_variant": experiment_variant,
                "model_diagnostic": {
                    "type": f"{model_name}_state",
                    "model_name": model_name,
                    "model_version": model_version,
                    "placement": placement,
                    "selection_position": position,
                    "selection_policy": selection_policy,
                    "selection_stage": state["selection_stage"],
                    "candidate_states": state["candidate_states"],
                    "selected_ad_id": state["selected_ad_id"],
                    "propensity": state.get("propensity"),
                    "propensity_status": state.get(
                        "propensity_status", "not_recorded"
                    ),
                    "model_name": model_name,
                    "experiment_id": experiment_id,
                    "experiment_variant": experiment_variant,
                },
            }
        )
    return metadata


def _decision_metadata_map(
    *,
    placement: str,
    eligible_pool: list[models.Ad],
    placement_pool: list[models.Ad],
    selected: list[models.Ad],
    excluded: set[int],
    selection_trace: list[list[int]],
    selection_state: list[dict],
    user_id: int | None,
    preferences: set[str],
    preference_match_applied: bool,
    selection_policy: str,
    model_name: str = RECOMMENDATION_MODEL,
    model_version: str = RECOMMENDATION_MODEL_VERSION,
    experiment_id: str | None = None,
    experiment_variant: str | None = None,
) -> dict[tuple[str, int, int], dict]:
    return {
        (placement, position, ad.id): metadata
        for position, (ad, metadata) in enumerate(
            zip(
                selected,
                _decision_metadata_for_selection(
                    placement=placement,
                    eligible_pool=eligible_pool,
                    placement_pool=placement_pool,
                    selected=selected,
                    excluded=excluded,
                    selection_trace=selection_trace,
                    selection_state=selection_state,
                    user_id=user_id,
                    preferences=preferences,
                    preference_match_applied=preference_match_applied,
                    selection_policy=selection_policy,
                    model_name=model_name,
                    model_version=model_version,
                    experiment_id=experiment_id,
                    experiment_variant=experiment_variant,
                ),
            )
        )
    }


def _log_delivery(
    *,
    kind: str,
    placement: str,
    started: float,
    pool_ms: float,
    pool_count: int,
    selected_count: int,
    selection_ms: float,
) -> None:
    """Emit safe, structured delivery timings without user or token data."""
    log.info(
        "ad_delivery %s",
        json.dumps(
            {
                "kind": kind,
                "placement": placement,
                "pool_count": pool_count,
                "selected_count": selected_count,
                "pool_ms": round(pool_ms, 2),
                "selection_ms": round(selection_ms, 2),
                "total_ms": round((time.perf_counter() - started) * 1000, 2),
            },
            separators=(",", ":"),
        ),
    )


def _validate_url(value: str | None, field: str, allow_relative: bool) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if allow_relative and value.startswith("/") and not value.startswith("//"):
        return value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(
            status_code=422,
            detail=f"{field} must be a valid http(s) URL"
            + (" or a path starting with /." if allow_relative else "."),
        )
    return value


_MEDIA_PATH_RE = re.compile(r"\.(?:mp4|webm|m4v|mov|ogv|gif|jpe?g|png|webp|avif|svg)$", re.I)


def _validate_destination_is_landing_page(data: dict, existing: models.Ad | None = None) -> None:
    """The advertiser destination is a landing page. It must never be (or point at) the creative's own media."""
    dest = (data.get("destination_url") or "").strip()
    if not dest:
        return
    if _MEDIA_PATH_RE.search(urlparse(dest).path):
        raise HTTPException(status_code=422, detail="destination_url must be the advertiser's landing page, not an image, video or GIF file.")
    media = {
        (data.get(key) if key in data else getattr(existing, key, "") or "") or ""
        for key in ("media_url", "image_url")
    }
    if dest in {m.strip() for m in media if m and m.strip()}:
        raise HTTPException(status_code=422, detail="destination_url must differ from media_url / image_url.")


def _validate_ad_fields(data: dict, db: Session, existing: models.Ad | None = None) -> None:
    if data.get("variant") is not None and data["variant"] not in ("A", "B"):
        raise HTTPException(status_code=400, detail="Variant must be 'A' or 'B'.")
    if data.get("placement") is not None and data["placement"] not in AD_PLACEMENTS:
        raise HTTPException(
            status_code=422, detail=f"placement must be one of {AD_PLACEMENTS}."
        )
    if data.get("status") is not None and data["status"] not in AD_STATUSES:
        raise HTTPException(
            status_code=422, detail=f"status must be one of {AD_STATUSES}."
        )
    if "destination_url" in data:
        data["destination_url"] = _validate_url(
            data["destination_url"], "destination_url", allow_relative=False
        )
        _validate_destination_is_landing_page(data, existing)
    if "media_url" in data:
        url = _validate_url(data["media_url"] or "", "media_url", allow_relative=True) or ""
        path = url.split("?")[0].lower()
        kind = "video" if path.endswith((".mp4", ".webm")) else "gif" if path.endswith(".gif") else "image"
        if url and kind == "image":
            raise HTTPException(status_code=422, detail="media_url must end in .mp4, .webm or .gif.")
        data["media_url"], data["media_type"] = url, kind
    if "image_url" in data:
        data["image_url"] = _validate_url(
            data["image_url"], "image_url", allow_relative=True
        )
    start, end = _utc(data.get("start_date")), _utc(data.get("end_date"))
    if start and end and end < start:
        raise HTTPException(status_code=422, detail="end_date must be after start_date.")
    if data.get("campaign_id") is not None:
        if not db.get(models.Campaign, data["campaign_id"]):
            raise HTTPException(status_code=404, detail="Campaign not found.")


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:90] or "article"


def _unique_slug(db: Session, base: str, ignore_id: int | None = None) -> str:
    slug, n = base, 2
    while True:
        q = db.query(models.Article).filter(models.Article.slug == slug)
        if ignore_id:
            q = q.filter(models.Article.id != ignore_id)
        if not q.first():
            return slug
        slug, n = f"{base}-{n}", n + 1


def _media_conditions():
    """SQL equivalents of article_media.classify(): a stored http(s) video URL => video; else a usable
    http(s) or site-relative image => image; else text. Kept next to the Python rule on purpose."""
    A = models.Article
    has_video = and_(A.video_url.isnot(None), or_(func.trim(A.video_url).like("https://%"), func.trim(A.video_url).like("http://%")))
    has_image = and_(
        A.image_url.isnot(None),
        or_(func.trim(A.image_url).like("https://%"), func.trim(A.image_url).like("http://%"), func.trim(A.image_url).like("/%")),
    )
    return has_video, has_image


def _media_filter(q, media: str | None):
    """Partition articles into the three presentation categories without overlap."""
    if not media:
        return q
    has_video, has_image = _media_conditions()
    if media == "video":
        return q.filter(has_video)
    if media == "image":
        return q.filter(~has_video, has_image)
    return q.filter(~has_video, ~has_image)


def _article_filters(q, category: str | None, search: str | None):
    if category:
        q = q.filter(func.lower(models.Article.category) == category.lower())
    if search:
        like = f"%{search.strip().lower()}%"
        q = q.filter(
            or_(
                func.lower(models.Article.title).like(like),
                func.lower(models.Article.summary).like(like),
            )
        )
    return q


def _page(q, page: int, page_size: int) -> schemas.ArticlePage:
    total = q.count()
    items = (
        q.order_by(desc(models.Article.published_at), desc(models.Article.id))
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return schemas.ArticlePage(
        items=items, total=total, page=page, page_size=page_size
    )


def _ad_stats(db: Session) -> dict[int, tuple[int, int]]:
    """Return only recommendation-attributed impressions and clicks.

    An impression is the exposure denominator. A click is valid only when it
    points to an existing impression for the same advertisement and is marked
    as impression-attributed. Historical NULL and legacy interactions are
    intentionally excluded from this reporting population.
    """
    stats: dict[int, list[int]] = {}
    for ad_id, n in (
        db.query(models.AdImpression.ad_id, func.count(models.AdImpression.id))
        .join(
            models.RecommendationDecision,
            and_(
                # decision_id is the public UUID string and is the FK target;
                # RecommendationDecision.id is the unrelated integer PK.
                models.AdImpression.decision_id
                == models.RecommendationDecision.decision_id,
                models.AdImpression.ad_id == models.RecommendationDecision.ad_id,
            ),
        )
        .group_by(models.AdImpression.ad_id)
        .all()
    ):
        stats.setdefault(ad_id, [0, 0])[0] = n
    for ad_id, n in (
        db.query(models.Interaction.ad_id, func.count(models.Interaction.id))
        .join(
            models.AdImpression,
            and_(
                models.AdImpression.impression_id == models.Interaction.impression_id,
                models.AdImpression.ad_id == models.Interaction.ad_id,
            ),
        )
        .join(
            models.RecommendationDecision,
            and_(
                models.AdImpression.decision_id == models.RecommendationDecision.decision_id,
                models.AdImpression.ad_id == models.RecommendationDecision.ad_id,
            ),
        )
        .filter(
            models.Interaction.interaction_type == "click",
            models.Interaction.attribution_source == "impression",
        )
        .group_by(models.Interaction.ad_id)
        .all()
    ):
        stats.setdefault(ad_id, [0, 0])[1] = n
    return {k: (v[0], v[1]) for k, v in stats.items()}


def _legacy_ad_stats(db: Session) -> dict[int, tuple[int, int]]:
    """Return historical/legacy interactions separately from attributed metrics."""
    rows = (
        db.query(
            models.Interaction.ad_id,
            models.Interaction.interaction_type,
            func.count(models.Interaction.id),
        )
        .filter(
            or_(
                models.Interaction.attribution_source.is_(None),
                models.Interaction.attribution_source == "legacy",
            )
        )
        .group_by(models.Interaction.ad_id, models.Interaction.interaction_type)
        .all()
    )
    stats: dict[int, list[int]] = {}
    for ad_id, kind, n in rows:
        entry = stats.setdefault(ad_id, [0, 0])
        if kind == "view":
            entry[0] = n
        elif kind == "click":
            entry[1] = n
    return {k: (v[0], v[1]) for k, v in stats.items()}


# ═══════════════════════════════════════════════════════════════════════════════
# PUBLIC ARTICLES
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/articles", response_model=schemas.ArticlePage, tags=["Articles"])
def list_articles(
    category: str | None = None,
    q: str | None = None,
    featured: bool | None = None,
    media: Literal["image", "video", "text"] | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(12, ge=1, le=48),
    db: Session = Depends(get_db),
):
    query = db.query(models.Article).filter(models.Article.status == "published")
    query = _article_filters(query, category, q)
    query = _media_filter(query, media)
    if featured is not None:
        query = query.filter(models.Article.is_featured == featured)
    return _page(query, page, page_size)


@router.get("/articles/categories", tags=["Articles"])
def article_categories(db: Session = Depends(get_db)):
    rows = (
        db.query(models.Article.category, func.count(models.Article.id))
        .filter(models.Article.status == "published")
        .group_by(models.Article.category)
        .order_by(models.Article.category)
        .all()
    )
    return [{"name": name, "count": n} for name, n in rows]


@router.get("/articles/sections", tags=["Articles"])
def article_sections(
    per_section: int = Query(5, ge=1, le=12),
    media: Literal["image", "video", "text"] | None = None,
    db: Session = Depends(get_db),
):
    """Latest articles grouped by category — one call for the homepage grids.

    The category/count query remains separate because the response needs the
    full published count for every category. The second query uses a portable
    SQL window function to keep only the newest ``per_section`` rows per
    category in the database, avoiding one article query per category.
    """
    cats = (
        _media_filter(
            db.query(models.Article.category, func.count(models.Article.id)).filter(models.Article.status == "published"),
            media,
        )
        .group_by(models.Article.category)
        .all()
    )

    if not cats:
        return []

    ranked_base = _media_filter(
        db.query(
            models.Article.id.label("article_id"),
            models.Article.category.label("article_category"),
            func.row_number()
            .over(
                partition_by=models.Article.category,
                order_by=(
                    models.Article.published_at.desc(),
                    models.Article.id.desc(),
                ),
            )
            .label("section_rank"),
        ).filter(models.Article.status == "published"),
        media,
    )
    ranked = ranked_base.subquery()
    articles = (
        db.query(models.Article)
        .join(ranked, models.Article.id == ranked.c.article_id)
        .filter(
            models.Article.status == "published",
            ranked.c.section_rank <= per_section,
        )
        .order_by(desc(models.Article.published_at), desc(models.Article.id))
        .all()
    )

    grouped: dict[str, list[models.Article]] = {name: [] for name, _ in cats}
    for article in articles:
        grouped[article.category].append(article)

    out = []
    for name, total in cats:
        items = grouped[name]
        out.append(
            {
                "name": name,
                "count": total,
                "items": [schemas.ArticleCard.model_validate(a).model_dump(mode="json") for a in items],
            }
        )
    return out


@router.get("/articles/for-you", response_model=schemas.ArticlePage, tags=["Articles"])
def articles_for_you(
    page: int = Query(1, ge=1),
    page_size: int = Query(12, ge=1, le=48),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Articles in categories mapped from the user's saved preferences."""
    cats: list[str] = []
    for pref in user_preference_categories(user):
        cats += PREFERENCE_TO_ARTICLE_CATEGORIES.get(pref, [])
    query = db.query(models.Article).filter(models.Article.status == "published")
    if cats:
        query = query.filter(models.Article.category.in_(sorted(set(cats))))
    return _page(query, page, page_size)


@router.get("/articles/{slug}", response_model=schemas.ArticleDetail, tags=["Articles"])
def get_article(slug: str, db: Session = Depends(get_db)):
    art = (
        db.query(models.Article)
        .filter(models.Article.slug == slug, models.Article.status == "published")
        .first()
    )
    if not art:
        raise HTTPException(status_code=404, detail="Article not found.")
    return art


@router.get("/articles/{slug}/related", response_model=list[schemas.ArticleCard], tags=["Articles"])
def related_articles(slug: str, limit: int = Query(4, ge=1, le=12), db: Session = Depends(get_db)):
    art = db.query(models.Article).filter(models.Article.slug == slug).first()
    if not art:
        raise HTTPException(status_code=404, detail="Article not found.")
    return (
        db.query(models.Article)
        .filter(
            models.Article.status == "published",
            models.Article.category == art.category,
            models.Article.id != art.id,
        )
        .order_by(desc(models.Article.published_at))
        .limit(limit)
        .all()
    )


# ═══════════════════════════════════════════════════════════════════════════════
# AD DELIVERY (public + personalized batch)
# ═══════════════════════════════════════════════════════════════════════════════


def _apply_ad_prefs(db, user, pool, interests):
    """Add opted-in ad categories and drop disliked ones."""
    row = user.ad_preference  # joined with the user, so no extra query
    if row is None:
        return pool, interests
    split = lambda v: {x.strip().lower() for x in (v or "").split(",") if x.strip()}
    disliked = split(row.disliked_categories)
    pool = [a for a in pool if (a.category or "").lower() not in disliked]
    return pool, (interests | split(row.ad_categories)) - disliked


@router.get("/users/me/ad-preferences", response_model=schemas.AdPreferences, tags=["Users"])
def get_ad_preferences(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    row = db.get(models.UserAdPreference, user.id)
    if row is None:
        return schemas.AdPreferences()
    return schemas.AdPreferences(
        consent=True,
        ad_categories=[x for x in row.ad_categories.split(",") if x],
        disliked_categories=[x for x in row.disliked_categories.split(",") if x],
        preferred_language=row.preferred_language or "",
        content_types=[x for x in (row.content_types or "").split(",") if x],
    )


@router.put("/users/me/ad-preferences", response_model=schemas.AdPreferences, tags=["Users"])
def put_ad_preferences(body: schemas.AdPreferences, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    row = db.get(models.UserAdPreference, user.id)
    if not body.consent:
        if row is not None:
            db.delete(row)
        db.commit()
        return schemas.AdPreferences()
    if row is None:
        row = models.UserAdPreference(user_id=user.id)
        db.add(row)
    row.ad_categories = ",".join(body.ad_categories[:20])
    row.disliked_categories = ",".join(body.disliked_categories[:20])
    row.preferred_language = body.preferred_language
    row.content_types = ",".join(dict.fromkeys(body.content_types))
    db.commit()
    return body


AD_SECTIONS = ad_rotation.sections_by_ad_category(PREFERENCE_TO_ARTICLE_CATEGORIES)
EXPOSURE_WINDOW = timedelta(hours=24)


def _recent_exposure(db: Session, user_id: int | None, session_id: str | None) -> dict[int, int]:
    """Impressions this viewer actually rendered in the last 24 h (existing ad_impressions rows)."""
    if user_id is None and not session_id:
        return {}
    query = db.query(models.AdImpression.ad_id, func.count(models.AdImpression.id)).filter(
        models.AdImpression.timestamp >= datetime.now(UTC) - EXPOSURE_WINDOW
    )
    query = query.filter(
        models.AdImpression.user_id == user_id if user_id is not None else models.AdImpression.anonymous_session_id == session_id
    )
    return {ad_id: n for ad_id, n in query.group_by(models.AdImpression.ad_id).all()}


def _rotated(db, pool, count, *, article=None, section="", preferences=(), user_id=None, session_id=None, avoid=(),
             reserve_preferences=False):
    """Randomised, relevance-tiered, exposure-aware candidate window (see ad_rotation). A no-op for small pools."""
    ctx = ad_rotation.RotationContext(
        section=(article.category if article is not None else (section or "")),
        topic_text=(f"{article.title} {article.summary}" if article is not None else ""),
        preferences=frozenset(preferences),
        ad_sections=AD_SECTIONS,
        reserve_preferences=reserve_preferences and article is not None,
    )
    return ad_rotation.narrow_pool(
        pool, count, ctx, exposure=lambda: _recent_exposure(db, user_id, session_id), avoid=avoid
    )


def _context_article(db, slug):
    if not slug:
        return None
    return db.query(models.Article).filter(
        models.Article.slug == slug, models.Article.status == "published"
    ).first()


@router.post(
    "/public/ads/batch",
    response_model=schemas.AdBatchResponse,
    tags=["Ad Serving"],
)
def public_ads_batch(
    request: schemas.AdBatchRequest,
    db: Session = Depends(get_db),
    http_request: Request = None,
    response: Response = None,
):
    """Anonymous multi-placement delivery using one pool and stats load."""
    started = time.perf_counter()
    requested = _validate_batch_placements(request)
    pool_started = time.perf_counter()
    pool = deliverable_ads(db)
    pool_ms = (time.perf_counter() - pool_started) * 1000
    placement_pools = [
        _placement_pool(pool, placement) for placement, _, _ in requested
    ]
    bandit = _shared_bandit(db, placement_pools)
    result: dict[str, list[models.Ad]] = {}
    decision_metadata: dict[tuple[str, int, int], dict] = {}
    session_id = _anonymous_session(http_request, response)

    article = _context_article(db, request.article_slug)
    for (placement, count, excluded), candidates in zip(requested, placement_pools):
        # Nearby slots on one page do not repeat a creative while alternatives exist.
        used_ids = {ad.id for ads in result.values() for ad in ads}
        excluded = set(excluded) | used_ids
        candidates = _rotated(
            db, candidates, count, article=article, section=request.context_category or "",
            session_id=session_id, avoid=used_ids,
        )
        selection_started = time.perf_counter()
        selection_trace: list[list[int]] = []
        selection_state: list[dict] = []
        assignment = assignment_for(
            db,
            user_id=None,
            anonymous_session_id=session_id,
            placement=placement,
        )
        if article is not None and candidates:
            selection_trace.clear()
            selection_state.clear()
            config = _contextual_configuration(
                assignment.configuration, user_id=None, preferences=set(),
                placement=placement, model_version=assignment.model_version,
            )
            result[placement] = hybrid_delivery.select(
                lambda pool_, n, skip: _pick_distinct(
                    db, pool_, n, skip, bandit, selection_trace, selection_state,
                    model_name=assignment.model_name, model_configuration=config,
                ),
                candidates, count, excluded, set(), article, selection_state, selection_trace,
                ad_sections=AD_SECTIONS,
            )
        else:
            result[placement] = (
                _pick_distinct(
                    db,
                    candidates,
                    count,
                    excluded,
                    bandit,
                    selection_trace,
                    selection_state,
                    model_name=assignment.model_name,
                    model_configuration=_contextual_configuration(
                        assignment.configuration,
                        user_id=None,
                        preferences=set(),
                        placement=placement,
                        model_version=assignment.model_version,
                    ),
                    top_up=True,
                )
                if candidates
                else []
            )
        decision_metadata.update(
            _decision_metadata_map(
                placement=placement,
                eligible_pool=pool,
                placement_pool=candidates,
                selected=result[placement],
                excluded=excluded,
                selection_trace=selection_trace,
                selection_state=selection_state,
                user_id=None,
                preferences=set(),
                preference_match_applied=False,
                selection_policy=_selection_policy_for_model(
                    THOMPSON_SELECTION_POLICY,
                    assignment.model_name,
                    assignment.model_version,
                ),
                model_name=assignment.model_name,
                model_version=assignment.model_version,
                experiment_id=assignment.experiment_id,
                experiment_variant=assignment.variant_id,
            )
        )
        _log_delivery(
            kind="anonymous_batch",
            placement=placement,
            started=started,
            pool_ms=pool_ms,
            pool_count=len(candidates),
            selected_count=len(result[placement]),
            selection_ms=(time.perf_counter() - selection_started) * 1000,
        )

    decisions = (
        record_recommendation_decisions(
            db,
            result,
            anonymous_session_id=session_id,
            decision_metadata=decision_metadata,
        )
        if http_request is not None
        else {}
    )
    return {"placements": _delivery_result(result, decisions, as_payload=http_request is not None)}


@router.get("/public/ads", response_model=list[schemas.AdResponse], tags=["Ad Serving"])
def public_ads(
    count: int = Query(1, ge=1, le=12),
    placement: str = "any",
    exclude_ids: str = "",
    db: Session = Depends(get_db),
    http_request: Request = None,
    response: Response = None,
):
    """Anonymous ad delivery: schedule/status rules + Thompson Sampling.

    No personalization and no interaction logging (interactions need a user).
    Returns [] when nothing is deliverable so the UI can show a fallback.
    """
    if placement not in AD_PLACEMENTS:
        raise HTTPException(status_code=422, detail=f"placement must be one of {AD_PLACEMENTS}.")
    started = time.perf_counter()
    pool_started = time.perf_counter()
    eligible_pool = deliverable_ads(db)
    pool = _placement_pool(eligible_pool, placement)
    pool_ms = (time.perf_counter() - pool_started) * 1000
    if not pool:
        _log_delivery(
            kind="anonymous",
            placement=placement,
            started=started,
            pool_ms=pool_ms,
            pool_count=0,
            selected_count=0,
            selection_ms=0,
        )
        return []
    session_id = _anonymous_session(http_request, response)
    pool = _rotated(db, pool, count, session_id=session_id)
    assignment = assignment_for(
        db,
        user_id=None,
        anonymous_session_id=session_id,
        placement=placement,
    )
    selection_started = time.perf_counter()
    excluded = _parse_ids(exclude_ids)
    selection_trace: list[list[int]] = []
    selection_state: list[dict] = []
    result = _pick_distinct(
        db,
        pool,
        count,
        excluded,
        selection_trace=selection_trace,
        selection_state=selection_state,
        model_name=assignment.model_name,
        model_configuration=_contextual_configuration(
            assignment.configuration,
            user_id=None,
            preferences=set(),
            placement=placement,
            model_version=assignment.model_version,
        ),
    )
    _log_delivery(
        kind="anonymous",
        placement=placement,
        started=started,
        pool_ms=pool_ms,
        pool_count=len(pool),
        selected_count=len(result),
        selection_ms=(time.perf_counter() - selection_started) * 1000,
    )
    selections = {placement: result}
    decision_metadata = _decision_metadata_map(
        placement=placement,
        eligible_pool=eligible_pool,
        placement_pool=pool,
        selected=result,
        excluded=excluded,
        selection_trace=selection_trace,
        selection_state=selection_state,
        user_id=None,
        preferences=set(),
        preference_match_applied=False,
        selection_policy=_selection_policy_for_model(
            THOMPSON_SELECTION_POLICY,
            assignment.model_name,
            assignment.model_version,
        ),
        model_name=assignment.model_name,
        model_version=assignment.model_version,
        experiment_id=assignment.experiment_id,
        experiment_variant=assignment.variant_id,
    )
    decisions = (
        record_recommendation_decisions(
            db,
            selections,
            anonymous_session_id=session_id,
            decision_metadata=decision_metadata,
        )
        if http_request is not None
        else {}
    )
    if http_request is None:
        return result
    return _delivery_result(selections, decisions, as_payload=True)[placement]


@router.post(
    "/serve-ads/{user_id}/batch",
    response_model=schemas.AdBatchResponse,
    tags=["Ad Serving"],
)
def serve_ads_batch_multi(
    user_id: int,
    request: schemas.AdBatchRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    http_request: Request = None,
):
    """Personalized multi-placement delivery using one user/pool/stats load."""
    if not current_user.is_admin and user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only request recommendations for your own account.",
        )
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    started = time.perf_counter()
    requested = _validate_batch_placements(request)
    pool_started = time.perf_counter()
    pool = deliverable_ads(db)
    pool_ms = (time.perf_counter() - pool_started) * 1000
    pool, preferences = _apply_ad_prefs(db, user, pool, set(user_preference_categories(user)))
    placement_pools = [
        _placement_pool(pool, placement) for placement, _, _ in requested
    ]
    bandit = _shared_bandit(db, placement_pools)
    result: dict[str, list[models.Ad]] = {}
    decision_metadata: dict[tuple[str, int, int], dict] = {}

    article = _context_article(db, request.article_slug)
    for (placement, count, excluded), candidates in zip(requested, placement_pools):
        used_ids = {ad.id for ads in result.values() for ad in ads}
        excluded = set(excluded) | used_ids
        candidates = _rotated(
            db, candidates, count, article=article, section=request.context_category or "",
            preferences=preferences, user_id=user_id, avoid=used_ids, reserve_preferences=True,
        )
        selection_started = time.perf_counter()
        selection_trace: list[list[int]] = []
        selection_state: list[dict] = []
        assignment = assignment_for(
            db,
            user_id=user_id,
            anonymous_session_id=_request_anonymous_session(http_request),
            placement=placement,
        )
        matching = [ad for ad in candidates if (ad.category or "").lower() in preferences]
        selection_policy, preference_match_applied = _selection_policy(preferences, matching)
        if article is not None and candidates:
            selection_trace.clear()
            selection_state.clear()
            config = _contextual_configuration(
                assignment.configuration, user_id=user_id, preferences=preferences,
                placement=placement, model_version=assignment.model_version,
            )
            result[placement] = hybrid_delivery.select(
                lambda pool_, n, skip: _pick_distinct(
                    db, pool_, n, skip, bandit, selection_trace, selection_state,
                    model_name=assignment.model_name, model_configuration=config,
                ),
                candidates, count, excluded, preferences, article, selection_state, selection_trace,
                logged_in=True, ad_sections=AD_SECTIONS,
            )
        else:
            result[placement] = (
                _select_personalized(
                    db,
                    candidates,
                    count,
                    excluded,
                    preferences,
                    bandit,
                    selection_trace,
                    selection_state,
                    assignment.model_name,
                    _contextual_configuration(
                        assignment.configuration,
                        user_id=user_id,
                        preferences=preferences,
                        placement=placement,
                        model_version=assignment.model_version,
                    ),
                )
                if candidates
                else []
            )
        decision_metadata.update(
            _decision_metadata_map(
                placement=placement,
                eligible_pool=pool,
                placement_pool=candidates,
                selected=result[placement],
                excluded=excluded,
                selection_trace=selection_trace,
                selection_state=selection_state,
                user_id=user_id,
                preferences=preferences,
                preference_match_applied=preference_match_applied,
                selection_policy=_selection_policy_for_model(
                    selection_policy,
                    assignment.model_name,
                    assignment.model_version,
                ),
                model_name=assignment.model_name,
                model_version=assignment.model_version,
                experiment_id=assignment.experiment_id,
                experiment_variant=assignment.variant_id,
            )
        )
        _log_delivery(
            kind="personalized_batch",
            placement=placement,
            started=started,
            pool_ms=pool_ms,
            pool_count=len(candidates),
            selected_count=len(result[placement]),
            selection_ms=(time.perf_counter() - selection_started) * 1000,
        )

    decisions = (
        record_recommendation_decisions(
            db, result, user_id=user_id, decision_metadata=decision_metadata
        )
        if http_request is not None
        else {}
    )
    return {
        "placements": _delivery_result(
            result, decisions, as_payload=http_request is not None
        )
    }


@router.get("/serve-ads/{user_id}", response_model=list[schemas.AdResponse], tags=["Ad Serving"])
def serve_ads_batch(
    user_id: int,
    count: int = Query(1, ge=1, le=12),
    placement: str = "any",
    exclude_ids: str = "",
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    http_request: Request = None,
):
    """Batch version of /serve-ad: preference filter first, then Thompson Sampling."""
    if not current_user.is_admin and user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only request recommendations for your own account.",
        )
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if placement not in AD_PLACEMENTS:
        raise HTTPException(status_code=422, detail=f"placement must be one of {AD_PLACEMENTS}.")

    started = time.perf_counter()
    pool_started = time.perf_counter()
    eligible_pool = deliverable_ads(db)
    pool = _placement_pool(eligible_pool, placement)
    pool_ms = (time.perf_counter() - pool_started) * 1000
    if not pool:
        _log_delivery(
            kind="personalized",
            placement=placement,
            started=started,
            pool_ms=pool_ms,
            pool_count=0,
            selected_count=0,
            selection_ms=0,
        )
        return []
    bandit = ThompsonSamplingBandit(db)
    bandit.load_stats(pool)
    assignment = assignment_for(
        db,
        user_id=user_id,
        anonymous_session_id=_request_anonymous_session(http_request),
        placement=placement,
    )
    pool, prefs = _apply_ad_prefs(db, user, pool, set(user_preference_categories(user)))
    if not pool:
        return []
    pool = _rotated(db, pool, count, preferences=prefs, user_id=user_id)
    if prefs:
        matching = [a for a in pool if (a.category or "").lower() in prefs]
        # Keep preference matches first, but top up from the rest so a batch
        # of several ads is never forced to repeat creatives.
        others = [a for a in pool if a not in matching]
        excluded = _parse_ids(exclude_ids)
        selection_started = time.perf_counter()
        selection_trace: list[list[int]] = []
        selection_state: list[dict] = []
        selection_policy, preference_match_applied = _selection_policy(set(prefs), matching)
        picked = (
            _pick_distinct(
                db,
                matching,
                count,
                excluded,
                bandit,
                selection_trace,
                selection_state,
                "preference_first",
                assignment.model_name,
                _contextual_configuration(
                    assignment.configuration,
                    user_id=user_id,
                    preferences=set(prefs),
                    placement=placement,
                    model_version=assignment.model_version,
                ),
            )
            if matching
            else []
        )
        if len(picked) < count and others:
            picked += _pick_distinct(
                db,
                others,
                count - len(picked),
                excluded | {a.id for a in picked},
                bandit,
                selection_trace,
                selection_state,
                "preference_fallback",
                assignment.model_name,
                _contextual_configuration(
                    assignment.configuration,
                    user_id=user_id,
                    preferences=set(prefs),
                    placement=placement,
                    model_version=assignment.model_version,
                ),
                position_offset=len(picked),
            )
        _log_delivery(
            kind="personalized",
            placement=placement,
            started=started,
            pool_ms=pool_ms,
            pool_count=len(pool),
            selected_count=len(picked),
            selection_ms=(time.perf_counter() - selection_started) * 1000,
        )
        selections = {placement: picked}
        decision_metadata = _decision_metadata_map(
            placement=placement,
            eligible_pool=eligible_pool,
            placement_pool=pool,
            selected=picked,
            excluded=excluded,
            selection_trace=selection_trace,
            selection_state=selection_state,
            user_id=user_id,
            preferences=set(prefs),
            preference_match_applied=preference_match_applied,
            selection_policy=_selection_policy_for_model(
                selection_policy,
                assignment.model_name,
                assignment.model_version,
            ),
            model_name=assignment.model_name,
            model_version=assignment.model_version,
            experiment_id=assignment.experiment_id,
            experiment_variant=assignment.variant_id,
        )
        decisions = (
            record_recommendation_decisions(
                db,
                selections,
                user_id=user_id,
                decision_metadata=decision_metadata,
            )
            if http_request is not None
            else {}
        )
        return (
            _delivery_result(selections, decisions, as_payload=True)[placement]
            if http_request is not None
            else picked
        )
    selection_started = time.perf_counter()
    excluded = _parse_ids(exclude_ids)
    selection_trace: list[list[int]] = []
    selection_state: list[dict] = []
    selection_policy, preference_match_applied = _selection_policy(set(prefs), [])
    result = _pick_distinct(
        db,
        pool,
        count,
        excluded,
        bandit,
        selection_trace,
        selection_state,
        "general",
        assignment.model_name,
        _contextual_configuration(
            assignment.configuration,
            user_id=user_id,
            preferences=set(),
            placement=placement,
            model_version=assignment.model_version,
        ),
    )
    _log_delivery(
        kind="personalized",
        placement=placement,
        started=started,
        pool_ms=pool_ms,
        pool_count=len(pool),
        selected_count=len(result),
        selection_ms=(time.perf_counter() - selection_started) * 1000,
    )
    selections = {placement: result}
    decision_metadata = _decision_metadata_map(
        placement=placement,
        eligible_pool=eligible_pool,
        placement_pool=pool,
        selected=result,
        excluded=excluded,
        selection_trace=selection_trace,
        selection_state=selection_state,
        user_id=user_id,
        preferences=set(),
        preference_match_applied=preference_match_applied,
        selection_policy=_selection_policy_for_model(
            selection_policy,
            assignment.model_name,
            assignment.model_version,
        ),
        model_name=assignment.model_name,
        model_version=assignment.model_version,
        experiment_id=assignment.experiment_id,
        experiment_variant=assignment.variant_id,
    )
    decisions = (
        record_recommendation_decisions(
            db,
            selections,
            user_id=user_id,
            decision_metadata=decision_metadata,
        )
        if http_request is not None
        else {}
    )
    return (
        _delivery_result(selections, decisions, as_payload=True)[placement]
        if http_request is not None
        else result
    )


def _validate_decision_actor(
    decision: models.RecommendationDecision,
    request: Request,
    current_user: models.User | None,
) -> tuple[int | None, str | None]:
    """Return the validated actor, never accepting a caller-supplied identity."""
    session_id = request.cookies.get(ANONYMOUS_SESSION_COOKIE)
    if current_user is not None:
        if decision.user_id == current_user.id and decision.anonymous_session_id is None:
            return current_user.id, None
        # A visitor may log in after an anonymous delivery. Preserve the
        # original anonymous attribution when the same opaque cookie is present.
        if (
            decision.user_id is None
            and _valid_anonymous_session_id(session_id)
            and decision.anonymous_session_id == session_id
        ):
            return None, session_id
        raise HTTPException(status_code=403, detail="Decision attribution is not valid for this user.")
    if (
        not _valid_anonymous_session_id(session_id)
        or decision.anonymous_session_id != session_id
        or decision.user_id is not None
    ):
        raise HTTPException(status_code=403, detail="Decision attribution is not valid for this session.")
    return None, session_id


@router.post("/impressions/", response_model=schemas.ImpressionResponse, tags=["Interactions"])
def record_impression(
    impression: schemas.ImpressionCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
):
    _validate_tracking_origin(request, current_user)
    decision = (
        db.query(models.RecommendationDecision)
        .filter(models.RecommendationDecision.decision_id == impression.decision_id)
        .first()
    )
    if decision is None or decision.ad_id != impression.ad_id:
        raise HTTPException(status_code=404, detail="Decision or advertisement not found.")
    user_id, session_id = _validate_decision_actor(decision, request, current_user)

    existing = (
        db.query(models.AdImpression)
        .filter(models.AdImpression.decision_id == decision.decision_id)
        .first()
    )
    if existing is not None:
        return schemas.ImpressionResponse(
            impression_id=existing.impression_id,
            decision_id=existing.decision_id,
            ad_id=existing.ad_id,
            user_id=existing.user_id,
            placement=existing.placement,
            timestamp=existing.timestamp,
        )

    row = models.AdImpression(
        impression_id=str(uuid4()),
        decision_id=decision.decision_id,
        ad_id=decision.ad_id,
        user_id=user_id,
        anonymous_session_id=session_id,
        placement=decision.placement,
    )
    try:
        db.add(row)
        db.flush()
        # Preserve the existing Thompson Sampling input: a visible impression is a view.
        db.add(
            models.Interaction(
                user_id=user_id,
                ad_id=decision.ad_id,
                interaction_type="view",
                impression_id=row.impression_id,
                anonymous_session_id=session_id,
                placement=decision.placement,
                attribution_source="impression",
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        row = (
            db.query(models.AdImpression)
            .filter(models.AdImpression.decision_id == decision.decision_id)
            .first()
        )
        if row is None:
            raise
    return schemas.ImpressionResponse(
        impression_id=row.impression_id,
        decision_id=row.decision_id,
        ad_id=row.ad_id,
        user_id=row.user_id,
        placement=row.placement,
        timestamp=row.timestamp,
    )


@router.post("/clicks/", response_model=schemas.ClickResponse, tags=["Interactions"])
def record_click(
    click: schemas.ClickCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
):
    _validate_tracking_origin(request, current_user)
    impression = (
        db.query(models.AdImpression)
        .filter(models.AdImpression.impression_id == click.impression_id)
        .first()
    )
    if impression is None or impression.ad_id != click.ad_id:
        raise HTTPException(status_code=404, detail="Impression or advertisement not found.")

    decision = (
        db.query(models.RecommendationDecision)
        .filter(models.RecommendationDecision.decision_id == impression.decision_id)
        .first()
    )
    if decision is None or decision.ad_id != impression.ad_id:
        raise HTTPException(status_code=404, detail="Decision or advertisement not found.")
    user_id, session_id = _validate_decision_actor(decision, request, current_user)
    if impression.user_id != user_id or impression.anonymous_session_id != session_id:
        raise HTTPException(status_code=403, detail="Impression attribution is not valid for this actor.")

    existing = (
        db.query(models.Interaction)
        .filter(
            models.Interaction.impression_id == impression.impression_id,
            models.Interaction.interaction_type == "click",
        )
        .first()
    )
    if existing is not None:
        return schemas.ClickResponse(
            click_id=existing.id,
            impression_id=impression.impression_id,
            ad_id=impression.ad_id,
            timestamp=existing.timestamp,
        )

    row = models.Interaction(
        user_id=impression.user_id,
        ad_id=impression.ad_id,
        interaction_type="click",
        impression_id=impression.impression_id,
        anonymous_session_id=impression.anonymous_session_id,
        placement=impression.placement,
        attribution_source="impression",
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = (
            db.query(models.Interaction)
            .filter(
                models.Interaction.impression_id == impression.impression_id,
                models.Interaction.interaction_type == "click",
            )
            .first()
        )
        if row is None:
            raise
    return schemas.ClickResponse(
        click_id=row.id,
        impression_id=impression.impression_id,
        ad_id=impression.ad_id,
        timestamp=row.timestamp,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# USER SELF-SERVICE
# ═══════════════════════════════════════════════════════════════════════════════


class _PrefUpdate(schemas.BaseModel):
    preferences: str


@router.get("/auth/me", response_model=schemas.UserResponse, tags=["Auth"])
def me(user: models.User = Depends(get_current_user)):
    return user


@router.put("/auth/preferences", response_model=schemas.UserResponse, tags=["Auth"])
def update_my_preferences(
    body: _PrefUpdate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    prefs = sorted(
        {p.strip().lower() for p in body.preferences.split(",") if p.strip()}
    )
    unknown = [p for p in prefs if p not in PREFERENCE_TO_ARTICLE_CATEGORIES]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown preference(s): {', '.join(unknown)}.")
    user.preferences = ",".join(prefs)
    db.commit()
    db.refresh(user)
    return user


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN — ADS
# ═══════════════════════════════════════════════════════════════════════════════


@router.put("/admin/ads/{ad_id}", response_model=schemas.AdResponse, tags=["Admin"])
def update_ad(
    ad_id: int,
    body: schemas.AdUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    ad = db.get(models.Ad, ad_id)
    if not ad:
        raise HTTPException(status_code=404, detail="Ad not found.")
    data = body.model_dump(exclude_unset=True)
    clear = data.pop("clear_schedule", False)
    _validate_ad_fields(data, db, existing=ad)
    for field, value in data.items():
        setattr(ad, field, value)
    if clear:
        ad.start_date = None
        ad.end_date = None
    db.commit()
    db.refresh(ad)
    return ad


@router.get("/admin/ads/inventory", tags=["Admin"])
def admin_ad_inventory(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    """Totals for the admin overview: valid / demo / production / eligible now, by category, status, placement."""
    import ad_inventory

    return ad_inventory.inventory_report(db, deliverable=is_ad_deliverable)


@router.post("/admin/ads", response_model=schemas.AdResponse, tags=["Admin"])
def admin_create_ad(
    body: schemas.AdCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    data = body.model_dump()
    _validate_ad_fields(data, db)
    ad = models.Ad(**data)
    db.add(ad)
    db.commit()
    db.refresh(ad)
    return ad


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN — RECOMMENDATION EXPERIMENTS
# ═══════════════════════════════════════════════════════════════════════════════


def _experiment_response(experiment: models.Experiment) -> dict:
    return {
        "experiment_id": experiment.experiment_id,
        "name": experiment.name,
        "status": experiment.status,
        "assignment_scope": experiment.assignment_scope,
        "start_date": experiment.start_date,
        "end_date": experiment.end_date,
        "variants": [
            {
                "variant_id": variant.variant_id,
                "allocation": variant.allocation,
                "model_name": variant.model_name,
                "model_version": variant.model_version,
                "configuration": variant.configuration or {},
            }
            for variant in experiment.variants
        ],
    }


@router.post(
    "/admin/experiments",
    response_model=schemas.ExperimentResponse,
    status_code=201,
    tags=["Admin"],
)
def create_recommendation_experiment(
    body: schemas.ExperimentCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    data = body.model_dump()
    variants = data.pop("variants")
    variant_data = [variant for variant in variants]
    try:
        validate_experiment_config(
            data["status"],
            data["assignment_scope"],
            data.get("start_date"),
            data.get("end_date"),
            variant_data,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if data["status"] == "active" and db.query(models.Experiment).filter_by(status="active").first():
        raise HTTPException(
            status_code=409,
            detail="Only one recommendation experiment may be active at a time.",
        )
    if db.query(models.Experiment).filter_by(experiment_id=data["experiment_id"]).first():
        raise HTTPException(status_code=409, detail="Experiment ID already exists.")
    experiment = models.Experiment(**data)
    experiment.variants = [models.ExperimentVariant(**variant) for variant in variant_data]
    db.add(experiment)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if data["status"] == "active":
            raise HTTPException(
                status_code=409,
                detail="Only one recommendation experiment may be active at a time.",
            ) from exc
        raise HTTPException(status_code=409, detail="Experiment ID already exists.") from exc
    db.refresh(experiment)
    refresh_experiment_cache(db)
    return _experiment_response(experiment)


@router.get(
    "/admin/experiments",
    response_model=list[schemas.ExperimentResponse],
    tags=["Admin"],
)
def list_recommendation_experiments(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    return [_experiment_response(item) for item in db.query(models.Experiment).order_by(models.Experiment.id).all()]


@router.get(
    "/admin/experiments/{experiment_id}",
    response_model=schemas.ExperimentResponse,
    tags=["Admin"],
)
def get_recommendation_experiment(
    experiment_id: str,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    experiment = db.query(models.Experiment).filter_by(experiment_id=experiment_id).first()
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    return _experiment_response(experiment)


@router.put(
    "/admin/experiments/{experiment_id}/status",
    response_model=schemas.ExperimentResponse,
    tags=["Admin"],
)
def update_recommendation_experiment_status(
    experiment_id: str,
    body: schemas.ExperimentStatusUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    experiment = db.query(models.Experiment).filter_by(experiment_id=experiment_id).first()
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    try:
        validate_experiment_transition(experiment.status, body.status)
        validate_experiment_config(
            body.status,
            experiment.assignment_scope,
            experiment.start_date,
            experiment.end_date,
            [
                {
                    "variant_id": variant.variant_id,
                    "allocation": variant.allocation,
                    "model_name": variant.model_name,
                    "model_version": variant.model_version,
                    "configuration": variant.configuration or {},
                }
                for variant in experiment.variants
            ],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    experiment.status = body.status
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Only one recommendation experiment may be active at a time.",
        ) from exc
    db.refresh(experiment)
    refresh_experiment_cache(db)
    return _experiment_response(experiment)


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN — CAMPAIGNS
# ═══════════════════════════════════════════════════════════════════════════════


def _campaign_out(c: models.Campaign, stats: dict[int, tuple[int, int]]) -> schemas.CampaignResponse:
    views = sum(stats.get(a.id, (0, 0))[0] for a in c.ads)
    clicks = sum(stats.get(a.id, (0, 0))[1] for a in c.ads)
    return schemas.CampaignResponse(
        id=c.id,
        name=c.name,
        status=c.status,
        budget=c.budget,
        start_date=c.start_date,
        end_date=c.end_date,
        created_at=c.created_at,
        ad_count=len(c.ads),
        views=views,
        clicks=clicks,
        ctr=round(clicks / views * 100, 2) if views else 0,
        attributed_impressions=views,
        attributed_clicks=clicks,
        metric_population="attributed",
    )


def _validate_campaign(data: dict) -> None:
    if data.get("status") is not None and data["status"] not in CAMPAIGN_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {CAMPAIGN_STATUSES}.")
    if data.get("budget") is not None and data["budget"] < 0:
        raise HTTPException(status_code=422, detail="budget cannot be negative.")
    if data.get("name") is not None and not data["name"].strip():
        raise HTTPException(status_code=422, detail="name is required.")
    s, e = _utc(data.get("start_date")), _utc(data.get("end_date"))
    if s and e and e < s:
        raise HTTPException(status_code=422, detail="end_date must be after start_date.")


@router.get("/admin/campaigns", response_model=list[schemas.CampaignResponse], tags=["Admin"])
def list_campaigns(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    stats = _ad_stats(db)
    return [_campaign_out(c, stats) for c in db.query(models.Campaign).order_by(models.Campaign.id).all()]


@router.post("/admin/campaigns", response_model=schemas.CampaignResponse, tags=["Admin"], status_code=201)
def create_campaign(
    body: schemas.CampaignCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    data = body.model_dump()
    data["name"] = data["name"].strip()
    _validate_campaign(data)
    if db.query(models.Campaign).filter(models.Campaign.name == data["name"]).first():
        raise HTTPException(status_code=409, detail="A campaign with that name already exists.")
    c = models.Campaign(**data)
    db.add(c)
    db.commit()
    db.refresh(c)
    return _campaign_out(c, {})


@router.put("/admin/campaigns/{campaign_id}", response_model=schemas.CampaignResponse, tags=["Admin"])
def update_campaign(
    campaign_id: int,
    body: schemas.CampaignUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    c = db.get(models.Campaign, campaign_id)
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        data["name"] = data["name"].strip()
        clash = (
            db.query(models.Campaign)
            .filter(models.Campaign.name == data["name"], models.Campaign.id != c.id)
            .first()
        )
        if clash:
            raise HTTPException(status_code=409, detail="A campaign with that name already exists.")
    _validate_campaign({**{"start_date": c.start_date, "end_date": c.end_date}, **data})
    for field, value in data.items():
        setattr(c, field, value)
    db.commit()
    db.refresh(c)
    return _campaign_out(c, _ad_stats(db))


@router.delete("/admin/campaigns/{campaign_id}", tags=["Admin"])
def delete_campaign(
    campaign_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    c = db.get(models.Campaign, campaign_id)
    if not c:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    for ad in c.ads:  # keep the ads; they just become campaign-less
        ad.campaign_id = None
    db.delete(c)
    db.commit()
    return {"message": f"Campaign {campaign_id} deleted. Its ads were kept."}


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN — USERS
# ═══════════════════════════════════════════════════════════════════════════════


@router.put("/admin/users/{user_id}", response_model=schemas.UserResponse, tags=["Admin"])
def admin_update_user(
    user_id: int,
    body: schemas.AdminUserUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    u = db.get(models.User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    data = body.model_dump(exclude_unset=True)
    if u.id == admin.id and (data.get("is_admin") is False or data.get("is_active") is False):
        raise HTTPException(
            status_code=400,
            detail="You cannot remove your own admin role or deactivate your own account.",
        )
    if "preferences" in data and data["preferences"] is not None:
        prefs = sorted({p.strip().lower() for p in data["preferences"].split(",") if p.strip()})
        unknown = [p for p in prefs if p not in PREFERENCE_TO_ARTICLE_CATEGORIES]
        if unknown:
            raise HTTPException(status_code=422, detail=f"Unknown preference(s): {', '.join(unknown)}.")
        data["preferences"] = ",".join(prefs)
    for field, value in data.items():
        if value is not None:
            setattr(u, field, value)
    db.commit()
    db.refresh(u)
    return u


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN — ARTICLES
# ═══════════════════════════════════════════════════════════════════════════════


def _validate_article(data: dict) -> None:
    if data.get("status") is not None and data["status"] not in ARTICLE_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {ARTICLE_STATUSES}.")
    if data.get("title") is not None and not data["title"].strip():
        raise HTTPException(status_code=422, detail="title is required.")
    if data.get("category") is not None and not data["category"].strip():
        raise HTTPException(status_code=422, detail="category is required.")
    if data.get("read_minutes") is not None and not 1 <= data["read_minutes"] <= 120:
        raise HTTPException(status_code=422, detail="read_minutes must be between 1 and 120.")
    if "image_url" in data:
        data["image_url"] = _validate_url(data["image_url"], "image_url", allow_relative=True)


@router.get("/admin/news/status", tags=["Admin"])
def news_status(admin: models.User = Depends(require_admin)):
    """Live-news ingestion status: last run, per-source results, which keys are set."""
    return news_ingest.get_status()


@router.post("/admin/news/refresh", status_code=202, tags=["Admin"])
def news_refresh(admin: models.User = Depends(require_admin)):
    """Fetch the latest news now (runs in the background; poll /admin/news/status)."""
    started = news_ingest.trigger_refresh_async()
    return {
        "started": started,
        "message": "News refresh started." if started else "A refresh is already running.",
    }


@router.get("/admin/articles", response_model=schemas.AdminArticlePage, tags=["Admin"])
def admin_list_articles(
    category: str | None = None,
    q: str | None = None,
    status: str | None = None,
    source: str | None = None,
    method: str | None = None,
    published_from: datetime | None = None,
    published_to: datetime | None = None,
    sort: str = "published",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    query = _article_filters(db.query(models.Article), category, q)
    if status:
        query = query.filter(models.Article.status == status)
    A = models.Article
    if source:
        query = query.filter(or_(A.source_name.ilike(f"%{source}%"), A.ingest_provider.ilike(f"%{source}%")))
    if method:
        query = query.filter(A.ingest_method == method)
    if published_from:
        query = query.filter(A.published_at >= published_from)
    if published_to:
        query = query.filter(A.published_at < published_to + timedelta(days=1))
    if sort == "fetched":
        query = query.order_by(A.fetched_at.is_(None), desc(A.fetched_at))
    total = query.count()
    rows = query.order_by(desc(A.published_at), desc(A.id)).offset((page - 1) * page_size).limit(page_size).all()
    return schemas.AdminArticlePage(
        items=[schemas.AdminArticleCard.model_validate(r, from_attributes=True) for r in rows],
        total=total, page=page, page_size=page_size,
    )


@router.get("/admin/articles/{article_id}", response_model=schemas.ArticleDetail, tags=["Admin"])
def admin_get_article(
    article_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    art = db.get(models.Article, article_id)
    if not art:
        raise HTTPException(status_code=404, detail="Article not found.")
    return art


@router.post("/admin/articles", response_model=schemas.ArticleDetail, tags=["Admin"], status_code=201)
def admin_create_article(
    body: schemas.ArticleCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    data = body.model_dump()
    _validate_article(data)
    data["slug"] = _unique_slug(db, _slugify(data.get("slug") or data["title"]))
    art = models.Article(**data, is_demo=False)
    db.add(art)
    db.commit()
    db.refresh(art)
    return art


@router.put("/admin/articles/{article_id}", response_model=schemas.ArticleDetail, tags=["Admin"])
def admin_update_article(
    article_id: int,
    body: schemas.ArticleUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    art = db.get(models.Article, article_id)
    if not art:
        raise HTTPException(status_code=404, detail="Article not found.")
    data = body.model_dump(exclude_unset=True)
    _validate_article(data)
    for field, value in data.items():
        if value is not None:
            setattr(art, field, value)
    db.commit()
    db.refresh(art)
    return art


@router.delete("/admin/articles/{article_id}", tags=["Admin"])
def admin_delete_article(
    article_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    art = db.get(models.Article, article_id)
    if not art:
        raise HTTPException(status_code=404, detail="Article not found.")
    db.delete(art)
    db.commit()
    return {"message": f"Article {article_id} deleted."}


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN — OVERVIEW + TARGETING
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/admin/overview", tags=["Admin"])
def admin_overview(
    days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    now = datetime.now(UTC)
    since = now - timedelta(days=days)

    # Daily series — bucketed in Python so it works on SQLite and Postgres alike.
    rows = [
        (ts, "view")
        for (ts,) in db.query(models.AdImpression.timestamp)
        .join(
            models.RecommendationDecision,
            and_(
                models.AdImpression.decision_id == models.RecommendationDecision.decision_id,
                models.AdImpression.ad_id == models.RecommendationDecision.ad_id,
            ),
        )
        .filter(models.AdImpression.timestamp >= since)
        .all()
    ]
    rows.extend(
        (ts, "click")
        for (ts,) in db.query(models.Interaction.timestamp)
        .join(
            models.AdImpression,
            and_(
                models.AdImpression.impression_id == models.Interaction.impression_id,
                models.AdImpression.ad_id == models.Interaction.ad_id,
            ),
        )
        .join(
            models.RecommendationDecision,
            and_(
                models.AdImpression.decision_id == models.RecommendationDecision.decision_id,
                models.AdImpression.ad_id == models.RecommendationDecision.ad_id,
            ),
        )
        .filter(
            models.Interaction.timestamp >= since,
            models.Interaction.interaction_type == "click",
            models.Interaction.attribution_source == "impression",
        )
        .all()
    )
    buckets = {
        (now - timedelta(days=i)).date().isoformat(): {"views": 0, "clicks": 0}
        for i in range(days - 1, -1, -1)
    }
    for ts, kind in rows:
        key = _utc(ts).date().isoformat()
        if key in buckets and kind in ("view", "click"):
            buckets[key]["views" if kind == "view" else "clicks"] += 1

    stats = _ad_stats(db)
    ads = db.query(models.Ad).all()
    top = sorted(
        (
            {
                "ad_id": a.id,
                "title": a.title,
                "views": stats.get(a.id, (0, 0))[0],
                "clicks": stats.get(a.id, (0, 0))[1],
                "metric_population": "attributed",
            }
            for a in ads
        ),
        key=lambda r: (r["clicks"], r["views"]),
        reverse=True,
    )[:5]
    for r in top:
        r["ctr"] = round(r["clicks"] / r["views"] * 100, 2) if r["views"] else 0

    total_views = sum(v for v, _ in stats.values())
    total_clicks = sum(c for _, c in stats.values())
    campaigns = db.query(models.Campaign).all()

    return {
        "totals": {
            "users": db.query(models.User).filter(models.User.is_admin == False).count(),  # noqa: E712
            "admins": db.query(models.User).filter(models.User.is_admin == True).count(),  # noqa: E712
            "ads": len(ads),
            "active_ads": sum(1 for a in ads if is_ad_deliverable(a, now)),
            "campaigns": len(campaigns),
            "active_campaigns": sum(1 for c in campaigns if c.status == "active"),
            "articles": db.query(models.Article).count(),
            "published_articles": db.query(models.Article).filter(models.Article.status == "published").count(),
            "views": total_views,
            "clicks": total_clicks,
            "ctr": round(total_clicks / total_views * 100, 2) if total_views else 0,
            "attributed_impressions": total_views,
            "attributed_clicks": total_clicks,
            "metric_population": "attributed",
        },
        "daily": [
            {"date": d, **v, "metric_population": "attributed"}
            for d, v in buckets.items()
        ],
        "top_ads": top,
        "campaigns": [c.model_dump() for c in (_campaign_out(c, stats) for c in campaigns)],
        "system": {"database": "ok", "server_time": now.isoformat()},
    }


@router.get("/admin/analytics/recommendations", tags=["Admin"])
def admin_recommendation_analytics(
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    """Attributed recommendation evaluation breakdowns."""
    try:
        return recommendation_evaluation_breakdowns(
            db, start_date=start_date, end_date=end_date
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/admin/analytics/targeting-sources", tags=["Admin"])
def targeting_source_analytics(
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    """Attributed impressions in the date range, and the clicks on those impressions."""
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=422, detail="end_date must not be before start_date.")
    I, D, X = models.AdImpression, models.RecommendationDecision, models.Interaction
    query = (
        db.query(D.context_snapshot, X.id)
        .select_from(I)
        .join(D, D.decision_id == I.decision_id)
        .outerjoin(X, (X.impression_id == I.impression_id) & (X.interaction_type == "click"))
    )
    # Dates are UTC calendar days, both ends included.
    if start_date:
        query = query.filter(func.date(I.timestamp) >= start_date.isoformat())
    if end_date:
        query = query.filter(func.date(I.timestamp) <= end_date.isoformat())
    totals = {s: [0, 0] for s in ("contextual", "preference", "general", "unrecorded")}
    for context, click_id in query:
        source = (context or {}).get("targeting_source")
        row = totals[source if source in totals else "unrecorded"]
        row[0] += 1
        row[1] += click_id is not None
    return [
        {"source": s, "impressions": v, "clicks": c, "ctr": round(c / v * 100, 2) if v else 0}
        for s, (v, c) in totals.items()
    ]


@router.get("/admin/targeting", tags=["Admin"])
def admin_targeting(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    """What the serving engine can actually target on: preference categories."""
    stats = _ad_stats(db)
    ads = db.query(models.Ad).all()
    users = db.query(models.User).filter(models.User.is_admin == False).all()  # noqa: E712
    out = []
    for cat, news_cats in PREFERENCE_TO_ARTICLE_CATEGORIES.items():
        cat_ads = [a for a in ads if (a.category or "").lower() == cat]
        views = sum(stats.get(a.id, (0, 0))[0] for a in cat_ads)
        clicks = sum(stats.get(a.id, (0, 0))[1] for a in cat_ads)
        out.append(
            {
                "category": cat,
                "news_categories": news_cats,
                "ads": len(cat_ads),
                "active_ads": sum(1 for a in cat_ads if is_ad_deliverable(a)),
                "users": sum(1 for u in users if cat in user_preference_categories(u)),
                "views": views,
                "clicks": clicks,
                "attributed_impressions": views,
                "attributed_clicks": clicks,
                "metric_population": "attributed",
                "ctr": round(clicks / views * 100, 2) if views else 0,
            }
        )
    return {
        "categories": out,
        "criteria": {
            "supported": ["User preference category matches ad category", "Thompson Sampling over view/click history", "Ad status, schedule window, campaign status/window, placement"],
            "not_supported": ["Age targeting", "Gender targeting", "Geographic targeting"],
        },
    }


def _performance_policy_payload(policy) -> dict:
    return {
        "min_impressions": policy.min_impressions,
        "ctr_threshold": policy.ctr_threshold,
        "confidence_level": policy.confidence_level,
        "evaluation_window_days": policy.evaluation_window_days,
        "exclusion_evaluations": policy.exclusion_evaluations,
        "recovery_evaluations": policy.recovery_evaluations,
        "exclusion_cooldown_hours": policy.exclusion_cooldown_hours,
    }


def _performance_row_payload(row: models.AdPerformanceEvaluation) -> dict:
    payload = serialize_evaluation(row)
    if row.ad is not None:
        payload.update(
            title=row.ad.title,
            category=row.ad.category,
            placement=row.ad.placement,
            campaign_id=row.ad.campaign_id,
        )
    return payload


@router.get("/admin/ad-performance", tags=["Admin"])
def admin_ad_performance(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    """Return current guardrail evidence and policy configuration."""
    policy = get_policy(db)
    db.commit()
    rows = (
        db.query(models.AdPerformanceEvaluation)
        .options(joinedload(models.AdPerformanceEvaluation.ad))
        .order_by(models.AdPerformanceEvaluation.ad_id)
        .all()
    )
    return {
        "policy": _performance_policy_payload(policy),
        "advertisements": [_performance_row_payload(row) for row in rows],
    }


@router.put("/admin/ad-performance/policy", tags=["Admin"])
def update_ad_performance_policy(
    body: schemas.AdPerformancePolicyUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    try:
        policy = set_policy(db, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"policy": _performance_policy_payload(policy)}


@router.post("/admin/ad-performance/evaluate", tags=["Admin"])
def evaluate_ad_performance(
    body: schemas.AdPerformanceEvaluateRequest | None = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    rows = evaluate_ads(db, ad_ids=(body.ad_ids if body else None))
    return {"evaluations": [_performance_row_payload(row) for row in rows]}


@router.post("/admin/ad-performance/{ad_id}/override", tags=["Admin"])
def override_ad_performance(
    ad_id: int,
    body: schemas.AdPerformanceOverride,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    if db.get(models.Ad, ad_id) is None:
        raise HTTPException(status_code=404, detail="Advertisement not found.")
    try:
        row = override_ad(db, ad_id, body.action)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.refresh(row)
    return _performance_row_payload(row)
