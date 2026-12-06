"""Tests for experiment assignment and non-baseline recommendation policies."""

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("MABLYTIC_JWT_SECRET", "experiment-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

from fastapi import HTTPException, Request
from starlette.responses import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import models
import schemas
from ad_serving import ThompsonSamplingBandit
from database import Base
from experiments import assignment_for, refresh_experiment_cache, validate_experiment_config
from evaluation_analytics import recommendation_evaluation_breakdowns
from recommendation_models import select_ad
from routes_v4 import (
    create_recommendation_experiment,
    public_ads,
    update_recommendation_experiment_status,
)


def request_with_cookie():
    return Request({"type": "http", "method": "GET", "path": "/public/ads", "headers": []})


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            f"sqlite:///{tempfile.mkdtemp()}/experiments.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        with self.Session() as db:
            user = models.User(
                username="experiment-user",
                email="experiment@example.com",
                password_hash="test",
                preferences="tech",
            )
            db.add(user)
            db.flush()
            db.add_all([
                models.Ad(title="Tech", content="x", category="tech", variant="A", placement="banner"),
                models.Ad(title="Sports", content="x", category="sports", variant="A", placement="banner"),
                models.Ad(title="Other", content="x", category="other", variant="A", placement="banner"),
            ])
            db.commit()
            self.user_id = user.id

    def tearDown(self):
        self.engine.dispose()

    def test_allocation_validation_and_stable_assignment(self):
        variants = [
            {"variant_id": "control", "allocation": 50, "model_name": "thompson_sampling"},
            {"variant_id": "treatment", "allocation": 50, "model_name": "epsilon_greedy"},
        ]
        validate_experiment_config("active", "actor", None, None, variants)
        with self.assertRaises(ValueError):
            validate_experiment_config("active", "actor", None, None, [
                {"variant_id": "only", "allocation": 99, "model_name": "ucb"}
            ])
        with self.Session() as db:
            experiment = models.Experiment(
                experiment_id="exp-stable",
                name="Stable experiment",
                status="active",
                assignment_scope="actor",
            )
            experiment.variants = [
                models.ExperimentVariant(
                    variant_id="control",
                    allocation=50,
                    model_name="thompson_sampling",
                    model_version="1",
                ),
                models.ExperimentVariant(
                    variant_id="treatment",
                    allocation=50,
                    model_name="epsilon_greedy",
                    model_version="1",
                ),
            ]
            db.add(experiment)
            db.commit()
            refresh_experiment_cache(db)
            first = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="banner")
            second = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="banner")
            self.assertEqual(first, second)
            experiment.variants[0].allocation = 100
            experiment.variants[1].allocation = 0
            db.commit()
            refresh_experiment_cache(db)
            self.assertEqual(
                assignment_for(
                    db, user_id=self.user_id, anonymous_session_id=None, placement="banner"
                ).variant_id,
                first.variant_id,
            )
            anonymous = assignment_for(
                db,
                user_id=None,
                anonymous_session_id="signed-anonymous-session-token",
                placement="banner",
            )
            self.assertIn(anonymous.variant_id, {"control", "treatment"})

    def test_placement_scope_is_stable_per_placement(self):
        with self.Session() as db:
            experiment = models.Experiment(
                experiment_id="exp-placement",
                name="Placement experiment",
                status="active",
                assignment_scope="placement",
            )
            experiment.variants = [
                models.ExperimentVariant(
                    variant_id="control",
                    allocation=100,
                    model_name="thompson_sampling",
                    model_version="1",
                )
            ]
            db.add(experiment)
            db.commit()
            refresh_experiment_cache(db)
            banner = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="banner")
            sidebar = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="sidebar")
            self.assertEqual(banner.variant_id, "control")
            self.assertEqual(sidebar.variant_id, "control")

    def test_epsilon_and_ucb_record_defined_propensities(self):
        with self.Session() as db:
            ads = db.query(models.Ad).order_by(models.Ad.id).all()
            bandit = ThompsonSamplingBandit(db)
            with patch("recommendation_models.random.random", return_value=0.99):
                selected, state = select_ad(
                    "epsilon_greedy", ads, bandit, {"epsilon": 0.2}
                )
            self.assertEqual(selected.id, ads[0].id)
            self.assertAlmostEqual(state["propensity"], 0.8666666667)
            self.assertEqual(state["propensity_status"], "exact_policy_probability")

            selected, state = select_ad("ucb", ads, bandit)
            self.assertEqual(selected.id, ads[0].id)
            self.assertEqual(state["propensity"], 1.0)
            self.assertEqual(state["propensity_status"], "deterministic_selection")

    def test_active_experiment_metadata_reaches_decision(self):
        with self.Session() as db:
            experiment = models.Experiment(
                experiment_id="exp-delivery",
                name="Delivery experiment",
                status="active",
                assignment_scope="actor",
            )
            experiment.variants = [
                models.ExperimentVariant(
                    variant_id="epsilon",
                    allocation=100,
                    model_name="epsilon_greedy",
                    model_version="2",
                    configuration={"epsilon": 0.25},
                )
            ]
            db.add(experiment)
            db.commit()
            refresh_experiment_cache(db)
            response = public_ads(
                count=1,
                placement="banner",
                exclude_ids="",
                db=db,
                http_request=request_with_cookie(),
                response=Response(),
            )
            decision = db.query(models.RecommendationDecision).one()
            self.assertEqual(decision.experiment_id, "exp-delivery")
            self.assertEqual(decision.experiment_variant, "epsilon")
            self.assertEqual(decision.model_name, "epsilon_greedy")
            self.assertEqual(decision.model_version, "2")
            self.assertEqual(decision.model_diagnostic["propensity_status"], "exact_policy_probability")
            self.assertEqual(
                decision.model_diagnostic["selection_policy"],
                "general_epsilon_greedy_v2",
            )
            self.assertEqual(response[0]["decision_id"], decision.decision_id)
            db.add(
                models.AdImpression(
                    impression_id="experiment-impression",
                    decision_id=decision.decision_id,
                    ad_id=decision.ad_id,
                    anonymous_session_id=decision.anonymous_session_id,
                    placement=decision.placement,
                )
            )
            db.commit()
            experiment_row = recommendation_evaluation_breakdowns(db)["experiment"][0]
            self.assertEqual(experiment_row["experiment_id"], "exp-delivery")
            self.assertEqual(experiment_row["experiment_variant"], "epsilon")
            self.assertEqual(experiment_row["unique_anonymous_sessions"], 1)
            self.assertEqual(experiment_row["candidate_coverage"], 0.3333)

    def test_admin_lifecycle_routes_validate_and_transition_states(self):
        with self.Session() as db:
            body = schemas.ExperimentCreate(
                experiment_id="exp-lifecycle",
                name="Lifecycle",
                status="scheduled",
                variants=[
                    schemas.ExperimentVariantCreate(
                        variant_id="control",
                        allocation=100,
                        model_name="thompson_sampling",
                        model_version="1",
                    )
                ],
            )
            created = create_recommendation_experiment(body, db=db, admin=None)
            self.assertEqual(created["status"], "scheduled")
            active = update_recommendation_experiment_status(
                "exp-lifecycle",
                schemas.ExperimentStatusUpdate(status="active"),
                db=db,
                admin=None,
            )
            self.assertEqual(active["status"], "active")
            with self.assertRaises(HTTPException):
                create_recommendation_experiment(
                    body.model_copy(update={"experiment_id": "invalid"}).model_copy(
                        update={
                            "variants": [
                                schemas.ExperimentVariantCreate(
                                    variant_id="bad",
                                    allocation=50,
                                    model_name="ucb",
                                    model_version="1",
                                )
                            ]
                        }
                    ),
                    db=db,
                    admin=None,
                )


if __name__ == "__main__":
    unittest.main()
