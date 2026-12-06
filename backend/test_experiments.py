"""Tests for experiment assignment and non-baseline recommendation policies."""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

os.environ.setdefault("MABLYTIC_JWT_SECRET", "experiment-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

from fastapi import HTTPException, Request
from starlette.responses import Response
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import models
import schemas
from ad_serving import ThompsonSamplingBandit
from database import Base
from experiments import assignment_for, refresh_experiment_cache, validate_experiment_config
from evaluation_analytics import recommendation_evaluation_breakdowns
from migrations import ensure_schema
from recommendation_models import select_ad
from routes_v4 import (
    ANONYMOUS_SESSION_COOKIE,
    _new_anonymous_session_id,
    create_recommendation_experiment,
    get_recommendation_experiment,
    public_ads,
    record_click,
    record_impression,
    update_recommendation_experiment_status,
)


def request_with_cookie(token=None, origin=None):
    headers = []
    if token:
        headers.append((b"cookie", f"{ANONYMOUS_SESSION_COOKIE}={token}".encode()))
    if origin:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "method": "GET", "path": "/public/ads", "headers": headers})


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

    def test_experiment_detail_and_terminal_lifecycle(self):
        with self.Session() as db:
            body = schemas.ExperimentCreate(
                experiment_id="exp-detail",
                name="Detail",
                status="scheduled",
                variants=[
                    schemas.ExperimentVariantCreate(
                        variant_id="control", allocation=50, model_name="thompson_sampling", model_version="1"
                    ),
                    schemas.ExperimentVariantCreate(
                        variant_id="treatment", allocation=50, model_name="ucb", model_version="1"
                    ),
                ],
            )
            created = create_recommendation_experiment(body, db=db, admin=None)
            detail = get_recommendation_experiment("exp-detail", db=db, admin=None)
            self.assertEqual(detail["experiment_id"], created["experiment_id"])
            update_recommendation_experiment_status(
                "exp-detail", schemas.ExperimentStatusUpdate(status="active"), db=db, admin=None
            )
            completed = update_recommendation_experiment_status(
                "exp-detail", schemas.ExperimentStatusUpdate(status="completed"), db=db, admin=None
            )
            self.assertEqual(completed["status"], "completed")
            with self.assertRaises(HTTPException) as error:
                update_recommendation_experiment_status(
                    "exp-detail", schemas.ExperimentStatusUpdate(status="active"), db=db, admin=None
                )
            self.assertEqual(error.exception.status_code, 422)

    def test_anonymous_assignment_is_adopted_once_after_login(self):
        with self.Session() as db:
            experiment = models.Experiment(
                experiment_id="exp-transition",
                name="Transition",
                status="active",
                assignment_scope="actor",
            )
            experiment.variants = [
                models.ExperimentVariant(variant_id="control", allocation=50, model_name="thompson_sampling", model_version="1"),
                models.ExperimentVariant(variant_id="treatment", allocation=50, model_name="epsilon_greedy", model_version="1", configuration={"epsilon": 0.2}),
            ]
            db.add(experiment)
            db.commit()
            refresh_experiment_cache(db)
            anonymous = assignment_for(
                db, user_id=None, anonymous_session_id="signed-session-token", placement="banner"
            )
            authenticated = assignment_for(
                db, user_id=self.user_id, anonymous_session_id="signed-session-token", placement="banner"
            )
            self.assertEqual(authenticated.variant_id, anonymous.variant_id)
            self.assertEqual(db.query(models.ExperimentAssignment).count(), 2)
            self.assertEqual(
                assignment_for(
                    db, user_id=self.user_id, anonymous_session_id=None, placement="banner"
                ).variant_id,
                anonymous.variant_id,
            )

    def test_concurrent_assignment_writes_remain_unique(self):
        with self.Session() as db:
            experiment = models.Experiment(
                experiment_id="exp-concurrent",
                name="Concurrent",
                status="active",
                assignment_scope="actor",
            )
            experiment.variants = [
                models.ExperimentVariant(variant_id="control", allocation=100, model_name="thompson_sampling", model_version="1"),
            ]
            db.add(experiment)
            db.commit()
            refresh_experiment_cache(db)

        barrier = __import__("threading").Barrier(2)

        def assign():
            with self.Session() as session:
                barrier.wait()
                result = assignment_for(
                    session,
                    user_id=self.user_id,
                    anonymous_session_id=None,
                    placement="banner",
                )
                session.commit()
                return result.variant_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            values = [future.result() for future in [pool.submit(assign), pool.submit(assign)]]
        with self.Session() as db:
            self.assertEqual(values, ["control", "control"])
            self.assertEqual(db.query(models.ExperimentAssignment).count(), 1)

    def test_fresh_schema_has_active_experiment_uniqueness_index(self):
        names = {index["name"] for index in inspect(self.engine).get_indexes("recommendation_experiments")}
        self.assertIn("uq_recommendation_experiments_one_active", names)

    def test_existing_experiment_schema_gets_active_index_idempotently(self):
        engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/migration.db")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "CREATE TABLE recommendation_experiments (id INTEGER PRIMARY KEY, status VARCHAR(20) NOT NULL)"
                )
            first = ensure_schema(engine)
            second = ensure_schema(engine)
            self.assertIn("uq_recommendation_experiments_one_active", {index["name"] for index in inspect(engine).get_indexes("recommendation_experiments")})
            self.assertEqual(second, [])
            self.assertTrue(first == [] or "recommendation_experiments" in " ".join(first))
        finally:
            engine.dispose()

    def test_invalid_numeric_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_experiment_config(
                "scheduled",
                "actor",
                None,
                None,
                [
                    {"variant_id": "control", "allocation": float("nan"), "model_name": "thompson_sampling"}
                ],
            )

    def test_end_to_end_experiment_delivery_attribution_and_analytics(self):
        with self.Session() as db:
            body = schemas.ExperimentCreate(
                experiment_id="exp-end-to-end",
                name="End to end",
                status="scheduled",
                variants=[
                    schemas.ExperimentVariantCreate(
                        variant_id="control", allocation=100, model_name="epsilon_greedy", model_version="2", configuration={"epsilon": 0.1}
                    ),
                ],
            )
            create_recommendation_experiment(body, db=db, admin=None)
            update_recommendation_experiment_status(
                "exp-end-to-end", schemas.ExperimentStatusUpdate(status="active"), db=db, admin=None
            )
            token = _new_anonymous_session_id()
            request = request_with_cookie(token, "https://mablytic.web.app")
            response = Response()
            delivered = public_ads(1, "banner", "", db, request, response)
            self.assertEqual(delivered[0]["recommendation_model"], "epsilon_greedy")
            decision_id, ad_id = delivered[0]["decision_id"], delivered[0]["id"]
            impression = record_impression(
                schemas.ImpressionCreate(decision_id=decision_id, ad_id=ad_id),
                request,
                db,
                None,
            )
            click = record_click(
                schemas.ClickCreate(impression_id=impression.impression_id, ad_id=ad_id),
                request,
                db,
                None,
            )
            self.assertEqual(click.impression_id, impression.impression_id)
            row = recommendation_evaluation_breakdowns(db)["experiment"]
            self.assertEqual(row[0]["experiment_id"], "exp-end-to-end")
            self.assertEqual(row[0]["experiment_variant"], "control")
            self.assertEqual(row[0]["impressions"], 1)
            self.assertEqual(row[0]["clicks"], 1)
        with self.assertRaises(ValueError):
            validate_experiment_config(
                "scheduled",
                "actor",
                None,
                None,
                [
                    {"variant_id": "control", "allocation": 100, "model_name": "epsilon_greedy", "configuration": {"epsilon": "bad"}}
                ],
            )


if __name__ == "__main__":
    unittest.main()
