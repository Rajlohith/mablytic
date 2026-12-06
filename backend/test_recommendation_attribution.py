"""Tests for recommendation decision, impression, and click attribution."""

import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request
from starlette.responses import Response

os.environ.setdefault("MABLYTIC_JWT_SECRET", "attribution-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models
import schemas
from auth import create_access_token, get_optional_current_user
from ad_serving import ThompsonSamplingBandit
from database import Base
from main import (
    get_ad_analytics,
    get_ad_analytics_by_id,
    get_dashboard_stats,
    get_user_analytics,
    log_interaction,
)
from routes_v4 import (
    ANONYMOUS_SESSION_COOKIE,
    ANONYMOUS_SESSION_MAX_AGE,
    _anonymous_session_signature,
    _ad_stats,
    _legacy_ad_stats,
    _campaign_out,
    _validate_tracking_origin,
    _new_anonymous_session_id,
    _valid_anonymous_session_id,
    public_ads_batch,
    record_click,
    record_impression,
    serve_ads_batch,
    serve_ads_batch_multi,
    admin_overview,
    admin_targeting,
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
