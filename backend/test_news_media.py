"""Image / video / text-only handling across RSS, the five keyed API providers and GDELT, storage and API."""
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("MABLYTIC_JWT_SECRET", "news-media-test-secret")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/unused.db")

import article_media  # noqa: E402
import models  # noqa: E402
import news_ingest as ni  # noqa: E402
import news_providers as np  # noqa: E402
import schemas  # noqa: E402
from database import Base  # noqa: E402
from routes_v4 import article_sections, list_articles  # noqa: E402

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
IMG, VID, THUMB = "https://img.example.com/a.jpg", "https://cdn.example.com/clip.mp4", "https://img.example.com/t.jpg"


def kind(item):
    return article_media.classify(item.image_url, item.video_url)


class ProviderAdapterTests(unittest.TestCase):
    def test_worldnews_maps_video_field(self):
        data = {"news": [
            {"title": "A", "url": "https://n.example.com/a", "image": IMG, "video": VID, "publish_date": "2026-12-10 10:00:00"},
            {"title": "B", "url": "https://n.example.com/b", "image": "", "video": VID, "publish_date": "2026-12-10 10:00:00"},
            {"title": "C", "url": "https://n.example.com/c", "image": IMG, "video": None, "publish_date": "2026-12-10 10:00:00"},
            {"title": "D", "url": "https://n.example.com/d", "image": "  ", "video": "   ", "publish_date": "2026-12-10 10:00:00"},
        ]}
        items = np.parse_keyed("WorldNewsAPI", data, "Technology", NOW)
        self.assertEqual([kind(i) for i in items], ["video", "video", "image", "text"])
        self.assertEqual(items[0].video_mime_type, "video/mp4")
        self.assertEqual(items[0].image_url, IMG)  # image preserved next to the video

    def test_newsdata_video_url_and_plan_placeholder(self):
        data = {"results": [
            {"title": "A", "link": "https://n.example.com/a", "image_url": IMG, "video_url": VID, "pubDate": "2026-12-10 10:00:00"},
            {"title": "B", "link": "https://n.example.com/b", "image_url": None, "video_url": "ONLY AVAILABLE IN PAID PLANS", "pubDate": "2026-12-10 10:00:00"},
        ]}
        items = np.parse_keyed("NewsData.io", data, "World", NOW)
        self.assertEqual([kind(i) for i in items], ["video", "text"])

    def test_providers_without_video_fields_stay_image_or_text(self):
        for name, root, url_key, img_key, date_key in (
            ("GNews", "articles", "url", "image", "publishedAt"),
            ("Mediastack", "data", "url", "image", "published_at"),
            ("NewsAPI", "articles", "url", "urlToImage", "publishedAt"),
        ):
            row = {"title": "T", url_key: "https://n.example.com/x", img_key: IMG, date_key: "2026-12-10T10:00:00Z", "video": VID, "video_url": VID}
            item = np.parse_keyed(name, {root: [row]}, "World", NOW)[0]
            self.assertEqual(item.video_url, "", name)  # stray keys are not interpreted as video
            self.assertEqual(kind(item), "image", name)

    def test_gdelt_has_no_video_metadata(self):
        data = {"articles": [{"title": "Tech update", "url": "https://n.example.com/g", "socialimage": IMG, "domain": "n.example.com", "seendate": "20261210T100000Z"},
                             {"title": "No image", "url": "https://n.example.com/h", "socialimage": "", "domain": "n.example.com", "seendate": "20261210T100000Z"}]}
        items = np.parse_gdelt(data, NOW)
        self.assertEqual([kind(i) for i in items], ["image", "text"])
        self.assertTrue(all(i.video_url == "" for i in items))


