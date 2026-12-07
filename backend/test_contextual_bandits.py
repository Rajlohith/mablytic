"""Mathematical and persistence tests for contextual recommendation models."""

import random
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import models
from contextual_bandits import ContextualBandit, update_from_feedback
from contextual_features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION, build_feature_vector
from database import Base
from experiments import validate_experiment_config
from recommendation_models import select_ad
from ad_serving import ThompsonSamplingBandit
from routes_v4 import _decision_metadata_map, _pick_distinct, record_recommendation_decisions


class ContextualBanditTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            f"sqlite:///{tempfile.mkdtemp()}/contextual.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.Session() as db:
            self.ads = [
                models.Ad(title="Tech", category="tech", placement="banner", status="active"),
                models.Ad(title="Food", category="food", placement="banner", status="active"),
            ]
            db.add_all(self.ads)
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_features_are_deterministic_and_versioned(self):
        with self.Session() as db:
            first = build_feature_vector(
                ad=self.ads[0], placement="banner", position=1,
                preferences={"tech"}, authenticated=True,
            )
            second = build_feature_vector(
                ad=self.ads[0], placement="banner", position=1,
                preferences={"tech"}, authenticated=True,
            )
            self.assertEqual(first, second)
            self.assertEqual(len(first), len(FEATURE_NAMES))
            self.assertEqual(FEATURE_SCHEMA_VERSION, "contextual_v1")

    def test_linucb_uses_upper_confidence_score_and_persists_state(self):
        with self.Session() as db:
            selected, state = select_ad(
                "linucb", self.ads, ThompsonSamplingBandit(db),
                {
                    "alpha": 1.0,
                    "regularization": 1.0,
                    "__context": {"placement": "banner", "preferences": ["tech"], "authenticated": True, "model_version": "v1"},
                },
            )
            self.assertEqual(selected.id, self.ads[0].id)
            self.assertEqual(state["propensity_status"], "deterministic_selection")
            self.assertEqual(len(state["feature_vector"]), 16)
            self.assertEqual(db.query(models.ContextualBanditState).count(), 2)

    def test_contextual_thompson_is_reproducible_with_controlled_rng(self):
        with self.Session() as db:
            kwargs = {"model_name": "contextual_thompson_sampling", "model_version": "v1", "configuration": {"posterior_noise": 1.0}, "rng": random.Random(4)}
            first = ContextualBandit(db, **kwargs).select(
                self.ads,
                context_builder=lambda ad: build_feature_vector(ad=ad, placement="banner", position=0),
            )
            # A fresh model/version and the same generator seed reproduce the draw.
            second = ContextualBandit(
                db,
                model_name="contextual_thompson_sampling",
                model_version="v2",
                configuration={"posterior_noise": 1.0},
                rng=random.Random(4),
            ).select(
                self.ads,
                context_builder=lambda ad: build_feature_vector(ad=ad, placement="banner", position=0),
            )
            self.assertEqual(first[0].id, second[0].id)
            self.assertIsNone(first[1]["propensity"])
            self.assertIn("not_recorded", first[1]["propensity_status"])

    def test_experiment_validation_accepts_contextual_models(self):
        validate_experiment_config(
            "scheduled", "actor", None, None,
            [{"variant_id": "lin", "allocation": 50, "model_name": "linucb", "configuration": {"alpha": 0.5}},
             {"variant_id": "cts", "allocation": 50, "model_name": "contextual_thompson_sampling", "configuration": {"posterior_noise": 1}}],
        )

    def test_matured_feedback_updates_once_and_uses_click_reward(self):
        with self.Session() as db:
            ad = self.ads[0]
            user = models.User(username="context-user", email="context@example.com", password_hash="x")
            db.add(user)
            db.flush()
            selected, state = select_ad(
                "linucb", [ad], ThompsonSamplingBandit(db),
                {"alpha": 1.0, "__context": {"placement": "banner", "model_version": "v1"}},
            )
            decision = models.RecommendationDecision(
                decision_id="ctx-decision", model_name="linucb", model_version="v1",
                ad_id=ad.id, placement="banner", position=0,
                user_id=user.id,
                context_snapshot={"feature_vector": state["feature_vector"], "schema_version": "contextual_v1"},
                timestamp=datetime.now(UTC) - timedelta(days=2),
            )
            db.add(decision)
            db.flush()
            impression = models.AdImpression(
                impression_id="ctx-impression", decision_id=decision.decision_id,
                ad_id=ad.id, placement="banner", timestamp=decision.timestamp,
                user_id=user.id,
            )
            db.add(impression)
            db.add(models.Interaction(
                ad_id=ad.id, interaction_type="click", impression_id=impression.impression_id,
                user_id=user.id,
                attribution_source="impression", timestamp=decision.timestamp,
            ))
            db.commit()
            self.assertEqual(update_from_feedback(db, now=datetime.now(UTC)), 1)
            self.assertEqual(update_from_feedback(db, now=datetime.now(UTC)), 0)
            persisted = db.query(models.ContextualBanditState).filter_by(model_name="linucb", model_version="v1", ad_id=ad.id).one()
            self.assertEqual(persisted.update_count, 1)
            self.assertEqual(db.query(models.ContextualFeedback).count(), 1)

    def test_selection_pipeline_records_context_and_model_state(self):
        with self.Session() as db:
            bandit = ThompsonSamplingBandit(db)
            trace, state = [], []
            config = {
                "alpha": 0.5,
                "regularization": 1.0,
                "__context": {
                    "authenticated": True,
                    "preferences": ["tech"],
                    "placement": "banner",
                    "model_version": "v2",
                },
            }
            selected = _pick_distinct(
                db, self.ads, 2, set(), bandit, trace, state,
                model_name="linucb", model_configuration=config,
            )
            metadata = _decision_metadata_map(
                placement="banner", eligible_pool=self.ads, placement_pool=self.ads,
                selected=selected, excluded=set(), selection_trace=trace,
                selection_state=state, user_id=7, preferences={"tech"},
                preference_match_applied=True,
                selection_policy="preference_first_linucb_v2",
                model_name="linucb", model_version="v2",
            )
            decisions = record_recommendation_decisions(
                db, {"banner": selected}, user_id=7,
                decision_metadata=metadata,
            )
            decision = next(iter(decisions.values()))
            self.assertEqual(decision.model_name, "linucb")
            self.assertEqual(decision.model_version, "v2")
            self.assertEqual(decision.context_snapshot["feature_schema_version"], "contextual_v1")
            self.assertEqual(len(decision.context_snapshot["feature_vector"]), 16)
            self.assertEqual(decision.model_diagnostic["propensity_status"], "deterministic_selection")


if __name__ == "__main__":
    unittest.main()
