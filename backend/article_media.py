"""Common article media normalization and classification (stdlib only).

One place decides what counts as a usable image or video for every ingestion path
(RSS and all six API providers) and for API responses. Nothing here fetches anything:
it only validates URLs that a feed or provider already supplied.

Presentation categories (``media_type``):
  video - a valid external video URL exists (the thumbnail/poster, or the article image, is its preview)
  image - a usable image and no video
  text  - neither
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

MAX_URL_LENGTH = 1000
# Declared dimensions at or below this are treated as tracking pixels / spacers, not thumbnails.
MIN_THUMBNAIL_EDGE = 50

VIDEO_EXTENSIONS = {".mp4": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".m4v": "video/mp4", ".mov": "video/quicktime"}
# Hosts for which the frontend has a safe embed; these are accepted as video URLs when a feed/provider
# explicitly labels them as video. The frontend repeats this allow-list (lib/media.ts).
EMBED_HOSTS = {
    "youtube.com": "youtube", "www.youtube.com": "youtube", "m.youtube.com": "youtube",
    "youtu.be": "youtube", "youtube-nocookie.com": "youtube", "www.youtube-nocookie.com": "youtube",
    "vimeo.com": "vimeo", "www.vimeo.com": "vimeo", "player.vimeo.com": "vimeo",
}
_PIXEL_RE = re.compile(
    r"(?:^|[/_\-.])(?:pixel|spacer|blank|beacon|tracking|tracker|1x1|clear)(?:[/_\-.]|$)|[?&](?:w|width|h|height)=1(?:&|$)",
    re.I,
)
_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|gif|avif|svg)(?:\?|$)", re.I)


def _blank(value) -> bool:
    return value is None or not isinstance(value, str) or not value.strip()


def clean_url(value, *, allow_relative: bool = False) -> str:
    """Return a normalised http(s) URL or "". Empty, whitespace-only, non-string, over-long and
    non-http(s) values are unavailable media. http:// is upgraded to https:// (as for article images)
    so the page never mixes content. A site-relative path is allowed only for stored article images."""
    if _blank(value):
        return ""
    url = value.strip()
    if len(url) > MAX_URL_LENGTH or re.search(r"\s", url):
        return ""
    if url.startswith("//"):
        url = "https:" + url
    if allow_relative and url.startswith("/") and not url.startswith("//"):
        return url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        return ""
    if parsed.scheme == "http":
        url = "https://" + url[len("http://"):]
    return url


def is_usable_image(value) -> bool:
    """A stored/supplied image URL that can be rendered (http(s), or a site-relative demo asset)."""
    return bool(clean_url(value, allow_relative=True))


def _dimension(value) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def is_thumbnail_candidate(url, width=None, height=None) -> bool:
    """Reject tracking pixels, spacers and tiny declared images; accept everything else that is a valid URL."""
    cleaned = clean_url(url)
    if not cleaned:
        return False
    w, h = _dimension(width), _dimension(height)
    if (0 < w <= MIN_THUMBNAIL_EDGE) or (0 < h <= MIN_THUMBNAIL_EDGE):
        return False
    return not _PIXEL_RE.search(cleaned)


def video_extension_mime(url: str) -> str:
    path = urlparse(url).path.lower()
    for ext, mime in VIDEO_EXTENSIONS.items():
        if path.endswith(ext):
            return mime
    return ""


def embed_provider(url) -> str:
    """'youtube' / 'vimeo' for a recognised platform URL, else ''. Used only for allow-listing."""
    cleaned = clean_url(url)
    if not cleaned:
        return ""
    host = (urlparse(cleaned).hostname or "").lower()
    return EMBED_HOSTS.get(host, "")


def clean_video_url(value) -> str:
    """Valid http(s) URL that is either a direct video file or a recognised embed platform URL.

    Used for API fields that a provider documents as 'video': a bare page URL on an unknown host is NOT
    accepted here, because an arbitrary link is not playable video content."""
    cleaned = clean_url(value)
    if not cleaned:
        return ""
    if video_extension_mime(cleaned) or embed_provider(cleaned):
        return cleaned
    return ""


def clean_declared_video_url(value, mime: str = "") -> str:
    """Like clean_video_url but also accepts any valid URL whose feed explicitly declared a video MIME
    type (e.g. an HLS manifest or extension-less CDN URL with type="video/mp4")."""
    cleaned = clean_url(value)
    if not cleaned:
        return ""
    if (mime or "").strip().lower().startswith("video/"):
        return cleaned
    return clean_video_url(cleaned)


def provider_video(value) -> dict:
    """Video fields for an API provider that documents a dedicated video-URL field (WorldNewsAPI `video`,
    NewsData.io `video_url`). Any valid http(s) URL is accepted because the provider labelled it as
    video; the frontend only embeds allow-listed hosts and otherwise shows a plain Watch Video link.
    Placeholder strings such as plan-restriction notices are not URLs and are dropped."""
    url = clean_url(value)
    return {"video_url": url, "video_thumbnail_url": "", "video_mime_type": video_extension_mime(url) if url else ""}


def normalize_media(image_url=None, video_url=None, video_thumbnail_url=None, video_mime_type=None) -> dict:
    """Normalise a raw media quadruple. Invalid parts become "" (never raise, never invent media)."""
    mime = (video_mime_type or "").strip().lower() if isinstance(video_mime_type, str) else ""
    video = clean_declared_video_url(video_url, mime)
    if video and not mime.startswith("video/"):
        mime = video_extension_mime(video)
    if not video:
        mime = ""
    thumb = clean_url(video_thumbnail_url) if video else ""
    if thumb and not is_thumbnail_candidate(thumb):
        thumb = ""
    return {
        "image_url": clean_url(image_url, allow_relative=True),
        "video_url": video,
        "video_thumbnail_url": thumb,
        "video_mime_type": mime,
    }


def classify(image_url=None, video_url=None) -> str:
    """'video' | 'image' | 'text' - the single presentation rule shared by every surface."""
    # Ingestion (normalize_media / extract_rss_media) is the gate for what may be stored as a video URL;
    # classification only requires the stored value to still be a usable http(s) URL.
    if clean_url(video_url):
        return "video"
    return "image" if is_usable_image(image_url) else "text"


def preview_url(image_url=None, video_url=None, video_thumbnail_url=None) -> str:
    """Poster to show for a video article: its thumbnail, else the article image, else ''."""
    thumb = clean_url(video_thumbnail_url)
    if thumb and is_thumbnail_candidate(thumb):
        return thumb
    return clean_url(image_url, allow_relative=True)


# ── RSS extraction ───────────────────────────────────────────────────────────────────────────────────

def _entry_get(m, key):
    return m.get(key) if isinstance(m, dict) else getattr(m, key, None)


def _is_video_item(url: str, medium: str, mime: str) -> bool:
    medium, mime = (medium or "").lower(), (mime or "").lower()
    if medium == "image" or mime.startswith("image/"):
        return False
    if medium == "video" or mime.startswith("video/"):
        return True
    return bool(video_extension_mime(url)) and not _IMAGE_EXT_RE.search(url)


def _html_video(blob: str):
    """Explicit <video>/<source> markup and JSON-LD VideoObject inside feed content. Plain links are ignored."""
    found = []
    for tag in re.findall(r"<video\b[^>]*>", blob, re.I):
        attrs = {k.lower(): v for k, v in re.findall(r"([\w:-]+)\s*=\s*[\"']([^\"']+)[\"']", tag)}
        found.append((attrs.get("src", ""), attrs.get("type", ""), attrs.get("poster", "")))
    for tag in re.findall(r"<source\b[^>]*>", blob, re.I):
        attrs = {k.lower(): v for k, v in re.findall(r"([\w:-]+)\s*=\s*[\"']([^\"']+)[\"']", tag)}
        if attrs.get("src"):
            found.append((attrs["src"], attrs.get("type", ""), ""))
    for raw in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", blob, re.I | re.S):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        for node in data if isinstance(data, list) else [data]:
            if isinstance(node, dict) and node.get("@type") == "VideoObject" and isinstance(node.get("contentUrl"), str):
                thumb = node.get("thumbnailUrl")
                thumb = thumb[0] if isinstance(thumb, list) and thumb else thumb
                found.append((node["contentUrl"], node.get("encodingFormat") or "", thumb if isinstance(thumb, str) else ""))
    return found


def extract_rss_media(entry) -> dict:
    """Video URL / thumbnail / MIME from a feedparser entry (media:content, enclosures, media:thumbnail,
    explicit poster attributes, <video> markup, JSON-LD VideoObject). Never scrapes pages or follows links.
    Returns {"video_url", "video_thumbnail_url", "video_mime_type"} with "" for anything absent/invalid."""
    video, mime, poster = "", "", ""

    def take(url, medium="", mimetype="", poster_url=""):
        nonlocal video, mime, poster
        if video or not _is_video_item(url or "", medium, mimetype):
            return
        declared_mime = (mimetype or "").strip().lower()
        declared = declared_mime if declared_mime.startswith("video/") else ("video/" if (medium or "").lower() == "video" else "")
        cleaned = clean_declared_video_url(url, declared)
        if cleaned:
            video = cleaned
            mime = declared_mime if declared_mime.startswith("video/") else video_extension_mime(cleaned)
            poster = poster_url or ""

    for m in entry.get("media_content") or []:
        take(_entry_get(m, "url"), _entry_get(m, "medium"), _entry_get(m, "type"), _entry_get(m, "poster") or "")
    for enc in entry.get("enclosures") or []:
        take(_entry_get(enc, "href") or _entry_get(enc, "url"), "", _entry_get(enc, "type"))
    for link in entry.get("links") or []:
        if (_entry_get(link, "rel") or "") == "enclosure":
            take(_entry_get(link, "href"), "", _entry_get(link, "type"))
    if not video:
        blob = (entry.get("summary") or "") + " ".join((c.get("value", "") if isinstance(c, dict) else "") for c in entry.get("content") or [])
        for src, typ, post in _html_video(blob):
            take(src, "", typ, post)
            if video:
                break
    if not video:
        return {"video_url": "", "video_thumbnail_url": "", "video_mime_type": ""}

    thumb = clean_url(poster) if poster and is_thumbnail_candidate(poster) else ""
    if not thumb:
        best, best_w = "", -1
        for t in entry.get("media_thumbnail") or []:
            url = _entry_get(t, "url")
            if is_thumbnail_candidate(url, _entry_get(t, "width"), _entry_get(t, "height")):
                width = _dimension(_entry_get(t, "width"))
                if width > best_w:
                    best, best_w = clean_url(url), width
        thumb = best
    return {"video_url": video, "video_thumbnail_url": thumb, "video_mime_type": mime}
