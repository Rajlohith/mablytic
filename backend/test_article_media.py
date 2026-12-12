"""Media normalization and RSS video extraction. Pure functions: no network, no database."""
import unittest

import article_media as am


class UrlCleaningTests(unittest.TestCase):
    def test_empty_whitespace_and_invalid_are_unavailable(self):
        for bad in (None, "", "   ", "\n\t", 5, "javascript:alert(1)", "ftp://x.com/a.mp4", "not a url", "https://", "data:image/png;base64,AAAA"):
            self.assertEqual(am.clean_url(bad), "", bad)

    def test_http_upgraded_and_protocol_relative_resolved(self):
        self.assertEqual(am.clean_url("http://cdn.example.com/a.jpg"), "https://cdn.example.com/a.jpg")
        self.assertEqual(am.clean_url("//cdn.example.com/a.jpg"), "https://cdn.example.com/a.jpg")

    def test_relative_paths_only_when_allowed(self):
        self.assertEqual(am.clean_url("/art/articles/x.svg"), "")
        self.assertEqual(am.clean_url("/art/articles/x.svg", allow_relative=True), "/art/articles/x.svg")
        self.assertEqual(am.clean_url("//evil.example/x", allow_relative=True), "https://evil.example/x")

    def test_thumbnail_rejects_pixels_and_tiny_images(self):
        self.assertFalse(am.is_thumbnail_candidate("https://ads.example.com/pixel.gif"))
        self.assertFalse(am.is_thumbnail_candidate("https://x.example.com/img/spacer.png"))
        self.assertFalse(am.is_thumbnail_candidate("https://x.example.com/t.jpg", 1, 1))
        self.assertFalse(am.is_thumbnail_candidate("https://x.example.com/t.jpg?w=1&h=1"))
        self.assertTrue(am.is_thumbnail_candidate("https://x.example.com/frame.jpg", 640, 360))
        self.assertTrue(am.is_thumbnail_candidate("https://x.example.com/frame.jpg"))


class VideoUrlTests(unittest.TestCase):
    def test_direct_files_and_platforms_accepted(self):
        self.assertEqual(am.clean_video_url("https://cdn.example.com/c.mp4?x=1"), "https://cdn.example.com/c.mp4?x=1")
        self.assertTrue(am.clean_video_url("https://www.youtube.com/watch?v=abc"))
        self.assertTrue(am.clean_video_url("https://vimeo.com/123"))

    def test_arbitrary_page_link_is_not_video(self):
        self.assertEqual(am.clean_video_url("https://news.example.com/story/video-of-the-day"), "")

    def test_declared_mime_accepts_extensionless_url(self):
        self.assertTrue(am.clean_declared_video_url("https://cdn.example.com/stream/123", "video/mp4"))
        self.assertEqual(am.clean_declared_video_url("https://cdn.example.com/stream/123", "text/html"), "")

    def test_normalize_media_derives_mime_and_drops_orphan_thumbnail(self):
        out = am.normalize_media("https://i.example.com/a.jpg", "https://v.example.com/a.webm", "https://i.example.com/t.jpg", "")
        self.assertEqual(out["video_mime_type"], "video/webm")
        self.assertEqual(out["video_thumbnail_url"], "https://i.example.com/t.jpg")
        no_video = am.normalize_media("", "  ", "https://i.example.com/t.jpg", "video/mp4")
        self.assertEqual(no_video, {"image_url": "", "video_url": "", "video_thumbnail_url": "", "video_mime_type": ""})


class ClassifyTests(unittest.TestCase):
    IMG, VID = "https://i.example.com/a.jpg", "https://v.example.com/a.mp4"

    def test_image_only_video_only_both_neither(self):
        self.assertEqual(am.classify(self.IMG, ""), "image")
        self.assertEqual(am.classify("", self.VID), "video")
        self.assertEqual(am.classify(self.IMG, self.VID), "video")
        self.assertEqual(am.classify("", ""), "text")
        self.assertEqual(am.classify(None, None), "text")

    def test_invalid_media_is_text(self):
        self.assertEqual(am.classify("   ", "not a url"), "text")
        self.assertEqual(am.classify("javascript:x", "ftp://v.example.com/a.mp4"), "text")

    def test_site_relative_demo_image_counts_as_image(self):
        self.assertEqual(am.classify("/art/articles/x.svg", ""), "image")

    def test_preview_prefers_thumbnail_then_image(self):
        self.assertEqual(am.preview_url(self.IMG, self.VID, "https://i.example.com/t.jpg"), "https://i.example.com/t.jpg")
        self.assertEqual(am.preview_url(self.IMG, self.VID, ""), self.IMG)
        self.assertEqual(am.preview_url("", self.VID, "https://x.example.com/pixel.gif"), "")


