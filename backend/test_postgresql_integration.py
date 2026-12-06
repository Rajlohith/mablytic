"""PostgreSQL integration coverage for experimentation and attribution.

The suite is intentionally opt-in through ``MABLYTIC_TEST_POSTGRES_URL`` so
normal discovery never connects to a developer or production database.  The
database named by that URL must be disposable and test-owned.
"""

from __future__ import annotations

import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor


POSTGRES_URL = os.environ.get("MABLYTIC_TEST_POSTGRES_URL", "")


if not POSTGRES_URL.startswith(("postgresql", "postgres://")):

    @unittest.skip(
        "set MABLYTIC_TEST_POSTGRES_URL to an isolated disposable PostgreSQL database"
    )
    class PostgreSQLIntegrationTests(unittest.TestCase):
        def test_postgresql_integration_requires_explicit_database(self):
            pass

else:
    os.environ["DATABASE_URL"] = POSTGRES_URL
    os.environ.setdefault("MABLYTIC_JWT_SECRET", "postgres-integration-test-secret-32-bytes")
    os.environ.setdefault("NEWS_AUTO_REFRESH", "0")

    from fastapi import HTTPException
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import sessionmaker
    from starlette.requests import Request
    from starlette.responses import Response

    import models
    import schemas
    from ad_serving import ThompsonSamplingBandit
    from database import Base
    from evaluation_analytics import recommendation_evaluation_breakdowns
    from experiments import assignment_for, refresh_experiment_cache
    from migrations import ensure_schema
    from routes_v4 import (
        ANONYMOUS_SESSION_COOKIE,
        _new_anonymous_session_id,
        create_recommendation_experiment,
        public_ads,
        record_click,
        record_impression,
        update_recommendation_experiment_status,
    )

    class PostgreSQLIntegrationTests(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
            cls.Session = sessionmaker(bind=cls.engine, autoflush=False)

        @classmethod
        def tearDownClass(cls):
            cls.engine.dispose()

        def setUp(self):
            Base.metadata.drop_all(bind=self.engine)
            Base.metadata.create_all(bind=self.engine)
            ensure_schema(self.engine)
            with self.Session() as db:
                self.user = models.User(
                    username="pg-experiment-user",
                    email="pg-experiment@example.com",
                    password_hash="test",
                    preferences="tech",
                )
                db.add(self.user)
                db.flush()
                self.ad = models.Ad(
                    title="PostgreSQL ad",
                    content="content",
                    category="tech",
                    variant="A",
                    placement="banner",
                    status="active",
                    destination_url="https://example.com",
                )
                db.add(self.ad)
                db.commit()
                self.user_id = self.user.id
                self.ad_id = self.ad.id

        def _request(self, session_id=None):
            headers = [(b"origin", b"https://mablytic.web.app")]
            if session_id:
                headers.append(
                    (b"cookie", f"{ANONYMOUS_SESSION_COOKIE}={session_id}".encode())
                )
            return Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/public/ads",
                    "headers": headers,
                    "query_string": b"",
                }
            )

        def _create_active_experiment(self, db, experiment_id="pg-exp", *, model="epsilon_greedy", scope="actor"):
            body = schemas.ExperimentCreate(
                experiment_id=experiment_id,
                name="PostgreSQL experiment",
                status="scheduled",
                assignment_scope=scope,
                variants=[
                    schemas.ExperimentVariantCreate(
                        variant_id="control",
                        allocation=100,
                        model_name=model,
                        model_version="pg-1",
                        configuration={"epsilon": 0.1} if model == "epsilon_greedy" else {},
                    )
                ],
            )
            create_recommendation_experiment(body, db=db, admin=None)
            update_recommendation_experiment_status(
                experiment_id,
                schemas.ExperimentStatusUpdate(status="active"),
                db=db,
                admin=None,
            )

        def test_migrations_are_idempotent_and_active_index_is_enforced(self):
            first = ensure_schema(self.engine)
            second = ensure_schema(self.engine)
            self.assertEqual(second, [])
            indexes = {item["name"] for item in inspect(self.engine).get_indexes("recommendation_experiments")}
            self.assertIn("uq_recommendation_experiments_one_active", indexes)
            with self.Session() as db:
                db.add_all(
                    [
                        models.Experiment(
                            experiment_id="active-one",
                            name="One",
                            status="active",
                            assignment_scope="actor",
                        ),
                        models.Experiment(
                            experiment_id="active-two",
                            name="Two",
                            status="active",
                            assignment_scope="actor",
                        ),
                    ]
                )
                with self.assertRaises(IntegrityError):
                    db.commit()
                db.rollback()
            self.assertIsInstance(first, list)

        def test_lifecycle_configuration_and_persisted_variant(self):
            with self.Session() as db:
                with self.assertRaises(HTTPException) as invalid:
                    create_recommendation_experiment(
                        schemas.ExperimentCreate(
                            experiment_id="invalid-pg",
                            name="Invalid",
                            status="scheduled",
                            variants=[
                                schemas.ExperimentVariantCreate(
                                    variant_id="control",
                                    allocation=100,
                                    model_name="epsilon_greedy",
                                    model_version="1",
                                    configuration={"epsilon": 2},
                                )
                            ],
                        ),
                        db=db,
                        admin=None,
                    )
                self.assertEqual(invalid.exception.status_code, 422)
                self._create_active_experiment(db)
                experiment = db.query(models.Experiment).filter_by(experiment_id="pg-exp").one()
                self.assertEqual(experiment.status, "active")
                self.assertEqual(experiment.variants[0].configuration["epsilon"], 0.1)

        def test_assignment_is_canonical_under_concurrency(self):
            with self.Session() as db:
                self._create_active_experiment(db, experiment_id="pg-concurrent")
                refresh_experiment_cache(db)
            barrier = threading.Barrier(2)

            def assign():
                with self.Session() as db:
                    barrier.wait()
                    result = assignment_for(
                        db,
                        user_id=self.user_id,
                        anonymous_session_id=None,
                        placement="banner",
                    )
                    db.commit()
                    return result.variant_id

            with ThreadPoolExecutor(max_workers=2) as pool:
                values = list(pool.map(lambda _: assign(), range(2)))
            with self.Session() as db:
                self.assertEqual(values, ["control", "control"])
                self.assertEqual(db.query(models.ExperimentAssignment).count(), 1)

        def test_anonymous_adoption_and_placement_scope_stability(self):
            token = _new_anonymous_session_id()
            with self.Session() as db:
                self._create_active_experiment(db, experiment_id="pg-transition")
                refresh_experiment_cache(db)
                anonymous = assignment_for(
                    db,
                    user_id=None,
                    anonymous_session_id=token,
                    placement="banner",
                )
                adopted = assignment_for(
                    db,
                    user_id=self.user_id,
                    anonymous_session_id=token,
                    placement="banner",
                )
                self.assertEqual(adopted.variant_id, anonymous.variant_id)
                self.assertEqual(db.query(models.ExperimentAssignment).count(), 2)
                db.query(models.Experiment).filter_by(experiment_id="pg-transition").update(
                    {models.Experiment.status: "completed"}
                )
                db.commit()

            with self.Session() as db:
                self._create_active_experiment(db, experiment_id="pg-placement", scope="placement")
                refresh_experiment_cache(db)
                first = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="banner")
                again = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="banner")
                other = assignment_for(db, user_id=self.user_id, anonymous_session_id=None, placement="sidebar")
                self.assertEqual(first.variant_id, again.variant_id)
                self.assertEqual(db.query(models.ExperimentAssignment).count(), 2)
                self.assertEqual(other.experiment_id, "pg-placement")

        def test_delivery_impression_click_and_variant_analytics(self):
            with self.Session() as db:
                self._create_active_experiment(db, experiment_id="pg-delivery")
                refresh_experiment_cache(db)
                token = _new_anonymous_session_id()
                response = Response()
                delivered = public_ads(
                    count=1,
                    placement="banner",
                    exclude_ids="",
                    db=db,
                    http_request=self._request(token),
                    response=response,
                )
                self.assertEqual(delivered[0]["recommendation_model"], "epsilon_greedy")
                decision_id = delivered[0]["decision_id"]
                decision = db.query(models.RecommendationDecision).filter_by(decision_id=decision_id).one()
                self.assertEqual(decision.experiment_id, "pg-delivery")
                self.assertEqual(decision.experiment_variant, "control")
                impression = record_impression(
                    schemas.ImpressionCreate(decision_id=decision_id, ad_id=self.ad_id),
                    self._request(token),
                    db,
                    None,
                )
                click = record_click(
                    schemas.ClickCreate(impression_id=impression.impression_id, ad_id=self.ad_id),
                    self._request(token),
                    db,
                    None,
                )
                self.assertEqual(click.impression_id, impression.impression_id)
                result = recommendation_evaluation_breakdowns(db)
                variant = next(row for row in result["experiment"] if row["experiment_id"] == "pg-delivery")
                self.assertEqual(variant["impressions"], 1)
                self.assertEqual(variant["clicks"], 1)
                self.assertEqual(variant["ctr"], 100.0)


if __name__ == "__main__":
    unittest.main()
