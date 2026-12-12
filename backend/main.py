import json
import logging
import os
import random
import re
import sys
import time
from pathlib import Path

import models
import schemas
from ad_serving import ThompsonSamplingBandit, user_preference_categories
from auth import (
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    verify_and_upgrade_password,
)
from database import SessionLocal, engine, get_db
from migrations import ensure_schema
from performance import RequestTimingMiddleware, emit_startup_event
from routes_v4 import (
    _apply_ad_prefs,
    _ad_stats,
    _legacy_ad_stats,
    TRACKING_ALLOWED_ORIGINS,
    _ad_payload,
    _decision_metadata_map,
    _selection_policy,
    _selection_policy_for_model,
    assignment_for,
    deliverable_ads,
    record_recommendation_decisions,
    router as v4_router,
)
from experiments import refresh_experiment_cache
from recommendation_models import select_ad
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import and_, desc, or_
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, joinedload

load_dotenv(Path(__file__).resolve().parent / ".env")

PRIMARY_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODEL = "gemini-3.1-flash-lite"


class AdGenerationRequest(BaseModel):
    product: str = Field(min_length=2, max_length=200)
    category: str = Field(min_length=2, max_length=60)
    audience: str = Field(default="General audience", max_length=200)
    tone: str = Field(default="Persuasive and professional", max_length=100)
    key_points: str = Field(default="", max_length=1000)
    variant: str = Field(default="A", pattern="^[AB]$")


# The running server must use PostgreSQL. A DATABASE_URL left in the shell or OS environment
# overrides backend/.env, which silently sent data to SQLite. Tests are unaffected.
if (
    engine.dialect.name == "sqlite"
    and "uvicorn" in sys.argv[0].lower()
    and os.getenv("MABLYTIC_ALLOW_SQLITE") != "1"
):
    raise RuntimeError(
        f"DATABASE_URL points to SQLite ({engine.url}), not PostgreSQL. Remove the DATABASE_URL "
        "environment variable from your terminal/system so backend/.env is used."
    )
logging.getLogger("uvicorn.error").info("Database: %s", engine.url.render_as_string(hide_password=True))

def _prepare_schema(attempts: int = 4) -> None:
    """Create/upgrade tables. Hosted PostgreSQL (e.g. Neon) can drop a connection while waking
    or restarting; both steps are safe to repeat, so retry instead of failing the deploy."""
    for attempt in range(1, attempts + 1):
        try:
            models.Base.metadata.create_all(bind=engine)
            ensure_schema(engine)
            return
        except OperationalError as error:
            if attempt == attempts:
                raise
            logging.getLogger("uvicorn.error").warning(
                "Database setup attempt %s/%s failed (%s); retrying.",
                attempt, attempts, type(error.orig).__name__,
            )
            engine.dispose()
            time.sleep(3 * attempt)


_schema_started = time.perf_counter()
_prepare_schema()
with SessionLocal() as _experiment_db:
    refresh_experiment_cache(_experiment_db)
emit_startup_event(
    phase="schema_ready",
    duration_ms=round((time.perf_counter() - _schema_started) * 1000, 2),
)

