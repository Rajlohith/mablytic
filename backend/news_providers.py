"""Quota-safe news API providers (GNews, Mediastack, NewsAPI, WorldNewsAPI, NewsData.io, GDELT).

Design rules
- Every provider has its own refresh interval (<PREFIX>_REFRESH_HOURS) and its own persisted schedule.
- One scheduled run == exactly one outbound HTTP request: no pagination, no retries, no extra category calls.
- The schedule is claimed in the database *before* the request (compare-and-swap), so restarts and several
  workers cannot send the same request twice. Failures set a cooldown; 429 / Retry-After are honoured.
- Every real request is logged in news_provider_requests; a local quota guard stops a provider when a
  conservative cap is reached (e.g. someone sets a very short interval).
- The admin health page and page views never trigger requests; only the background scheduler does.
"""
import logging, os, re, time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import article_media, models, news_ingest as ni
from database import SessionLocal

log = logging.getLogger("news_providers")
logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs contain keys

# name: (env prefix, key env vars, url, key param or "H:header", fixed params, list key, url key, image key, date key, category param)
P = {
 "GNews": ("GNEWS", ("GNEWS_API_KEY",), "https://gnews.io/api/v4/top-headlines", "apikey", {"lang": "en", "max": 10}, "articles", "url", "image", "publishedAt", "category"),
 "Mediastack": ("MEDIASTACK", ("MEDIASTACK_API_KEY",), "https://api.mediastack.com/v1/news", "access_key", {"languages": "en", "limit": 25}, "data", "url", "image", "published_at", "categories"),
 "NewsAPI": ("NEWSAPI", ("NEWSAPI_API_KEY",), "https://newsapi.org/v2/top-headlines", "H:X-Api-Key", {"country": "us", "pageSize": 20}, "articles", "url", "urlToImage", "publishedAt", "category"),
 "WorldNewsAPI": ("WORLDNEWS", ("WORLDNEWS_API_KEY",), "https://api.worldnewsapi.com/search-news", "H:x-api-key", {"language": "en", "number": 10}, "news", "url", "image", "publish_date", "categories"),
 "NewsData.io": ("NEWSDATA", ("NEWSDATA_API_KEY",), "https://newsdata.io/api/1/latest", "apikey", {"language": "en"}, "results", "link", "image_url", "pubDate", "category"),
}
# Provider response fields that carry a video URL. Only providers whose documented response includes one are
# listed; GNews, Mediastack, NewsAPI and GDELT (artlist: url, title, seendate, socialimage, domain, language,
# sourcecountry) supply images at most, so their articles are image or text-only articles.
VIDEO_KEY = {"WorldNewsAPI": "video", "NewsData.io": "video_url"}
GDELT = "GDELT"
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_DEFAULT_QUERY = "(technology OR business OR science OR health OR world)"
GDELT_MIN_GAP_SECONDS = 5
ORDER = ["GNews", "Mediastack", "NewsAPI", "WorldNewsAPI", "NewsData.io", GDELT]

DEFAULT_HOURS = {"GNews": 48, "Mediastack": 72, "NewsAPI": 72, "WorldNewsAPI": 72, "NewsData.io": 72, GDELT: 72}
# Providers off unless explicitly enabled. NewsAPI's free plan is development-only.
DEFAULT_ENABLED = {"GNews": True, "Mediastack": True, "NewsAPI": False, "WorldNewsAPI": True, "NewsData.io": True, GDELT: True}
# Free-plan limits as published (shown on the health page; never invented for GDELT).
PUBLISHED_LIMIT = {
    "GNews": "100 requests/day (free)", "Mediastack": "100 requests/month (free)", "NewsAPI": "100 requests/day (free, dev only)",
    "WorldNewsAPI": "50 points/day (free)", "NewsData.io": "200 credits/day (free)",
    GDELT: "Rate-limited; no fixed daily/monthly allowance published",
}
# Our own conservative caps: (window, cap, unit). Far below the published limits.
GUARD = {"GNews": ("day", 5, "requests"), "Mediastack": ("month", 12, "requests"), "NewsAPI": ("day", 5, "requests"),
         "WorldNewsAPI": ("day", 10.0, "points"), "NewsData.io": ("day", 5, "requests")}
