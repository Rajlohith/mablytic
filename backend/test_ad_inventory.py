"""Inventory builder: pure data checks (no database). The database-backed checks are in test_ad_inventory_db.py."""
import unittest
from collections import Counter
from datetime import UTC, datetime
from urllib.parse import urlparse

import ad_inventory as inv
from demo_content import LEGACY_ADS, NEW_ADS

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
ORIGINAL_COUNT = len(LEGACY_ADS) + len(NEW_ADS)  # 32 creatives defined in the project's seed data


class InventoryDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = inv.build_inventory(NOW)

    def test_baseline_is_32_and_target_is_320_or_more(self):
        self.assertEqual(ORIGINAL_COUNT, 32)
        self.assertGreaterEqual(ORIGINAL_COUNT + len(self.records), 320)
        self.assertGreaterEqual(ORIGINAL_COUNT + len(self.records), 10 * ORIGINAL_COUNT)

    def test_creative_fields_are_distinct(self):
        for field in ("title", "content", "call_to_action", "destination_url", "image_url"):
            values = [r[field] for r in self.records]
            self.assertEqual(len(values), len(set(values)), f"duplicate {field}")
        media = [r["media_url"] for r in self.records if r["media_url"]]
        self.assertEqual(len(media), len(set(media)))

    def test_no_collision_with_original_ads(self):
        self.assertFalse(inv.existing_titles() & {r["title"] for r in self.records})

    def test_cta_limit_and_valid_destinations(self):
        for r in self.records:
            self.assertTrue(0 < len(r["call_to_action"]) <= 60, r["title"])
            parsed = urlparse(r["destination_url"])
            self.assertIn(parsed.scheme, ("http", "https"))
            self.assertTrue(parsed.netloc)
            self.assertFalse(r["destination_url"].lower().endswith((".mp4", ".webm", ".gif", ".svg", ".jpg", ".png")))
            self.assertNotIn(r["destination_url"], (r["media_url"], r["image_url"]))
            self.assertIn(r["variant"], ("A", "B"))

    def test_only_existing_taxonomy_and_balanced_categories(self):
        counts = Counter(r["category"] for r in self.records)
        self.assertEqual(set(counts), {"tech", "gaming", "fitness", "health", "food", "travel", "sports", "books", "education"})
        self.assertGreaterEqual(min(counts.values()), 30)

    def test_every_placement_has_a_large_pool_in_every_category(self):
        for category in {r["category"] for r in self.records}:
            for placement in ("feed", "sidebar", "inline", "banner"):
                n = sum(1 for r in self.records if r["category"] == category and r["placement"] in ("any", placement))
                self.assertGreaterEqual(n, 10, (category, placement))

    def test_media_formats_and_demo_labelling(self):
        self.assertEqual({r["media_type"] for r in self.records}, {"image", "video", "gif"})
        for r in self.records:
            if r["media_url"]:
                self.assertTrue(r["media_url"].endswith((".mp4", ".webm", ".gif")))
            self.assertTrue(r["campaign"].startswith("[DEMO]"))

    def test_status_mix_supports_admin_filters(self):
        kinds = Counter(
            "paused" if r["status"] == "paused" else "expired" if r["end_date"] else "scheduled" if r["start_date"] else "active"
            for r in self.records
        )
        self.assertEqual(set(kinds), {"active", "paused", "scheduled", "expired"})
        self.assertGreater(kinds["active"], 200)

    def test_builder_is_deterministic(self):
        self.assertEqual(inv.build_inventory(NOW), inv.build_inventory(NOW))


if __name__ == "__main__":
    unittest.main()
