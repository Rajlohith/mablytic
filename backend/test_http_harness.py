"""Smoke tests proving the real-Uvicorn harness handles sync dependencies."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

os.environ["MABLYTIC_JWT_SECRET"] = "http-harness-test-secret-32-bytes"
TEST_DATABASE_URL = f"sqlite:///{tempfile.mkdtemp()}/harness.db"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["NEWS_AUTO_REFRESH"] = "0"

from fastapi import Depends, FastAPI

from database import Base, get_db
from http_test_harness import UvicornTestServer


class HttpHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = FastAPI()
        cls.lifecycle = []
        cls.database_directory = Path(TEST_DATABASE_URL.removeprefix("sqlite:///")).parent
        cls.previous_override = object()
        cls.app.dependency_overrides[get_db] = cls.previous_override

        @cls.app.on_event("startup")
        def startup_marker():
            cls.lifecycle.append("startup")

        @cls.app.on_event("shutdown")
        def shutdown_marker():
            cls.lifecycle.append("shutdown")

        @cls.app.get("/health")
        def health():
            return {"status": "ok"}

        def dependency():
            return 1

        def generator_dependency():
            yield 2

        @cls.app.get("/sync")
        def sync_endpoint(value=Depends(dependency)):
            return {"value": value}

        @cls.app.get("/sync-generator")
        def sync_generator_endpoint(value=Depends(generator_dependency)):
            return {"value": value}

        cls.server = UvicornTestServer(
            cls.app,
            get_db,
            Base,
            database_url=TEST_DATABASE_URL,
            cleanup_database=True,
        )
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        if cls.lifecycle != ["startup", "shutdown"]:
            raise AssertionError(f"Unexpected lifecycle events: {cls.lifecycle!r}")
        if cls.app.dependency_overrides.get(get_db) is not cls.previous_override:
            raise AssertionError("Existing dependency override was not restored")
        if cls.database_directory.exists():
            raise AssertionError("Harness-owned temporary database was not removed")

    def request(self, path):
        with self.server.client(timeout=2) as client:
            return client.get(path)

    def test_sync_dependency_over_real_http(self):
        response = self.request("/sync")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"value": 1})

    def test_sync_generator_dependency_over_real_http(self):
        response = self.request("/sync-generator")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"value": 2})

    def test_sequential_requests(self):
        self.assertEqual([self.request("/sync").status_code for _ in range(3)], [200, 200, 200])

    def test_concurrent_requests(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: self.request("/sync").status_code, range(4)))
        self.assertEqual(statuses, [200, 200, 200, 200])

    def test_health_failure_cleans_up_server_and_override(self):
        app = FastAPI()
        server = UvicornTestServer(app, get_db, Base)
        with self.assertRaises(httpx.HTTPStatusError):
            server.start(startup_timeout=3)
        self.assertTrue(server.shutdown_complete)
        self.assertFalse(server._thread.is_alive())
        self.assertNotIn(get_db, app.dependency_overrides)


if __name__ == "__main__":
    unittest.main(verbosity=2)