PLAN_NOTE = {
    "GNews": "Free plan: non-commercial / development use.", "Mediastack": "Free plan: non-commercial use only.",
    "NewsAPI": "Free Developer plan: development and testing only, not production.",
    "WorldNewsAPI": "Free plan: testing and hobby projects, backlink required.", "NewsData.io": "Free plan: testing and personal projects.",
}
STAGGER_SECONDS = 10
MAX_FAILURE_COOLDOWN_H = 168


class ProviderError(Exception):
    def __init__(self, message, status=None, rate_limited=False, retry_after=None):
        super().__init__(message)
        self.status, self.rate_limited, self.retry_after = status, rate_limited, retry_after


# ── configuration (read at call time so tests and Render env changes apply) ──────────────────────

def app_env() -> str:
    v = os.getenv("MABLYTIC_ENV", "production").strip().lower()
    return v if v in ("production", "development", "test") else "production"

def _flag(name, default):
    raw = os.getenv(name, "").strip().lower()
    return default if raw == "" else raw not in ("0", "false", "no", "off")

def prefix(name):
    return "GDELT" if name == GDELT else P[name][0]

def interval_hours(name) -> int:
    """Positive integer hours from <PREFIX>_REFRESH_HOURS; anything invalid falls back to the default."""
    raw = os.getenv(f"{prefix(name)}_REFRESH_HOURS", "").strip()
    try:
        v = int(raw)
        return v if v > 0 else DEFAULT_HOURS[name]
    except ValueError:
        return DEFAULT_HOURS[name]

def api_key(name) -> str:
    if name == GDELT:
        return ""
    return next((os.getenv(e).strip() for e in P[name][1] if (os.getenv(e) or "").strip()), "")

def plan(name) -> str:
    v = os.getenv(f"{prefix(name)}_PLAN", "free").strip().lower()
    return v if v in ("free", "free_verified", "paid") else "free"

def gdelt_max_records() -> int:
    try:
        return min(250, max(1, int(os.getenv("GDELT_MAX_RECORDS", "10"))))
    except ValueError:
        return 10

def gdelt_query() -> str:
    return os.getenv("GDELT_QUERY", "").strip() or GDELT_DEFAULT_QUERY

def eligibility(name):
    """(enabled, reason). A disabled provider never sends a request."""
    if name != GDELT and not api_key(name):
        return False, "No API key configured."
    if not _flag(f"{prefix(name)}_ENABLED", DEFAULT_ENABLED[name]):
        return False, f"Disabled by configuration ({prefix(name)}_ENABLED)."
    if name != GDELT and app_env() == "production":
        pl = plan(name)
        if name == "NewsAPI" and pl != "paid":
            return False, "NewsAPI free Developer plan is not allowed in production. Set NEWSAPI_PLAN=paid for an eligible paid plan."
        if pl == "free":
            return False, f"Free plan not confirmed for production. Verify the provider's terms, then set {prefix(name)}_PLAN=free_verified or paid."
    return True, ""


# ── persistence helpers ───────────────────────────────────────────────────────────────────────────

def _utc(d):
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)

def _state(db, name, create=False):
    s = db.get(models.NewsProviderState, name)
    if s is None and create:
        s = models.NewsProviderState(provider=name, runs=0, consecutive_failures=0)
        db.add(s)
        try:
            db.commit()
        except IntegrityError:  # another worker created it first
            db.rollback()
            s = db.get(models.NewsProviderState, name)
    return s

def is_due(s, name, now) -> bool:
    nxt = _utc(getattr(s, "next_eligible_fetch_at", None))
    if nxt is not None:
        return now >= nxt
    last = _utc(s.last_attempt_at)  # rows from before this column existed
    return last is None or now - last >= timedelta(hours=interval_hours(name))

def claim(db, s, name, now) -> bool:
    """Atomically take this provider's slot. Only one worker/process can win; sets last_attempt_at BEFORE the request."""
    old = s.last_attempt_at
    won = db.query(models.NewsProviderState).filter(
        models.NewsProviderState.provider == name, models.NewsProviderState.last_attempt_at == old,
    ).update({"last_attempt_at": now, "runs": (s.runs or 0) + 1,
              "next_eligible_fetch_at": now + timedelta(hours=interval_hours(name))}, synchronize_session=False)
    db.commit()
    db.refresh(s)
    return won == 1

