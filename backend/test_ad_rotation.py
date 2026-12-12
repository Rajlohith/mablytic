"""Rotation helper: pure functions, injectable random source, no database."""
import random
import unittest
from types import SimpleNamespace

import ad_rotation as ar

SECTIONS = ar.sections_by_ad_category({"tech": ["Technology", "Science"], "food": ["Health", "Business"], "travel": ["Travel", "World"]})


def ads(n, category, start=1):
    return [SimpleNamespace(id=start + i, category=category, title=f"{category} offer {i} number{i}") for i in range(n)]


class RotationTests(unittest.TestCase):
    def test_small_pool_is_returned_untouched_and_rng_unused(self):
        class Exploding:
            def random(self):
                raise AssertionError("rng must not be consulted for a small pool")
        pool = ads(5, "tech")
        self.assertEqual(ar.narrow_pool(pool, 3, rng=Exploding()), pool)

    def test_exposure_not_loaded_for_small_pool(self):
        def boom():
            raise AssertionError("exposure query must be lazy")
        self.assertEqual(len(ar.narrow_pool(ads(4, "tech"), 2, exposure=boom)), 4)

    def test_window_not_in_id_order_and_varies_by_seed(self):
        pool = ads(60, "tech")
        a = [x.id for x in ar.narrow_pool(pool, 3, rng=random.Random(1))]
        b = [x.id for x in ar.narrow_pool(pool, 3, rng=random.Random(2))]
        self.assertNotEqual(a, sorted(a))
        self.assertNotEqual(a, b)
        self.assertEqual(len(a), ar.window_size(3))

    def test_deterministic_for_a_fixed_seed(self):
        pool = ads(60, "tech")
        self.assertEqual([x.id for x in ar.narrow_pool(pool, 3, rng=random.Random(7))],
                         [x.id for x in ar.narrow_pool(pool, 3, rng=random.Random(7))])

    def test_repeated_requests_reach_much_of_the_inventory(self):
        pool = ads(80, "tech")
        reached = set()
        for seed in range(30):
            reached |= {x.id for x in ar.narrow_pool(pool, 3, rng=random.Random(seed))}
        self.assertGreater(len(reached), 60)

    def test_relevant_ads_never_share_window_with_irrelevant_when_enough(self):
        pool = ads(30, "tech") + ads(30, "food", start=100)
        ctx = ar.RotationContext(section="Technology", ad_sections=SECTIONS)
        for seed in range(20):
            window = ar.narrow_pool(pool, 3, ctx, rng=random.Random(seed))
            self.assertTrue(all(x.category == "tech" for x in window))

    def test_irrelevant_only_tops_up_when_too_few_relevant(self):
        pool = ads(2, "tech") + ads(40, "food", start=100)
        ctx = ar.RotationContext(section="Technology", ad_sections=SECTIONS)
        window = ar.narrow_pool(pool, 3, ctx, rng=random.Random(3))
        self.assertEqual(sum(1 for x in window if x.category == "tech"), 2)
        self.assertEqual(len(window), 3)

    def test_recently_seen_ads_are_deprioritised_when_alternatives_exist(self):
        pool = ads(40, "tech")
        seen = {x.id: 5 for x in pool[:20]}
        window = ar.narrow_pool(pool, 3, exposure=seen, rng=random.Random(4))
        self.assertTrue(all(x.id not in seen for x in window[:20]))

    def test_ads_used_in_nearby_slots_sort_last(self):
        pool = ads(40, "tech")
        avoid = {x.id for x in pool[:25]}
        window = ar.narrow_pool(pool, 3, avoid=avoid, rng=random.Random(5))
        self.assertTrue(all(x.id not in avoid for x in window))

    def test_topic_overlap_counts_as_strong_relevance(self):
        pool = [SimpleNamespace(id=1, category="books", title="Quantum computing handbook")] + ads(40, "food", start=100)
        ctx = ar.RotationContext(topic_text="Quantum computing breakthrough announced")
        window = ar.narrow_pool(pool, 1, ctx, rng=random.Random(6))
        self.assertEqual(window[0].id, 1)

    def test_preferences_form_second_tier(self):
        pool = ads(30, "travel") + ads(30, "food", start=100)
        ctx = ar.RotationContext(preferences=frozenset({"travel"}))
        window = ar.narrow_pool(pool, 3, ctx, rng=random.Random(8))
        self.assertTrue(all(x.category == "travel" for x in window))


if __name__ == "__main__":
    unittest.main()
