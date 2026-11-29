"""Offline tests for persistent RSS validators and conditional requests."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from unittest import mock

import httpx
from sqlalchemy.exc import IntegrityError

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("NEWS_AUTO_REFRESH", "0")
os.environ.setdefault("GUARDIAN_API_KEY", "")
os.environ.setdefault("NYT_API_KEY", "")

import models  # noqa: E402
import news_ingest as ni  # noqa: E402
from database import Base  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402


RSS_XML = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Conditional feed</title>
<item><title>Conditional story</title><description>Summary.</description>
<link>https://example.test/story</link>
<pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""
OLD_RSS_XML = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Old feed</title>
<item><title>Old story</title><description>Old.</description>
<link>https://example.test/old</link>
<pubDate>Mon, 30 Nov 2020 10:00:00 GMT</pubDate></item>
</channel></rss>"""
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


class RSSConditionalTests(unittest.TestCase):
    def setUp(self):
        self.db_path = tempfile.mktemp(suffix=".db")
        self.engine = create_engine(f"sqlite:///{self.db_path}")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.feed = ("World", "Test", "https://example.test/feed.xml")

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        try:
            os.unlink(self.db_path)
        except FileNotFoundError:
            pass

    def collect(self, handler, feeds=None, retries="0"):
        real_client = httpx.Client

        def factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        with mock.patch.object(ni, "RSS_FEEDS", feeds or [self.feed]), mock.patch.object(
            ni.httpx, "Client", side_effect=factory
        ), mock.patch.dict(
            os.environ,
            {"GUARDIAN_API_KEY": "", "NYT_API_KEY": "", "RSS_MAX_RETRIES": retries},
        ):
            return ni.collect_items(now=NOW, db=self.db)

    def run_http(self, handler, feeds, seed=None):
        run_db = self.Session()
        for row in seed or []:
            run_db.add(row)
        run_db.commit()
        real_client = httpx.Client

        def client_factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        patches = [
            mock.patch.object(ni, "RSS_FEEDS", feeds),
            mock.patch.object(ni.httpx, "Client", side_effect=client_factory),
            mock.patch.dict(
                os.environ,
                {"GUARDIAN_API_KEY": "", "NYT_API_KEY": "", "RSS_MAX_RETRIES": "0"},
            ),
        ]
        for patcher in patches:
            patcher.start()
        try:
            return ni.run_ingest(session_factory=lambda: run_db)
        finally:
            for patcher in reversed(patches):
                patcher.stop()

    @staticmethod
    def rss_response(request, status=200, content=RSS_XML, headers=None):
        return httpx.Response(status, headers=headers or {}, content=content, request=request)

    def test_first_fetch_persists_validators_and_second_sends_both(self):
        requests = []
        outcomes = iter(
            [
                httpx.Response(
                    200,
                    headers={
                        "ETag": '"v1"',
                        "Last-Modified": "Mon, 30 Nov 2026 10:00:00 GMT",
                    },
                    content=RSS_XML,
                ),
                httpx.Response(304),
            ]
        )

        def handler(request):
            requests.append(request)
            response = next(outcomes)
            response.request = request
            return response

        items, _ = self.collect(handler)
        self.db.commit()
        self.assertEqual(len(items), 1)
        row = self.db.query(models.RSSFeed).one()
        self.assertEqual(row.etag, '"v1"')
        self.assertEqual(row.last_modified, "Mon, 30 Nov 2026 10:00:00 GMT")
        first_success = row.last_success_at

        # A pre-existing article proves 304 does not invoke article storage.
        self.db.add(
            models.Article(slug="existing", title="Existing", category="World", source_url="https://example.test/existing")
        )
        self.db.commit()
        with mock.patch.object(ni.feedparser, "parse", side_effect=AssertionError("304 was parsed")):
            items, report = self.collect(handler)
        self.db.commit()

        self.assertEqual(items, [])
        self.assertTrue(report["rss · Test · World"]["ok"])
        self.assertEqual(requests[1].headers["If-None-Match"], '"v1"')
        self.assertEqual(requests[1].headers["If-Modified-Since"], "Mon, 30 Nov 2026 10:00:00 GMT")
        self.assertEqual(self.db.query(models.Article).count(), 1)
        self.assertEqual(self.db.query(models.RSSFeed).one().last_status_code, 304)
        self.assertGreaterEqual(self.db.query(models.RSSFeed).one().last_success_at, first_success)

    def test_validators_survive_restart_and_are_isolated_between_feeds(self):
        feeds = [
            self.feed,
            ("Technology", "Other", "https://example.test/other.xml"),
        ]
        requests = []

        def handler(request):
            requests.append(request)
            headers = {"ETag": '"' + request.url.path.split("/")[-1] + '"'}
            status = 304 if request.headers.get("If-None-Match") else 200
            return httpx.Response(status, headers=headers, content=RSS_XML if status == 200 else b"", request=request)

        self.collect(handler, feeds)
        self.db.commit()
        self.db.close()
        self.db = self.Session()
        self.collect(handler, feeds)

        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[2].headers["If-None-Match"], '"feed.xml"')
        self.assertEqual(requests[3].headers["If-None-Match"], '"other.xml"')
        rows = {row.feed_url: row for row in self.db.query(models.RSSFeed).all()}
        self.assertEqual(rows[self.feed[2]].last_status_code, 304)
        self.assertEqual(rows[feeds[1][2]].last_status_code, 304)

    def test_missing_validator_is_allowed_and_new_200_updates_values(self):
        requests = []
        responses = iter(
            [
                httpx.Response(200, content=RSS_XML),
                httpx.Response(200, headers={"ETag": '"v2"'}, content=RSS_XML),
            ]
        )

        def handler(request):
            requests.append(request)
            response = next(responses)
            response.request = request
            return response

        self.collect(handler)
        self.db.commit()
        self.assertNotIn("If-None-Match", requests[0].headers)
        self.assertNotIn("If-Modified-Since", requests[0].headers)
        self.collect(handler)
        self.db.commit()
        self.assertNotIn("If-None-Match", requests[1].headers)
        self.assertEqual(self.db.query(models.RSSFeed).one().etag, '"v2"')

    def test_success_without_a_validator_clears_stale_validator(self):
        self.db.add(models.RSSFeed(feed_url=self.feed[2], etag='"stale"', last_modified="old"))
        self.db.commit()

        def handler(request):
            return httpx.Response(200, content=RSS_XML, request=request)

        self.collect(handler)
        self.db.commit()
        row = self.db.query(models.RSSFeed).one()
        self.assertIsNone(row.etag)
        self.assertIsNone(row.last_modified)

    def test_full_refresh_with_only_304_does_not_mutate_articles(self):
        self.db.add(models.RSSFeed(feed_url=self.feed[2], etag='"current"'))
        article = models.Article(
            slug="existing-refresh",
            title="Existing refresh article",
            category="World",
            source_url="https://example.test/existing-refresh",
            is_external=True,
            is_featured=True,
        )
        self.db.add(article)
        self.db.commit()
        before = (article.id, article.is_featured)

        def handler(request):
            return httpx.Response(304, request=request)

        run_db = self.Session()
        real_client = httpx.Client

        def client_factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        with mock.patch.object(ni, "RSS_FEEDS", [self.feed]), mock.patch.object(
            ni.httpx, "Client", side_effect=client_factory
        ), mock.patch.dict(
            os.environ,
            {"GUARDIAN_API_KEY": "", "NYT_API_KEY": "", "RSS_MAX_RETRIES": "0"},
        ):
            summary = ni.run_ingest(
                session_factory=lambda: run_db,
                collect=lambda: ni.collect_items(now=NOW, db=run_db),
            )

        check_db = self.Session()
        try:
            refreshed = check_db.query(models.Article).one()
        finally:
            check_db.close()
        self.assertEqual((refreshed.id, refreshed.is_featured), before)
        self.assertEqual(summary["added"], 0)
        self.assertEqual(summary["pruned"], 0)
        self.assertEqual(summary["demo_removed"], 0)

    def test_retry_keeps_conditional_headers_and_updates_200_state(self):
        self.db.add(models.RSSFeed(feed_url=self.feed[2], etag='"old"', last_modified=None))
        self.db.commit()
        requests = []
        responses = iter(
            [
                httpx.Response(503, headers={"Retry-After": "0"}),
                httpx.Response(200, headers={"ETag": '"new"'}, content=RSS_XML),
            ]
        )

        def handler(request):
            requests.append(request)
            response = next(responses)
            response.request = request
            return response

        with mock.patch.object(ni.time, "sleep"):
            self.collect(handler, retries="1")
        self.db.commit()
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].headers["If-None-Match"], '"old"')
        self.assertEqual(requests[1].headers["If-None-Match"], '"old"')
        self.assertEqual(self.db.query(models.RSSFeed).one().etag, '"new"')

    def test_failed_fetch_preserves_last_success_timestamp(self):
        previous = datetime(2026, 11, 29, 12, tzinfo=UTC)
        self.db.add(
            models.RSSFeed(
                feed_url=self.feed[2],
                etag='"old"',
                last_success_at=previous,
            )
        )
        self.db.commit()

        def handler(request):
            return httpx.Response(503, request=request)

        self.collect(handler)
        self.db.commit()
        row = self.db.query(models.RSSFeed).one()
        self.assertEqual(row.last_status_code, 503)
        self.assertEqual(row.last_success_at, previous.replace(tzinfo=None))

    def test_mixed_304_and_200_stores_articles_and_runs_maintenance(self):
        unchanged = ("World", "Unchanged", "https://example.test/unchanged.xml")
        fresh = ("Technology", "Fresh", "https://example.test/fresh.xml")

        def handler(request):
            if request.url.path.endswith("unchanged.xml"):
                return self.rss_response(request, 304)
            return self.rss_response(request, 200)

        with mock.patch.object(ni, "refresh_featured", wraps=ni.refresh_featured) as featured:
            summary = self.run_http(
                handler,
                [unchanged, fresh],
                seed=[models.RSSFeed(feed_url=unchanged[2], etag='"unchanged"')],
            )
        self.assertEqual(summary["added"], 1)
        featured.assert_called_once()

    def test_mixed_304_and_failed_feed_stores_subset_without_maintenance(self):
        unchanged = ("World", "Unchanged", "https://example.test/unchanged.xml")
        fresh = ("Technology", "Fresh", "https://example.test/fresh.xml")
        broken = ("Sports", "Broken", "https://example.test/broken.xml")

        def handler(request):
            if request.url.path.endswith("unchanged.xml"):
                return self.rss_response(request, 304)
            if request.url.path.endswith("broken.xml"):
                return self.rss_response(request, 503)
            return self.rss_response(request, 200)

        with mock.patch.object(ni, "refresh_featured") as featured, mock.patch.object(
            ni, "prune"
        ) as prune, mock.patch.object(ni, "remove_demo") as remove_demo:
            summary = self.run_http(
                handler,
                [unchanged, fresh, broken],
                seed=[models.RSSFeed(feed_url=unchanged[2], etag='"unchanged"')],
            )
        self.assertEqual(summary["added"], 1)
        featured.assert_not_called()
        prune.assert_not_called()
        remove_demo.assert_not_called()

    def test_all_feeds_fail_after_retries_without_maintenance(self):
        feeds = [self.feed, ("Technology", "Other", "https://example.test/other.xml")]

        def handler(request):
            return self.rss_response(request, 503)

        with mock.patch.object(ni, "refresh_featured") as featured, mock.patch.object(
            ni, "prune"
        ) as prune, mock.patch.object(ni, "remove_demo") as remove_demo:
            summary = self.run_http(handler, feeds)
        self.assertEqual(summary["added"], 0)
        featured.assert_not_called()
        prune.assert_not_called()
        remove_demo.assert_not_called()

    def test_200_with_zero_eligible_articles_without_maintenance(self):
        def handler(request):
            return self.rss_response(request, 200, OLD_RSS_XML)

        with mock.patch.object(ni, "refresh_featured") as featured, mock.patch.object(
            ni, "prune"
        ) as prune, mock.patch.object(ni, "remove_demo") as remove_demo:
            summary = self.run_http(handler, [self.feed])
        self.assertEqual(summary["added"], 0)
        featured.assert_not_called()
        prune.assert_not_called()
        remove_demo.assert_not_called()

    def test_malformed_200_preserves_last_success_timestamp(self):
        previous = datetime(2026, 11, 29, 12, tzinfo=UTC)

        def handler(request):
            return self.rss_response(request, 200, b"not an RSS document")

        self.run_http(
            handler,
            [self.feed],
            seed=[models.RSSFeed(feed_url=self.feed[2], last_success_at=previous)],
        )
        check_db = self.Session()
        try:
            row = check_db.query(models.RSSFeed).one()
            self.assertEqual(row.last_status_code, 200)
            self.assertIsNotNone(row.last_attempted_at)
            self.assertEqual(row.last_success_at, previous.replace(tzinfo=None))
        finally:
            check_db.close()

    def test_persistence_failure_prevents_article_mutations(self):
        def handler(request):
            return self.rss_response(request, 200)

        run_db = self.Session()
        run_db.add(models.Article(slug="before", title="Before", category="World"))
        run_db.commit()
        run_db.close()
        with mock.patch.object(ni, "_persist_rss_state", side_effect=RuntimeError("db unavailable")):
            with self.assertRaises(RuntimeError):
                self.run_http(handler, [self.feed])
        check_db = self.Session()
        try:
            self.assertEqual(check_db.query(models.Article).count(), 1)
        finally:
            check_db.close()

    def test_duplicate_feed_insert_conflict_recovers_inside_savepoint(self):
        existing = models.RSSFeed(feed_url=self.feed[2])
        fake_db = mock.MagicMock()
        fake_db.query.return_value.filter.return_value.first.side_effect = [None, existing]
        fake_db.flush.side_effect = IntegrityError("insert", {}, Exception("duplicate"))

        ni._persist_rss_state(
            fake_db,
            ni.RSSFetchState(
                feed_url=self.feed[2],
                etag='"new"',
                last_modified=None,
                last_attempted_at=NOW,
                last_success_at=NOW,
                last_status_code=200,
            ),
        )
        self.assertEqual(existing.etag, '"new"')
        fake_db.rollback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