def reserve_slot(db, name, now_fn, sleep, gap=GDELT_MIN_GAP_SECONDS, tries=3) -> bool:
    """Database-coordinated pacing: at least `gap` seconds between requests to this provider across all workers."""
    for _ in range(tries):
        now = now_fn()
        cutoff = now - timedelta(seconds=gap)
        S = models.NewsProviderState
        got = db.query(S).filter(S.provider == name, (S.last_request_at.is_(None)) | (S.last_request_at <= cutoff)).update(
            {"last_request_at": now}, synchronize_session=False)
        db.commit()
        if got == 1:
            return True
        sleep(gap)
    return False

def usage(db, name, now):
    """(count, points) of real HTTP requests in the guard window."""
    window = GUARD.get(name, ("day",))[0]
    since = now - timedelta(days=30 if window == "month" else 1)
    R = models.NewsProviderRequest
    n, pts = db.query(func.count(R.id), func.coalesce(func.sum(R.points), 0.0)).filter(R.provider == name, R.requested_at >= since).one()
    return int(n), float(pts)

def guard_blocks(db, name, now):
    g = GUARD.get(name)
    if not g:
        return ""
    window, cap, unit = g
    n, pts = usage(db, name, now)
    used = pts if unit == "points" else n
    return f"Local quota guard: {used:g}/{cap:g} {unit} used in the last {'30 days' if window == 'month' else '24 hours'}." if used >= cap else ""

def log_request(db, name, now, status, points=0.0, outcome="ok"):
    db.add(models.NewsProviderRequest(provider=name, requested_at=now, status_code=status, points=points, outcome=outcome))
    db.commit()


# ── HTTP + parsing ────────────────────────────────────────────────────────────────────────────────

def _retry_after(resp):
    try:
        return max(0, int(float(resp.headers.get("Retry-After", ""))))
    except (TypeError, ValueError):
        return None

def _json(resp):
    """Parse a JSON body or raise a ProviderError describing a rate limit / unexpected content."""
    if resp.status_code == 429:
        raise ProviderError("HTTP 429 rate limited", 429, True, _retry_after(resp))
    if resp.status_code >= 400:
        raise ProviderError(f"HTTP {resp.status_code}", resp.status_code, False, _retry_after(resp))
    try:
        return resp.json()
    except ValueError:
        text = (resp.text or "")[:300].lower()
        if "limit" in text:
            raise ProviderError("Rate-limit message from provider", resp.status_code, True, _retry_after(resp))
        raise ProviderError("Invalid response (not JSON)", resp.status_code)

_KEYWORDS = {
    "Technology": ("tech", "software", "ai ", "artificial intelligence", "cyber", "chip", "internet", "app ", "robot", "digital"),
    "Business": ("business", "market", "econom", "stock", "trade", "company", "bank", "inflation", "profit", "earnings"),
    "Science": ("science", "research", "scientist", "space", "nasa", "study", "physics", "species"),
    "Health": ("health", "medical", "vaccine", "disease", "hospital", "cancer", "drug", "virus", "patients"),
}
def gdelt_category(title):
    t = f" {title.lower()} "
    return next((c for c, ws in _KEYWORDS.items() if any(w in t for w in ws)), "World")

def _gdelt_date(v, now):
    try:
        return min(datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc), now)
    except (TypeError, ValueError):
        return now

def gdelt_params(s, now):
    """One combined query. Starts at the last successful fetch minus a 2 h overlap (never older than 7 days)."""
    last = _utc(s.last_success_at) if s else None
    start = max(now - timedelta(days=7), (last - timedelta(hours=2)) if last else now - timedelta(hours=interval_hours(GDELT)))
    q = gdelt_query()
    if "sourcelang:" not in q.lower():
        q += " sourcelang:english"
    return {"query": q, "mode": "artlist", "format": "json", "sort": "datedesc", "maxrecords": gdelt_max_records(),
            "startdatetime": start.strftime("%Y%m%d%H%M%S")}

def parse_gdelt(data, now, limit=None):
    if not isinstance(data, dict):
        raise ProviderError("Unexpected response shape")
    rows = data.get("articles") or []  # an empty result may come back as {} or without the key
    if not isinstance(rows, list):
        raise ProviderError("Unexpected response shape")
    items = []
    for a in rows[: limit or gdelt_max_records()]:
        if not isinstance(a, dict) or not a.get("title") or not str(a.get("url", "")).startswith("http"):
            continue
        domain = str(a.get("domain") or "").strip()
        title = ni.clean_text(a["title"])
        items.append(ni.NewsItem(
            method="api", provider=GDELT, category=gdelt_category(title), title=title, url=ni.normalize_url(a["url"]),
            source=f"{domain} via GDELT" if domain else GDELT,
            summary=ni.make_summary(f"Reported by {domain}. Read the original article at the source." if domain else "Read the original article at the source."),
            published=_gdelt_date(a.get("seendate"), now), image_url=a.get("socialimage") or ""))
    return items

