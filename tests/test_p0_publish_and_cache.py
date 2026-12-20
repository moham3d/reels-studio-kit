import json
import os
import tempfile
import unittest
from unittest import mock

import meta_upload
import overlay_renderer
import publish_all
import reels_routes


class TestTikTokReceiptVerification(unittest.TestCase):
    def test_rejects_stale_href_from_before_snapshot(self):
        before = {"https://www.tiktok.com/@taaraf.eg/video/111"}
        candidates = [{"href": "/@taaraf.eg/video/111", "text": "Old Marib reel"}]
        self.assertIsNone(publish_all._pick_verified_tiktok_href(candidates, before, "Prison Break tattoo"))

    def test_accepts_single_new_href(self):
        before = {"https://www.tiktok.com/@taaraf.eg/video/111"}
        candidates = [
            {"href": "/@taaraf.eg/video/222", "text": "New reel"},
            {"href": "/@taaraf.eg/video/111", "text": "Old Marib reel"},
        ]
        self.assertEqual(
            publish_all._pick_verified_tiktok_href(candidates, before, "Prison Break"),
            "https://www.tiktok.com/@taaraf.eg/video/222",
        )

    def test_matches_caption_when_multiple_new_hrefs(self):
        before = {"https://www.tiktok.com/@taaraf.eg/video/111"}
        candidates = [
            {"href": "/@taaraf.eg/video/222", "text": "Other upload"},
            {"href": "/@taaraf.eg/video/333", "text": "Prison Break Tattoo Story #shorts"},
        ]
        self.assertEqual(
            publish_all._pick_verified_tiktok_href(candidates, before, "Prison Break Tattoo Story"),
            "https://www.tiktok.com/@taaraf.eg/video/333",
        )

    def test_returns_none_when_multiple_new_without_match(self):
        before = set()
        candidates = [
            {"href": "/@taaraf.eg/video/222", "text": "Alpha"},
            {"href": "/@taaraf.eg/video/333", "text": "Beta"},
        ]
        self.assertIsNone(publish_all._pick_verified_tiktok_href(candidates, before, "Gamma"))


class TestPublishCopyAndIGSkip(unittest.TestCase):
    def test_prepare_ig_mp4_copies_without_ffmpeg_when_compliant(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "src.mp4")
            dst = os.path.join(td, "dst.mp4")
            with open(src, "wb") as f:
                f.write(b"fake-mp4-data")
            with mock.patch.object(meta_upload, "is_ig_compliant_mp4", return_value=True), \
                 mock.patch("subprocess.run") as mock_run:
                meta_upload._prepare_ig_mp4(src, dst)
                mock_run.assert_not_called()
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), b"fake-mp4-data")

    def test_ensure_publish_copy_reuses_fresh_compliant_file(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "final.mp4")
            dst = os.path.join(td, "final.publish.mp4")
            with open(src, "wb") as f:
                f.write(b"a" * 100)
            os.utime(src, (1000, 1000))
            with open(dst, "wb") as f:
                f.write(b"b" * 40)
            os.utime(dst, (2000, 2000))
            with mock.patch.object(meta_upload, "is_ig_compliant_mp4", return_value=True), \
                 mock.patch("subprocess.run") as mock_run:
                info = meta_upload.ensure_publish_copy(src, dst)
                mock_run.assert_not_called()
            self.assertTrue(info["reused"])
            self.assertEqual(info["path"], dst)
            self.assertEqual(info["publish_bytes"], 40)


