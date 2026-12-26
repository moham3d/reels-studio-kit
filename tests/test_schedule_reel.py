"""Tests for schedule_reel MCP tool, native YouTube/Facebook scheduling, and publish_mode validation."""

from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import publish_all
import reels_mcp
import youtube_upload


class TestScheduleHelpers(unittest.TestCase):
    def test_normalize_publish_mode(self):
        self.assertEqual(publish_all.normalize_publish_mode(""), "render_only")
        self.assertEqual(publish_all.normalize_publish_mode(None), "render_only")
        self.assertEqual(publish_all.normalize_publish_mode("render_only"), "render_only")
        self.assertEqual(publish_all.normalize_publish_mode("schedule"), "schedule")
        self.assertEqual(publish_all.normalize_publish_mode("PUBLISH_NOW"), "publish_now")
        with self.assertRaises(ValueError):
            publish_all.normalize_publish_mode("whenever_free_text")

    def test_parse_scheduled_at_valid_and_invalid(self):
        future = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)
        iso_z = future.strftime("%Y-%m-%dT%H:%M:%SZ")
        dt_utc, rfc, ts = publish_all.parse_scheduled_at(iso_z)
        self.assertEqual(dt_utc, future)
        self.assertEqual(rfc, iso_z)
        self.assertEqual(ts, int(future.timestamp()))

        iso_plus = (future + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S+02:00")
        dt_utc2, rfc2, ts2 = publish_all.parse_scheduled_at(iso_plus)
        self.assertEqual(dt_utc2, future)
        self.assertEqual(rfc2, iso_z)
        self.assertEqual(ts2, int(future.timestamp()))

        with self.assertRaises(ValueError):
            publish_all.parse_scheduled_at("")
        with self.assertRaises(ValueError):
            publish_all.parse_scheduled_at("2030-01-01T12:00:00")  # naive (no tz)
        with self.assertRaises(ValueError):
            publish_all.parse_scheduled_at("not-a-date")
        with self.assertRaises(ValueError):
            past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            publish_all.parse_scheduled_at(past, require_future=True)


class TestYouTubeNativeSchedule(unittest.TestCase):
    def test_upload_video_sets_private_and_publish_at(self):
        captured = {}

        class _FakeInsert:
            def next_chunk(self):
                return None, {"id": "abc123XYZ00"}

        class _FakeVideos:
            def insert(self, body, media_body, part):
                captured["body"] = body
                captured["part"] = part
                return _FakeInsert()

        class _FakeYT:
            def videos(self):
                return _FakeVideos()

        with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
            tmp.write(b"fake")
            tmp.flush()
            with patch.object(youtube_upload, "get_service", return_value=_FakeYT()), \
                 patch.object(youtube_upload, "fetch_authenticated_channel_info", return_value={"id": "UC123", "title": "Test"}), \
                 patch.object(youtube_upload.channels, "assert_youtube_channel_unique"), \
                 patch.object(youtube_upload.channels, "get_channel", return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC123", "privacy": "public"}}):
                res = youtube_upload.upload_video(
                    tmp.name,
                    {"title": "T", "description": "D", "tags": ["a"]},
                    channel_id="taaraf",
                    publish_at="2027-01-10T12:00:00Z",
                )

        self.assertEqual(captured["body"]["status"]["privacyStatus"], "private")
        self.assertEqual(captured["body"]["status"]["publishAt"], "2027-01-10T12:00:00Z")
        self.assertEqual(res["url"], "https://youtube.com/watch?v=abc123XYZ00")
        self.assertEqual(res["scheduled_at"], "2027-01-10T12:00:00Z")
        self.assertEqual(res["status"], "scheduled")


class TestPublishUnifiedSchedule(unittest.TestCase):
    def _make_reel(self, tmpdir: str, slug: str = "sched-test"):
        rdir = os.path.join(tmpdir, slug)
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, "final.mp4"), "wb") as f:
            f.write(b"fake-mp4")
        meta = {
            "reel_id": slug,
            "channel_id": "taaraf",
            "title": "Test Title",
            "description": "Test Desc",
            "hashtags": "#shorts",
            "format": "reel",
            "status": "rendered",
        }
        mpath = os.path.join(rdir, "metadata.json")
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        return rdir, mpath

    def test_schedule_native_platforms_and_sets_published_status(self):
        future = (datetime.now(timezone.utc) + timedelta(days=3)).replace(microsecond=0)
        sched_iso = (future + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S+02:00")
        expected_rfc = future.strftime("%Y-%m-%dT%H:%M:%SZ")
        expected_ts = int(future.timestamp())

        with tempfile.TemporaryDirectory() as tmpdir:
            _, mpath = self._make_reel(tmpdir)
            mock_yt = MagicMock(return_value={"id": "yt1", "url": "https://youtube.com/watch?v=yt1"})
            mock_fb = MagicMock(return_value={"video_id": "fb1", "url": "https://www.facebook.com/reel/fb1"})
            mock_ig = MagicMock()
            mock_tt = MagicMock()

            with patch.object(publish_all, "REELS_DIR", tmpdir), \
                 patch.dict(os.environ, {"REELS_PUBLISH_TRANSCODE": "0"}), \
                 patch.object(publish_all.channels, "get_channel", return_value={
                     "enabled_platforms": {"youtube": True, "facebook": True, "instagram": True, "tiktok": True},
                     "youtube_defaults": {"privacy": "public"},
                 }), \
                 patch.object(publish_all.youtube_upload, "has_credentials", return_value=True), \
                 patch.object(publish_all.youtube_upload, "upload_video", mock_yt), \
                 patch.object(publish_all.meta_upload, "upload_facebook_reel", mock_fb), \
                 patch.object(publish_all.meta_upload, "upload_instagram_reel", mock_ig), \
                 patch.object(publish_all, "_publish_tiktok", mock_tt):
                res = publish_all.publish_unified(
                    "sched-test",
                    platforms=["youtube", "facebook", "instagram", "tiktok"],
                    scheduled_at=sched_iso,
                )

            self.assertEqual(mock_yt.call_args.kwargs["publish_at"], expected_rfc)
            self.assertEqual(mock_fb.call_args.kwargs["scheduled_ts"], expected_ts)
            mock_ig.assert_not_called()
            mock_tt.assert_not_called()
            self.assertEqual(res["instagram"]["code"], "SCHEDULE_UNSUPPORTED")
            self.assertEqual(res["tiktok"]["code"], "SCHEDULE_UNSUPPORTED")

            saved = json.load(open(mpath, "r", encoding="utf-8"))
            self.assertEqual(saved["status"], "published")
            self.assertEqual(saved["scheduled_at"], sched_iso)
            self.assertEqual(saved["publish_mode"], "schedule")
            self.assertEqual(saved["youtube_url"], "https://youtube.com/watch?v=yt1")
            self.assertEqual(saved["facebook_url"], "https://www.facebook.com/reel/fb1")

    def test_schedule_facebook_never_falls_back_to_immediate_cdp(self):
        future = (datetime.now(timezone.utc) + timedelta(days=3)).replace(microsecond=0)
        sched_iso = future.strftime("%Y-%m-%dT%H:%M:%SZ")

        with tempfile.TemporaryDirectory() as tmpdir:
            self._make_reel(tmpdir)
            mock_fb_cdp = MagicMock()
            with patch.object(publish_all, "REELS_DIR", tmpdir), \
                 patch.dict(os.environ, {"REELS_PUBLISH_TRANSCODE": "0"}), \
                 patch.object(publish_all.channels, "get_channel", return_value={
                     "enabled_platforms": {"facebook": True},
                     "youtube_defaults": {"privacy": "public"},
                 }), \
                 patch.object(publish_all.meta_upload, "upload_facebook_reel", side_effect=RuntimeError("API down")), \
                 patch.object(publish_all, "_publish_facebook_cdp", mock_fb_cdp):
                res = publish_all.publish_unified("sched-test", platforms=["facebook"], scheduled_at=sched_iso)

            mock_fb_cdp.assert_not_called()
            self.assertIn("API down", res["facebook"]["error"])


class TestMcpSchema(unittest.TestCase):
    def test_schedule_reel_and_publish_mode_enum_present(self):
        by_name = {t["name"]: t for t in reels_mcp.MCP_TOOLS_SPEC}
        self.assertIn("schedule_reel", by_name)
        sched = by_name["schedule_reel"]
        self.assertEqual(sched["inputSchema"]["required"], ["reel_id", "scheduled_at"])
        self.assertIn("scheduled_at", sched["inputSchema"]["properties"])

        create_props = by_name["create_reel"]["inputSchema"]["properties"]
        self.assertEqual(
            create_props["publish_mode"]["enum"],
            ["render_only", "schedule", "publish_now"],
        )


if __name__ == "__main__":
    unittest.main()