def parse_keyed(name, data, cat, now):
    _, _, _, _, _, root, u, img, date, _ = P[name]
    if not isinstance(data, dict) or not isinstance(data.get(root), list):
        raise ProviderError("Unexpected response shape")
    items = []
    for a in data[root]:
        if not a.get("title") or not str(a.get(u, "")).startswith("http"):
            continue
        src = a.get("source")
        src = src.get("name") if isinstance(src, dict) else src or a.get("source_name")
        items.append(ni.NewsItem(
            method="api", provider=name, category=cat, title=ni.clean_text(a["title"]), url=ni.normalize_url(a[u]),
            source=f"{src} via {name}" if src else name,
            summary=ni.make_summary(ni.clean_text(a.get("description") or a.get("summary"))[:700]),
            published=ni._parse_iso(a.get(date), now), image_url=a.get(img) or "",
            **(article_media.provider_video(a.get(VIDEO_KEY[name])) if name in VIDEO_KEY else {})))
    return items


# ── scheduler ─────────────────────────────────────────────────────────────────────────────────────

def _fail_cooldown(name, n, rate_limited, status, retry_after):
    hours = min(interval_hours(name), 6 * 2 ** (n - 1))
    if rate_limited:
        hours = max(hours, 12 * 2 ** (n - 1))
    if status in (401, 403):
        hours = max(hours, 24)
    hours = min(hours, MAX_FAILURE_COOLDOWN_H)
    return timedelta(hours=hours if retry_after is None else max(hours, retry_after / 3600))

def run_providers(session_factory=SessionLocal, client=None, now=None, sleep=time.sleep, now_fn=None):
    """Send at most one request per due provider. Providers are independent: one failing never delays another."""
    fixed_now = now  # tests pass a fixed clock; production reads the real one each time
    now_fn = now_fn or (lambda: fixed_now or datetime.now(timezone.utc))
    client = client or httpx.Client(timeout=12, headers={"User-Agent": ni.USER_AGENT})
    cats = [c for c in ("Technology", "Business", "Science", "Health", "Sports") if c in ni.CATEGORIES]
    db = session_factory()
    try:
        for name in ORDER:
            ok, _ = eligibility(name)
            if not ok:
                continue
            now = now_fn()
            s = _state(db, name, create=True)
            if s is None or not is_due(s, name, now):
                continue
            blocked = guard_blocks(db, name, now)
            if blocked:  # nothing sent; look again in 6 hours
                s.next_eligible_fetch_at, s.last_error = now + timedelta(hours=6), blocked
                db.commit()
                continue
            if not claim(db, s, name, now):
                continue  # another worker took this slot
            if name == GDELT and not reserve_slot(db, name, now_fn, sleep):
                s.next_eligible_fetch_at = now + timedelta(minutes=5)
                db.commit()
                continue
            cat = cats[(s.runs - 1) % len(cats)] if name != GDELT else ""
            status, points, rate_limited, retry_after = None, 0.0, False, None
            try:
                if name == GDELT:
                    q, h, url = gdelt_params(s, now), {}, GDELT_URL
                else:
                    _, envs, url, auth, params, *_rest, cat_param = P[name]
                    q, h = dict(params, **{cat_param: cat.lower()}), {}
                    if auth.startswith("H:"):
                        h[auth[2:]] = api_key(name)
                    else:
                        q[auth] = api_key(name)
                try:
                    r = client.get(url, params=q, headers=h)
                except httpx.HTTPError as exc:
                    raise ProviderError(f"Network error ({type(exc).__name__})")
                status = r.status_code
                try:
                    data = _json(r)
                    items = parse_gdelt(data, now) if name == GDELT else parse_keyed(name, data, cat, now)
                except ProviderError as exc:
                    log_request(db, name, now, status, 0.0, "error")
                    raise exc
                points = round(1 + 0.01 * len(items), 2) if name == "WorldNewsAPI" else 1.0
                log_request(db, name, now, status, points, "ok")
                s.last_added = ni.store_items(db, items)
                s.last_success_at, s.last_error, s.consecutive_failures = now, "", 0
                s.next_eligible_fetch_at = now + timedelta(hours=interval_hours(name))
            except ProviderError as exc:
                db.rollback()
                s = _state(db, name)
                s.consecutive_failures = (s.consecutive_failures or 0) + 1
                s.last_error = str(exc)[:200]
                s.next_eligible_fetch_at = now + _fail_cooldown(name, s.consecutive_failures, exc.rate_limited, exc.status, exc.retry_after)
                log.warning("news provider %s failed: %s", name, s.last_error)
            s.last_status_code = status
            db.commit()
            sleep(STAGGER_SECONDS)  # stagger: never fire providers back to back
    finally:
        db.close()