class TestOverlayCache(unittest.TestCase):
    def test_store_and_lookup_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = os.path.join(td, "cache")
            src = os.path.join(td, "rendered.webm")
            dst = os.path.join(td, "reused.webm")
            with open(src, "wb") as f:
                f.write(b"webm-bytes")

            k1 = overlay_renderer.overlay_cache_key({"tpl": "title", "v": {"a": 1, "b": 2}})
            k2 = overlay_renderer.overlay_cache_key({"tpl": "title", "v": {"b": 2, "a": 1}})
            k3 = overlay_renderer.overlay_cache_key({"tpl": "title", "v": {"a": 9, "b": 2}})
            self.assertEqual(k1, k2)
            self.assertNotEqual(k1, k3)

            with mock.patch.object(overlay_renderer, "OVERLAY_CACHE_DIR", cache_dir):
                overlay_renderer.store_overlay_cache(k1, ".webm", src, {"template": "title", "alpha_verified": True})
                hit = overlay_renderer.lookup_overlay_cache(k1, ".webm", dst)
                miss = overlay_renderer.lookup_overlay_cache(k3, ".webm", dst)

            self.assertIsNotNone(hit)
            self.assertTrue(hit["cache_hit"])
            self.assertEqual(hit["asset"], os.path.abspath(dst))
            self.assertEqual(hit["size_bytes"], len(b"webm-bytes"))
            self.assertIsNone(miss)
            with open(dst, "rb") as f:
                self.assertEqual(f.read(), b"webm-bytes")


class TestCleanupRetentionGuard(unittest.TestCase):
    def test_cleanup_keeps_final_publish_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            reels_dir = os.path.join(td, "reels")
            proj_dir = os.path.join(td, "viedit")
            slug = "keep-pub-copy"
            rdir = os.path.join(reels_dir, slug)
            os.makedirs(rdir, exist_ok=True)
            os.makedirs(os.path.join(proj_dir, slug), exist_ok=True)
            for name in ("metadata.json", "final.mp4", "final.publish.mp4", "vo.wav", "cover.jpg", "temp.log"):
                with open(os.path.join(rdir, name), "w", encoding="utf-8") as f:
                    f.write("{}" if name.endswith(".json") else "x")
            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", proj_dir):
                res = reels_routes._cleanup_published_reel_disk_sync(slug)
            self.assertIn("final.publish.mp4", res["kept_files"])
            self.assertTrue(os.path.isfile(os.path.join(rdir, "final.publish.mp4")))
            self.assertFalse(os.path.isfile(os.path.join(rdir, "temp.log")))

    def test_all_platforms_published_guard(self):
        import channels
        with tempfile.TemporaryDirectory() as td:
            ch_path = os.path.join(td, "channels.json")
            with mock.patch.object(channels, "CHANNELS_PATH", ch_path):
                channels.ensure_channels_initialized()
                channels.update_channel("taaraf", {
                    "enabled_platforms": {"youtube": True, "facebook": True, "instagram": True, "tiktok": True}
                })
                partial = {"format": "reel", "youtube_url": "https://yt", "facebook_url": "https://fb"}
                full = {
                    "format": "reel",
                    "youtube_url": "https://yt",
                    "facebook_url": "https://fb",
                    "instagram_url": "https://ig",
                    "tiktok_url": "https://tt",
                }
                self.assertFalse(reels_routes._is_all_platforms_published(partial))
                self.assertTrue(reels_routes._is_all_platforms_published(full))

    def test_compress_rendered_final_replaces_when_smaller(self):
        with tempfile.TemporaryDirectory() as td:
            final_mp4 = os.path.join(td, "final.mp4")
            with open(final_mp4, "wb") as f:
                f.write(b"x" * 200)

            def fake_ensure(src, dst, force=False):
                with open(dst, "wb") as f:
                    f.write(b"y" * 60)
                return {"path": dst, "source_bytes": 200, "publish_bytes": 60, "encode_sec": 1.2}

            with mock.patch.object(meta_upload, "is_ig_compliant_mp4", return_value=False), \
                 mock.patch.object(meta_upload, "ensure_publish_copy", side_effect=fake_ensure):
                res = reels_routes._compress_rendered_final_sync(td)

            self.assertTrue(res["replaced"])
            self.assertEqual(res["source_bytes"], 200)
            self.assertEqual(res["final_bytes"], 60)
            self.assertEqual(os.path.getsize(final_mp4), 60)
            self.assertFalse(os.path.exists(os.path.join(td, "final.publish.mp4")))


if __name__ == "__main__":
    unittest.main()
