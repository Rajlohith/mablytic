"""Quota-safe news API providers: one request each per NEWS_API_REFRESH_HOURS."""
import logging, os
from datetime import datetime, timedelta, timezone
import httpx
import models, news_ingest as ni
from database import SessionLocal

log = logging.getLogger("news_providers")
logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs contain keys

# name: (key env vars, url, key param or header, fixed params, list key, url/image/date keys, category param)
P = {
 "GNews": (("GNEWS_API_KEY",), "https://gnews.io/api/v4/top-headlines", "apikey", {"lang": "en", "max": 10}, "articles", "url", "image", "publishedAt", "category"),
 "Mediastack": (("MEDIASTACK_API_KEY",), "https://api.mediastack.com/v1/news", "access_key", {"languages": "en", "limit": 25}, "data", "url", "image", "published_at", "categories"),
 "NewsAPI": (("NEWSAPI_API_KEY", "NEWS_API_KEY"), "https://newsapi.org/v2/top-headlines", "H:X-Api-Key", {"country": "us", "pageSize": 20}, "articles", "url", "urlToImage", "publishedAt", "category"),
 "WorldNewsAPI": (("WORLDNEWS_API_KEY",), "https://api.worldnewsapi.com/search-news", "H:x-api-key", {"language": "en", "number": 10}, "news", "url", "image", "publish_date", "categories"),
 "NewsData.io": (("NEWSDATA_API_KEY",), "https://newsdata.io/api/1/latest", "apikey", {"language": "en"}, "results", "link", "image_url", "pubDate", "category"),
}

def _hours():
    return 48 if os.getenv("NEWS_API_REFRESH_HOURS") == "48" else 24

def _utc(d):
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)

def run_providers(session_factory=SessionLocal, client=None, now=None):
    now = now or datetime.now(timezone.utc)
    client = client or httpx.Client(timeout=12)
    cats = [c for c in ("Technology", "Business", "Science", "Health", "Sports") if c in ni.CATEGORIES]
    db = session_factory()
    try:
        for name, (envs, url, auth, params, root, u, img, date, cat_param) in P.items():
            key = next((os.getenv(e).strip() for e in envs if os.getenv(e)), "")
            if not key:
                continue
            s = db.get(models.NewsProviderState, name)
            if s and now - _utc(s.last_attempt_at) < timedelta(hours=_hours()):
                continue
            if not s:
                s = models.NewsProviderState(provider=name, runs=0)
                db.add(s)
            cat = cats[s.runs % len(cats)]
            s.last_attempt_at, s.runs = now, s.runs + 1
            db.commit()  # claim before calling, so restarts do not repeat it
            q, h = dict(params, **{cat_param: cat.lower()}), {}
            if auth.startswith("H:"):
                h[auth[2:]] = key
            else:
                q[auth] = key
            try:
                r = client.get(url, params=q, headers=h)
                r.raise_for_status()
                items = []
                for a in r.json()[root]:
                    if not a.get("title") or not str(a.get(u, "")).startswith("http"):
                        continue
                    src = a.get("source")
                    src = src.get("name") if isinstance(src, dict) else src or a.get("source_name")
                    items.append(ni.NewsItem(
                        method="api", provider=name, category=cat, title=ni.clean_text(a["title"]), url=ni.normalize_url(a[u]),
                        source=f"{src} via {name}" if src else name,
                        summary=ni.make_summary(ni.clean_text(a.get("description") or a.get("summary"))[:700]),
                        published=ni._parse_iso(a.get(date), now), image_url=a.get(img) or ""))
                s.last_added = ni.store_items(db, items)
                s.last_success_at, s.last_error = now, ""
            except Exception as exc:
                db.rollback()
                code = getattr(getattr(exc, "response", None), "status_code", "")
                s.last_error = f"{type(exc).__name__} {code}".strip()
                log.warning("news provider %s failed: %s", name, s.last_error)
            db.commit()
    finally:
        db.close()

def health(db):
    return [{"provider": n, "configured": any(os.getenv(e) for e in v[0]), "interval_hours": _hours(),
             **{k: getattr(db.get(models.NewsProviderState, n), k, None)
                for k in ("last_attempt_at", "last_success_at", "last_added", "last_error")}}
            for n, v in P.items()]
