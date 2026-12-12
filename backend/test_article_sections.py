"""Regression and query-count tests for the article sections endpoint."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "article-sections-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import models  # noqa: E402
from database import Base  # noqa: E402
from routes_v4 import article_sections  # noqa: E402


class ArticleSectionsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.query_count = 0

        @event.listens_for(self.engine, "before_cursor_execute")
        def count_queries(conn, cursor, statement, parameters, context, executemany):
            self.query_count += 1

        self._query_listener = count_queries

    def tearDown(self):
        event.remove(self.engine, "before_cursor_execute", self._query_listener)
        self.engine.dispose()

    def add_article(self, db, category, number, published, status="published"):
        article = models.Article(
            slug=f"{category.lower()}-{number}-{status}",
            title=f"{category} story {number}",
            summary=f"Summary {number}",
            body="Excerpt",
            category=category,
            author="Reporter",
            status=status,
            published_at=published,
        )
        db.add(article)

    def test_response_shape_counts_limits_ordering_and_published_filter(self):
        now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
        with self.Session() as db:
            for number in range(6):
                self.add_article(db, "World", number, now - timedelta(hours=number))
            self.add_article(db, "World", 99, now + timedelta(hours=1), status="draft")
            for number in range(2):
                self.add_article(db, "Sports", number, now - timedelta(days=number))
            self.add_article(db, "Science", 0, now - timedelta(days=3))
            self.add_article(db, "DraftOnly", 0, now, status="draft")
            db.commit()

            result = article_sections(per_section=3, db=db)

        # SQLite's GROUP BY result order matches the existing implementation's
        # category-query order; the optimized endpoint preserves that order.
        self.assertEqual([section["name"] for section in result], ["Science", "Sports", "World"])
        self.assertEqual([section["count"] for section in result], [1, 2, 6])
        self.assertEqual(len(result[0]["items"]), 1)
        self.assertEqual(len(result[1]["items"]), 2)
        self.assertEqual(len(result[2]["items"]), 3)
        self.assertEqual(
            [item["title"] for item in result[2]["items"]],
            ["World story 0", "World story 1", "World story 2"],
        )
        expected_keys = {
            "id", "slug", "title", "summary", "category", "author", "image_url",
            "image_alt", "image_credit", "read_minutes", "is_featured", "is_demo",
            "is_external", "source_name", "source_url", "status", "published_at",
            "media_type", "video_url", "video_thumbnail_url", "video_mime_type",
        }
        self.assertEqual(set(result[2]["items"][0]), expected_keys)
        self.assertNotIn("DraftOnly", {section["name"] for section in result})
        self.assertTrue(all(section["items"] for section in result))

    def test_query_count_is_bounded_independent_of_category_count(self):
        now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
        with self.Session() as db:
            for number in range(4):
                self.add_article(db, f"Category{number}", 0, now - timedelta(hours=number))
            db.commit()

            self.query_count = 0
            first = article_sections(per_section=2, db=db)
            first_query_count = self.query_count

            for number in range(4, 12):
                self.add_article(db, f"Category{number}", 0, now - timedelta(hours=number))
            db.commit()

            self.query_count = 0
            second = article_sections(per_section=2, db=db)
            second_query_count = self.query_count

        self.assertEqual(len(first), 4)
        self.assertEqual(len(second), 12)
        self.assertEqual(first_query_count, 2)
        self.assertEqual(second_query_count, 2)

    def test_empty_database_returns_empty_sections_with_one_query(self):
        with self.Session() as db:
            self.query_count = 0
            result = article_sections(per_section=5, db=db)

        self.assertEqual(result, [])
        self.assertEqual(self.query_count, 1)


if __name__ == "__main__":
    unittest.main()