app = FastAPI(
    title="MABlytic — Personalized Ad Engine API",
    description="Backend for serving personalized ads and tracking A/B testing data.",
    version="4.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# ── Frontend (React SPA build) ───────────────────────────
# `npm run build` in web/ writes web/dist. The legacy static site is kept in
# frontend-legacy/ for reference and is only served if no build exists.
ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = (
    ROOT_DIR / "web" / "dist"
    if (ROOT_DIR / "web" / "dist" / "index.html").is_file()
    else ROOT_DIR / "frontend-legacy"
)
NOT_FOUND_PAGE = FRONTEND_DIR / "404.html"


_API_PREFIXES = (
    "auth", "articles", "public", "serve-ad", "serve-ads", "interactions",
    "ads", "admin", "users", "health",
)


class SPAStaticFiles(StaticFiles):
    """Static files that fall back to index.html so client-side routes work.

    Real misses stay 404: anything with a file extension (a missing asset) and
    anything under an API prefix (so a mistyped API URL isn't answered with HTML).
    """

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            first = path.strip("/").split("/", 1)[0]
            looks_like_file = "." in path.rsplit("/", 1)[-1]
            index = FRONTEND_DIR / "index.html"
            if exc.status_code == 404 and index.is_file() and not looks_like_file and first not in _API_PREFIXES:
                return FileResponse(index)
            raise


@app.exception_handler(404)
async def custom_404_handler(request: Request, exc: HTTPException):
    # Keep API errors in JSON format.
    if request.url.path.startswith(
        (
            "/auth/",
            "/users",
            "/ads",
            "/articles",
            "/public/",
            "/serve-ad",
            "/serve-ad/",
            "/interactions",
            "/admin/",
            "/clear-database/",
            "/health",
            "/robots.txt",
        )
    ):
        return JSONResponse({"detail": str(exc.detail)}, status_code=404)

    if NOT_FOUND_PAGE.is_file():
        return FileResponse(
            NOT_FOUND_PAGE,
            status_code=404,
            media_type="text/html",
        )

    return PlainTextResponse(
        "404 — Page not found",
        status_code=404,
    )


# Block crawlers
@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    return "User-agent: *\nDisallow: /"


origins = sorted(TRACKING_ALLOWED_ORIGINS)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
from fastapi.middleware.gzip import GZipMiddleware

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(RequestTimingMiddleware)


# ── Auto-seed on startup ──────────────────────────────────────────────────────
@app.on_event("startup")
def seed_on_startup():
    """Optionally seed local demo data; production is disabled by default."""
    from seed_data import demo_seeding_enabled, seed, seed_content

    if demo_seeding_enabled():
        seed()
        seed_content()

    # Real news: pull RSS feeds / free APIs now and then every NEWS_REFRESH_MINUTES.
    # Runs in a background thread so start-up is never blocked by the network.
    import news_ingest

    news_ingest.start_background_refresh()


# ── Health check (used by Render keep-alive ping) ─────────────────────────────
@app.get("/health")
def health():
    return {"status": "ok", "service": "MABlytic API"}


def require_self_or_admin(
    user_id: int,
    current_user: models.User = Depends(get_current_user),
) -> models.User:
    if current_user.id != user_id and not current_user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="You can only access your own account.",
        )
    return current_user


# ── Validation ────────────────────────────────────────────────────────────────
def validate_username(username: str):
    if not re.match(r"^[a-zA-Z0-9]+$", username):
        raise HTTPException(
            status_code=400, detail="Username must contain only letters and numbers."
        )


def validate_password(password: str):
    if len(password) < 6 or len(password) > 128:
        raise HTTPException(
            status_code=400,
            detail="Password must be between 6 and 128 characters.",
        )


# ═══════════════════════════════════════════════════════════════════════════════
# AUTH
# ═══════════════════════════════════════════════════════════════════════════════


@app.post("/auth/register", response_model=schemas.UserPublic, tags=["Auth"])
def register(user: schemas.UserRegister, db: Session = Depends(get_db)):
    validate_username(user.username)
    validate_password(user.password)
    if db.query(models.User).filter(models.User.username == user.username).first():
        raise HTTPException(status_code=409, detail="Username already taken.")
    if (
        user.email
        and db.query(models.User).filter(models.User.email == user.email).first()
    ):
        raise HTTPException(status_code=409, detail="Email already registered.")
    db_user = models.User(
        username=user.username,
        password_hash=hash_password(user.password),
        first_name=user.first_name,
        last_name=user.last_name,
        email=user.email,
        gender=user.gender,
        age=user.age,
        preferences=user.preferences.lower(),
        is_admin=False,
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


@app.post("/auth/login", tags=["Auth"])
def login(creds: schemas.UserLogin, db: Session = Depends(get_db)):
    db_user = (
        db.query(models.User).filter(models.User.username == creds.username).first()
    )

    if not db_user:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password.",
        )

    valid, replacement_hash = verify_and_upgrade_password(
        creds.password,
        db_user.password_hash,
    )

    if not valid:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password.",
        )

    if db_user.is_active is False:
        raise HTTPException(
            status_code=403,
            detail="This account has been deactivated. Contact an administrator.",
        )

    # Upgrade legacy hashes, or refresh outdated Argon2 parameters.
    if replacement_hash is not None:
        db_user.password_hash = replacement_hash
        db.commit()
        db.refresh(db_user)

    access_token = create_access_token(db_user)

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "id": db_user.id,
        "username": db_user.username,
        "first_name": db_user.first_name,
        "last_name": db_user.last_name,
        "is_admin": db_user.is_admin,
        "preferences": db_user.preferences,
    }


