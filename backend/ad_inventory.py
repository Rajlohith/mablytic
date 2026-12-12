"""Expanded advertisement inventory: deterministic, idempotent, clearly labelled demonstration records.

Every record built here is synthetic: fictional advertisers, reserved-domain landing pages
(https://example.com/demo/...), and a campaign whose name starts with "[DEMO]". The delivery layer refuses
[DEMO] ads in production unless MABLYTIC_SERVE_DEMO_ADS is explicitly enabled (routes_v4.demo_delivery_allowed).

    python ad_inventory.py            # print the inventory report for the configured database
    python ad_inventory.py --seed     # idempotently add missing demo ads (needs MABLYTIC_SEED_DEMO=1)

The pure builder (build_inventory) needs no database; the seeder matches existing ads by title, so running it
twice adds nothing, and existing records are never changed (empty destination URLs on the original demo
creatives are filled, nothing else).
"""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from ad_catalog_1 import FITNESS, GAMING, TECH
from ad_catalog_2 import FOOD, HEALTH, TRAVEL
from ad_catalog_3 import BOOKS, EDUCATION, SPORTS
from demo_content import LEGACY_ADS, NEW_ADS, slugify

DEMO_PREFIX = "[DEMO]"
CATALOGS = {
    "tech": TECH, "gaming": GAMING, "fitness": FITNESS, "health": HEALTH, "food": FOOD,
    "travel": TRAVEL, "sports": SPORTS, "books": BOOKS, "education": EDUCATION,
}
CAMPAIGN_FOR_CATEGORY = {
    "tech": f"{DEMO_PREFIX} Devices and Software", "gaming": f"{DEMO_PREFIX} Devices and Software",
    "fitness": f"{DEMO_PREFIX} Health and Fitness", "health": f"{DEMO_PREFIX} Health and Fitness",
    "food": f"{DEMO_PREFIX} Food and Travel", "travel": f"{DEMO_PREFIX} Food and Travel",
    "sports": f"{DEMO_PREFIX} Sports and Reading", "books": f"{DEMO_PREFIX} Sports and Reading",
    "education": f"{DEMO_PREFIX} Learning and Careers",
}
PLACEMENT_CYCLE = ("any", "feed", "sidebar", "inline", "banner")
CTA_MAX = 60
DEMO_HOST = "https://example.com/demo"
DEMO_MEDIA_HOST = "https://demo-media.example.com/ads"


def _lifecycle_for_index(i: int) -> str:
    """Deterministic status mix so the admin filters (active / paused / scheduled / expired) have data."""
    if i % 11 == 7:
        return "paused"
    if i % 19 == 5:
        return "expired"
    if i % 17 == 13:
        return "scheduled"
    return "active"


def build_inventory(now: datetime | None = None) -> list[dict]:
    """The demonstration records as plain dicts (no database). Order and content are deterministic."""
    now = now or datetime.now(UTC)
    out: list[dict] = []
    n = 0
    for category, rows in CATALOGS.items():
        for i, row in enumerate(rows):
            advertiser, title, copy, cta = (part.strip() for part in row.split("|"))
            slug = slugify(title)
            life = _lifecycle_for_index(i)
            media_url, media_type = "", "image"
            if i % 9 == 4:
                media_url, media_type = f"{DEMO_MEDIA_HOST}/{slug}.mp4", "video"
            elif i % 13 == 6:
                media_url, media_type = f"{DEMO_MEDIA_HOST}/{slug}.gif", "gif"
            out.append(
                dict(
                    title=title, content=copy, category=category, variant="A" if n % 2 == 0 else "B",
                    call_to_action=cta, advertiser=advertiser,
                    destination_url=f"{DEMO_HOST}/{category}/{slug}",
                    image_url=f"/art/ads/{slug}.svg", media_url=media_url, media_type=media_type,
                    placement=PLACEMENT_CYCLE[(n + i) % len(PLACEMENT_CYCLE)],
                    status="paused" if life == "paused" else "active",
                    start_date=now + timedelta(days=14) if life == "scheduled" else (now - timedelta(days=60) if life == "expired" else None),
                    end_date=now - timedelta(days=7) if life == "expired" else None,
                    campaign=CAMPAIGN_FOR_CATEGORY[category],
                )
            )
            n += 1
    return out


