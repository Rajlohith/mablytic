"""Tests for recommendation decision, impression, and click attribution."""

import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request
from starlette.responses import Response

os.environ.setdefault("MABLYTIC_JWT_SECRET", "attribution-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models
import schemas
import main as main_app
from auth import create_access_token, get_optional_current_user
from ad_serving import ThompsonSamplingBandit
from database import Base
from main import (
    get_ad_analytics,
    get_ad_analytics_by_id,
    get_dashboard_stats,
    get_user_analytics,
    log_interaction,
    serve_ad,
)
from migrations import ensure_schema
from routes_v4 import (
    ANONYMOUS_SESSION_COOKIE,
    ANONYMOUS_SESSION_MAX_AGE,
    TRACKING_ALLOWED_ORIGINS,
    _anonymous_session_signature,
    _ad_stats,
    _legacy_ad_stats,
    _campaign_out,
    _load_allowed_origins,
    _validate_tracking_origin,
    _new_anonymous_session_id,
    _valid_anonymous_session_id,
    public_ads_batch,
    public_ads,
    record_click,
    record_impression,
    serve_ads_batch,
    serve_ads_batch_multi,
    admin_overview,
    admin_recommendation_analytics,
    admin_targeting,
)
from evaluation_analytics import (
    _dimension_columns,
    recommendation_evaluation_breakdowns,
)


def request_with_cookie(
    cookie: str | None = None,
    origin: str | None = "https://mablytic.web.app",
    referer: str | None = None,
    authorization: str | None = None,
) -> Request:
    headers = []
    if cookie is not None:
        headers.append((b"cookie", f"{ANONYMOUS_SESSION_COOKIE}={cookie}".encode()))
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    if referer is not None:
        headers.append((b"referer", referer.encode()))
    if authorization is not None:
        headers.append((b"authorization", authorization.encode()))
    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers, "query_string": b""})


class RecommendationAttributionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            f"sqlite:///{tempfile.mkdtemp()}/ads.db",
            connect_args={"check_same_thread": False, "timeout": 10},
        )
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        with self.Session() as db:
            campaign = models.Campaign(name="Attribution campaign", status="active")
            alice = models.User(username="alice", email="alice@test", password_hash="test", preferences="tech")
            bob = models.User(username="bob", email="bob@test", password_hash="test", preferences="tech")
            db.add_all([campaign, alice, bob])
            db.flush()
            db.add_all([
                models.Ad(title="One", content="x", category="tech", variant="A", placement="any", campaign_id=campaign.id),
                models.Ad(title="Two", content="x", category="tech", variant="A", placement="banner", campaign_id=campaign.id),
            ])
            db.commit()
            self.alice_id, self.bob_id = alice.id, bob.id

    def tearDown(self):
        self.engine.dispose()

    def test_individual_decision_and_idempotent_authenticated_events(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                ad = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            self.assertEqual(ad[0]["recommendation_model"], "thompson_sampling")
            self.assertEqual(ad[0]["recommendation_model_version"], "1")

            body = schemas.ImpressionCreate(decision_id=ad[0]["decision_id"], ad_id=ad[0]["id"])
            first = record_impression(body, request_with_cookie(), db, user)
            second = record_impression(body, request_with_cookie(), db, user)
            self.assertEqual(first.impression_id, second.impression_id)
            self.assertEqual(db.query(models.Interaction).count(), 1)

            click_body = schemas.ClickCreate(impression_id=first.impression_id, ad_id=ad[0]["id"])
            click = record_click(click_body, request_with_cookie(), db, user)
            duplicate = record_click(click_body, request_with_cookie(), db, user)
            self.assertEqual(click.click_id, duplicate.click_id)
            self.assertEqual(db.query(models.Interaction).filter_by(interaction_type="click").count(), 1)

    def test_click_requires_a_valid_matching_impression(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            other_ad = db.query(models.Ad).filter(models.Ad.id != 1).first()
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            ad = delivered[0]
            with self.assertRaises(HTTPException) as missing:
                record_click(
                    schemas.ClickCreate(impression_id="missing-impression", ad_id=ad["id"]),
                    request_with_cookie(), db, user,
                )
            self.assertEqual(missing.exception.status_code, 404)

            impression = record_impression(
                schemas.ImpressionCreate(decision_id=ad["decision_id"], ad_id=ad["id"]),
                request_with_cookie(), db, user,
            )
            with self.assertRaises(HTTPException) as mismatch:
                record_click(
                    schemas.ClickCreate(impression_id=impression.impression_id, ad_id=other_ad.id),
                    request_with_cookie(), db, user,
                )
            self.assertEqual(mismatch.exception.status_code, 404)

            with self.assertRaises(HTTPException) as cross_user:
                record_click(
                    schemas.ClickCreate(impression_id=impression.impression_id, ad_id=ad["id"]),
                    request_with_cookie(), db, db.get(models.User, self.bob_id),
                )
            self.assertEqual(cross_user.exception.status_code, 403)

    def test_zero_attributed_population_has_zero_ctr_across_analytics(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            dashboard = get_dashboard_stats(db, user)
            ad_rows = get_ad_analytics(db, user)
            user_metrics = get_user_analytics(user.id, db, user)
            overview = admin_overview(days=14, db=db, admin=user)
            targeting = admin_targeting(db, user)

            self.assertEqual(dashboard["attributed_impressions"], 0)
            self.assertEqual(dashboard["attributed_clicks"], 0)
            self.assertEqual(dashboard["attributed_ctr"], 0)
            self.assertEqual(dashboard["global_ctr"], 0)
            self.assertTrue(all(row["ctr_percentage"] == 0 for row in ad_rows))
            self.assertEqual(user_metrics["ctr"], 0)
            self.assertTrue(all(day["views"] == 0 and day["clicks"] == 0 for day in overview["daily"]))
            self.assertTrue(all(row["ctr"] == 0 for row in targeting["categories"]))

    def test_evaluation_breakdowns_use_consistent_attributed_population(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            ad, other_ad = db.query(models.Ad).order_by(models.Ad.id).all()
            event_time = datetime(2026, 1, 2, 12, tzinfo=UTC)
            decision = models.RecommendationDecision(
                decision_id="evaluation-auth-decision",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=ad.id,
                placement="banner",
                position=0,
                timestamp=event_time,
            )
            anonymous_token = "anonymous-evaluation-session"
            anonymous_decision = models.RecommendationDecision(
                decision_id="evaluation-anonymous-decision",
                model_name="thompson_sampling",
                model_version="1",
                anonymous_session_id=anonymous_token,
                ad_id=other_ad.id,
                placement="sidebar",
                position=0,
                timestamp=event_time,
            )
            valid_impression = models.AdImpression(
                impression_id="evaluation-auth-impression",
                decision_id=decision.decision_id,
                ad_id=ad.id,
                user_id=user.id,
                placement="banner",
                timestamp=event_time,
            )
            anonymous_impression = models.AdImpression(
                impression_id="evaluation-anonymous-impression",
                decision_id=anonymous_decision.decision_id,
                ad_id=other_ad.id,
                anonymous_session_id=anonymous_token,
                placement="sidebar",
                timestamp=event_time,
            )
            invalid_actor_decision = models.RecommendationDecision(
                decision_id="evaluation-invalid-actor-decision",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=ad.id,
                placement="banner",
                position=1,
                timestamp=event_time,
            )
            invalid_actor_impression = models.AdImpression(
                impression_id="evaluation-invalid-actor-impression",
                decision_id=invalid_actor_decision.decision_id,
                ad_id=ad.id,
                user_id=self.bob_id,
                placement="banner",
                timestamp=event_time,
            )
            invalid_ad_decision = models.RecommendationDecision(
                decision_id="evaluation-invalid-ad-decision",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=other_ad.id,
                placement="banner",
                position=1,
                timestamp=event_time,
            )
            invalid_ad_impression = models.AdImpression(
                impression_id="evaluation-invalid-ad-impression",
                decision_id=invalid_ad_decision.decision_id,
                ad_id=ad.id,
                user_id=user.id,
                placement="banner",
                timestamp=event_time,
            )
            db.add_all([
                decision,
                anonymous_decision,
                invalid_actor_decision,
                invalid_ad_decision,
                valid_impression,
                anonymous_impression,
                invalid_actor_impression,
                invalid_ad_impression,
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    impression_id=valid_impression.impression_id,
                    attribution_source="impression",
                    timestamp=event_time,
                ),
                models.Interaction(
                    user_id=user.id,
                    ad_id=other_ad.id,
                    interaction_type="click",
                    impression_id=invalid_ad_impression.impression_id,
                    attribution_source="impression",
                    timestamp=event_time,
                ),
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    attribution_source=None,
                    timestamp=event_time,
                ),
            ])
            db.commit()

            metrics = recommendation_evaluation_breakdowns(
                db, start_date=date(2026, 1, 2), end_date=date(2026, 1, 2)
            )
            self.assertEqual(metrics["metric_population"], "attributed")
            self.assertEqual(metrics["model_version"], [{
                "impressions": 2,
                "clicks": 1,
                "ctr": 50.0,
                "ctr_confidence_interval_95": [9.45, 90.55],
                "metric_population": "attributed",
                "model_name": "thompson_sampling",
                "model_version": "1",
            }])
            placement = {row["placement"]: row for row in metrics["placement"]}
            self.assertEqual((placement["banner"]["impressions"], placement["banner"]["clicks"]), (1, 1))
            self.assertEqual((placement["sidebar"]["impressions"], placement["sidebar"]["clicks"]), (1, 0))
            actors = {row["actor_type"]: row for row in metrics["actor_type"]}
            self.assertEqual((actors["authenticated"]["impressions"], actors["authenticated"]["clicks"]), (1, 1))
            self.assertEqual((actors["anonymous"]["impressions"], actors["anonymous"]["clicks"]), (1, 0))
            self.assertEqual(metrics["campaign"][0]["impressions"], 2)
            self.assertEqual(metrics["campaign"][0]["clicks"], 1)
            self.assertEqual(metrics["daily"], [{
                "date": "2026-01-02",
                "impressions": 2,
                "clicks": 1,
                "ctr": 50.0,
                "ctr_confidence_interval_95": [9.45, 90.55],
                "metric_population": "attributed",
            }])

            endpoint_metrics = admin_recommendation_analytics(
                start_date=date(2026, 1, 2), end_date=date(2026, 1, 2), db=db, admin=user
            )
            self.assertEqual(endpoint_metrics, metrics)

    def test_evaluation_breakdowns_empty_and_admin_route_is_protected(self):
        with self.Session() as db:
            metrics = recommendation_evaluation_breakdowns(db)
            self.assertEqual(metrics["metric_population"], "attributed")
            self.assertTrue(all(metrics[name] == [] for name in (
                "model_version", "placement", "actor_type", "campaign", "daily"
            )))
        route = next(
            route for route in main_app.app.routes
            if getattr(route, "path", None) == "/admin/analytics/recommendations"
        )
        self.assertTrue(any(
            getattr(dependency.call, "__name__", "") == "require_admin"
            for dependency in route.dependant.dependencies
        ))
        with self.Session() as db:
            with self.assertRaises(HTTPException) as exc:
                admin_recommendation_analytics(
                    start_date=date(2026, 2, 1),
                    end_date=date(2026, 1, 1),
                    db=db,
                    admin=None,
                )
            self.assertEqual(exc.exception.status_code, 422)

    def test_evaluation_daily_grouping_is_utc_and_excludes_null_click_timestamps(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            ad = db.query(models.Ad).first()
            before_midnight = datetime(2026, 1, 2, 23, 59, 59, 999999, tzinfo=UTC)
            after_midnight = datetime(2026, 1, 3, 0, 0, 0, 1, tzinfo=UTC)
            decisions = [
                models.RecommendationDecision(
                    decision_id="evaluation-utc-before",
                    model_name="thompson_sampling",
                    model_version="1",
                    user_id=user.id,
                    ad_id=ad.id,
                    placement="banner",
                    position=0,
                    timestamp=before_midnight,
                ),
                models.RecommendationDecision(
                    decision_id="evaluation-utc-after",
                    model_name="thompson_sampling",
                    model_version="1",
                    user_id=user.id,
                    ad_id=ad.id,
                    placement="banner",
                    position=1,
                    timestamp=after_midnight,
                ),
            ]
            impressions = [
                models.AdImpression(
                    impression_id="evaluation-utc-before-impression",
                    decision_id=decisions[0].decision_id,
                    ad_id=ad.id,
                    user_id=user.id,
                    placement="banner",
                    timestamp=before_midnight,
                ),
                models.AdImpression(
                    impression_id="evaluation-utc-after-impression",
                    decision_id=decisions[1].decision_id,
                    ad_id=ad.id,
                    user_id=user.id,
                    placement="banner",
                    timestamp=after_midnight,
                ),
            ]
            db.add_all(decisions + impressions)
            db.flush()
            db.add_all([
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    impression_id=impressions[0].impression_id,
                    attribution_source="impression",
                    timestamp=before_midnight,
                ),
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    impression_id=impressions[1].impression_id,
                    attribution_source="impression",
                    timestamp=after_midnight,
                ),
            ])
            db.flush()
            db.query(models.Interaction).filter(
                models.Interaction.impression_id == impressions[1].impression_id
            ).update({models.Interaction.timestamp: None}, synchronize_session=False)
            db.commit()

            metrics = recommendation_evaluation_breakdowns(
                db, start_date=date(2026, 1, 2), end_date=date(2026, 1, 3)
            )
            daily = {row["date"]: row for row in metrics["daily"]}
            self.assertEqual(daily["2026-01-02"]["impressions"], 1)
            self.assertEqual(daily["2026-01-02"]["clicks"], 1)
            self.assertEqual(daily["2026-01-03"]["impressions"], 1)
            self.assertEqual(daily["2026-01-03"]["clicks"], 0)
            model_row = metrics["model_version"][0]
            self.assertEqual(model_row["impressions"], 2)
            self.assertEqual(model_row["clicks"], 1)

            postgres_daily = _dimension_columns(
                "daily", models.AdImpression.timestamp, dialect_name="postgresql"
            )[0].compile(dialect=postgresql.dialect())
            self.assertIn("timezone", str(postgres_daily).lower())
            self.assertIn("UTC", postgres_daily.params.values())

    def test_batch_preserves_placement_local_positions_and_decisions(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            request = schemas.AdBatchRequest(
                placements={
                    "banner": schemas.AdBatchPlacement(count=1),
                    "sidebar": schemas.AdBatchPlacement(count=1),
                }
            )
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                response = serve_ads_batch_multi(self.alice_id, request, db, user, request_with_cookie())
            banner = response["placements"]["banner"][0]
            sidebar = response["placements"]["sidebar"][0]
            self.assertEqual(banner["decision_id"] != sidebar["decision_id"], True)
            rows = db.query(models.RecommendationDecision).all()
            self.assertEqual({row.position for row in rows}, {0})
            self.assertEqual({row.placement for row in rows}, {"banner", "sidebar"})

    def test_decisions_capture_ordered_candidate_and_context_snapshots(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            db.add(
                models.Ad(
                    title="Three",
                    content="x",
                    category="sports",
                    variant="A",
                    placement="banner",
                )
            )
            db.commit()
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(
                    self.alice_id, 3, "banner", "", db, user, request_with_cookie()
                )

            rows = (
                db.query(models.RecommendationDecision)
                .filter_by(user_id=self.alice_id)
                .order_by(models.RecommendationDecision.position)
                .all()
            )
            self.assertEqual([row.ad_id for row in rows], [ad["id"] for ad in delivered])
            self.assertTrue(all(row.feature_schema_version == "1" for row in rows))
            diagnostics = [row.model_diagnostic for row in rows]
            self.assertTrue(all(item["type"] == "thompson_sampling_state" for item in diagnostics))
            self.assertEqual([item["selected_ad_id"] for item in diagnostics], [row.ad_id for row in rows])
            self.assertEqual([item["selection_position"] for item in diagnostics], [0, 1, 2])
            self.assertEqual([item["placement"] for item in diagnostics], ["banner"] * 3)
            self.assertEqual(diagnostics[0]["selection_stage"], "preference_first")
            self.assertEqual(diagnostics[0]["candidate_states"], [
                {"ad_id": 1, "alpha": 1, "beta": 1},
                {"ad_id": 2, "alpha": 1, "beta": 1},
            ])
            self.assertIsNone(diagnostics[0]["propensity"])
            self.assertEqual(diagnostics[0]["propensity_status"], "not_recorded")
            self.assertEqual(rows[0].context_snapshot["actor_type"], "authenticated")
            self.assertEqual(rows[0].context_snapshot["preference_categories"], ["tech"])
            self.assertTrue(rows[0].context_snapshot["preference_match_applied"])
            self.assertEqual(rows[0].candidate_set_snapshot["eligible_candidate_ids"], [1, 2, 3])
            self.assertEqual(rows[0].candidate_set_snapshot["placement_candidate_ids"], [1, 2, 3])
            self.assertEqual(rows[0].candidate_set_snapshot["selection_pool_ids"], [1, 2])
            self.assertEqual(rows[2].candidate_set_snapshot["selection_pool_ids"], [3])

    def test_anonymous_batch_metadata_is_placement_specific(self):
        with self.Session() as db:
            request = schemas.AdBatchRequest(
                placements={
                    "banner": schemas.AdBatchPlacement(count=1),
                    "sidebar": schemas.AdBatchPlacement(count=1),
                }
            )
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = public_ads_batch(request, db, request_with_cookie(), Response())
            rows = db.query(models.RecommendationDecision).order_by(models.RecommendationDecision.id).all()
            self.assertEqual({row.placement for row in rows}, {"banner", "sidebar"})
            for row in rows:
                self.assertEqual(row.context_snapshot["actor_type"], "anonymous")
                self.assertEqual(row.context_snapshot["selection_policy"], "thompson_sampling_v1")
                self.assertFalse(row.context_snapshot["preference_match_applied"])
                self.assertEqual(row.model_diagnostic["placement"], row.placement)
                self.assertEqual(row.model_diagnostic["selection_position"], row.position)
                self.assertEqual(row.model_diagnostic["selected_ad_id"], row.ad_id)
                self.assertEqual(row.candidate_set_snapshot["placement_candidate_ids"], [1, 2] if row.placement == "banner" else [1])
                self.assertEqual(row.position, 0)
            self.assertEqual(set(delivered["placements"]), {"banner", "sidebar"})

    def test_legacy_delivery_records_metadata_and_old_decisions_remain_nullable(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ad(self.alice_id, "", db, user, request_with_cookie())
            row = db.query(models.RecommendationDecision).filter_by(decision_id=delivered["decision_id"]).one()
            self.assertEqual(row.placement, "any")
            self.assertEqual(row.context_snapshot["selection_policy"], "preference_first_thompson_sampling_v1")
            self.assertTrue(row.context_snapshot["preference_match_applied"])

            db.execute(text("UPDATE recommendation_decisions SET candidate_set_snapshot = NULL, context_snapshot = NULL, feature_schema_version = NULL, model_diagnostic = NULL WHERE id = :id"), {"id": row.id})
            db.commit()
            historical = db.get(models.RecommendationDecision, row.id)
            self.assertIsNone(historical.candidate_set_snapshot)
            self.assertIsNone(historical.context_snapshot)
            self.assertIsNone(historical.model_diagnostic)

    def test_selection_policy_describes_preference_and_general_paths(self):
        with self.Session() as db:
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                anonymous = public_ads(1, "banner", "", db, request_with_cookie(), Response())
            anonymous_row = db.query(models.RecommendationDecision).filter_by(
                decision_id=anonymous[0]["decision_id"]
            ).one()
            self.assertEqual(anonymous_row.context_snapshot["selection_policy"], "thompson_sampling_v1")
            self.assertFalse(anonymous_row.context_snapshot["preference_match_applied"])

            user = db.get(models.User, self.alice_id)
            user.preferences = ""
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                general = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            general_row = db.query(models.RecommendationDecision).filter_by(decision_id=general[0]["decision_id"]).one()
            self.assertEqual(general_row.context_snapshot["selection_policy"], "thompson_sampling_v1")
            self.assertFalse(general_row.context_snapshot["preference_match_applied"])

            user.preferences = "travel"
            db.commit()
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                fallback = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            fallback_row = db.query(models.RecommendationDecision).filter_by(decision_id=fallback[0]["decision_id"]).one()
            self.assertEqual(fallback_row.context_snapshot["selection_policy"], "preference_fallback_thompson_sampling_v1")
            self.assertFalse(fallback_row.context_snapshot["preference_match_applied"])

    def test_multi_placement_policy_is_independent_per_placement(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            db.add(models.Ad(title="Sidebar sports", content="x", category="sports", variant="A", placement="sidebar"))
            db.flush()
            tech_ad = db.query(models.Ad).filter(models.Ad.category == "tech").first()
            tech_ad.placement = "banner"
            db.commit()
            request = schemas.AdBatchRequest(
                placements={
                    "banner": schemas.AdBatchPlacement(count=1),
                    "sidebar": schemas.AdBatchPlacement(count=1),
                }
            )
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                response = serve_ads_batch_multi(self.alice_id, request, db, user, request_with_cookie())
            rows = {row.placement: row for row in db.query(models.RecommendationDecision).all()}
            self.assertEqual(rows["banner"].context_snapshot["selection_policy"], "preference_first_thompson_sampling_v1")
            self.assertTrue(rows["banner"].context_snapshot["preference_match_applied"])
            self.assertEqual(rows["banner"].model_diagnostic["selection_stage"], "preference_first")
            self.assertEqual(rows["banner"].model_diagnostic["placement"], "banner")
            self.assertEqual(rows["sidebar"].context_snapshot["selection_policy"], "preference_fallback_thompson_sampling_v1")
            self.assertFalse(rows["sidebar"].context_snapshot["preference_match_applied"])
            self.assertEqual(rows["sidebar"].model_diagnostic["selection_stage"], "preference_fallback")
            self.assertEqual(rows["sidebar"].model_diagnostic["placement"], "sidebar")
            self.assertEqual(response["placements"]["sidebar"][0]["id"], rows["sidebar"].ad_id)

    def test_decision_logging_columns_are_additive_and_fresh_schema_compatible(self):
        columns = {column["name"] for column in inspect(self.engine).get_columns("recommendation_decisions")}
        self.assertTrue({"candidate_set_snapshot", "context_snapshot", "feature_schema_version", "model_diagnostic"} <= columns)

    def test_migration_adds_logging_columns_idempotently_without_rewriting_old_rows(self):
        engine = create_engine(f"sqlite:///{tempfile.mkdtemp()}/old.db")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE recommendation_decisions ("
                        "id INTEGER PRIMARY KEY, decision_id VARCHAR(36) NOT NULL, "
                        "model_name VARCHAR(100) NOT NULL, model_version VARCHAR(50) NOT NULL, "
                        "ad_id INTEGER NOT NULL, placement VARCHAR NOT NULL, position INTEGER NOT NULL)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO recommendation_decisions "
                        "(id, decision_id, model_name, model_version, ad_id, placement, position) "
                        "VALUES (1, 'old-decision', 'thompson_sampling', '1', 7, 'banner', 0)"
                    )
                )
            first = ensure_schema(engine)
            second = ensure_schema(engine)
            self.assertIn("recommendation_decisions.candidate_set_snapshot", first)
            self.assertNotIn("recommendation_decisions.candidate_set_snapshot", second)
            columns = {column["name"] for column in inspect(engine).get_columns("recommendation_decisions")}
            self.assertTrue({"experiment_variant", "candidate_set_snapshot", "context_snapshot", "feature_schema_version", "model_diagnostic"} <= columns)
            with engine.connect() as connection:
                row = connection.execute(
                    text("SELECT decision_id, candidate_set_snapshot, context_snapshot FROM recommendation_decisions WHERE id = 1")
                ).one()
            self.assertEqual(row.decision_id, "old-decision")
            self.assertIsNone(row.candidate_set_snapshot)
            self.assertIsNone(row.context_snapshot)
        finally:
            engine.dispose()

    def test_actual_delivery_path_persists_decisions_separately_from_selection(self):
        statements = []

        def capture(_conn, _cursor, statement, *_args):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            with self.Session() as db:
                user = db.get(models.User, self.alice_id)
                with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                    delivered = serve_ads_batch(
                        self.alice_id, 1, "banner", "", db, user, request_with_cookie()
                    )
                self.assertEqual(len(delivered), 1)
                self.assertEqual(db.query(models.RecommendationDecision).count(), 1)
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertTrue(any("INSERT INTO recommendation_decisions" in statement for statement in statements))

    def test_anonymous_cookie_attribution_and_cross_session_rejection(self):
        with self.Session() as db:
            body = schemas.AdBatchRequest(placements={"banner": schemas.AdBatchPlacement(count=1)})
            response = Response()
            request = request_with_cookie()
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = public_ads_batch(body, db, request, response)
            cookie = response.headers["set-cookie"].split("=", 1)[1].split(";", 1)[0]
            ad = delivered["placements"]["banner"][0]
            impression = record_impression(
                schemas.ImpressionCreate(decision_id=ad["decision_id"], ad_id=ad["id"]),
                request_with_cookie(cookie), db, None,
            )
            with self.assertRaises(HTTPException):
                record_click(
                    schemas.ClickCreate(impression_id=impression.impression_id, ad_id=ad["id"]),
                    request_with_cookie("different-session"), db, None,
                )

    def test_real_signed_anonymous_token_persists_in_decision_and_impression(self):
        with self.Session() as db:
            token = _new_anonymous_session_id()
            self.assertGreater(len(token), 64)
            body = schemas.AdBatchRequest(placements={"banner": schemas.AdBatchPlacement(count=1)})
            response = Response()
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = public_ads_batch(body, db, request_with_cookie(token), response)
            ad = delivered["placements"]["banner"][0]
            decision = db.query(models.RecommendationDecision).filter_by(decision_id=ad["decision_id"]).one()
            self.assertEqual(decision.anonymous_session_id, token)
            impression = record_impression(
                schemas.ImpressionCreate(decision_id=ad["decision_id"], ad_id=ad["id"]),
                request_with_cookie(token), db, None,
            )
            stored = db.query(models.AdImpression).filter_by(impression_id=impression.impression_id).one()
            self.assertEqual(stored.anonymous_session_id, token)

    def test_short_anonymous_session_identifier_remains_compatible(self):
        with self.Session() as db:
            token = "short-session-id"
            decision = models.RecommendationDecision(
                decision_id="short-token-decision", model_name="thompson_sampling", model_version="1",
                anonymous_session_id=token, ad_id=1, placement="banner", position=0,
            )
            db.add(decision)
            db.commit()
            self.assertEqual(db.get(models.RecommendationDecision, decision.id).anonymous_session_id, token)
            impression = models.AdImpression(
                impression_id="short-token-impression",
                decision_id=decision.decision_id,
                ad_id=decision.ad_id,
                anonymous_session_id=token,
                placement="banner",
            )
            db.add(impression)
            db.commit()
            self.assertEqual(db.get(models.AdImpression, impression.id).anonymous_session_id, token)

    def test_anonymous_decision_survives_login_without_reassignment(self):
        with self.Session() as db:
            body = schemas.AdBatchRequest(placements={"banner": schemas.AdBatchPlacement(count=1)})
            response = Response()
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = public_ads_batch(body, db, request_with_cookie(), response)
            cookie = response.headers["set-cookie"].split("=", 1)[1].split(";", 1)[0]
            ad = delivered["placements"]["banner"][0]
            logged_in_user = db.get(models.User, self.alice_id)
            impression = record_impression(
                schemas.ImpressionCreate(decision_id=ad["decision_id"], ad_id=ad["id"]),
                request_with_cookie(cookie), db, logged_in_user,
            )
            self.assertIsNone(impression.user_id)
            self.assertEqual(impression.placement, "banner")

    def test_attribution_writes_reject_unapproved_origins(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            with self.assertRaises(HTTPException) as exc:
                record_impression(
                    schemas.ImpressionCreate(
                        decision_id=delivered[0]["decision_id"], ad_id=delivered[0]["id"]
                    ),
                    request_with_cookie(origin="https://evil.example"), db, user,
                )
            self.assertEqual(exc.exception.status_code, 403)

    def test_origin_and_referer_policy(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            body = schemas.ImpressionCreate(decision_id=delivered[0]["decision_id"], ad_id=delivered[0]["id"])

            # Anonymous cookie writes require an approved Origin or Referer.
            anonymous_cookie = _new_anonymous_session_id()
            for request in (
                request_with_cookie(anonymous_cookie, origin=None),
                request_with_cookie(anonymous_cookie, origin=None, referer=None),
                request_with_cookie(anonymous_cookie, origin=None, referer="not-a-url"),
                request_with_cookie(anonymous_cookie, origin=None, referer="https://evil.example/page"),
                request_with_cookie(anonymous_cookie, origin="not-an-origin"),
                request_with_cookie(anonymous_cookie, origin="https://mablytic.web.app.evil.example"),
                request_with_cookie(anonymous_cookie, origin="https://mablytic.web.app/path"),
            ):
                with self.assertRaises(HTTPException) as exc:
                    record_impression(body, request, db, None)
                self.assertEqual(exc.exception.status_code, 403)

            # Referer fallback compares parsed origins, not prefixes.
            self.assertEqual(
                record_impression(body, request_with_cookie(origin=None, referer="https://mablytic.web.app/home"), db, user).ad_id,
                delivered[0]["id"],
            )

    def test_origin_defaults_are_environment_specific_and_wildcards_are_rejected(self):
        with patch.dict(os.environ, {"MABLYTIC_ENV": "production"}, clear=False):
            os.environ.pop("MABLYTIC_ALLOWED_ORIGINS", None)
            production = _load_allowed_origins()
        self.assertIn("https://mablytic.web.app", production)
        self.assertNotIn("http://localhost:5173", production)

        with patch.dict(os.environ, {"MABLYTIC_ENV": "development"}, clear=False):
            os.environ.pop("MABLYTIC_ALLOWED_ORIGINS", None)
            development = _load_allowed_origins()
        self.assertIn("http://localhost:5173", development)
        self.assertIn("https://mablytic.web.app", development)

        with patch.dict(
            os.environ,
            {
                "MABLYTIC_ENV": "production",
                "MABLYTIC_ALLOWED_ORIGINS": " https://custom.example ",
            },
            clear=False,
        ):
            self.assertEqual(_load_allowed_origins(), frozenset({"https://custom.example"}))

        for origin in ("http://localhost:5173", "http://127.0.0.1:5173", "http://[::1]:5173"):
            with patch.dict(
                os.environ,
                {"MABLYTIC_ENV": "production", "MABLYTIC_ALLOWED_ORIGINS": origin},
                clear=False,
            ):
                with self.assertRaises(RuntimeError):
                    _load_allowed_origins()

        for environment in (" DeVeLoPmEnT ", "TEST"):
            with patch.dict(
                os.environ,
                {"MABLYTIC_ENV": environment, "MABLYTIC_ALLOWED_ORIGINS": " http://localhost:5173 "},
                clear=False,
            ):
                self.assertEqual(_load_allowed_origins(), frozenset({"http://localhost:5173"}))

        with patch.dict(os.environ, {"MABLYTIC_ALLOWED_ORIGINS": "*"}, clear=False):
            with self.assertRaises(RuntimeError):
                _load_allowed_origins()

        cors = next(
            middleware for middleware in main_app.app.user_middleware
            if middleware.cls.__name__ == "CORSMiddleware"
        )
        self.assertEqual(set(cors.kwargs["allow_origins"]), TRACKING_ALLOWED_ORIGINS)
        self.assertTrue(cors.kwargs["allow_credentials"])

    def test_overview_with_no_ads_has_empty_top_ads_and_compatible_fields(self):
        with self.Session() as db:
            db.query(models.Ad).delete(synchronize_session=False)
            db.commit()
            overview = admin_overview(days=14, db=db, admin=db.get(models.User, self.alice_id))

            self.assertEqual(overview["top_ads"], [])
            self.assertIn("totals", overview)
            self.assertIn("daily", overview)
            self.assertIn("campaigns", overview)
            self.assertIn("system", overview)

    def test_valid_bearer_can_omit_origin_without_anonymous_cookie(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            token = create_access_token(user)
            _validate_tracking_origin(
                request_with_cookie(origin=None, authorization=f"Bearer {token}"),
                user,
            )

    def test_anonymous_token_expiry_and_tamper_checks(self):
        token = _new_anonymous_session_id()
        self.assertTrue(_valid_anonymous_session_id(token))
        random_part, _, _, _ = token.split(".")
        now = int(time.time())
        expired_payload = f"{random_part}.{now - ANONYMOUS_SESSION_MAX_AGE - 1}.{now - 1}"
        expired = f"{expired_payload}.{_anonymous_session_signature(expired_payload)}"
        self.assertFalse(_valid_anonymous_session_id(expired))
        future_payload = f"{random_part}.{now + 3600}.{now + 3600 + ANONYMOUS_SESSION_MAX_AGE}"
        future = f"{future_payload}.{_anonymous_session_signature(future_payload)}"
        self.assertFalse(_valid_anonymous_session_id(future))
        too_long_payload = f"{random_part}.{now}.{now + ANONYMOUS_SESSION_MAX_AGE + 1}"
        too_long = f"{too_long_payload}.{_anonymous_session_signature(too_long_payload)}"
        self.assertFalse(_valid_anonymous_session_id(too_long))
        for issued_at, expires_at in (
            (f"0{now}", str(now + ANONYMOUS_SESSION_MAX_AGE)),
            (f"+{now}", str(now + ANONYMOUS_SESSION_MAX_AGE)),
            (f"-{now}", str(now + ANONYMOUS_SESSION_MAX_AGE)),
            (f" {now}", str(now + ANONYMOUS_SESSION_MAX_AGE)),
            (f"{now}.0", str(now + ANONYMOUS_SESSION_MAX_AGE)),
        ):
            payload = f"{random_part}.{issued_at}.{expires_at}"
            signed = f"{payload}.{_anonymous_session_signature(payload)}"
            self.assertFalse(_valid_anonymous_session_id(signed))
        self.assertFalse(_valid_anonymous_session_id(token[:-1] + ("A" if token[-1] != "A" else "B")))
        self.assertFalse(_valid_anonymous_session_id(token[:-1] + ("A" if token[-1] != "A" else "B")))

    def test_invalid_bearer_credentials_do_not_downgrade_to_anonymous(self):
        with self.Session() as db:
            for header, credentials in (
                ("Basic not-bearer", None),
                ("Bearer invalid", HTTPAuthorizationCredentials(scheme="Bearer", credentials="invalid")),
            ):
                request = request_with_cookie(authorization=header)
                with self.assertRaises(HTTPException) as exc:
                    get_optional_current_user(request, credentials, db)
                self.assertEqual(exc.exception.status_code, 401)

    def test_legacy_click_requires_impression_and_historical_click_is_excluded(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            ad = db.query(models.Ad).first()
            with self.assertRaises(HTTPException) as exc:
                log_interaction(
                    schemas.InteractionCreate(
                        user_id=user.id, ad_id=ad.id, interaction_type="click"
                    ),
                    db,
                    user,
                )
            self.assertEqual(exc.exception.status_code, 409)

            db.add(
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    attribution_source=None,
                )
            )
            db.add(
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="view",
                    attribution_source="legacy",
                )
            )
            db.commit()
            views, clicks = ThompsonSamplingBandit(db).get_ad_stats(ad)
            self.assertEqual((views, clicks), (1, 0))

    def test_reporting_populations_keep_historical_clicks_out_of_attributed_ctr(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            ad, other_ad = db.query(models.Ad).order_by(models.Ad.id).all()
            decision = models.RecommendationDecision(
                decision_id="reporting-decision",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=ad.id,
                placement="banner",
                position=0,
            )
            impression = models.AdImpression(
                impression_id="reporting-impression",
                decision_id=decision.decision_id,
                ad_id=ad.id,
                user_id=user.id,
                placement="banner",
            )
            mismatched_decision = models.RecommendationDecision(
                decision_id="mismatched-decision",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=ad.id,
                placement="banner",
                position=1,
            )
            mismatched_impression = models.AdImpression(
                impression_id="mismatched-impression",
                decision_id=mismatched_decision.decision_id,
                ad_id=other_ad.id,
                user_id=user.id,
                placement="banner",
            )
            invalid_impression = models.AdImpression(
                impression_id="invalid-impression",
                decision_id="missing-decision",
                ad_id=ad.id,
                user_id=user.id,
                placement="banner",
            )
            db.add_all([
                decision,
                impression,
                mismatched_decision,
                mismatched_impression,
                invalid_impression,
                models.Interaction(
                    user_id=user.id, ad_id=ad.id, interaction_type="view",
                    impression_id=impression.impression_id, attribution_source="impression",
                ),
                models.Interaction(
                    user_id=user.id, ad_id=ad.id, interaction_type="click",
                    impression_id=impression.impression_id, attribution_source="impression",
                ),
                models.Interaction(
                    user_id=user.id, ad_id=ad.id, interaction_type="click",
                    impression_id=mismatched_impression.impression_id, attribution_source="impression",
                ),
                models.Interaction(
                    user_id=user.id, ad_id=ad.id, interaction_type="click",
                    impression_id=invalid_impression.impression_id, attribution_source="impression",
                ),
                models.Interaction(
                    user_id=user.id, ad_id=ad.id, interaction_type="click",
                    attribution_source=None,
                ),
                models.Interaction(
                    user_id=user.id, ad_id=ad.id, interaction_type="view",
                    attribution_source="legacy",
                ),
            ])
            db.commit()
            self.assertEqual(_ad_stats(db)[ad.id], (1, 1))
            self.assertEqual(_ad_stats(db).get(other_ad.id, (0, 0)), (0, 0))
            self.assertEqual(_legacy_ad_stats(db)[ad.id], (1, 1))
            attributed_views, attributed_clicks = _ad_stats(db)[ad.id]
            self.assertEqual(attributed_clicks / attributed_views, 1.0)

    def test_user_and_daily_attributed_analytics_share_valid_decision_population(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            ad = db.query(models.Ad).first()
            decision = models.RecommendationDecision(
                decision_id="analytics-valid-decision",
                model_name="thompson_sampling",
                model_version="1",
                user_id=user.id,
                ad_id=ad.id,
                placement="banner",
                position=0,
            )
            valid_impression = models.AdImpression(
                impression_id="analytics-valid-impression",
                decision_id=decision.decision_id,
                ad_id=ad.id,
                user_id=user.id,
                placement="banner",
            )
            invalid_impression = models.AdImpression(
                impression_id="analytics-invalid-impression",
                decision_id="missing-analytics-decision",
                ad_id=ad.id,
                user_id=user.id,
                placement="banner",
            )
            db.add_all([
                decision,
                valid_impression,
                invalid_impression,
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    impression_id=valid_impression.impression_id,
                    attribution_source="impression",
                ),
                models.Interaction(
                    user_id=user.id,
                    ad_id=ad.id,
                    interaction_type="click",
                    impression_id=invalid_impression.impression_id,
                    attribution_source="impression",
                ),
            ])
            db.commit()

            user_metrics = get_user_analytics(user.id, db, user)
            overview = admin_overview(days=14, db=db, admin=user)

            self.assertEqual((user_metrics["attributed_impressions"], user_metrics["attributed_clicks"]), (1, 1))
            self.assertEqual(user_metrics["metric_population"], "attributed")
            self.assertEqual(sum(day["views"] for day in overview["daily"]), 1)
            self.assertEqual(sum(day["clicks"] for day in overview["daily"]), 1)
            self.assertEqual(overview["totals"]["metric_population"], "attributed")
            self.assertTrue(all(row["metric_population"] == "attributed" for row in overview["top_ads"]))

            dashboard = get_dashboard_stats(db, user)
            ad_rows = get_ad_analytics(db, user)
            ad_detail = get_ad_analytics_by_id(ad.id, db, user)
            targeting = admin_targeting(db, user)
            campaign = _campaign_out(ad.campaign, _ad_stats(db))

            self.assertEqual((dashboard["attributed_impressions"], dashboard["attributed_clicks"]), (1, 1))
            self.assertEqual((ad_rows[0]["attributed_impressions"], ad_rows[0]["attributed_clicks"]), (1, 1))
            self.assertEqual(ad_rows[0]["metric_population"], "attributed")
            self.assertEqual((ad_detail["attributed_impressions"], ad_detail["attributed_clicks"]), (1, 1))
            self.assertEqual(ad_detail["metric_population"], "attributed")
            tech = next(row for row in targeting["categories"] if row["category"] == "tech")
            self.assertEqual((tech["attributed_impressions"], tech["attributed_clicks"]), (1, 1))
            self.assertEqual(campaign.metric_population, "attributed")
            self.assertEqual((campaign.attributed_impressions, campaign.attributed_clicks), (1, 1))

    def _run_concurrent(self, callback, needle: str):
        barrier = threading.Barrier(2)

        def before_cursor_execute(_conn, _cursor, statement, *_args):
            if needle in statement:
                barrier.wait(timeout=10)

        event.listen(self.engine, "before_cursor_execute", before_cursor_execute)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(callback), pool.submit(callback)]
                return [future.result(timeout=20) for future in futures]
        finally:
            event.remove(self.engine, "before_cursor_execute", before_cursor_execute)

    def test_concurrent_impressions_are_idempotent_across_sessions(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            decision_id, ad_id = delivered[0]["decision_id"], delivered[0]["id"]

        def submit():
            with self.Session() as db:
                return record_impression(
                    schemas.ImpressionCreate(decision_id=decision_id, ad_id=ad_id),
                    request_with_cookie(), db, db.get(models.User, self.alice_id),
                ).impression_id

        results = self._run_concurrent(submit, "INSERT INTO ad_impressions")
        self.assertEqual(len(set(results)), 1)
        with self.Session() as db:
            self.assertEqual(db.query(models.AdImpression).filter_by(decision_id=decision_id).count(), 1)
            self.assertEqual(db.query(models.Interaction).filter_by(interaction_type="view").count(), 1)

    def test_concurrent_clicks_are_idempotent_across_sessions(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            impression = record_impression(
                schemas.ImpressionCreate(
                    decision_id=delivered[0]["decision_id"], ad_id=delivered[0]["id"]
                ),
                request_with_cookie(), db, user,
            )
            impression_id, ad_id = impression.impression_id, impression.ad_id

        def submit():
            with self.Session() as db:
                return record_click(
                    schemas.ClickCreate(impression_id=impression_id, ad_id=ad_id),
                    request_with_cookie(), db, db.get(models.User, self.alice_id),
                ).click_id

        results = self._run_concurrent(submit, "INSERT INTO interactions")
        self.assertEqual(len(set(results)), 1)
        with self.Session() as db:
            self.assertEqual(
                db.query(models.Interaction)
                .filter_by(impression_id=impression_id, interaction_type="click")
                .count(),
                1,
            )

    def test_invalid_and_cross_user_attribution_is_rejected(self):
        with self.Session() as db:
            user = db.get(models.User, self.alice_id)
            with patch.object(ThompsonSamplingBandit, "choose", autospec=True, side_effect=lambda _, ads: ads[0]):
                delivered = serve_ads_batch(self.alice_id, 1, "banner", "", db, user, request_with_cookie())
            body = schemas.ImpressionCreate(decision_id=delivered[0]["decision_id"], ad_id=delivered[0]["id"])
            with self.assertRaises(HTTPException):
                record_impression(body, request_with_cookie(), db, db.get(models.User, self.bob_id))
            with self.assertRaises(HTTPException):
                record_impression(schemas.ImpressionCreate(decision_id="missing", ad_id=delivered[0]["id"]), request_with_cookie(), db, user)


if __name__ == "__main__":
    unittest.main()
