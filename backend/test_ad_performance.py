"""Offline regression tests for advertisement query efficiency and delivery rules."""

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
import os

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "isolated-performance-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models
from database import Base
from routes_v4 import public_ads, serve_ads_batch


class AdPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/ads.db")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        now = datetime.now(UTC)
        with self.Session() as db:
            campaign = models.Campaign(name="Performance campaign", status="active")
            user = models.User(
                username="reader",
                password_hash="test-only",
                preferences="tech",
            )
            db.add_all([campaign, user])
            db.flush()
            self.user_id = user.id
            for i in range(24):
                db.add(
                    models.Ad(
                        title=f"Ad {i}",
                        content="content",
                        category="tech" if i < 12 else "food",
                        variant="A",
                        placement="any",
                        status="active",
                        campaign_id=campaign.id,
                    )
                )
            db.add(
                models.Ad(
                    title="Paused",
                    content="content",
                    category="tech",
                    variant="A",
                    status="paused",
                )
            )
            db.add(
                models.Ad(
                    title="Scheduled",
                    content="content",
                    category="tech",
                    variant="A",
                    status="active",
                    start_date=now + timedelta(days=1),
                )
            )
            db.commit()

            ads = db.query(models.Ad).filter(models.Ad.title.like("Ad %")).all()
            db.add_all(
                [
                    models.Interaction(
                        user_id=self.user_id,
                        ad_id=ad.id,
                        interaction_type="view",
                    )
                    for ad in ads
                ]
                + [
                    models.Interaction(
                        user_id=self.user_id,
                        ad_id=ads[0].id,
                        interaction_type="click",
                    )
                ]
            )
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def _counted(self, callback):
        count = 0

        def before(*_args):
            nonlocal count
            count += 1

        event.listen(self.engine, "before_cursor_execute", before)
        try:
            result = callback()
        finally:
            event.remove(self.engine, "before_cursor_execute", before)
        return result, count

    def test_all_placements_use_bounded_query_count(self):
        for placement, count in (("banner", 4), ("sidebar", 4), ("feed", 9)):
            with self.Session() as db:
                ads, queries = self._counted(
                    lambda: public_ads(count, placement, "", db)
                )
            self.assertEqual(len(ads), count)
            self.assertLessEqual(queries, 3, placement)
            self.assertTrue(all(ad.status == "active" for ad in ads))

    def test_personalized_delivery_reuses_batched_stats(self):
        with self.Session() as db:
            user = db.get(models.User, self.user_id)
            ads, queries = self._counted(
                lambda: serve_ads_batch(
                    self.user_id,
                    6,
                    "feed",
                    "",
                    db,
                    user,
                )
            )
        self.assertEqual(len(ads), 6)
        self.assertLessEqual(queries, 4)
        self.assertTrue(all(ad.category == "tech" for ad in ads))


if __name__ == "__main__":
    unittest.main()
