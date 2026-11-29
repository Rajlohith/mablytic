"""Repeatable offline baseline for the current RSS ingestion pipeline.

Run from backend/:
    python benchmark_rss_baseline.py

The benchmark uses the real configured RSS registry, deterministic mocked HTTP
responses, and a throwaway SQLite database. It does not contact providers or
modify a development/production database.
"""

import json
import os
import tempfile
import threading
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from unittest import mock

os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/rss-benchmark.db")
os.environ.setdefault("NEWS_AUTO_REFRESH", "0")
os.environ.setdefault("GUARDIAN_API_KEY", "")
os.environ.setdefault("NYT_API_KEY", "")

import httpx

import models
import news_ingest
from database import Base, SessionLocal, engine


def _feed_xml(feed_url: str, now: datetime) -> bytes:
    feed_key = str(abs(hash(feed_url)))
    entries = []
    for index in range(news_ingest.MAX_PER_FEED):
        published = (now - timedelta(minutes=index)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        entries.append(
            f"""<item>
  <title>Baseline story {feed_key}-{index}</title>
  <description><![CDATA[Summary for baseline story {index}.]]></description>
  <link>https://example.test/{feed_key}/{index}?utm_source=benchmark</link>
  <guid>https://example.test/{feed_key}/{index}</guid>
  <pubDate>{published}</pubDate>
  <author>Benchmark Desk</author>
</item>"""
        )
    return (
        "<?xml version=\"1.0\"?><rss version=\"2.0\"><channel>"
        "<title>Baseline Feed</title>"
        + "".join(entries)
        + "</channel></rss>"
    ).encode()


def main() -> None:
    Base.metadata.create_all(bind=engine)
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    calls = 0
    calls_lock = threading.Lock()
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        with calls_lock:
            calls += 1
        return httpx.Response(
            200,
            headers={"Content-Type": "application/rss+xml"},
            content=_feed_xml(str(request.url), now),
            request=request,
        )

    def client_factory(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    original_client = news_ingest.httpx.Client
    news_ingest.httpx.Client = client_factory
    try:
        fetch_started = time.perf_counter()
        items, report = news_ingest.collect_items(now=now)
        fetch_seconds = time.perf_counter() - fetch_started

        storage_started = time.perf_counter()
        with SessionLocal() as db:
            added = news_ingest.store_items(db, items)
            news_ingest.refresh_featured(db)
            pruned = news_ingest.prune(db)
            demo_removed = news_ingest.remove_demo(db)
            db.commit()
        storage_seconds = time.perf_counter() - storage_started
        rss_reports = {
            label: result for label, result in report.items() if label.startswith("rss · ")
        }
        rejected = Counter()
        parsed_entries = accepted_entries = 0
        emitted_entries = 0
        for result in rss_reports.values():
            parsed_entries += result.get("parsed_entries", 0)
            accepted_entries += result.get("accepted_entries", 0)
            emitted_entries += result.get("items", 0)
            rejected.update(result.get("rejected", {}))
    finally:
        news_ingest.httpx.Client = original_client

    print(
        json.dumps(
            {
                "configured_feeds": len(news_ingest.RSS_FEEDS),
                "mock_requests": calls,
                "items_collected": len(items),
                "parsed_entries": parsed_entries,
                "accepted_entries": accepted_entries,
                "rejected_by_reason": dict(rejected),
                "duplicates_merged": max(0, emitted_entries - len(items)),
                "feed_article_counts": {
                    label: result.get("items", 0) for label, result in rss_reports.items()
                },
                "sources_ok": sum(1 for result in report.values() if result["ok"]),
                "sources_failed": sum(1 for result in report.values() if not result["ok"]),
                "articles_added": added,
                "articles_pruned": pruned,
                "demo_articles_removed": demo_removed,
                "fetch_seconds": round(fetch_seconds, 4),
                "storage_seconds": round(storage_seconds, 4),
                "total_seconds": round(fetch_seconds + storage_seconds, 4),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
