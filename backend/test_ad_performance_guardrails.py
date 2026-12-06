"""Regression tests for attributed ad-performance guardrails."""

import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import models
from database import Base
from migrations import ensure_schema
from performance_guardrails import (
    STATUS_ADEQUATE,
    STATUS_EXCLUDED,
    STATUS_INSUFFICIENT,
    STATUS_RECOVERED,
    evaluate_ads,
    get_policy,
    override_ad,
    set_policy,
)
from routes_v4 import admin_ad_performance, deliverable_ads


class AdPerformanceGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            f"sqlite:///{tempfile.mkdtemp()}/guardrails.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        with self.Session() as db:
            self.ad = models.Ad(
                title="Primary",
                content="x",
                category="tech",
                variant="A",
                placement="banner",
                status="active",
            )
            self.alternative = models.Ad(
                title="Alternative",
                content="x",
                category="tech",
                variant="B",
                placement="banner",
                status="active",
            )
            self.sidebar = models.Ad(
                title="Sidebar",
                content="x",
                category="tech",
                variant="A",
                placement="sidebar",
                status="active",
            )
            db.add_all([self.ad, self.alternative, self.sidebar])
            db.commit()
            self.ad_id = self.ad.id
            self.alt_id = self.alternative.id
            self.sidebar_id = self.sidebar.id

    def tearDown(self):
        self.engine.dispose()

    def _event_data(self, db, ad_id, *, clicks=0, impressions=10, offset=0):
        user = db.query(models.User).first()
        if user is None:
            user = models.User(
                username="guardrail-user",
                email="guardrail@example.com",
                password_hash="x",
                preferences="tech",
            )
            db.add(user)
            db.flush()
        for index in range(impressions):
            decision = models.RecommendationDecision(
                decision_id=f"decision-{ad_id}-{offset + index}",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=ad_id,
                placement="banner",
                position=0,
                timestamp=datetime.now(UTC) - timedelta(minutes=offset + index),
            )
            db.add(decision)
            db.flush()
            impression = models.AdImpression(
                impression_id=f"impression-{ad_id}-{offset + index}",
                decision_id=decision.decision_id,
                ad_id=ad_id,
                user_id=user.id,
                placement="banner",
                timestamp=decision.timestamp,
            )
            db.add(impression)
            db.flush()
            db.add(
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad_id,
                    interaction_type="view",
                    impression_id=impression.impression_id,
                    placement="banner",
                    attribution_source="impression",
                    timestamp=decision.timestamp,
                )
            )
            if index < clicks:
                db.add(
                    models.Interaction(
                        user_id=user.id,
                        ad_id=ad_id,
                        interaction_type="click",
                        impression_id=impression.impression_id,
                        placement="banner",
                        attribution_source="impression",
                        timestamp=decision.timestamp,
                    )
                )
        db.commit()

    def _policy(self, **changes):
        values = {
            "min_impressions": 10,
            "ctr_threshold": 0.5,
            "confidence_level": 0.95,
            "evaluation_window_days": 30,
            "exclusion_evaluations": 2,
            "recovery_evaluations": 1,
            "exclusion_cooldown_hours": 0,
        }
        values.update(changes)
        return values

    def test_insufficient_exposure_is_not_excluded(self):
        with self.Session() as db:
            set_policy(db, self._policy(min_impressions=20))
            self._event_data(db, self.ad_id, impressions=3)
            row = evaluate_ads(db, ad_ids=[self.ad_id])[0]
            self.assertEqual(row.status, STATUS_INSUFFICIENT)
            self.assertIn(self.ad_id, {ad.id for ad in deliverable_ads(db)})

    def test_statistically_supported_underperformance_requires_two_evaluations(self):
        with self.Session() as db:
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10, clicks=0)
            first = evaluate_ads(db, ad_ids=[self.ad_id])[0]
            self.assertEqual(first.status, "underperforming")
            self.assertIn(self.ad_id, {ad.id for ad in deliverable_ads(db)})
            second = evaluate_ads(db, ad_ids=[self.ad_id])[0]
            self.assertEqual(second.status, STATUS_EXCLUDED)
            self.assertNotIn(self.ad_id, {ad.id for ad in deliverable_ads(db)})
            self.assertIn(self.alt_id, second.alternative_candidate_ids)
            self.assertTrue(second.alternative_delivered)

    def test_strong_performance_is_adequate(self):
        with self.Session() as db:
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10, clicks=10)
            row = evaluate_ads(db, ad_ids=[self.ad_id])[0]
            self.assertEqual(row.status, STATUS_ADEQUATE)
            self.assertGreaterEqual(row.ctr_lower, row.ctr_threshold)

    def test_excluded_ad_can_recover_after_new_positive_evidence(self):
        with self.Session() as db:
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10, clicks=0)
            evaluate_ads(db, ad_ids=[self.ad_id])
            evaluate_ads(db, ad_ids=[self.ad_id])
            self._event_data(db, self.ad_id, impressions=10, clicks=10, offset=100)
            recovered = evaluate_ads(db, ad_ids=[self.ad_id])[0]
            self.assertEqual(recovered.status, STATUS_RECOVERED)
            self.assertIn(self.ad_id, {ad.id for ad in deliverable_ads(db)})

    def test_alternatives_respect_placement_and_campaign_availability(self):
        with self.Session() as db:
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10)
            evaluate_ads(db, ad_ids=[self.ad_id])
            evaluate_ads(db, ad_ids=[self.ad_id])
            row = db.query(models.AdPerformanceEvaluation).filter_by(ad_id=self.ad_id).one()
            self.assertIn(self.alt_id, row.alternative_candidate_ids)
            self.assertNotIn(self.sidebar_id, row.alternative_candidate_ids)

    def test_alternatives_respect_campaign_schedule(self):
        with self.Session() as db:
            campaign = models.Campaign(
                name="Future campaign",
                status="active",
                start_date=datetime.now(UTC) + timedelta(days=1),
            )
            scheduled = models.Ad(
                title="Scheduled alternative",
                content="x",
                category="tech",
                variant="C",
                placement="banner",
                status="active",
                campaign=campaign,
            )
            db.add(scheduled)
            db.commit()
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10)
            evaluate_ads(db, ad_ids=[self.ad_id])
            evaluate_ads(db, ad_ids=[self.ad_id])
            row = db.query(models.AdPerformanceEvaluation).filter_by(ad_id=self.ad_id).one()
            self.assertNotIn(scheduled.id, row.alternative_candidate_ids)

    def test_guardrail_schema_is_additive_and_repeatable(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine(f"sqlite:///{directory}/schema.db")
            Base.metadata.create_all(bind=engine)
            first = ensure_schema(engine)
            second = ensure_schema(engine)
            names = set(inspect(engine).get_table_names())
            columns = {column["name"] for column in inspect(engine).get_columns("ad_impressions")}
            self.assertIn("ad_performance_policies", names)
            self.assertIn("ad_performance_evaluations", names)
            self.assertIn("timestamp", columns)
            self.assertEqual(second, [])
            engine.dispose()

    def test_no_available_alternative_is_reported(self):
        with self.Session() as db:
            db.delete(self.alternative)
            db.delete(self.sidebar)
            db.commit()
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10)
            evaluate_ads(db, ad_ids=[self.ad_id])
            row = evaluate_ads(db, ad_ids=[self.ad_id])[0]
            self.assertEqual(row.status, STATUS_EXCLUDED)
            self.assertEqual(row.alternative_candidate_ids, [])
            self.assertFalse(row.alternative_delivered)
            self.assertEqual(deliverable_ads(db), [])

    def test_manual_override_and_admin_evidence_are_persisted(self):
        with self.Session() as db:
            set_policy(db, self._policy())
            self._event_data(db, self.ad_id, impressions=10)
            evaluate_ads(db, ad_ids=[self.ad_id])
            evaluate_ads(db, ad_ids=[self.ad_id])
            override_ad(db, self.ad_id, "include")
            self.assertIn(self.ad_id, {ad.id for ad in deliverable_ads(db)})
            payload = admin_ad_performance(db=db, admin=None)
            self.assertEqual(payload["policy"]["min_impressions"], 10)
            entry = next(item for item in payload["advertisements"] if item["ad_id"] == self.ad_id)
            self.assertEqual(entry["manual_override"], "include")
            self.assertFalse(entry["effective_excluded"])


if __name__ == "__main__":
    unittest.main()
