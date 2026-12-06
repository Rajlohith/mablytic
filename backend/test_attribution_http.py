"""Real-HTTP attribution, authentication, CORS, and lifespan tests."""

import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

import jwt

os.environ["MABLYTIC_JWT_SECRET"] = "http-attribution-test-secret-32-bytes"
TEST_DATABASE_URL = f"sqlite:///{tempfile.mkdtemp()}/http.db"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["NEWS_AUTO_REFRESH"] = "0"
os.environ["MABLYTIC_SEED_DEMO"] = "0"

import auth
import main
import models
import news_ingest
import schemas
from database import Base, get_db
from http_test_harness import UvicornTestServer


class AttributionHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = UvicornTestServer(
            main.app,
            get_db,
            Base,
            database_url=TEST_DATABASE_URL,
            cleanup_database=True,
        )
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.server.reset_database()
        self.client = self.server.client()
        with self.server.Session() as db:
            campaign = models.Campaign(name="HTTP attribution campaign", status="active")
            alice = models.User(
                username="http-alice",
                password_hash=auth.hash_password("AlicePass1!"),
                email="http-alice@example.test",
                preferences="tech",
            )
            bob = models.User(
                username="http-bob",
                password_hash=auth.hash_password("BobPass1!"),
                email="http-bob@example.test",
                preferences="food",
            )
            db.add_all([campaign, alice, bob])
            db.flush()
            ad = models.Ad(
                title="HTTP attribution ad",
                content="content",
                category="tech",
                variant="A",
                placement="banner",
                status="active",
                campaign_id=campaign.id,
            )
            db.add(ad)
            db.commit()
            self.alice_id, self.bob_id, self.ad_id = alice.id, bob.id, ad.id

    def tearDown(self):
        self.client.close()

    def token(self, user_id):
        with self.server.Session() as db:
            return auth.create_access_token(db.get(models.User, user_id))

    def anonymous_decision(self):
        response = self.client.get("/public/ads?placement=banner&count=1")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("mablytic_anonymous_session", response.cookies)
        set_cookie = response.headers["set-cookie"]
        self.assertIn("Secure", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("samesite=none", set_cookie.lower())
        self.assertIn("Max-Age=2592000", set_cookie)
        # Plain loopback HTTP cannot exercise browser persistence of a Secure
        # cookie. This explicit test-only bridge is not a browser persistence
        # assertion; the attributes above are the production-cookie checks.
        self.client.cookies.set(
            "mablytic_anonymous_session",
            response.cookies["mablytic_anonymous_session"],
            domain="127.0.0.1",
            path="/",
        )
        return response.json()[0]

    def authenticated_decision(self, user_id=None):
        user_id = user_id or self.alice_id
        response = self.client.get(
            f"/serve-ads/{user_id}?placement=banner&count=1",
            headers={"Authorization": f"Bearer {self.token(user_id)}"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()[0], self.token(user_id)

    def impression(self, decision, *, headers=None):
        return self.client.post(
            "/impressions/",
            json={"decision_id": decision["decision_id"], "ad_id": decision["id"]},
            headers=headers,
        )

    def test_lifespan_started_and_health_is_http_reachable(self):
        self.assertTrue(self.server.started)
        self.assertFalse(news_ingest.get_status()["auto_refresh"])
        self.assertFalse(news_ingest._loop_started)
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_cors_preflight_approved_and_rejected(self):
        approved = self.client.options(
            "/impressions/",
            headers={
                "Origin": "https://mablytic.web.app",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.headers["access-control-allow-origin"], "https://mablytic.web.app")
        self.assertEqual(approved.headers["access-control-allow-credentials"], "true")

        rejected = self.client.options(
            "/impressions/",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertNotIn("access-control-allow-origin", rejected.headers)

    def test_origin_and_referer_rules_over_real_http(self):
        decision = self.anonymous_decision()
        approved = self.impression(decision, headers={"Origin": "https://mablytic.web.app"})
        self.assertEqual(approved.status_code, 200, approved.text)

        missing = self.impression(decision)
        self.assertEqual(missing.status_code, 403)

        referer = self.impression(
            decision,
            headers={"Referer": "https://mablytic.web.app/articles/story"},
        )
        self.assertEqual(referer.status_code, 200, referer.text)

        invalid_origin = self.impression(
            decision,
            headers={
                "Origin": "https://evil.example",
                "Referer": "https://mablytic.web.app/articles/story",
            },
        )
        self.assertEqual(invalid_origin.status_code, 403)

    def test_bearer_authentication_and_no_origin_policy(self):
        decision, token = self.authenticated_decision()
        response = self.impression(decision, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 200, response.text)

        for value in (
            "Basic not-bearer",
            "Bearer invalid-token",
            "Bearer",
        ):
            response = self.client.get(
                f"/serve-ads/{self.alice_id}?placement=banner&count=1",
                headers={"Authorization": value},
            )
            self.assertEqual(response.status_code, 401, value)

        expired = jwt.encode(
            {
                "sub": str(self.alice_id),
                "iat": datetime.now(UTC) - timedelta(hours=2),
                "exp": datetime.now(UTC) - timedelta(hours=1),
            },
            auth.JWT_SECRET,
            algorithm=auth.JWT_ALGORITHM,
        )
        self.assertEqual(
            self.client.get(
                f"/serve-ads/{self.alice_id}?placement=banner&count=1",
                headers={"Authorization": f"Bearer {expired}"},
            ).status_code,
            401,
        )
        unknown = jwt.encode(
            {"sub": "999999", "iat": datetime.now(UTC), "exp": datetime.now(UTC) + timedelta(minutes=5)},
            auth.JWT_SECRET,
            algorithm=auth.JWT_ALGORITHM,
        )
        self.assertEqual(
            self.client.get(
                f"/serve-ads/{self.alice_id}?placement=banner&count=1",
                headers={"Authorization": f"Bearer {unknown}"},
            ).status_code,
            401,
        )

    def test_invalid_bearer_cannot_downgrade_valid_anonymous_cookie(self):
        decision = self.anonymous_decision()
        response = self.impression(
            decision,
            headers={
                "Origin": "https://mablytic.web.app",
                "Authorization": "Bearer invalid-token",
            },
        )
        self.assertEqual(response.status_code, 401)

    def test_anonymous_impression_click_and_duplicate_protection(self):
        decision = self.anonymous_decision()
        headers = {"Origin": "https://mablytic.web.app"}
        first = self.impression(decision, headers=headers)
        duplicate = self.impression(decision, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertEqual(first.json()["impression_id"], duplicate.json()["impression_id"])

        body = {"impression_id": first.json()["impression_id"], "ad_id": decision["id"]}
        click = self.client.post("/clicks/", json=body, headers=headers)
        duplicate_click = self.client.post("/clicks/", json=body, headers=headers)
        self.assertEqual(click.status_code, 200, click.text)
        self.assertEqual(duplicate_click.status_code, 200, duplicate_click.text)
        self.assertEqual(click.json()["click_id"], duplicate_click.json()["click_id"])

        with self.server.Session() as db:
            self.assertEqual(db.query(models.AdImpression).count(), 1)
            self.assertEqual(db.query(models.Interaction).filter_by(interaction_type="view").count(), 1)
            self.assertEqual(db.query(models.Interaction).filter_by(interaction_type="click").count(), 1)

    def test_cross_session_cross_user_and_invalid_ids_are_rejected(self):
        decision = self.anonymous_decision()
        second_client = self.server.client()
        try:
            second_client.get("/public/ads?placement=banner&count=1")
            response = second_client.post(
                "/impressions/",
                json={"decision_id": decision["decision_id"], "ad_id": decision["id"]},
                headers={"Origin": "https://mablytic.web.app"},
            )
            self.assertEqual(response.status_code, 403)
        finally:
            second_client.close()

        bob_client = self.server.client()
        try:
            response = bob_client.post(
                "/impressions/",
                json={"decision_id": decision["decision_id"], "ad_id": decision["id"]},
                headers={
                    "Origin": "https://mablytic.web.app",
                    "Authorization": f"Bearer {self.token(self.bob_id)}",
                },
            )
            self.assertEqual(response.status_code, 403)
        finally:
            bob_client.close()
        self.assertEqual(
            self.client.post(
                "/impressions/",
                json={"decision_id": "missing-decision", "ad_id": self.ad_id},
                headers={"Origin": "https://mablytic.web.app"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/clicks/",
                json={"impression_id": "missing-impression", "ad_id": self.ad_id},
                headers={"Origin": "https://mablytic.web.app"},
            ).status_code,
            404,
        )

    def test_anonymous_decision_can_be_attributed_after_login(self):
        decision = self.anonymous_decision()
        login = self.client.post(
            "/auth/login",
            json={"username": "http-alice", "password": "AlicePass1!"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        response = self.impression(
            decision,
            headers={
                "Origin": "https://mablytic.web.app",
                "Authorization": f"Bearer {login.json()['access_token']}",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["user_id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