def existing_titles() -> set[str]:
    """Titles of the original 32 demo creatives (never regenerated or altered)."""
    return {a["title"] for a in LEGACY_ADS} | {row[0] for row in NEW_ADS}


# ── database operations ───────────────────────────────────────────────────────────────────────────────────

def seed_inventory(db, now: datetime | None = None) -> dict:
    """Add any missing demo ads. Matched by title, so a second run adds nothing. Existing ads are untouched,
    except that the original demo creatives with an empty destination_url get a unique reserved-domain URL
    so their call-to-action button has somewhere to go."""
    import models

    now = now or datetime.now(UTC)
    titles = {t for (t,) in db.query(models.Ad.title).all()}
    campaigns = {c.name: c for c in db.query(models.Campaign).filter(models.Campaign.name.like(f"{DEMO_PREFIX}%")).all()}
    added = new_campaigns = 0
    for record in build_inventory(now):
        if record["title"] in titles:
            continue
        name = record.pop("campaign")
        if name not in campaigns:
            campaigns[name] = models.Campaign(name=name, status="active", budget=0.0)
            db.add(campaigns[name])
            db.flush()
            new_campaigns += 1
        db.add(models.Ad(campaign_id=campaigns[name].id, **record))
        titles.add(record["title"])
        added += 1
    filled = 0
    legacy = {a["title"]: a["category"] for a in LEGACY_ADS}
    for ad in db.query(models.Ad).filter(models.Ad.title.in_(list(legacy))).all():
        if not (ad.destination_url or "").strip():
            ad.destination_url = f"{DEMO_HOST}/{legacy[ad.title]}/{slugify(ad.title)}"
            filled += 1
    db.flush()
    return {"ads": added, "campaigns": new_campaigns, "legacy_destinations_filled": filled}


def lifecycle(ad, now: datetime | None = None) -> str:
    """active (live now) | paused | draft | scheduled | expired - for admin filters and reporting."""
    now = now or datetime.now(UTC)

    def utc(dt):
        return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=UTC))

    status = (ad.status or "active")
    if status != "active":
        return status
    start, end = utc(ad.start_date), utc(ad.end_date)
    if start and start > now:
        return "scheduled"
    if end and end < now:
        return "expired"
    return "active"


def is_valid_record(ad) -> bool:
    """Required fields present, CTA within its limit, and any destination is a usable http(s) URL."""
    if not all((getattr(ad, f, "") or "").strip() for f in ("title", "content", "category")):
        return False
    if ad.variant not in ("A", "B") or len(ad.call_to_action or "") > CTA_MAX:
        return False
    dest = (ad.destination_url or "").strip()
    if dest:
        parsed = urlparse(dest)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    return True


def inventory_report(db, now: datetime | None = None, deliverable=None) -> dict:
    """Counts for the admin overview and the completion report."""
    import models
    from sqlalchemy.orm import joinedload

    now = now or datetime.now(UTC)
    ads = db.query(models.Ad).options(joinedload(models.Ad.campaign)).all()
    by_status, by_category, by_placement = Counter(), Counter(), Counter()
    demo = valid = with_destination = eligible = 0
    for ad in ads:
        by_status[lifecycle(ad, now)] += 1
        by_category[ad.category] += 1
        by_placement[ad.placement or "any"] += 1
        demo += 1 if ad.is_demo else 0
        valid += 1 if is_valid_record(ad) else 0
        with_destination += 1 if (ad.destination_url or "").strip() else 0
        if deliverable is not None and deliverable(ad):
            eligible += 1
    return {
        "total": len(ads), "valid": valid, "with_destination": with_destination,
        "demo": demo, "production": len(ads) - demo,
        "eligible_now": eligible if deliverable is not None else None,
        "by_status": dict(by_status), "by_category": dict(sorted(by_category.items())),
        "by_placement": dict(by_placement),
    }


if __name__ == "__main__":  # pragma: no cover - operator utility
    import sys

    from database import SessionLocal
    from seed_data import demo_seeding_enabled

    with SessionLocal() as session:
        if "--seed" in sys.argv:
            if not demo_seeding_enabled():
                raise SystemExit("Set MABLYTIC_SEED_DEMO=1 to add demonstration advertisements.")
            print(seed_inventory(session))
            session.commit()
        print(inventory_report(session))
