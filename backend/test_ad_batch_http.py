"""HTTP-level tests for the multi-placement ad delivery endpoints."""

import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

import jwt

os.environ["MABLYTIC_JWT_SECRET"] = "isolated-batch-http-secret"
TEST_DATABASE_URL = f"sqlite:///{tempfile.mkdtemp()}/batch-http.db"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["NEWS_AUTO_REFRESH"] = "0"
os.environ["MABLYTIC_SEED_DEMO"] = "0"

import main
import models
from auth import JWT_ALGORITHM, JWT_SECRET, create_access_token
from database import Base, get_db
from http_test_harness import UvicornTestServer


class BatchHttpTests(unittest.TestCase):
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
        cls.engine = cls.server.engine
        cls.Session = cls.server.Session

    def setUp(self):
        self.server.reset_database()
        with self.Session() as db:
            campaign = models.Campaign(name="HTTP batch campaign", status="active")
            user = models.User(
                username="http-reader",
                password_hash="test-only",
                email="http-reader@example.test",
                preferences="tech",
            )
            other = models.User(
                username="http-other",
                password_hash="test-only",
                email="http-other@example.test",
                preferences="food",
            )
            db.add_all([campaign, user, other])
            db.flush()
            self.user_id = user.id
            self.other_id = other.id
            db.add(
                models.Ad(
                    title="Banner technology ad",
                    content="content",
                    category="tech",
                    variant="A",
                    placement="banner",
                    status="active",
                    campaign_id=campaign.id,
                )
            )
            db.commit()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def request(self, method, path, **kwargs):
        with self.server.client() as client:
            return client.request(method, path, **kwargs)

    def token(self, user_id):
        return create_access_token(models.User(id=user_id))

    def test_public_batch_serializes_multiple_placements_and_empty_result(self):
        response = self.request(
            "POST",
            "/public/ads/batch",
            json={
                "placements": {
                    "banner": {"count": 1, "exclude_ids": []},
                    "feed": {"count": 2, "exclude_ids": []},
                }
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {"placements"})
        self.assertEqual(len(body["placements"]["banner"]), 1)
        self.assertEqual(body["placements"]["banner"][0]["category"], "tech")
        self.assertEqual(body["placements"]["feed"], [])
        self.assertEqual(body["placements"]["banner"][0]["placement"], "banner")

    def test_batch_persists_placement_local_decisions(self):
        with self.Session() as db:
            campaign = db.query(models.Campaign).one()
            db.add(
                models.Ad(
                    title="Any-placement batch ad",
                    content="content",
                    category="tech",
                    variant="A",
                    placement="any",
                    status="active",
                    campaign_id=campaign.id,
                )
            )
            db.commit()

        response = self.request(
            "POST",
            "/public/ads/batch",
            json={
                "placements": {
                    "sidebar": {"count": 1, "exclude_ids": []},
                    "inline": {"count": 1, "exclude_ids": []},
                }
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()["placements"]
        returned = [body[placement][0] for placement in ("sidebar", "inline")]
        self.assertEqual(returned[0]["id"], returned[1]["id"])
        self.assertTrue(all(ad.get("decision_id") for ad in returned))

        with self.Session() as db:
            decisions = [
                db.query(models.RecommendationDecision)
                .filter_by(decision_id=ad["decision_id"])
                .one()
                for ad in returned
            ]
            self.assertEqual(len({decision.decision_id for decision in decisions}), 2)
            self.assertEqual([decision.placement for decision in decisions], ["sidebar", "inline"])
            self.assertEqual([decision.position for decision in decisions], [0, 0])
            self.assertTrue(all(decision.user_id is None for decision in decisions))
            self.assertTrue(all(decision.anonymous_session_id for decision in decisions))

    def test_personalized_batch_accepts_valid_token_and_preserves_authorization(self):
        headers = {"Authorization": f"Bearer {self.token(self.user_id)}"}
        response = self.request(
            "POST",
            f"/serve-ads/{self.user_id}/batch",
            headers=headers,
            json={"placements": {"banner": {"count": 1, "exclude_ids": []}}},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["placements"]["banner"][0]["category"], "tech")

        self.assertEqual(
            self.request(
                "POST",
                f"/serve-ads/{self.user_id}/batch",
                json={"placements": {"banner": {"count": 1, "exclude_ids": []}}},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.request(
                "POST",
                f"/serve-ads/{self.user_id}/batch",
                headers={"Authorization": "Bearer invalid-token"},
                json={"placements": {"banner": {"count": 1, "exclude_ids": []}}},
            ).status_code,
            401,
        )
        expired = jwt.encode(
            {
                "sub": str(self.user_id),
                "iat": datetime.now(UTC) - timedelta(hours=2),
                "exp": datetime.now(UTC) - timedelta(hours=1),
            },
            JWT_SECRET,
            algorithm=JWT_ALGORITHM,
        )
        self.assertEqual(
            self.request(
                "POST",
                f"/serve-ads/{self.user_id}/batch",
                headers={"Authorization": f"Bearer {expired}"},
                json={"placements": {"banner": {"count": 1, "exclude_ids": []}}},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.request(
                "POST",
                f"/serve-ads/{self.user_id}/batch",
                headers={"Authorization": f"Bearer {self.token(self.other_id)}"},
                json={"placements": {"banner": {"count": 1, "exclude_ids": []}}},
            ).status_code,
            403,
        )

    def test_batch_request_validation(self):
        cases = [
            {"placements": {"unknown": {"count": 1, "exclude_ids": []}}},
            {"placements": {"banner": {"count": 0, "exclude_ids": []}}},
            {"placements": {"banner": {"count": -1, "exclude_ids": []}}},
            {"placements": {"banner": {"count": 1, "exclude_ids": [0]}}},
            {"placements": {"banner": {"count": 1, "exclude_ids": [-3]}}},
            {"placements": {}},
            {"placements": {"banner": "malformed"}},
            {},
        ]
        for body in cases:
            with self.subTest(body=body):
                response = self.request("POST", "/public/ads/batch", json=body)
                self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
