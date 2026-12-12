"""Live news ingestion from FREE sources only.

Sources
-------
* RSS / Atom feeds (BBC News, NPR, The Guardian, Ars Technica, The Verge, NASA,
  ESPN, Grist). No key needed, so the site always has real news.
* The Guardian Open Platform API (free developer key, non-commercial use).
  Enabled when ``GUARDIAN_API_KEY`` is set.
* The New York Times Top Stories API (free key). Enabled when ``NYT_API_KEY``
  is set.

What is stored
--------------
Only what publishers expose for syndication: headline, summary, a short
excerpt, image URL, byline and the link to the original story. Full article
text is never copied; each story page links readers back to the publisher.

Run it
------
* Automatically: ``start_background_refresh()`` is called on app start-up and
  refreshes every ``NEWS_REFRESH_MINUTES`` (default 60).
* Manually: ``python news_ingest.py`` (from ``backend/``) or the admin
  endpoint ``POST /admin/news/refresh``.

Environment (all optional)
--------------------------
GUARDIAN_API_KEY, NYT_API_KEY      free API keys
NEWS_AUTO_REFRESH=0                disable the background refresher
NEWS_REFRESH_MINUTES=60            refresh interval (min 10)
NEWS_MAX_AGE_DAYS=14               ignore items older than this
NEWS_KEEP_PER_CATEGORY=60          newest feed articles kept per section
NEWS_REMOVE_DEMO=1                 delete fictional demo articles once real
                                   news has been stored
RSS_HTTP_TIMEOUT_SECONDS=12        per-attempt RSS request timeout
RSS_MAX_RETRIES=2                  retries after the initial RSS request
RSS_BACKOFF_BASE_SECONDS=0.5       exponential backoff base
RSS_BACKOFF_MAX_SECONDS=30         maximum retry delay
"""

from __future__ import annotations

import hashlib
import html
import logging
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import article_media
import feedparser
import httpx
import models
from database import SessionLocal
from performance import active_request_count, emit_refresh_event
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError

log = logging.getLogger("mablytic.news")

CATEGORIES = (
    "World", "U.S.", "Politics", "Business", "Technology", "Science", "Health",
    "Climate", "Sports", "Education", "Arts", "Opinion", "Travel",
)

USER_AGENT = "MablyticNewsReader/1.0 (+https://mablytic.web.app; educational demo)"
HTTP_TIMEOUT = 12.0
MAX_RESPONSE_BYTES = 6_000_000
MAX_PER_FEED = 12
SUMMARY_MAX_CHARS = 300
EXCERPT_MAX_CHARS = 700

