"""Idempotent seeding, preservation of the original ads and the report, against a real SQLite schema."""
import os
import tempfile
import unittest
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "ad-inventory-db-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import ad_inventory as inv  # noqa: E402
import models  # noqa: E402
import routes_v4  # noqa: E402
from database import Base  # noqa: E402
from demo_content import LEGACY_ADS, NEW_ADS  # noqa: E402

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


class InventorySeedTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        with self.Session() as db:  # the original 32 demo creatives, as the existing seed creates them
            for a in LEGACY_ADS:
                db.add(models.Ad(image_url="", **a))
            for title, advertiser, cat, variant, placement, copy in NEW_ADS:
                db.add(models.Ad(title=title, content=copy, category=cat, variant=variant, advertiser=advertiser, placement=placement,
                                 destination_url="https://example.com/demo-advertiser"))
            db.commit()

    def snapshot(self, db):
        return {a.title: (a.content, a.category, a.destination_url, a.advertiser, a.call_to_action, a.status)
                for a in db.query(models.Ad).filter(models.Ad.title.in_(inv.existing_titles()))}

    def test_expansion_reaches_target_and_preserves_originals(self):
        with self.Session() as db:
            self.assertEqual(db.query(models.Ad).count(), 32)
            before = self.snapshot(db)
            result = inv.seed_inventory(db, NOW)
            db.commit()
            self.assertEqual(db.query(models.Ad).count(), 32 + result["ads"])
            self.assertGreaterEqual(db.query(models.Ad).count(), 320)
            after = self.snapshot(db)
            for title, old in before.items():  # only an empty destination may be filled
                new = after[title]
                self.assertEqual(old[:2] + old[3:], new[:2] + new[3:], title)
                self.assertTrue(new[2])
                if old[2]:
                    self.assertEqual(old[2], new[2])

    def test_rerun_creates_no_duplicates(self):
        with self.Session() as db:
            inv.seed_inventory(db, NOW); db.commit()
            total = db.query(models.Ad).count()
            titles = [t for (t,) in db.query(models.Ad.title).all()]
            again = inv.seed_inventory(db, NOW); db.commit()
            self.assertEqual(again, {"ads": 0, "campaigns": 0, "legacy_destinations_filled": 0})
            self.assertEqual(db.query(models.Ad).count(), total)
            self.assertEqual(len(titles), len(set(titles)))

    def test_new_records_are_valid_distinct_and_demo_labelled(self):
        with self.Session() as db:
            inv.seed_inventory(db, NOW); db.commit()
            new = [a for a in db.query(models.Ad).all() if a.title not in inv.existing_titles()]
            self.assertTrue(new and all(a.is_demo and inv.is_valid_record(a) and a.destination_url for a in new))
            self.assertEqual(len({a.content for a in new}), len(new))
            self.assertEqual(len({a.call_to_action for a in new}), len(new))

    def test_report_counts(self):
        with self.Session() as db:
            inv.seed_inventory(db, NOW); db.commit()
            report = inv.inventory_report(db, NOW, deliverable=lambda ad: routes_v4.is_ad_deliverable(ad, NOW))
            self.assertGreaterEqual(report["total"], 320)
            self.assertEqual(report["demo"] + report["production"], report["total"])
            self.assertEqual(set(report["by_status"]) - {"active", "paused", "scheduled", "expired"}, set())
            self.assertEqual(sum(report["by_category"].values()), report["total"])
            self.assertEqual(report["valid"], report["total"])


if __name__ == "__main__":
    unittest.main()
