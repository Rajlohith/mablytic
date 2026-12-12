"""Regression tests for multi-placement advertisement delivery."""

import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "isolated-batch-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models
from ad_serving import ThompsonSamplingBandit
from database import Base
from routes_v4 import public_ads_batch, serve_ads_batch_multi
from schemas import AdBatchPlacement, AdBatchRequest


class AdBatchTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/ads.db")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        now = datetime.now(UTC)
        with self.Session() as db:
            active = models.Campaign(name="Batch active", status="active")
            paused = models.Campaign(name="Batch paused", status="paused")
            user = models.User(
                username="batch-reader",
                password_hash="test-only",
                preferences="tech",
            )
            db.add_all([active, paused, user])
            db.flush()
            self.user_id = user.id
            self.ads = {}
            for name, placement, category, campaign in (
                ("any-1", "any", "tech", active),
                ("any-2", "any", "food", active),
                ("any-3", "any", "tech", active),
                ("banner-only", "banner", "food", active),
                ("sidebar-only", "sidebar", "food", active),
                ("feed-only", "feed", "food", active),
                ("paused-campaign", "any", "tech", paused),
            ):
                ad = models.Ad(
                    title=name,
                    content="content",
                    category=category,
                    variant="A",
                    placement=placement,
                    status="active",
                    campaign_id=campaign.id,
                )
                db.add(ad)
                db.flush()
                self.ads[name] = ad.id
            scheduled = models.Ad(
                title="scheduled",
                content="content",
                category="tech",
                variant="A",
                placement="any",
                status="active",
                start_date=now + timedelta(days=1),
                campaign_id=active.id,
            )
            db.add(scheduled)
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def _request(self, **placements):
        return AdBatchRequest(
            placements={
                name: AdBatchPlacement(count=count, exclude_ids=excluded)
                for name, (count, excluded) in placements.items()
            }
        )

    def _counted(self, callback):
        count = 0

        def before(*_args):
            nonlocal count
            count += 1

        event.listen(self.engine, "before_cursor_execute", before)
        try:
            return callback(), count
        finally:
            event.remove(self.engine, "before_cursor_execute", before)

    def test_anonymous_batch_loads_pool_and_stats_once(self):
        request = self._request(
            banner=(3, []), sidebar=(2, []), feed=(2, []),
        )
        with self.Session() as db:
            response, queries = self._counted(lambda: public_ads_batch(request, db))

        self.assertEqual(queries, 2)  # deliverable pool + union interaction stats
        self.assertEqual(set(response["placements"]), {"banner", "sidebar", "feed"})
        self.assertEqual(len(response["placements"]["banner"]), 3)
        self.assertEqual(len(response["placements"]["sidebar"]), 2)
        self.assertEqual(len(response["placements"]["feed"]), 2)
        for placement, ads in response["placements"].items():
            self.assertEqual(len({ad.id for ad in ads}), len(ads))
            self.assertNotIn(self.ads["paused-campaign"], {ad.id for ad in ads})

        self.assertTrue(all(ad.placement in ("any", "banner") for ad in response["placements"]["banner"]))
        self.assertTrue(all(ad.placement in ("any", "sidebar") for ad in response["placements"]["sidebar"]))
        self.assertTrue(all(ad.placement in ("any", "feed") for ad in response["placements"]["feed"]))

    def test_personalized_batch_preserves_preference_first_and_exclusions(self):
        request = self._request(feed=(2, [self.ads["any-1"]]), banner=(1, []))
        with self.Session() as db:
            current_user = models.User(id=self.user_id, is_admin=False)
            response, queries = self._counted(
                lambda: serve_ads_batch_multi(self.user_id, request, db, current_user)
            )

        self.assertEqual(queries, 3)  # user lookup + pool + union interaction stats
        feed = response["placements"]["feed"]
        self.assertEqual(len(feed), 2)
        self.assertNotIn(self.ads["any-1"], {ad.id for ad in feed})
        self.assertEqual(feed[0].category, "tech")
        self.assertEqual(response["placements"]["banner"][0].category, "tech")

    def test_cross_placement_repeats_only_when_inventory_is_exhausted(self):
        # Plenty of inventory: nearby slots never repeat a creative.
        request = self._request(banner=(1, []), sidebar=(1, []))
        with self.Session() as db:
            response = public_ads_batch(request, db)
        self.assertNotEqual(
            response["placements"]["banner"][0].id,
            response["placements"]["sidebar"][0].id,
        )

        # A single deliverable ad: both slots still fill, so it repeats.
        with self.Session() as db, patch.object(
            ThompsonSamplingBandit, "choose", autospec=True,
            side_effect=lambda _bandit, candidates: candidates[0],
        ):
            db.query(models.Ad).filter(models.Ad.id != self.ads["any-1"]).update(
                {models.Ad.status: "paused"}
            )
            db.commit()
            response = public_ads_batch(request, db)
        self.assertEqual(
            response["placements"]["banner"][0].id,
            response["placements"]["sidebar"][0].id,
        )

    def test_empty_placement_returns_empty_without_stats_query(self):
        request = self._request(banner=(2, []))
        with self.Session() as db:
            db.query(models.Ad).update({models.Ad.status: "paused"})
            db.commit()
            response, queries = self._counted(lambda: public_ads_batch(request, db))

        self.assertEqual(response, {"placements": {"banner": []}})
        self.assertEqual(queries, 1)


if __name__ == "__main__":
    unittest.main()