# (category, source name, feed URL)
RSS_FEEDS: list[tuple[str, str, str]] = [
    # World
    ("World", "BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("World", "NPR", "https://feeds.npr.org/1004/rss.xml"),
    ("World", "The Guardian", "https://www.theguardian.com/world/rss"),
    # U.S.
    ("U.S.", "NPR", "https://feeds.npr.org/1003/rss.xml"),
    ("U.S.", "BBC News", "https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml"),
    ("U.S.", "The Guardian", "https://www.theguardian.com/us-news/rss"),
    # Politics
    ("Politics", "NPR", "https://feeds.npr.org/1014/rss.xml"),
    ("Politics", "BBC News", "https://feeds.bbci.co.uk/news/politics/rss.xml"),
    ("Politics", "The Guardian", "https://www.theguardian.com/us-news/us-politics/rss"),
    # Business
    ("Business", "BBC News", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("Business", "NPR", "https://feeds.npr.org/1017/rss.xml"),
    ("Business", "The Guardian", "https://www.theguardian.com/business/rss"),
    # Technology
    ("Technology", "BBC News", "https://feeds.bbci.co.uk/news/technology/rss.xml"),
    ("Technology", "NPR", "https://feeds.npr.org/1019/rss.xml"),
    ("Technology", "Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
    ("Technology", "The Verge", "https://www.theverge.com/rss/index.xml"),
    ("Technology", "The Guardian", "https://www.theguardian.com/technology/rss"),
    # Science
    ("Science", "BBC News", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"),
    ("Science", "NPR", "https://feeds.npr.org/1007/rss.xml"),
    ("Science", "NASA", "https://www.nasa.gov/feed/"),
    ("Science", "The Guardian", "https://www.theguardian.com/science/rss"),
    # Health
    ("Health", "BBC News", "https://feeds.bbci.co.uk/news/health/rss.xml"),
    ("Health", "NPR", "https://feeds.npr.org/1128/rss.xml"),
    ("Health", "The Guardian", "https://www.theguardian.com/society/health/rss"),
    # Climate
    ("Climate", "The Guardian", "https://www.theguardian.com/environment/climate-crisis/rss"),
    ("Climate", "Grist", "https://grist.org/feed/"),
    # Sports
    ("Sports", "BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"),
    ("Sports", "ESPN", "https://www.espn.com/espn/rss/news"),
    ("Sports", "The Guardian", "https://www.theguardian.com/sport/rss"),
    # Education
    ("Education", "BBC News", "https://feeds.bbci.co.uk/news/education/rss.xml"),
    ("Education", "NPR", "https://feeds.npr.org/1013/rss.xml"),
    ("Education", "The Guardian", "https://www.theguardian.com/education/rss"),
    # Arts
    ("Arts", "BBC News", "https://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml"),
    ("Arts", "NPR", "https://feeds.npr.org/1008/rss.xml"),
    ("Arts", "The Guardian", "https://www.theguardian.com/culture/rss"),
    # Opinion
    ("Opinion", "The Guardian", "https://www.theguardian.com/commentisfree/rss"),
    # Travel
    ("Travel", "The Guardian", "https://www.theguardian.com/travel/rss"),
]

GUARDIAN_URL = "https://content.guardianapis.com/search"
# (category, extra query params). Section/tag ids are Guardian's own.
GUARDIAN_SEARCHES: list[tuple[str, dict[str, str]]] = [
    ("World", {"section": "world"}),
    ("U.S.", {"section": "us-news"}),
    ("Politics", {"tag": "us-news/us-politics"}),
    ("Business", {"section": "business"}),
    ("Technology", {"section": "technology"}),
    ("Science", {"section": "science"}),
    ("Health", {"tag": "society/health"}),
    ("Climate", {"tag": "environment/climate-crisis"}),
    ("Sports", {"section": "sport"}),
    ("Education", {"section": "education"}),
    ("Arts", {"section": "culture"}),
    ("Opinion", {"section": "commentisfree"}),
    ("Travel", {"section": "travel"}),
]

NYT_URL = "https://api.nytimes.com/svc/topstories/v2/{section}.json"
# category -> NYT Top Stories section
NYT_SECTIONS: list[tuple[str, str]] = [
    ("World", "world"),
    ("U.S.", "us"),
    ("Politics", "politics"),
    ("Business", "business"),
    ("Technology", "technology"),
    ("Science", "science"),
    ("Health", "health"),
    ("Sports", "sports"),
    ("Arts", "arts"),
    ("Opinion", "opinion"),
    ("Travel", "travel"),
]


# ── Settings (read at call time so tests can override them) ──────────────────


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def guardian_key() -> str:
    return os.environ.get("GUARDIAN_API_KEY", "").strip()


def nyt_key() -> str:
    return os.environ.get("NYT_API_KEY", "").strip()


# ── Data model ───────────────────────────────────────────────────────────────


@dataclass
class NewsItem:
    category: str
    title: str
    url: str
    source: str
    summary: str
    published: datetime
    body: str = ""
    author: str = ""
    image_url: str = ""
    image_alt: str = ""
    guid: str = ""
    method: str = "rss"
    provider: str = ""
    video_url: str = ""
    video_thumbnail_url: str = ""
    video_mime_type: str = ""


@dataclass(frozen=True)
class RSSValidators:
    etag: str | None = None
    last_modified: str | None = None
    last_success_at: datetime | None = None


@dataclass(frozen=True)
class RSSFetchState:
    feed_url: str
    etag: str | None
    last_modified: str | None
    last_attempted_at: datetime
    last_success_at: datetime | None
    last_status_code: int | None


@dataclass
class RSSJobResult:
    items: list[NewsItem]
    errors: list[str]
    state: RSSFetchState
    exception: Exception | None = None
    stats: "RSSParseStats | None" = None


@dataclass
class RSSParseStats:
    entries_seen: int = 0
    entries_accepted: int = 0
    rejected: dict[str, int] = field(default_factory=dict)

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1


# ── Text and URL helpers ─────────────────────────────────────────────────────

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v\u00a0]+")
_BREAK_RE = re.compile(r"(?i)<br\s*/?>|</p>|</div>|</li>")
_TRAILING_JUNK_RE = re.compile(
    r"\s*(?:continue reading\.{0,3}|read more(?: »)?|\[(?:…|\.\.\.|&#8230;)\])\s*$", re.I
)
_JUNK_PARAGRAPH_RE = re.compile(
    r"^(?:continue reading\.{0,3}|read more.*|the post .* appeared first on .*|"
    r"advertisement|related:?.*|photo:.*|image:.*)$",
    re.I,
)
_TRACKING_PREFIXES = ("utm_", "at_", "ns_", "cmp", "ocid", "taid")
_TRACKING_KEYS = {"partner", "emc", "smid", "ftag", "ref", "campaign_id", "referringsource", "fbclid", "gclid"}
_RSS_TRACKING_KEYS = {"mc_cid", "mc_eid", "vero_id", "s_cid", "oly_anon_id", "oly_enc_id", "spm"}
_SCRIPT_STYLE_RE = re.compile(r"<(?P<tag>script|style)\b[^>]*>.*?</(?P=tag)\s*>", re.I | re.S)


def clean_text(raw: str | None) -> str:
    """HTML -> plain text, one paragraph per line."""
    if not raw:
        return ""
    text = _BREAK_RE.sub("\n", raw)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = []
    for line in text.split("\n"):
        line = _WS_RE.sub(" ", line).strip()
        line = _TRAILING_JUNK_RE.sub("", line).strip()
        if line and not _JUNK_PARAGRAPH_RE.match(line):
            lines.append(line)
    return "\n".join(lines)


def _one_line(raw: str | None) -> str:
    return " ".join(clean_text(raw).split())


def _rss_clean_text(raw: str | None) -> str:
    """Clean RSS HTML without changing shared API-adapter behavior."""
    if not raw:
        return ""
    return clean_text(_SCRIPT_STYLE_RE.sub("", raw))


def _rss_one_line(raw: str | None) -> str:
    return " ".join(_rss_clean_text(raw).split())


def _truncate(text: str, limit: int) -> str:
    """Cut at a sentence end when one is reasonably close, else at a word."""
    if len(text) <= limit:
        return text
    window = text[:limit]
    sentence_end = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
    if sentence_end >= limit * 0.55:
        return window[: sentence_end + 1]
    cut = window.rsplit(" ", 1)[0] if " " in window else window
    return cut.rstrip(" ,;:-–—") + "…"


def make_summary(text: str) -> str:
    first = text.split("\n", 1)[0] if text else ""
    return _truncate(first, SUMMARY_MAX_CHARS)


def make_body(full_text: str, summary: str) -> str:
    """A short excerpt (never the full story): paragraphs after the summary."""
    paragraphs = [p for p in full_text.split("\n") if p]
    if paragraphs and len(paragraphs[0]) <= SUMMARY_MAX_CHARS and paragraphs[0] == summary:
        paragraphs = paragraphs[1:]
    elif paragraphs and summary.endswith("…"):
        pass  # summary was cut from the first paragraph: keep it for the excerpt
    out: list[str] = []
    used = 0
    for p in paragraphs:
        room = EXCERPT_MAX_CHARS - used
        if room <= 80 and out:
            break
        if len(p) > room:
            out.append(_truncate(p, max(room, 120)))
            break
        out.append(p)
        used += len(p)
    return "\n\n".join(out)


def normalize_url(url: str | None) -> str:
    """Canonical https URL without tracking parameters (used for de-duplication)."""
    if not url:
        return ""
    parts = urlparse(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING_PREFIXES) and k.lower() not in _TRACKING_KEYS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunparse(("https", parts.netloc.lower(), path, "", urlencode(query), ""))


def normalize_rss_url(url: str | None) -> str:
    """Normalize RSS links while leaving Guardian/NYT URL behavior unchanged."""
    normalized = normalize_url(url)
    if not normalized:
        return ""
    parts = urlparse(normalized)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _RSS_TRACKING_KEYS
    ]
    return urlunparse((parts.scheme, parts.netloc, parts.path, "", urlencode(query), ""))


def slugify(title: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return out[:80].strip("-") or "story"


def make_slug(title: str, url: str) -> str:
    return f"{slugify(title)}-{hashlib.sha1(url.encode()).hexdigest()[:8]}"


_BBC_IMG_RE = re.compile(r"(ichef\.bbci\.co\.uk/(?:ace/)?(?:ws/)?standard/)\d+(/)")


def clean_image_url(url: str | None) -> str:
    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    if not url.startswith("https://") or len(url) > 1000:
        return ""
    # BBC feeds ship 240px thumbnails; their image host serves 800px too.
    return _BBC_IMG_RE.sub(r"\g<1>800\g<2>", url)


def _to_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _safe_err(exc: Exception) -> str:
    """Error text that can never contain a URL (API keys travel in query strings)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    return type(exc).__name__ + (f": {exc}" if isinstance(exc, ValueError) else "")


# ── Fetching ─────────────────────────────────────────────────────────────────


def _get(client: httpx.Client, url: str, params: dict | None = None) -> httpx.Response:
    resp = client.get(url, params=params)
    resp.raise_for_status()
    if len(resp.content) > MAX_RESPONSE_BYTES:
        raise ValueError("response too large")
    return resp


def _retry_after_delay(response: httpx.Response, maximum: float) -> float | None:
    raw = response.headers.get("Retry-After", "").strip()
    if not raw:
        return None
    try:
        return min(maximum, max(0.0, float(raw)))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(raw)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            return min(maximum, max(0.0, (retry_at - datetime.now(UTC)).total_seconds()))
        except (TypeError, ValueError, OverflowError):
            return None


def _rss_backoff_delay(response: httpx.Response | None, retry_number: int) -> float:
    maximum = _env_float("RSS_BACKOFF_MAX_SECONDS", 30.0)
    if response is not None and response.status_code in (429, 503):
        retry_after = _retry_after_delay(response, maximum)
        if retry_after is not None:
            return retry_after

    base = _env_float("RSS_BACKOFF_BASE_SECONDS", 0.5)
    exponential = min(maximum, base * (2 ** max(0, retry_number - 1)))
    jitter = random.uniform(0.0, exponential * 0.25)
    return min(maximum, exponential + jitter)


def _rss_get(
    client: httpx.Client,
    url: str,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Fetch one RSS response with bounded, RSS-only retries.

    RSS_MAX_RETRIES is the number of retries after the initial request.
    Guardian and NYT continue using _get() and are intentionally unaffected.
    """
    retries = _env_int("RSS_MAX_RETRIES", 2, minimum=0)
    attempts = retries + 1
    timeout = _env_float("RSS_HTTP_TIMEOUT_SECONDS", HTTP_TIMEOUT)
    retryable_statuses = {408, 429} | set(range(500, 600))

    for attempt in range(attempts):
        try:
            response = client.get(url, timeout=timeout, headers=headers)
            if response.status_code == 304:
                return response
            if response.status_code in retryable_statuses:
                if attempt == retries:
                    response.raise_for_status()
                time.sleep(_rss_backoff_delay(response, attempt + 1))
                continue
            response.raise_for_status()
            if len(response.content) > MAX_RESPONSE_BYTES:
                raise ValueError("response too large")
            return response
        except httpx.RequestError:
            if attempt == retries:
                raise
            time.sleep(_rss_backoff_delay(None, attempt + 1))

    raise RuntimeError("RSS request retry loop ended unexpectedly")


def _date_from_entry(entry, field_name: str) -> tuple[datetime | None, str | None]:
    parsed = entry.get(f"{field_name}_parsed")
    raw = entry.get(field_name)
    if parsed is None and not raw:
        return None, "missing_date"
    if parsed is None:
        return None, "invalid_date"
    try:
        when = datetime(*parsed[:6], tzinfo=UTC)
    except (TypeError, ValueError, OverflowError):
        return None, "invalid_date"
    return when, None


def _rss_entry_time(entry, now: datetime) -> tuple[datetime | None, str | None]:
    """Prefer published, then updated; reject invalid or implausibly future dates."""
    reasons: list[str] = []
    had_date = False
    for field_name in ("published", "updated"):
        parsed, reason = _date_from_entry(entry, field_name)
        if reason == "missing_date":
            continue
        had_date = True
        if parsed is None:
            reasons.append(reason or "invalid_date")
            continue
        if parsed > now + timedelta(hours=24):
            reasons.append("future_date")
            continue
        return min(parsed, now), None
    if not had_date:
        return None, "missing_date"
    return None, reasons[-1] if reasons else "invalid_date"


def _entry_time(entry, now: datetime) -> datetime | None:
    """Compatibility wrapper for RSS date extraction."""
    return _rss_entry_time(entry, now)[0]


def _pick_image(entry) -> str:
    candidates: list[tuple[int, str]] = []
    for m in entry.get("media_content") or []:
        url = m.get("url")
        kind = (m.get("medium") or "").lower()
        mime = (m.get("type") or "").lower()
        if url and (kind == "image" or mime.startswith("image/") or re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", url, re.I)):
            candidates.append((_to_int(m.get("width")), url))
    for m in entry.get("media_thumbnail") or []:
        if m.get("url"):
            candidates.append((_to_int(m.get("width")), m["url"]))
    for enc in entry.get("enclosures") or []:
        enc_url = enc.get("href") or enc.get("url") or ""
        if (
            (enc.get("type") or "").lower().startswith("image/")
            or re.search(r"\.(?:jpe?g|png|webp|gif)(?:\?|$)", enc_url, re.I)
        ):
            candidates.append((0, enc_url))
    blob = (entry.get("summary") or "") + " ".join(c.get("value", "") for c in entry.get("content") or [])
    for tag in re.findall(r"<img\b[^>]*>", blob, re.I):
        attrs = {
            key.lower(): value
            for key, value in re.findall(r"([\w:-]+)\s*=\s*[\"']([^\"']+)[\"']", tag, re.I)
        }
        for attr in ("data-src", "data-lazy-src", "data-original", "src"):
            if attrs.get(attr):
                candidates.append((0, attrs[attr]))
                break
        srcset = attrs.get("srcset") or attrs.get("data-srcset")
        if srcset:
            for candidate in srcset.split(","):
                pieces = candidate.strip().split()
                if pieces:
                    width = _to_int(re.sub(r"\D", "", pieces[1])) if len(pieces) > 1 else 0
                    candidates.append((width, pieces[0]))
    for _, url in sorted(candidates, key=lambda c: c[0], reverse=True):
        cleaned = clean_image_url(url)
        if cleaned:
            return cleaned
    return ""


def _entry_author(entry) -> str:
    names: list[str] = []
    for author in entry.get("authors") or []:
        if isinstance(author, dict):
            names.append(author.get("name", ""))
        else:
            names.append(str(author))
    names.extend(
        value for value in (
            entry.get("author"),
            entry.get("dc_creator"),
            entry.get("creator"),
            (entry.get("author_detail") or {}).get("name") if isinstance(entry.get("author_detail"), dict) else "",
        ) if value
    )
    name = _rss_one_line(", ".join(dict.fromkeys(str(value) for value in names)))
    paren = re.search(r"\(([^)]+)\)", name)  # "mail@x.com (Jane Doe)"
    if "@" in name and paren:
        name = paren.group(1)
    name = re.sub(r"^by\s+", "", name, flags=re.I)
    return "" if "@" in name else name[:120]


def _entry_guid(entry) -> str:
    return str(entry.get("guid") or entry.get("id") or "").strip()


def _entry_url(entry) -> str:
    links = entry.get("links") or []
    for relation in ("alternate", "canonical"):
        for link in links:
            if (link.get("rel") or "alternate").lower() != relation:
                continue
            normalized = normalize_rss_url(link.get("href") or link.get("url"))
            if normalized:
                return normalized
    direct = normalize_rss_url(entry.get("link"))
    if direct:
        return direct
    detail = entry.get("guid_detail") or {}
    explicit_permalink = entry.get("guidislink") is True or str(detail.get("isPermaLink", "")).lower() == "true"
    if explicit_permalink:
        return normalize_rss_url(entry.get("guid") or entry.get("id"))
    return ""


def entry_to_item(
    entry,
    category: str,
    source: str,
    now: datetime,
    stats: RSSParseStats | None = None,
) -> NewsItem | None:
    title = _rss_one_line(entry.get("title"))
    if not title:
        if stats:
            stats.reject("missing_title")
        return None
    url = _entry_url(entry)
    if not title or not url:
        if stats:
            stats.reject("missing_url")
        return None
    published, date_reason = _rss_entry_time(entry, now)
    if published is None:
        if stats:
            stats.reject(date_reason or "invalid_date")
        return None
    if published < now - timedelta(days=_env_int("NEWS_MAX_AGE_DAYS", 14)):
        if stats:
            stats.reject("old_article")
        return None

    description_candidates = (
        entry.get("summary"),
        entry.get("description"),
        entry.get("media_description"),
    )
    desc_text = next(
        (cleaned for value in description_candidates if (cleaned := _rss_clean_text(value))),
        "",
    )
    content_text = max(
        (_rss_clean_text(c.get("value", "")) for c in entry.get("content") or []),
        key=len,
        default="",
    )
    lead = desc_text or content_text
    summary = make_summary(lead)
    longer = content_text if len(content_text) > len(desc_text) else desc_text
    video = article_media.extract_rss_media(entry)
    return NewsItem(
        category=category,
        title=title[:300],
        url=url,
        source=source,
        summary=summary,
        body=make_body(longer, summary),
        author=_entry_author(entry),
        image_url=_pick_image(entry),
        published=published,
        guid=_entry_guid(entry),
        **video,
    )


def fetch_rss(
    client: httpx.Client,
    category: str,
    source: str,
    url: str,
    now: datetime,
    validators: RSSValidators | None = None,
    include_state: bool = False,
    include_stats: bool = False,
):
    request_headers = {}
    if validators and validators.etag:
        request_headers["If-None-Match"] = validators.etag
    if validators and validators.last_modified:
        request_headers["If-Modified-Since"] = validators.last_modified

    resp = _rss_get(client, url, headers=request_headers or None)
    attempted_at = datetime.now(UTC)
    if resp.status_code == 304:
        # A 304 has no representation headers in many implementations; retain
        # the validators that produced the conditional request.
        etag = validators.etag if validators else None
        last_modified = validators.last_modified if validators else None
        last_success_at = attempted_at
    else:
        # A fresh 200 is the current representation. Clear validators that the
        # publisher no longer returns instead of sending stale values later.
        etag = resp.headers.get("ETag")
        last_modified = resp.headers.get("Last-Modified")
        last_success_at = validators.last_success_at if validators else None
    state = RSSFetchState(
        feed_url=url,
        etag=etag,
        last_modified=last_modified,
        last_attempted_at=attempted_at,
        last_success_at=last_success_at,
        last_status_code=resp.status_code,
    )
    if resp.status_code == 304:
        result = ([], [], state, RSSParseStats())
        if include_state and include_stats:
            return result
        return result[:3] if include_state else result[:2]

    stats = RSSParseStats()
    try:
        parsed = feedparser.parse(resp.content)
        if not parsed.entries:
            stats.reject("empty_feed")
            raise ValueError("feed has no entries")
    except Exception as exc:
        # Keep fetch status observable without treating an unparsable 200 as a
        # successful refresh. The worker still isolates this feed's failure.
        exc._rss_state = replace(
            state,
            last_success_at=validators.last_success_at if validators else None,
        )
        exc._rss_stats = stats
        raise
    stats.entries_seen = min(len(parsed.entries), MAX_PER_FEED * 3)
    items = []
    for entry in parsed.entries[: MAX_PER_FEED * 3]:
        item = entry_to_item(entry, category, source, now, stats=stats)
        if item:
            items.append(item)
            stats.entries_accepted += 1
    items.sort(key=lambda i: i.published, reverse=True)
    state = replace(state, last_success_at=attempted_at)
    result = (items[:MAX_PER_FEED], [], state, stats)
    if include_state and include_stats:
        return result
    return result[:3] if include_state else result[:2]


def _parse_iso(value: str | None, now: datetime) -> datetime:
    if not value:
        return now
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return now
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return min(when.astimezone(UTC), now)


def fetch_guardian(client: httpx.Client, key: str, now: datetime):
    items: list[NewsItem] = []
    errors: list[str] = []
    cutoff = now - timedelta(days=_env_int("NEWS_MAX_AGE_DAYS", 14))
    for n, (category, extra) in enumerate(GUARDIAN_SEARCHES):
        if n:
            time.sleep(_env_float("GUARDIAN_CALL_SPACING", 1.0))
        params = {
            "api-key": key,
            "page-size": MAX_PER_FEED,
            "order-by": "newest",
            "show-fields": "trailText,byline,thumbnail",
            **extra,
        }
        try:
            results = _get(client, GUARDIAN_URL, params).json()["response"]["results"]
        except Exception as exc:  # one bad section must not sink the rest
            errors.append(f"{category}: {_safe_err(exc)}")
            continue
        for r in results:
            fields = r.get("fields") or {}
            title = _one_line(r.get("webTitle"))
            url = normalize_url(r.get("webUrl"))
            published = _parse_iso(r.get("webPublicationDate"), now)
            if not title or not url or published < cutoff:
                continue
            summary = make_summary(clean_text(fields.get("trailText")))
            items.append(
                NewsItem(
                    method="api", provider="Guardian API",
                    category=category, title=title[:300], url=url, source="The Guardian",
                    summary=summary, published=published,
                    author=_one_line(fields.get("byline"))[:120],
                    image_url=clean_image_url(fields.get("thumbnail")),
                )
            )
    return items, errors


def fetch_nyt(client: httpx.Client, key: str, now: datetime):
    items: list[NewsItem] = []
    errors: list[str] = []
    cutoff = now - timedelta(days=_env_int("NEWS_MAX_AGE_DAYS", 14))
    for n, (category, section) in enumerate(NYT_SECTIONS):
        if n:
            time.sleep(_env_float("NYT_CALL_SPACING", 12.5))  # free tier: 5 calls/minute
        try:
            results = _get(client, NYT_URL.format(section=section), {"api-key": key}).json().get("results") or []
        except httpx.HTTPStatusError as exc:
            errors.append(f"{category}: {_safe_err(exc)}")
            if exc.response.status_code == 429:
                break  # rate limited: stop, try again next run
            continue
        except Exception as exc:
            errors.append(f"{category}: {_safe_err(exc)}")
            continue
        for r in results[:MAX_PER_FEED]:
            title = _one_line(r.get("title"))
            url = normalize_url(r.get("url"))
            published = _parse_iso(r.get("published_date"), now)
            if not title or not url or published < cutoff:
                continue
            media = [m for m in r.get("multimedia") or [] if (m.get("type") or "image") == "image" and m.get("url")]
            best = max(media, key=lambda m: _to_int(m.get("width")), default=None)
            author = re.sub(r"^by\s+", "", _one_line(r.get("byline")), flags=re.I)
            items.append(
                NewsItem(
                    method="api", provider="NYT API",
                    category=category, title=title[:300], url=url, source="The New York Times",
                    summary=make_summary(clean_text(r.get("abstract"))), published=published,
                    author=author[:120],
                    image_url=clean_image_url(best["url"]) if best else "",
                    image_alt=_one_line(best.get("caption"))[:300] if best else "",
                )
            )
    return items, errors


def _load_rss_validators(db) -> dict[str, RSSValidators]:
    """Read validator snapshots before RSS workers are started."""
    urls = [url for _, _, url in RSS_FEEDS]
    if not urls:
        return {}
    rows = db.query(models.RSSFeed).filter(models.RSSFeed.feed_url.in_(urls)).all()
    return {
        row.feed_url: RSSValidators(
            etag=row.etag,
            last_modified=row.last_modified,
            last_success_at=row.last_success_at,
        )
        for row in rows
    }


def _persist_rss_state(db, state: RSSFetchState) -> None:
    """Persist one worker result from the main ingestion thread."""
    try:
        # The savepoint makes a unique-key race recoverable without poisoning
        # the surrounding ingestion transaction.
        with db.begin_nested():
            row = (
                db.query(models.RSSFeed)
                .filter(models.RSSFeed.feed_url == state.feed_url)
                .first()
            )
            if row is None:
                row = models.RSSFeed(feed_url=state.feed_url)
                db.add(row)
                db.flush()
    except IntegrityError:
        row = (
            db.query(models.RSSFeed)
            .filter(models.RSSFeed.feed_url == state.feed_url)
            .first()
        )
        if row is None:
            raise
    row.etag = state.etag
    row.last_modified = state.last_modified
    row.last_attempted_at = state.last_attempted_at
    row.last_success_at = state.last_success_at
    row.last_status_code = state.last_status_code


def _fetch_rss_job(
    client: httpx.Client,
    category: str,
    source: str,
    url: str,
    now: datetime,
    validators: RSSValidators,
) -> RSSJobResult:
    """Run one RSS job and convert failures into an isolated worker result."""
    try:
        items, errors, state, stats = fetch_rss(
            client,
            category,
            source,
            url,
            now,
            validators=validators,
            include_state=True,
            include_stats=True,
        )
        return RSSJobResult(items=items, errors=errors, state=state, stats=stats)
    except Exception as exc:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        state = getattr(exc, "_rss_state", None)
        if state is None:
            state = RSSFetchState(
                feed_url=url,
                etag=validators.etag,
                last_modified=validators.last_modified,
                last_attempted_at=datetime.now(UTC),
                last_success_at=validators.last_success_at,
                last_status_code=status_code,
            )
        return RSSJobResult(
            items=[],
            errors=[],
            state=state,
            exception=exc,
            stats=getattr(exc, "_rss_stats", None),
        )


def _merge(a: NewsItem, b: NewsItem) -> NewsItem:
    """Same story from two sources: keep the first, fill its gaps from the second."""
    a.image_url = a.image_url or b.image_url
    a.image_alt = a.image_alt or b.image_alt
    if not a.video_url and b.video_url:  # video fields travel together
        a.video_url, a.video_thumbnail_url, a.video_mime_type = b.video_url, b.video_thumbnail_url, b.video_mime_type
    elif a.video_url and not a.video_thumbnail_url and b.video_url == a.video_url:
        a.video_thumbnail_url = b.video_thumbnail_url
    a.author = a.author or b.author
    if len(b.summary) > len(a.summary):
        a.summary = b.summary
    a.body = a.body or b.body
    return a


def collect_items(now: datetime | None = None, db=None) -> tuple[list[NewsItem], dict]:
    """Fetch every configured source concurrently. Failures are isolated per source."""
    now = now or datetime.now(UTC)
    report: dict[str, dict] = {}
    gathered: list[NewsItem] = []
    owns_db = db is None
    db = db or SessionLocal()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, application/json;q=0.9, */*;q=0.5"}

    try:
        validators = _load_rss_validators(db)
        with httpx.Client(headers=headers, timeout=HTTP_TIMEOUT, follow_redirects=True) as client:
            with ThreadPoolExecutor(max_workers=10, thread_name_prefix="news") as pool:
                futures = {}
                for position, (category, source, url) in enumerate(RSS_FEEDS):
                    snapshot = validators.get(url, RSSValidators())
                    futures[pool.submit(_fetch_rss_job, client, category, source, url, now, snapshot)] = (
                        position,
                        f"rss · {source} · {category}",
                    )
                if guardian_key():
                    futures[pool.submit(fetch_guardian, client, guardian_key(), now)] = (
                        len(RSS_FEEDS),
                        "api · The Guardian",
                    )
                if nyt_key():
                    futures[pool.submit(fetch_nyt, client, nyt_key(), now)] = (
                        len(RSS_FEEDS) + 1,
                        "api · The New York Times",
                    )
                completed = {}
                for fut in as_completed(futures):
                    position, label = futures[fut]
                    try:
                        completed[position] = (label, fut.result(), None)
                    except Exception as exc:
                        completed[position] = (label, None, exc)
                for position in sorted(completed):
                    label, result, fetch_exception = completed[position]
                    if fetch_exception is not None:
                        report[label] = {"ok": False, "items": 0, "error": _safe_err(fetch_exception)}
                        log.warning("news source failed: %s (%s)", label, _safe_err(fetch_exception))
                        continue
                    if isinstance(result, RSSJobResult):
                        _persist_rss_state(db, result.state)
                        if result.exception is not None:
                            error = _safe_err(result.exception)
                            report[label] = {
                                "ok": False,
                                "items": 0,
                                "eligible_items": 0,
                                "successful": False,
                                "not_modified": False,
                                "status_code": result.state.last_status_code,
                                "error": error,
                            }
                            if result.stats:
                                report[label]["parsed_entries"] = result.stats.entries_seen
                                report[label]["accepted_entries"] = result.stats.entries_accepted
                                report[label]["rejected"] = result.stats.rejected
                            log.warning("news source failed: %s (%s)", label, error)
                            continue
                        items, errors = result.items, result.errors
                        not_modified = result.state.last_status_code == 304
                        eligible_items = len(items)
                        successful = not_modified or (
                            result.state.last_status_code == 200 and eligible_items > 0
                        )
                    else:
                        try:
                            items, errors = result
                        except Exception as exc:
                            report[label] = {"ok": False, "items": 0, "error": _safe_err(exc)}
                            log.warning("news source failed: %s (%s)", label, _safe_err(exc))
                            continue
                        not_modified = False
                        eligible_items = len(items)
                        successful = False
                    gathered.extend(items)
                    report[label] = {
                        "ok": not errors or bool(items),
                        "items": len(items),
                        "eligible_items": eligible_items,
                        "successful": successful,
                        "not_modified": not_modified,
                    }
                    if isinstance(result, RSSJobResult):
                        report[label]["status_code"] = result.state.last_status_code
                        if result.stats:
                            report[label]["parsed_entries"] = result.stats.entries_seen
                            report[label]["accepted_entries"] = result.stats.entries_accepted
                            report[label]["rejected"] = result.stats.rejected
                    if errors:
                        report[label]["errors"] = errors
        if owns_db:
            db.commit()
    except Exception:
        if owns_db:
            db.rollback()
        raise
    finally:
        if owns_db:
            db.close()

    merged: dict[tuple[str, str], NewsItem] = {}
    for item in gathered:  # RSS first, then APIs: APIs fill gaps, RSS wins ties
        existing = merged.get(("url", item.url))
        guid_key = normalize_rss_url(item.guid) if item.guid else ""
        if not existing and guid_key:
            existing = merged.get(("guid", guid_key))
        if existing:
            merged[("url", item.url)] = _merge(existing, item)
            if guid_key:
                merged[("guid", guid_key)] = existing
        else:
            merged[("url", item.url)] = item
            if guid_key:
                merged[("guid", guid_key)] = item
    unique_items: list[NewsItem] = []
    seen_ids: set[int] = set()
    for item in merged.values():
        marker = id(item)
        if marker not in seen_ids:
            seen_ids.add(marker)
            unique_items.append(item)
    return unique_items, report


# ── Storage ──────────────────────────────────────────────────────────────────


def store_items(db, items: list[NewsItem]) -> int:
    """Insert items not stored yet (matched on canonical URL). Returns the count added."""
    ext = models.Article
    seen_urls = {u for (u,) in db.query(ext.source_url).filter(ext.is_external.is_(True)).all()}
    seen_slugs = {s for (s,) in db.query(ext.slug).all()}
    added = 0
    for item in sorted(items, key=lambda i: i.published):  # oldest first -> newest gets the highest id
        if item.category not in CATEGORIES or item.url in seen_urls:
            continue
        slug = make_slug(item.title, item.url)
        if slug in seen_slugs:
            continue
        words = len(f"{item.summary} {item.body}".split())
        db.add(
            ext(
                slug=slug,
                title=item.title,
                summary=item.summary,
                body=item.body,
                category=item.category,
                author=item.author or item.source,
                # Unusable values (blank, whitespace, non-http) are stored as "", valid ones untouched.
                image_url=item.image_url.strip() if article_media.is_usable_image(item.image_url) else "",
                image_alt=item.image_alt or item.title,
                image_credit=f"Image: {item.source}" if article_media.is_usable_image(item.image_url) else "",
                video_url=item.video_url or None,
                video_thumbnail_url=item.video_thumbnail_url or None,
                video_mime_type=item.video_mime_type or None,
                read_minutes=max(1, round(words / 200)),
                is_featured=False,
                is_demo=False,
                is_external=True,
                status="published",
                source_name=item.source,
                source_url=item.url,
                fetched_at=datetime.now(UTC),
                ingest_method=item.method,
                ingest_provider=item.provider or f"{item.source} {item.category} feed",
                published_at=item.published,
            )
        )
        seen_urls.add(item.url)
        seen_slugs.add(slug)
        added += 1
    db.flush()
    return added


def refresh_featured(db) -> None:
    """Feature the newest illustrated story of each section (feed articles only)."""
    ext = models.Article
    base = db.query(ext).filter(ext.is_external.is_(True))
    base.filter(ext.is_featured.is_(True)).update({"is_featured": False}, synchronize_session=False)
    for category in CATEGORIES:
        top = (
            base.filter(ext.status == "published", ext.category == category, ext.image_url != "")
            .order_by(desc(ext.published_at), desc(ext.id))
            .first()
        )
        if top:
            top.is_featured = True
    db.flush()


def prune(db) -> int:
    """Keep only the newest NEWS_KEEP_PER_CATEGORY feed articles per section."""
    ext = models.Article
    keep = _env_int("NEWS_KEEP_PER_CATEGORY", 60, minimum=10)
    removed = 0
    for category in CATEGORIES:
        stale = (
            db.query(ext.id)
            .filter(ext.is_external.is_(True), ext.category == category)
            .order_by(desc(ext.published_at), desc(ext.id))
            .offset(keep)
            .all()
        )
        ids = [i for (i,) in stale]
        if ids:
            removed += db.query(ext).filter(ext.id.in_(ids)).delete(synchronize_session=False)
    return removed


MIN_REAL_ARTICLES_BEFORE_DEMO_REMOVAL = 10


def remove_demo(db) -> int:
    """Delete the fictional demo articles once enough real ones exist."""
    if not _env_flag("NEWS_REMOVE_DEMO", True):
        return 0
    ext = models.Article
    real = db.query(ext).filter(ext.is_external.is_(True), ext.status == "published").count()
    if real < MIN_REAL_ARTICLES_BEFORE_DEMO_REMOVAL:
        return 0  # feeds unreachable: don't leave the site empty
    return db.query(ext).filter(ext.is_demo.is_(True)).delete(synchronize_session=False)


# ── Orchestration, status, scheduling ────────────────────────────────────────

_run_lock = threading.Lock()
_status_lock = threading.Lock()
_STATUS: dict = {"running": False, "last_started": None, "last_finished": None, "last_summary": None, "sources": {}}


def _set_status(**changes) -> None:
    with _status_lock:
        _STATUS.update(changes)


def get_status() -> dict:
    with _status_lock:
        snapshot = dict(_STATUS)
    snapshot["configured"] = {"guardian_api": bool(guardian_key()), "nyt_api": bool(nyt_key()), "rss_feeds": len(RSS_FEEDS)}
    snapshot["auto_refresh"] = _env_flag("NEWS_AUTO_REFRESH", True)
    snapshot["interval_minutes"] = _env_int("NEWS_REFRESH_MINUTES", 60, minimum=10)
    return snapshot


# report label -> (name on the News providers page, NewsItem.provider)
KEYED_SOURCES = {
    "api · The Guardian": ("The Guardian", "Guardian API"),
    "api · The New York Times": ("New York Times", "NYT API"),
}


def _record_keyed_sources(db, report: dict, items: list[NewsItem], now: datetime) -> None:
    """Persist Guardian/NYT results so the admin page can show them. Call before store_items."""
    for label, (name, provider) in KEYED_SOURCES.items():
        result = report.get(label)
        if result is None:
            continue
        state = db.get(models.NewsProviderState, name)
        if state is None:
            state = models.NewsProviderState(provider=name, runs=0, consecutive_failures=0)
            db.add(state)
        urls = [i.url for i in items if i.provider == provider]
        stored = db.query(models.Article.source_url).filter(models.Article.source_url.in_(urls)).count() if urls else 0
        errors = result.get("errors") or ([result["error"]] if result.get("error") else [])
        state.runs = (state.runs or 0) + 1
        state.last_attempt_at = now
        state.last_error = "; ".join(errors)[:200]
        if result.get("ok"):
            state.last_success_at = now
            state.last_added = max(0, len(urls) - stored)
            state.consecutive_failures = 0
        else:
            state.consecutive_failures = (state.consecutive_failures or 0) + 1
        state.next_eligible_fetch_at = now + timedelta(
            minutes=_env_int("NEWS_REFRESH_MINUTES", 60, minimum=10)
        )


def run_ingest(session_factory=SessionLocal, collect=collect_items) -> dict:
    """One full refresh: fetch -> store -> feature -> prune -> drop demo content."""
    if not _run_lock.acquire(blocking=False):
        return {"skipped": "a refresh is already running"}
    started = datetime.now(UTC)
    _set_status(running=True, last_started=started.isoformat())
    t0 = time.monotonic()
    active_at_start = active_request_count()
    emit_refresh_event(
        phase="started",
        active_requests=active_at_start,
        overlap=active_at_start > 0,
    )
    db = session_factory()
    try:
        if collect is collect_items:
            items, report = collect(db=db)
        else:
            items, report = collect()
        rss_reports = [
            result for label, result in report.items() if label.startswith("rss · ")
        ]
        rss_refresh_complete = bool(rss_reports) and all(
            result.get("successful", False) for result in rss_reports
        )
        rss_has_eligible_200 = any(
            result.get("status_code") == 200 and result.get("eligible_items", 0) > 0
            for result in rss_reports
        )
        maintenance_allowed = (
            not rss_reports or (rss_refresh_complete and rss_has_eligible_200)
        )

        persistence_started = time.monotonic()
        _record_keyed_sources(db, report, items, started)
        added = store_items(db, items) if items else 0
        if maintenance_allowed:
            refresh_featured(db)
            pruned = prune(db)
            demo_removed = remove_demo(db)
        else:
            pruned = demo_removed = 0
        db.commit()
        persistence_duration_ms = (time.monotonic() - persistence_started) * 1000
        active_at_finish = active_request_count()
        refresh_overlapped_requests = active_at_start > 0 or active_at_finish > 0
        summary = {
            "fetched": len(items),
            "added": added,
            "pruned": pruned,
            "demo_removed": demo_removed,
            "sources_ok": sum(1 for r in report.values() if r["ok"]),
            "sources_failed": sum(1 for r in report.values() if not r["ok"]),
            "seconds": round(time.monotonic() - t0, 1),
            "persistence_ms": round(persistence_duration_ms, 2),
            "active_requests_at_start": active_at_start,
            "active_requests_at_finish": active_at_finish,
            "overlapped_requests": refresh_overlapped_requests,
        }
        _set_status(last_summary=summary, sources=report)
        log.info("news refresh: %s", summary)
        emit_refresh_event(
            phase="completed",
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
            persistence_ms=round(persistence_duration_ms, 2),
            feeds_ok=summary["sources_ok"],
            feeds_failed=summary["sources_failed"],
            active_requests_at_start=active_at_start,
            active_requests_at_finish=active_at_finish,
            overlapped_requests=refresh_overlapped_requests,
        )
        return summary
    except Exception:
        db.rollback()
        log.exception("news refresh failed")
        emit_refresh_event(
            phase="failed",
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
            active_requests_at_start=active_at_start,
            overlapped_requests=active_at_start > 0,
        )
        _set_status(last_summary={"error": "refresh failed; see server log"})
        raise
    finally:
        db.close()
        _set_status(running=False, last_finished=datetime.now(UTC).isoformat())
        _run_lock.release()


def trigger_refresh_async() -> bool:
    """Start a refresh in the background. False if one is already running."""
    if _run_lock.locked():
        return False

    def _job():
        try:
            run_ingest()
        except Exception:
            pass  # already logged

    threading.Thread(target=_job, name="news-refresh-now", daemon=True).start()
    return True


def _loop() -> None:
    time.sleep(2)  # let the app finish starting
    while True:
        try:
            run_ingest()
        except Exception:
            pass  # already logged; try again next interval
        try:
            import news_providers

            news_providers.run_providers()
        except Exception as exc:
            log.warning("news providers failed: %s", type(exc).__name__)
        time.sleep(_env_int("NEWS_REFRESH_MINUTES", 60, minimum=10) * 60)


_loop_started = False


def start_background_refresh() -> bool:
    """Start the refresher thread once per process. No-op when NEWS_AUTO_REFRESH=0."""
    global _loop_started
    if _loop_started or not _env_flag("NEWS_AUTO_REFRESH", True):
        return False
    _loop_started = True
    threading.Thread(target=_loop, name="news-refresher", daemon=True).start()
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import json

    from database import engine
    from migrations import ensure_schema

    models.Base.metadata.create_all(bind=engine)
    ensure_schema(engine)
    result = run_ingest()
    print(json.dumps({"summary": result, "sources": get_status()["sources"]}, indent=2, default=str))
    sys.exit(0)