class ChangePassword(BaseModel):
    current_password: str
    new_password: str


@app.post("/auth/change-password", tags=["Auth"])
def change_password(
    body: ChangePassword,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    valid, _ = verify_and_upgrade_password(
        body.current_password, current_user.password_hash
    )
    if not valid:
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    validate_password(body.new_password)
    current_user.password_hash = hash_password(body.new_password)
    db.commit()
    return {"message": "Password updated."}


@app.get("/auth/profile/{user_id}", response_model=schemas.UserResponse, tags=["Auth"])
def get_profile(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if current_user.id != user_id and not current_user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="You can only access your own account.",
        )

    u = db.query(models.User).filter(models.User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    return u


# ═══════════════════════════════════════════════════════════════════════════════
# USERS
# ═══════════════════════════════════════════════════════════════════════════════


@app.post("/users/", tags=["Users"], status_code=410)
def create_user_legacy():
    raise HTTPException(
        status_code=410,
        detail="This endpoint is retired. Use /auth/register instead.",
    )


@app.get("/users/", response_model=list[schemas.UserResponse], tags=["Users"])
def list_users(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    return db.query(models.User).all()


@app.get("/users/{user_id}", response_model=schemas.UserResponse, tags=["Users"])
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if current_user.id != user_id and not current_user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="You can only access your own account.",
        )

    u = db.query(models.User).filter(models.User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    return u


@app.delete("/users/{user_id}", tags=["Users"])
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    u = db.query(models.User).filter(models.User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")

    db.query(models.Interaction).filter(models.Interaction.user_id == user_id).delete()

    db.delete(u)
    db.commit()

    return {"message": f"User {user_id} deleted."}


# ═══════════════════════════════════════════════════════════════════════════════
# ADS
# ═══════════════════════════════════════════════════════════════════════════════


@app.post("/ads/", response_model=schemas.AdResponse, tags=["Ads"])
def create_ad(
    ad: schemas.AdCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    if ad.variant not in ("A", "B"):
        raise HTTPException(status_code=400, detail="Variant must be 'A' or 'B'.")
    from routes_v4 import _validate_ad_fields

    data = ad.model_dump()
    _validate_ad_fields(data, db)
    db_ad = models.Ad(**data)
    db.add(db_ad)
    db.commit()
    db.refresh(db_ad)
    return db_ad


@app.get("/ads/", response_model=list[schemas.AdResponse], tags=["Ads"])
def list_ads(db: Session = Depends(get_db)):
    return db.query(models.Ad).options(joinedload(models.Ad.campaign)).all()


@app.get("/ads/{ad_id}", response_model=schemas.AdResponse, tags=["Ads"])
def get_ad(ad_id: int, db: Session = Depends(get_db)):
    ad = db.query(models.Ad).filter(models.Ad.id == ad_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Ad not found.")
    return ad


@app.delete("/ads/{ad_id}", tags=["Ads"])
def delete_ad(
    ad_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    ad = db.query(models.Ad).filter(models.Ad.id == ad_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Ad not found.")

    db.query(models.Interaction).filter(models.Interaction.ad_id == ad_id).delete()

    db.delete(ad)
    db.commit()

    return {"message": f"Ad {ad_id} deleted."}


# ═══════════════════════════════════════════════════════════════════════════════
# AD SERVING
# ═══════════════════════════════════════════════════════════════════════════════


@app.get(
    "/serve-ad/{user_id}",
    response_model=schemas.AdResponse,
    tags=["Ad Serving"],
)
def serve_ad(
    user_id: int,
    exclude_ids: str = "",
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    http_request: Request = None,
):
    """Serve an ad using Thompson Sampling, avoiding displayed ads when possible."""

    if not current_user.is_admin and user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only request recommendations for your own account.",
        )

    user = db.query(models.User).filter(models.User.id == user_id).first()

    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    eligible_ads = deliverable_ads(db)

    if not eligible_ads:
        raise HTTPException(status_code=404, detail="No ads available to serve.")
    ads = eligible_ads

    # Parse and validate IDs of ads already displayed in the feed.
    excluded_ids = set()
    try:
        if exclude_ids:
            excluded_ids = {
                int(value.strip()) for value in exclude_ids.split(",") if value.strip()
            }
            if any(ad_id <= 0 for ad_id in excluded_ids):
                raise ValueError
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="exclude_ids must contain positive integer IDs.",
        )

    ads, prefs = _apply_ad_prefs(db, user, ads, set(user_preference_categories(user)))
    if not ads:
        raise HTTPException(status_code=404, detail="No ads available to serve.")
    eligible_ads = ads

    # Keep preference-based filtering as the first priority.
    matching_ads = []
    if prefs:
        matching_ads = [ad for ad in ads if (ad.category or "").lower() in prefs]
        if matching_ads:
            ads = matching_ads
    selection_policy, preference_match_applied = _selection_policy(set(prefs), matching_ads)

    # Prefer ads not already displayed in the current feed.
    unseen_ads = [ad for ad in ads if ad.id not in excluded_ids]

    # If every eligible ad is excluded, allow the full eligible pool again.
    candidates = unseen_ads if unseen_ads else ads

    bandit = ThompsonSamplingBandit(db)
    bandit.load_stats(candidates)
    assignment = assignment_for(
        db,
        user_id=user_id,
        anonymous_session_id=None,
        placement="any",
    )
    selection_trace = [[ad.id for ad in candidates]]
    selected, model_state = select_ad(
        assignment.model_name, candidates, bandit, assignment.configuration
    )
    model_state["selection_stage"] = (
        "preference_first"
        if matching_ads
        else "preference_fallback"
        if prefs
        else "general"
    )
    selection_state = [model_state]
    if http_request is None:
        return selected
    decision_metadata = _decision_metadata_map(
        placement="any",
        eligible_pool=eligible_ads,
        placement_pool=eligible_ads,
        selected=[selected],
        excluded=excluded_ids,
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
    decisions = record_recommendation_decisions(
        db,
        {"any": [selected]},
        user_id=user_id,
        decision_metadata=decision_metadata,
    )
    return _ad_payload(selected, decisions[("any", 0, selected.id)])


# ═══════════════════════════════════════════════════════════════════════════════
# INTERACTIONS
# ═══════════════════════════════════════════════════════════════════════════════


@app.post(
    "/interactions/",
    response_model=schemas.InteractionResponse,
    tags=["Interactions"],
)
def log_interaction(
    interaction: schemas.InteractionCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    # Ensure the referenced user exists.
    user = db.query(models.User).filter(models.User.id == interaction.user_id).first()

    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    interaction_type = interaction.interaction_type.lower()

    if interaction_type not in ("view", "click"):
        raise HTTPException(
            status_code=400,
            detail="interaction_type must be 'view' or 'click'.",
        )

    # Regular users can only record interactions for themselves.
    if not current_user.is_admin and interaction.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only record interactions for your own account.",
        )

    # Ensure the referenced ad exists.
    ad = db.query(models.Ad).filter(models.Ad.id == interaction.ad_id).first()

    if not ad:
        raise HTTPException(status_code=404, detail="Ad not found.")

    impression = None
    if interaction_type == "click":
        if not interaction.impression_id:
            raise HTTPException(
                status_code=409,
                detail="Legacy clicks require a valid impression_id; use /clicks/.",
            )
        impression = (
            db.query(models.AdImpression)
            .filter(models.AdImpression.impression_id == interaction.impression_id)
            .first()
        )
        if (
            impression is None
            or impression.ad_id != interaction.ad_id
            or impression.user_id != current_user.id
            or impression.anonymous_session_id is not None
        ):
            raise HTTPException(
                status_code=403,
                detail="Impression attribution is not valid for this user.",
            )
        existing = (
            db.query(models.Interaction)
            .filter(
                models.Interaction.impression_id == impression.impression_id,
                models.Interaction.interaction_type == "click",
            )
            .first()
        )
        if existing is not None:
            return existing

    db_i = models.Interaction(
        user_id=interaction.user_id,
        ad_id=interaction.ad_id,
        interaction_type=interaction_type,
        impression_id=interaction.impression_id if interaction_type == "click" else None,
        placement=impression.placement if impression is not None else None,
        attribution_source="impression" if interaction_type == "click" else "legacy",
    )

    try:
        db.add(db_i)
        db.commit()
        db.refresh(db_i)
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(models.Interaction)
            .filter(
                models.Interaction.impression_id == interaction.impression_id,
                models.Interaction.interaction_type == "click",
            )
            .first()
        )
        if existing is None:
            raise
        return existing
    return db_i


@app.get(
    "/interactions/",
    response_model=list[schemas.InteractionResponse],
    tags=["Interactions"],
)
def list_interactions(
    limit: int = 100,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # Keep the requested limit within a reasonable range.
    limit = max(1, min(limit, 500))

    return (
        db.query(models.Interaction)
        .order_by(desc(models.Interaction.id))
        .limit(limit)
        .all()
    )


# ═══════════════════════════════════════════════════════════════════════════════
# DATABASE MANAGEMENT
# ═══════════════════════════════════════════════════════════════════════════════


@app.post("/clear-database/", tags=["Database"])
def clear_database(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    try:
        db.query(models.Interaction).delete()
        db.query(models.Ad).delete()
        db.query(models.User).delete()
        db.commit()
        return {"message": "All data cleared successfully."}
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Failed to clear database.",
        )


# ═══════════════════════════════════════════════════════════════════════════════
# ADMIN
# ═══════════════════════════════════════════════════════════════════════════════


@app.get("/admin/dashboard-stats", tags=["Admin"])
def get_dashboard_stats(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    total_users = db.query(models.User).filter(models.User.is_admin == False).count()
    total_admins = db.query(models.User).filter(models.User.is_admin == True).count()
    total_ads = db.query(models.Ad).count()
    attributed = _ad_stats(db)
    legacy = _legacy_ad_stats(db)
    total_views = sum(views for views, _ in attributed.values())
    total_clicks = sum(clicks for _, clicks in attributed.values())
    legacy_views = sum(views for views, _ in legacy.values())
    legacy_clicks = sum(clicks for _, clicks in legacy.values())
    global_ctr = round((total_clicks / total_views * 100), 2) if total_views else 0
    combined_views = total_views + legacy_views
    combined_clicks = total_clicks + legacy_clicks
    return {
        "total_users": total_users,
        "total_admins": total_admins,
        "total_ads": total_ads,
        "total_views": total_views,
        "total_clicks": total_clicks,
        "global_ctr": global_ctr,
        "attributed_impressions": total_views,
        "attributed_clicks": total_clicks,
        "attributed_ctr": global_ctr,
        "legacy_views": legacy_views,
        "legacy_clicks": legacy_clicks,
        "combined_views": combined_views,
        "combined_clicks": combined_clicks,
        "combined_ctr": round(combined_clicks / combined_views * 100, 2) if combined_views else 0,
    }


@app.get("/admin/news/providers", tags=["Admin"])
def news_provider_health(admin: models.User = Depends(require_admin), db=Depends(get_db)):
    import news_providers

    return news_providers.health(db) + news_providers.keyed_source_health(db)


@app.post("/admin/ads/generate", tags=["Admin"])
def generate_ad_copy(
    request: AdGenerationRequest,
    admin: models.User = Depends(require_admin),
):
    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini API key is not configured on the server.",
        )

    # Keep the optional provider out of application import/startup. Its
    # httpx2 dependency changes the test/runtime HTTP client environment, while
    # this integration is only needed when an admin explicitly generates copy.
    try:
        from google import genai
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail="Ad generation is not installed on this server.",
        ) from exc

    prompt = f"""
You are an advertising copywriter for MABlytic.

Generate one advertisement using the supplied information.
Do not invent specifications, prices, discounts, or guarantees.

Product: {request.product}
Category: {request.category}
Audience: {request.audience}
Tone: {request.tone}
Key points: {request.key_points or "No additional details provided"}
Variant: {request.variant}

Return a JSON object with exactly these string fields:
- title: a concise headline
- content: engaging advertisement copy
- call_to_action: a short action phrase

Keep the content concise and suitable for a website advertisement.
"""

    client = genai.Client(api_key=api_key)

    config = {
        "response_mime_type": "application/json",
        "response_schema": {
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING"},
                "content": {"type": "STRING"},
                "call_to_action": {"type": "STRING"},
            },
            "required": ["title", "content", "call_to_action"],
        },
    }

    response = None

    for model_name in (PRIMARY_MODEL, FALLBACK_MODEL):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=config,
            )
            print(f"Ad generated using {model_name}")
            break

        except Exception as exc:
            print(f"{model_name} failed: {type(exc).__name__}: {exc}")

    if response is None:
        raise HTTPException(
            status_code=502,
            detail="Ad generation failed with both Gemini models.",
        )

    try:
        generated = json.loads(response.text or "{}")

        title = generated.get("title", "").strip()
        content = generated.get("content", "").strip()
        call_to_action = generated.get("call_to_action", "").strip()

        if not all([title, content, call_to_action]):
            raise ValueError("Incomplete ad content returned.")

    except (ValueError, AttributeError, TypeError) as exc:
        print(f"Invalid Gemini response: {type(exc).__name__}: {exc}")
        raise HTTPException(
            status_code=502,
            detail="Gemini returned invalid or incomplete ad content.",
        ) from exc

    return {
        "title": title,
        "content": content,
        "call_to_action": call_to_action,
        "category": request.category.lower(),
        "variant": request.variant,
    }


@app.get("/admin/analytics", tags=["Admin"])
def get_ad_analytics(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    ads = db.query(models.Ad).all()
    attributed = _ad_stats(db)
    legacy = _legacy_ad_stats(db)
    result = []
    for ad in ads:
        views, clicks = attributed.get(ad.id, (0, 0))
        legacy_views, legacy_clicks = legacy.get(ad.id, (0, 0))
        result.append(
            {
                "ad_id": ad.id,
                "title": ad.title,
                "category": ad.category,
                "variant": ad.variant,
                "views": views,
                "clicks": clicks,
                "ctr_percentage": round((clicks / views * 100), 2) if views > 0 else 0,
                "attributed_impressions": views,
                "attributed_clicks": clicks,
                "legacy_views": legacy_views,
                "legacy_clicks": legacy_clicks,
                "combined_views": views + legacy_views,
                "combined_clicks": clicks + legacy_clicks,
                "metric_population": "attributed",
            }
        )
    result.sort(key=lambda x: x["ctr_percentage"], reverse=True)
    return result


@app.get("/admin/users", response_model=list[schemas.UserResponse], tags=["Admin"])
def get_all_users(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    return db.query(models.User).order_by(models.User.id).all()


@app.get("/admin/ads", response_model=list[schemas.AdResponse], tags=["Admin"])
def get_all_ads(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    return db.query(models.Ad).options(joinedload(models.Ad.campaign)).order_by(models.Ad.id).all()


@app.get("/admin/analytics/user/{user_id}", tags=["Admin"])
def get_user_analytics(
    user_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    u = db.query(models.User).filter(models.User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    attributed_views = (
        db.query(models.AdImpression)
        .join(
            models.RecommendationDecision,
            and_(
                models.AdImpression.decision_id == models.RecommendationDecision.decision_id,
                models.AdImpression.ad_id == models.RecommendationDecision.ad_id,
            ),
        )
        .filter(models.AdImpression.user_id == user_id)
        .count()
    )
    attributed_clicks = (
        db.query(models.Interaction)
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
            models.Interaction.user_id == user_id,
            models.Interaction.interaction_type == "click",
            models.Interaction.attribution_source == "impression",
            models.AdImpression.user_id == user_id,
        )
        .count()
    )
    legacy = (
        db.query(models.Interaction)
        .filter(
            models.Interaction.user_id == user_id,
            or_(
                models.Interaction.attribution_source.is_(None),
                models.Interaction.attribution_source == "legacy",
            ),
        )
        .all()
    )
    legacy_views = sum(1 for i in legacy if i.interaction_type == "view")
    legacy_clicks = sum(1 for i in legacy if i.interaction_type == "click")
    views, clicks = attributed_views, attributed_clicks
    return {
        "user_id": u.id,
        "username": u.username,
        "full_name": f"{u.first_name} {u.last_name}".strip(),
        "email": u.email,
        "gender": u.gender,
        "age": u.age,
        "preferences": u.preferences,
        "total_views": views,
        "total_clicks": clicks,
        "ctr": round((clicks / views * 100), 2) if views > 0 else 0,
        "attributed_impressions": views,
        "attributed_clicks": clicks,
        "legacy_views": legacy_views,
        "legacy_clicks": legacy_clicks,
        "combined_views": views + legacy_views,
        "combined_clicks": clicks + legacy_clicks,
        "metric_population": "attributed",
    }


@app.get("/admin/analytics/ad/{ad_id}", tags=["Admin"])
def get_ad_analytics_by_id(
    ad_id: int,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    ad = db.query(models.Ad).filter(models.Ad.id == ad_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Ad not found.")
    attributed = _ad_stats(db).get(ad_id, (0, 0))
    legacy = _legacy_ad_stats(db).get(ad_id, (0, 0))
    views, clicks = attributed
    return {
        "ad_id": ad.id,
        "title": ad.title,
        "category": ad.category,
        "variant": ad.variant,
        "image_url": ad.image_url,
        "media_url": ad.media_url,
        "media_type": ad.media_type,
        "total_views": views,
        "total_clicks": clicks,
        "ctr": round((clicks / views * 100), 2) if views > 0 else 0,
        "attributed_impressions": views,
        "attributed_clicks": clicks,
        "legacy_views": legacy[0],
        "legacy_clicks": legacy[1],
        "combined_views": views + legacy[0],
        "combined_clicks": clicks + legacy[1],
        "metric_population": "attributed",
    }


@app.get("/admin/history", tags=["Admin"])
def get_history(
    limit: int = 50,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    logs = (
        db.query(models.Interaction)
        .order_by(desc(models.Interaction.id))
        .limit(limit)
        .all()
    )
    out = []
    for log in logs:
        u = db.query(models.User).filter(models.User.id == log.user_id).first()
        a = db.query(models.Ad).filter(models.Ad.id == log.ad_id).first()
        out.append(
            {
                "log_id": log.id,
                "timestamp": log.timestamp.strftime("%Y-%m-%d %H:%M:%S")
                if log.timestamp
                else "N/A",
                "user_id": log.user_id,
                "username": u.username if u else "Unknown",
                "user_prefs": u.preferences if u else "—",
                "ad_title": a.title if a else "Unknown",
                "variant": a.variant if a else "-",
                "type": log.interaction_type,
            }
        )
    return out


@app.post("/admin/users", tags=["Admin"])
def admin_create_user(
    user_in: schemas.UserCreate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    new_user = models.User(
        username=f"persona_{random.randint(10000, 99999)}",
        password_hash=hash_password("Pass12"),
        preferences=user_in.preferences,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return {
        "message": "Persona created.",
        "user_id": new_user.id,
        "username": new_user.username,
    }


# ── Frontend static files — keep this last ───────────────
app.include_router(v4_router)

from ai_lab import router as ai_lab_router

app.include_router(ai_lab_router)

# Without a web build (backend-only run) there is nothing to serve; don't crash on start.
if FRONTEND_DIR.is_dir():
    app.mount(
        "/",
        SPAStaticFiles(directory=FRONTEND_DIR, html=True),
        name="frontend",
    )
    