class RssTests(unittest.TestCase):
    def entry(self, **extra):
        # feedparser always supplies published_parsed next to the raw string; the
        # ingest date rules require it, so the fixture mirrors real parser output.
        return {"title": "Story", "link": "https://n.example.com/s", "published": "Thu, 10 Dec 2026 10:00:00 GMT",
                "published_parsed": time.gmtime(datetime(2026, 12, 10, 10, 0, tzinfo=UTC).timestamp()),
                "summary": "x", **extra}

    def test_rss_video_entry(self):
        e = self.entry(media_content=[{"url": VID, "type": "video/mp4", "medium": "video"}], media_thumbnail=[{"url": THUMB, "width": "640"}])
        item = ni.entry_to_item(e, "World", "Feed", NOW)
        self.assertEqual((item.video_url, item.video_thumbnail_url, item.video_mime_type), (VID, THUMB, "video/mp4"))
        self.assertEqual(kind(item), "video")

    def test_rss_image_text_and_enclosure(self):
        self.assertEqual(kind(ni.entry_to_item(self.entry(media_content=[{"url": IMG, "type": "image/jpeg"}]), "World", "Feed", NOW)), "image")
        self.assertEqual(kind(ni.entry_to_item(self.entry(), "World", "Feed", NOW)), "text")
        enc = self.entry(enclosures=[{"href": VID, "type": "video/mp4"}])
        self.assertEqual(kind(ni.entry_to_item(enc, "World", "Feed", NOW)), "video")


class StorageAndApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def item(self, n, image="", video="", thumb=""):
        return ni.NewsItem(category="World", title=f"Story number {n}", url=f"https://n.example.com/{n}", source="Pub", summary="s", published=NOW,
                           image_url=image, video_url=video, video_thumbnail_url=thumb, video_mime_type="video/mp4" if video else "")

    def seed(self, db):
        ni.store_items(db, [self.item(1, IMG), self.item(2, "", VID, THUMB), self.item(3, IMG, VID), self.item(4), self.item(5, "   ")])
        db.commit()

    def test_store_keeps_articles_and_fields(self):
        with self.Session() as db:
            self.seed(db)
            rows = {a.source_url.rsplit("/", 1)[1]: a for a in db.query(models.Article).all()}
            self.assertEqual(len(rows), 5)  # nothing is discarded for missing media
            self.assertEqual(rows["2"].video_url, VID)
            self.assertEqual(rows["3"].image_url, IMG)
            self.assertEqual(rows["5"].image_url, "")  # whitespace-only is stored as unavailable
            self.assertIsNone(rows["1"].video_url)

    def test_rerun_does_not_duplicate(self):
        with self.Session() as db:
            self.seed(db)
            self.assertEqual(ni.store_items(db, [self.item(2, "", VID, THUMB)]), 0)

    def test_media_filter_partitions_without_overlap(self):
        with self.Session() as db:
            self.seed(db)
            ids = {}
            for media in ("image", "video", "text"):
                page = list_articles(category=None, q=None, featured=None, media=media, page=1, page_size=48, db=db)
                ids[media] = {i.id for i in page.items}
                for card in page.items:
                    self.assertEqual(card.media_type, media)
            self.assertEqual((len(ids["image"]), len(ids["video"]), len(ids["text"])), (1, 2, 2))
            self.assertFalse(ids["image"] & ids["video"] or ids["image"] & ids["text"] or ids["video"] & ids["text"])
            everything = list_articles(category=None, q=None, featured=None, media=None, page=1, page_size=48, db=db)
            self.assertEqual({i.id for i in everything.items}, ids["image"] | ids["video"] | ids["text"])

    def test_sections_respect_media_filter(self):
        with self.Session() as db:
            self.seed(db)
            out = article_sections(per_section=12, media="video", db=db)
            self.assertEqual(sum(len(s["items"]) for s in out), 2)

    def test_card_schema_cleans_media_and_derives_type(self):
        base = dict(id=1, slug="s", title="t", summary="", category="World", author="", image_url="", image_alt="", image_credit="",
                    read_minutes=1, is_featured=False, is_demo=False, status="published")
        card = schemas.ArticleCard(**base, video_url="  ", video_thumbnail_url="not a url")
        self.assertIsNone(card.video_url)
        self.assertIsNone(card.video_thumbnail_url)
        self.assertEqual(card.media_type, "text")
        self.assertEqual(schemas.ArticleCard(**{**base, "image_url": "   "}).media_type, "text")
        self.assertEqual(schemas.ArticleCard(**{**base, "image_url": IMG}, video_url=VID).media_type, "video")
        self.assertEqual(schemas.ArticleCard(**{**base, "image_url": "/art/articles/x.svg"}).media_type, "image")
        self.assertIn("media_type", schemas.ArticleCard(**base).model_dump())


if __name__ == "__main__":
    unittest.main()
