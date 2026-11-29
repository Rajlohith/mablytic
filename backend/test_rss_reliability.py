"""Offline tests for RSS-only HTTP retry behavior."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from email.utils import format_datetime
from unittest import mock

import httpx

os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/rss-reliability.db")
os.environ.setdefault("MABLYTIC_JWT_SECRET", "rss-reliability-test-secret")
os.environ.setdefault("NEWS_AUTO_REFRESH", "0")

import news_ingest as ni
from database import Base, engine

Base.metadata.create_all(bind=engine)


RSS_XML = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Test feed</title>
<item><title>Reliable story</title><description>Summary.</description>
<link>https://example.test/story</link><pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""


class RSSReliabilityTests(unittest.TestCase):
    def client_for(self, outcomes):
        remaining = iter(outcomes)

        def handler(request):
            outcome = next(remaining)
            if isinstance(outcome, Exception):
                raise outcome
            return httpx.Response(
                outcome[0],
                headers=outcome[1] if len(outcome) > 1 else {},
                content=outcome[2] if len(outcome) > 2 else b"",
                request=request,
            )

        return httpx.Client(transport=httpx.MockTransport(handler))

    def fetch_one(self, client):
        return ni.fetch_rss(
            client,
            "World",
            "Test",
            "https://example.test/feed.xml",
            datetime(2026, 11, 30, 12, tzinfo=UTC),
        )

    def test_timeout_then_success(self):
        with self.client_for(
            [
                httpx.ReadTimeout("timed out"),
                (200, {}, RSS_XML.encode()),
            ]
        ) as client, mock.patch.object(ni.time, "sleep") as sleep:
            items, errors = self.fetch_one(client)
        self.assertEqual(len(items), 1)
        self.assertEqual(errors, [])
        sleep.assert_called_once()

    def test_network_error_then_success(self):
        with self.client_for(
            [
                httpx.ConnectError("connection failed"),
                (200, {}, RSS_XML.encode()),
            ]
        ) as client, mock.patch.object(ni.time, "sleep"):
            items, _ = self.fetch_one(client)
        self.assertEqual(len(items), 1)

    def test_transient_statuses_retry(self):
        for status in (408, 500):
            with self.subTest(status=status):
                with self.client_for(
                    [(status, {}, b""), (200, {}, RSS_XML.encode())]
                ) as client, mock.patch.object(ni.time, "sleep") as sleep:
                    with mock.patch.dict(os.environ, {"RSS_MAX_RETRIES": "1"}):
                        items, _ = self.fetch_one(client)
                self.assertEqual(len(items), 1)
                sleep.assert_called_once()

    def test_429_retry_after_is_bounded(self):
        with self.client_for(
            [(429, {"Retry-After": "9"}, b""), (200, {}, RSS_XML.encode())]
        ) as client, mock.patch.object(ni.time, "sleep") as sleep:
            with mock.patch.dict(
                os.environ,
                {"RSS_MAX_RETRIES": "1", "RSS_BACKOFF_MAX_SECONDS": "3"},
            ):
                self.fetch_one(client)
        sleep.assert_called_once_with(3.0)

    def test_503_http_date_retry_after(self):
        retry_at = format_datetime(datetime.now(UTC), usegmt=True)
        with self.client_for(
            [(503, {"Retry-After": retry_at}, b""), (200, {}, RSS_XML.encode())]
        ) as client, mock.patch.object(ni.time, "sleep") as sleep:
            with mock.patch.dict(os.environ, {"RSS_MAX_RETRIES": "1"}):
                self.fetch_one(client)
        sleep.assert_called_once()
        self.assertGreaterEqual(sleep.call_args.args[0], 0)

    def test_invalid_retry_after_uses_bounded_backoff(self):
        with self.client_for(
            [(503, {"Retry-After": "not-a-delay"}, b""), (200, {}, RSS_XML.encode())]
        ) as client, mock.patch.object(ni.time, "sleep") as sleep, mock.patch.object(
            ni.random, "uniform", return_value=0.0
        ):
            with mock.patch.dict(
                os.environ,
                {
                    "RSS_MAX_RETRIES": "1",
                    "RSS_BACKOFF_BASE_SECONDS": "2",
                    "RSS_BACKOFF_MAX_SECONDS": "3",
                },
            ):
                self.fetch_one(client)
        sleep.assert_called_once_with(2.0)

    def test_permanent_404_is_not_retried(self):
        with self.client_for([(404, {}, b"not found")]) as client, mock.patch.object(
            ni.time, "sleep"
        ) as sleep:
            with self.assertRaises(httpx.HTTPStatusError):
                self.fetch_one(client)
        sleep.assert_not_called()

    def test_retry_exhaustion_raises_after_initial_plus_retries(self):
        outcomes = [(500, {}, b"")] * 3
        with self.client_for(outcomes) as client, mock.patch.object(ni.time, "sleep") as sleep:
            with mock.patch.dict(os.environ, {"RSS_MAX_RETRIES": "2"}):
                with self.assertRaises(httpx.HTTPStatusError):
                    self.fetch_one(client)
        self.assertEqual(sleep.call_count, 2)

    def test_backoff_and_jitter_are_bounded(self):
        with mock.patch.dict(
            os.environ,
            {"RSS_BACKOFF_BASE_SECONDS": "2", "RSS_BACKOFF_MAX_SECONDS": "5"},
        ), mock.patch.object(ni.random, "uniform", return_value=0.5):
            self.assertEqual(ni._rss_backoff_delay(None, 1), 2.5)
            self.assertEqual(ni._rss_backoff_delay(None, 4), 5.0)

    def test_one_feed_can_exhaust_retries_while_another_succeeds(self):
        feeds = [
            ("World", "Broken", "https://example.test/broken.xml"),
            ("Technology", "Good", "https://example.test/good.xml"),
        ]
        calls = {"broken": 0, "good": 0}

        def handler(request):
            if request.url.path.endswith("broken.xml"):
                calls["broken"] += 1
                return httpx.Response(503, request=request)
            calls["good"] += 1
            return httpx.Response(200, content=RSS_XML.encode(), request=request)

        real_client = httpx.Client

        def factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        with mock.patch.object(ni, "RSS_FEEDS", feeds), mock.patch.object(
            ni.httpx, "Client", side_effect=factory
        ), mock.patch.object(ni.time, "sleep"), mock.patch.dict(
            os.environ,
            {"GUARDIAN_API_KEY": "", "NYT_API_KEY": "", "RSS_MAX_RETRIES": "2"},
        ):
            items, report = ni.collect_items(datetime(2026, 11, 30, 12, tzinfo=UTC))

        self.assertEqual(len(items), 1)
        self.assertEqual(calls, {"broken": 3, "good": 1})
        self.assertFalse(report["rss · Broken · World"]["ok"])
        self.assertTrue(report["rss · Good · Technology"]["ok"])


if __name__ == "__main__":
    unittest.main()