class RssExtractionTests(unittest.TestCase):
    def test_media_content_video_with_thumbnail(self):
        entry = {"media_content": [{"url": "https://v.example.com/clip.mp4", "type": "video/mp4", "medium": "video"}],
                 "media_thumbnail": [{"url": "https://i.example.com/small.jpg", "width": "120"}, {"url": "https://i.example.com/big.jpg", "width": "800"}]}
        out = am.extract_rss_media(entry)
        self.assertEqual(out["video_url"], "https://v.example.com/clip.mp4")
        self.assertEqual(out["video_mime_type"], "video/mp4")
        self.assertEqual(out["video_thumbnail_url"], "https://i.example.com/big.jpg")

    def test_media_content_image_is_not_video(self):
        entry = {"media_content": [{"url": "https://i.example.com/a.jpg", "type": "image/jpeg", "medium": "image"}]}
        self.assertEqual(am.extract_rss_media(entry)["video_url"], "")

    def test_video_enclosure_by_mime_and_by_link(self):
        enc = {"enclosures": [{"href": "https://v.example.com/stream/9", "type": "video/mp4"}]}
        self.assertEqual(am.extract_rss_media(enc)["video_url"], "https://v.example.com/stream/9")
        link = {"links": [{"rel": "enclosure", "href": "https://v.example.com/a.webm", "type": "video/webm"}]}
        self.assertEqual(am.extract_rss_media(link)["video_mime_type"], "video/webm")

    def test_audio_and_unrelated_enclosures_ignored(self):
        entry = {"enclosures": [{"href": "https://a.example.com/pod.mp3", "type": "audio/mpeg"}]}
        self.assertEqual(am.extract_rss_media(entry)["video_url"], "")

    def test_explicit_poster_wins_over_media_thumbnail(self):
        entry = {"media_content": [{"url": "https://v.example.com/a.mp4", "type": "video/mp4", "poster": "https://i.example.com/poster.jpg"}],
                 "media_thumbnail": [{"url": "https://i.example.com/thumb.jpg", "width": "300"}]}
        self.assertEqual(am.extract_rss_media(entry)["video_thumbnail_url"], "https://i.example.com/poster.jpg")

    def test_tracking_pixel_thumbnail_is_ignored_but_video_kept(self):
        entry = {"media_content": [{"url": "https://v.example.com/a.mp4", "type": "video/mp4"}],
                 "media_thumbnail": [{"url": "https://t.example.com/pixel.gif", "width": "1", "height": "1"}]}
        out = am.extract_rss_media(entry)
        self.assertEqual(out["video_url"], "https://v.example.com/a.mp4")
        self.assertEqual(out["video_thumbnail_url"], "")

    def test_video_tag_and_json_ld_in_content(self):
        html = '<p>x</p><video poster="https://i.example.com/p.jpg"><source src="https://v.example.com/a.mp4" type="video/mp4"></video>'
        out = am.extract_rss_media({"summary": html})
        self.assertEqual(out["video_url"], "https://v.example.com/a.mp4")
        ld = '<script type="application/ld+json">{"@type":"VideoObject","contentUrl":"https://v.example.com/b.mp4","thumbnailUrl":"https://i.example.com/b.jpg"}</script>'
        out = am.extract_rss_media({"content": [{"value": ld}]})
        self.assertEqual((out["video_url"], out["video_thumbnail_url"]), ("https://v.example.com/b.mp4", "https://i.example.com/b.jpg"))

    def test_plain_html_links_are_not_video(self):
        html = '<a href="https://news.example.com/watch-the-video">Watch the video</a> <a href="https://v.example.com/x.mp4">file</a>'
        self.assertEqual(am.extract_rss_media({"summary": html})["video_url"], "")

    def test_no_media_returns_empty_fields(self):
        self.assertEqual(am.extract_rss_media({}), {"video_url": "", "video_thumbnail_url": "", "video_mime_type": ""})


if __name__ == "__main__":
    unittest.main()