def health(db):
    now = datetime.now(timezone.utc)
    out = []
    for n in ORDER:
        s = db.get(models.NewsProviderState, n)
        enabled, reason = eligibility(n)
        since30 = now - timedelta(days=30)
        R = models.NewsProviderRequest
        r30 = db.query(func.count(R.id), func.coalesce(func.sum(R.points), 0.0)).filter(R.provider == n, R.requested_at >= since30).one()
        r24 = db.query(func.count(R.id)).filter(R.provider == n, R.requested_at >= now - timedelta(days=1)).scalar()
        g = GUARD.get(n)
        out.append({
            "provider": n, "configured": n == GDELT or bool(api_key(n)), "requires_api_key": n != GDELT,
            "auth_label": "Public API - No API key required" if n == GDELT else ("API key set" if api_key(n) else "API key missing"),
            "enabled": enabled, "disabled_reason": reason, "plan": None if n == GDELT else plan(n),
            "plan_note": PLAN_NOTE.get(n, ""), "interval_hours": interval_hours(n),
            "last_attempt_at": getattr(s, "last_attempt_at", None), "last_success_at": getattr(s, "last_success_at", None),
            "next_eligible_fetch_at": getattr(s, "next_eligible_fetch_at", None), "last_added": getattr(s, "last_added", None),
            "last_error": getattr(s, "last_error", None), "last_status_code": getattr(s, "last_status_code", None),
            "rate_limited": getattr(s, "last_status_code", None) == 429 or "rate" in (getattr(s, "last_error", "") or "").lower(),
            "requests_24h": int(r24 or 0), "requests_30d": int(r30[0]), "points_30d": round(float(r30[1]), 2) if n == "WorldNewsAPI" else None,
            "published_limit": PUBLISHED_LIMIT[n],
            "quota_status": ("Rate-limited; no fixed daily/monthly allowance published" if n == GDELT
                             else f"Local guard: max {g[1]:g} {g[2]}/{'30 days' if g[0] == 'month' else 'day'}; published {PUBLISHED_LIMIT[n]}"),
            "rate_limit_note": "At least 5 seconds between API requests" if n == GDELT else "",
            "max_articles_per_request": gdelt_max_records() if n == GDELT else None,
        })
    return out


def keyed_source_health(db):
    """Guardian and NYT run with the RSS refresh (news_ingest), not the scheduler above."""
    hours = max(1, round(ni._env_int("NEWS_REFRESH_MINUTES", 60, minimum=10) / 60))
    out = []
    for name, env, key in (
        ("The Guardian", "GUARDIAN_API_KEY", ni.guardian_key()),
        ("New York Times", "NYT_API_KEY", ni.nyt_key()),
    ):
        s = db.get(models.NewsProviderState, name)
        error = getattr(s, "last_error", None)
        out.append({
            "provider": name, "configured": bool(key), "requires_api_key": True,
            "auth_label": "API key set" if key else "API key missing",
            "enabled": bool(key), "disabled_reason": "" if key else f"No API key configured ({env} is blank).",
            "plan": None, "plan_note": "", "interval_hours": hours,
            "last_attempt_at": getattr(s, "last_attempt_at", None), "last_success_at": getattr(s, "last_success_at", None),
            "next_eligible_fetch_at": getattr(s, "next_eligible_fetch_at", None), "last_added": getattr(s, "last_added", None),
            "last_error": error, "last_status_code": None, "rate_limited": "429" in (error or ""),
            "requests_24h": None, "requests_30d": None, "points_30d": None, "published_limit": "",
            "quota_status": "Fetched with the RSS refresh; request counts are not tracked",
            "rate_limit_note": "", "max_articles_per_request": None,
        })
    return out
