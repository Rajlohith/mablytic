"""Controlled legacy-equivalence coverage for batch ad selection."""

import os
import random
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "isolated-equivalence-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models
from database import Base
from routes_v4 import serve_ads_batch, serve_ads_batch_multi
from schemas import AdBatchPlacement, AdBatchRequest


class AdBatchEquivalenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/ads.db")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        with self.Session() as db:
            campaign = models.Campaign(name="Equivalence campaign", status="active")
            paused_campaign = models.Campaign(name="Equivalence paused", status="paused")
            user = models.User(
                username="equivalence-reader",
                email="equivalence-reader@example.test",
                password_hash="test-only",
                preferences="tech",
            )
            db.add_all([campaign, paused_campaign, user])
            db.flush()
            self.user_id = user.id
            self.ad_ids = {}
            for name, category, placement, campaign_id in (
                ("tech-1", "tech", "any", campaign.id),
                ("food-1", "food", "any", campaign.id),
                ("food-2", "food", "any", campaign.id),
                ("feed-only", "food", "feed", campaign.id),
                ("paused-campaign", "tech", "any", paused_campaign.id),
            ):
                ad = models.Ad(
                    title=name,
                    content="content",
                    category=category,
                    variant="A",
                    placement=placement,
                    status="active",
                    campaign_id=campaign_id,
                )
                db.add(ad)
                db.flush()
                self.ad_ids[name] = ad.id
            scheduled = models.Ad(
                title="scheduled",
                content="content",
                category="tech",
                variant="A",
                placement="any",
                status="active",
                campaign_id=campaign.id,
                start_date=datetime.now(UTC) + timedelta(days=1),
            )
            db.add(scheduled)
            db.flush()
            self.ad_ids["scheduled"] = scheduled.id
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_batch_matches_legacy_selection_with_controlled_randomness(self):
        excluded = [self.ad_ids["food-1"]]
        request = AdBatchRequest(
            placements={
                "feed": AdBatchPlacement(count=3, exclude_ids=excluded),
            }
        )
        current_user = models.User(id=self.user_id, is_admin=False)

        with self.Session() as db:
            random.seed(1729)
            legacy = serve_ads_batch(
                self.user_id,
                3,
                "feed",
                ",".join(str(value) for value in excluded),
                db,
                current_user,
            )

        with self.Session() as db:
            random.seed(1729)
            batch = serve_ads_batch_multi(self.user_id, request, db, current_user)

        legacy_ids = [ad.id for ad in legacy]
        batch_ids = [ad.id for ad in batch["placements"]["feed"]]
        self.assertEqual(batch_ids, legacy_ids)
        self.assertEqual(len(batch_ids), len(set(batch_ids)))
        self.assertNotIn(self.ad_ids["food-1"], batch_ids)
        self.assertNotIn(self.ad_ids["paused-campaign"], batch_ids)
        self.assertNotIn(self.ad_ids["scheduled"], batch_ids)
        self.assertEqual(
            set(batch_ids),
            {self.ad_ids["tech-1"], self.ad_ids["food-2"], self.ad_ids["feed-only"]},
        )


if __name__ == "__main__":
    unittest.main()
