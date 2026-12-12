"""Contextual rotation through the real delivery handlers, the demo-delivery gate and CTA/destination validation."""
import os
import random
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "ad-rotation-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models  # noqa: E402
import routes_v4  # noqa: E402
import schemas  # noqa: E402
from database import Base  # noqa: E402
from schemas import AdBatchPlacement, AdBatchRequest  # noqa: E402

NOW = datetime.now(UTC)


class RotationDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/ads.db")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        with self.Session() as db:
            live = models.Campaign(name="Live", status="active")
            paused = models.Campaign(name="Paused", status="paused")
            demo = models.Campaign(name="[DEMO] Sample", status="active")
            db.add_all([live, paused, demo])
            db.flush()
            self.ids = {"tech": [], "food": [], "bad": [], "demo": []}
            for i in range(60):
                for cat in ("tech", "food"):
                    ad = models.Ad(title=f"{cat} ad {i}", content="c", category=cat, variant="A", placement="any", status="active", campaign_id=live.id)
                    db.add(ad); db.flush(); self.ids[cat].append(ad.id)
            for name, kw in {
                "inactive": dict(status="paused"),
                "expired": dict(end_date=NOW - timedelta(days=1)),
                "unscheduled": dict(start_date=NOW + timedelta(days=2)),
                "paused-campaign": dict(campaign_id=paused.id),
            }.items():
                kw = {"status": "active", "campaign_id": live.id, **kw}
                ad = models.Ad(title=name, content="c", category="tech", variant="A", placement="any", **kw)
                db.add(ad); db.flush(); self.ids["bad"].append(ad.id)
            for i in range(5):
                ad = models.Ad(title=f"demo {i}", content="c", category="tech", variant="A", placement="any", status="active", campaign_id=demo.id)
                db.add(ad); db.flush(); self.ids["demo"].append(ad.id)
            db.add(models.Article(slug="tech-story", title="Chip makers expand", summary="Semiconductor plants", body="b", category="Technology",
                                  author="a", status="published", published_at=NOW))
            db.commit()
        patcher = patch.dict(os.environ, {"MABLYTIC_ENV": "production", "MABLYTIC_SERVE_DEMO_ADS": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.engine.dispose()

    def serve(self, placements, seed, **kw):
        random.seed(seed)
        with self.Session() as db:
            result = routes_v4.public_ads_batch(AdBatchRequest(placements=placements, **kw), db)["placements"]
            return {p: [a.id for a in ads] for p, ads in result.items()}

    def test_delivery_varies_and_is_not_id_order(self):
        seen, orders = set(), set()
        for seed in range(25):
            ids = self.serve({"feed": AdBatchPlacement(count=3)}, seed)["feed"]
            seen |= set(ids)
            orders.add(tuple(ids))
            self.assertNotEqual(ids, sorted(self.ids["tech"] + self.ids["food"])[:3])  # not insertion/ID order
        self.assertGreater(len(seen), 30)
        self.assertGreater(len(orders), 15)

    def test_article_context_keeps_strongly_relevant_ads(self):
        for seed in range(15):
            ids = self.serve({"feed": AdBatchPlacement(count=3)}, seed, article_slug="tech-story")["feed"]
            self.assertTrue(set(ids) <= set(self.ids["tech"]), ids)

    def test_section_context_without_article(self):
        for seed in range(10):
            ids = self.serve({"banner": AdBatchPlacement(count=1)}, seed, context_category="Technology")["banner"]
            self.assertTrue(set(ids) <= set(self.ids["tech"]))

    def test_ineligible_and_demo_ads_never_served_in_production(self):
        blocked = set(self.ids["bad"]) | set(self.ids["demo"])
        for seed in range(40):
            ids = self.serve({"feed": AdBatchPlacement(count=6), "sidebar": AdBatchPlacement(count=3)}, seed)
            self.assertFalse(blocked & {i for v in ids.values() for i in v})

    def test_demo_ads_delivered_when_explicitly_enabled(self):
        with patch.dict(os.environ, {"MABLYTIC_SERVE_DEMO_ADS": "1"}):
            with self.Session() as db:
                self.assertTrue(set(self.ids["demo"]) <= {a.id for a in routes_v4.deliverable_ads(db)})
        with patch.dict(os.environ, {"MABLYTIC_SERVE_DEMO_ADS": "0", "MABLYTIC_ENV": "development"}):
            with self.Session() as db:
                self.assertFalse(set(self.ids["demo"]) & {a.id for a in routes_v4.deliverable_ads(db)})

    def test_nearby_slots_do_not_repeat_creatives(self):
        for seed in range(25):
            ids = self.serve({"banner": AdBatchPlacement(count=2), "sidebar": AdBatchPlacement(count=2), "feed": AdBatchPlacement(count=3)}, seed)
            flat = [i for v in ids.values() for i in v]
            self.assertEqual(len(flat), len(set(flat)))

    def test_recent_exposure_reduces_repeats(self):
        exposed = (self.ids["tech"] + self.ids["food"])[:70]
        with self.Session() as db:
            for n, ad_id in enumerate(exposed):
                db.add(models.AdImpression(impression_id=f"imp-{n}", decision_id=f"dec-{n}", ad_id=ad_id, anonymous_session_id="sess-1",
                                           placement="feed", timestamp=NOW - timedelta(hours=1)))
            db.commit()
            pool = routes_v4.deliverable_ads(db)
            for seed in range(15):
                random.seed(seed)
                window = routes_v4._rotated(db, pool, 3, session_id="sess-1")
                self.assertTrue(all(a.id not in exposed for a in window))
            self.assertEqual(routes_v4._recent_exposure(db, None, "other-session"), {})

    def test_exposure_older_than_a_day_is_ignored(self):
        with self.Session() as db:
            db.add(models.AdImpression(impression_id="old", decision_id="old", ad_id=self.ids["tech"][0], anonymous_session_id="s", placement="feed",
                                       timestamp=NOW - timedelta(days=3)))
            db.commit()
            self.assertEqual(routes_v4._recent_exposure(db, None, "s"), {})


class AdFieldValidationTests(unittest.TestCase):
    def check(self, data, existing=None):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with sessionmaker(bind=engine)() as db:
            routes_v4._validate_ad_fields(data, db, existing=existing)
        return data

    def test_destination_must_be_http_or_https(self):
        with pytest.raises(HTTPException):
            self.check({"destination_url": "javascript:alert(1)"})
        with pytest.raises(HTTPException):
            self.check({"destination_url": "ftp://example.com/x"})
        self.assertEqual(self.check({"destination_url": "https://example.com/landing"})["destination_url"], "https://example.com/landing")

    def test_media_urls_cannot_be_destinations(self):
        for bad in ("https://cdn.example.com/ad.mp4", "https://cdn.example.com/ad.gif", "https://cdn.example.com/ad.png"):
            with pytest.raises(HTTPException):
                self.check({"destination_url": bad})
        with pytest.raises(HTTPException):
            self.check({"destination_url": "https://cdn.example.com/watch", "image_url": "https://cdn.example.com/watch"})
        existing = models.Ad(media_url="https://cdn.example.com/stream.webm", image_url="")
        with pytest.raises(HTTPException):
            self.check({"destination_url": "https://cdn.example.com/stream.webm"}, existing)

    def test_cta_limit_is_60(self):
        base = dict(title="t", content="c", category="tech", variant="A")
        self.assertEqual(schemas.AdCreate(**base, call_to_action="x" * 60).call_to_action, "x" * 60)
        with pytest.raises(ValidationError):
            schemas.AdCreate(**base, call_to_action="x" * 61)


if __name__ == "__main__":
    unittest.main()
