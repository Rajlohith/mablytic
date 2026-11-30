"""HTTP-level tests for the multi-placement ad delivery endpoints."""

import asyncio
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

import httpx
import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "isolated-batch-http-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/batch-http.db")
os.environ.setdefault("NEWS_AUTO_REFRESH", "0")

import main
import models
from auth import JWT_ALGORITHM, JWT_SECRET, create_access_token
from database import Base, get_db


class BatchHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(
            f"sqlite:///{tempfile.mkdtemp()}/fixture.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(bind=cls.engine)
        cls.Session = sessionmaker(bind=cls.engine, autoflush=False)

        def override_get_db():
            with cls.Session() as db:
                yield db

        # Keep the application dependency bound to this throwaway database
        # without changing the process-wide production session factory.
        cls._override_get_db = override_get_db
        main.app.dependency_overrides[get_db] = override_get_db

        with cls.Session() as db:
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
            cls.user_id = user.id
            cls.other_id = other.id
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
        main.app.dependency_overrides.pop(get_db, None)
        cls.engine.dispose()

    def request(self, method, path, **kwargs):
        async def send():
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)

        return asyncio.run(send())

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
