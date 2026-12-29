"""Tests for YouTube-only API-only social posts & comments workflow."""

from __future__ import annotations

import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

import channels
import youtube_upload


class _FakeReq:
    def __init__(self, payload: Any):
        self._payload = payload

    def execute(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeYouTube:
    def __init__(
        self,
        *,
        uc_id: str = "UC_TAARAF_TEST",
        comment_id: str = "UgzTestComment1",
        thread_id: str = "UgzTestThread1",
        readback_video_id: str = "abc12345678",
        readback_author_uc: str = "UC_TAARAF_TEST",
        readback_items: Optional[List[Dict[str, Any]]] = None,
        thread_readback_items: Optional[List[Dict[str, Any]]] = None,
        insert_response: Optional[Dict[str, Any]] = None,
    ):
        self.uc_id = uc_id
        self.comment_id = comment_id
        self.thread_id = thread_id
        self.readback_video_id = readback_video_id
        self.readback_author_uc = readback_author_uc
        self.readback_items = readback_items
        self.thread_readback_items = thread_readback_items
        self.insert_response = insert_response
        self.insert_calls: List[Dict[str, Any]] = []
        self.comments_list_calls: List[Dict[str, Any]] = []
        self.threads_list_calls: List[Dict[str, Any]] = []

    def channels(self):
        outer = self

        class _Channels:
            def list(self, **kwargs):
                return _FakeReq(
                    {
                        "items": [
                            {
                                "id": outer.uc_id,
                                "snippet": {"title": "Taaraf Test", "customUrl": "@taaraf_test"},
                                "statistics": {},
                            }
                        ]
                    }
                )

        return _Channels()

    def commentThreads(self):
        outer = self

        class _Threads:
            def insert(self, part=None, body=None):
                outer.insert_calls.append({"part": part, "body": body})
                if outer.insert_response is not None:
                    return _FakeReq(outer.insert_response)
                return _FakeReq(
                    {
                        "id": outer.thread_id,
                        "snippet": {
                            "videoId": body["snippet"]["videoId"],
                            "topLevelComment": {
                                "id": outer.comment_id,
                                "snippet": {
                                    "videoId": body["snippet"]["videoId"],
                                    "authorChannelId": {"value": outer.uc_id},
                                    "textOriginal": body["snippet"]["topLevelComment"]["snippet"]["textOriginal"],
                                },
                            },
                        },
                    }
                )

            def list(self, **kwargs):
                outer.threads_list_calls.append(kwargs)
                if outer.thread_readback_items is not None:
                    return _FakeReq({"items": outer.thread_readback_items})
                return _FakeReq(
                    {
                        "items": [
                            {
                                "id": outer.thread_id,
                                "snippet": {
                                    "videoId": outer.readback_video_id,
                                    "topLevelComment": {
                                        "id": outer.comment_id,
                                        "snippet": {
                                            "videoId": outer.readback_video_id,
                                            "authorChannelId": {"value": outer.readback_author_uc},
                                        },
                                    },
                                },
                            }
                        ]
                    }
                )

        return _Threads()

    def comments(self):
        outer = self

        class _Comments:
            def list(self, **kwargs):
                outer.comments_list_calls.append(kwargs)
                if outer.readback_items is not None:
                    return _FakeReq({"items": outer.readback_items})
                return _FakeReq(
                    {
                        "items": [
                            {
                                "id": outer.comment_id,
                                "snippet": {
                                    "videoId": outer.readback_video_id,
                                    "authorChannelId": {"value": outer.readback_author_uc},
                                },
                            }
                        ]
                    }
                )

        return _Comments()


class TestYouTubeCommentClient(unittest.TestCase):
    def test_comments_scope_in_full_scopes_and_auth_status(self):
        import json
        import os
        import tempfile

        self.assertEqual(
            youtube_upload.COMMENTS_SCOPE,
            "https://www.googleapis.com/auth/youtube.force-ssl",
        )
        self.assertIn(youtube_upload.COMMENTS_SCOPE, youtube_upload.FULL_SCOPES)
        with tempfile.TemporaryDirectory() as td:
            fake_tok = os.path.join(td, "yt_token.json")
            with open(fake_tok, "w", encoding="utf-8") as f:
                json.dump({"scopes": ["https://www.googleapis.com/auth/youtube.upload"]}, f)
            with (
                mock.patch.object(youtube_upload, "token_path", return_value=fake_tok),
                mock.patch.object(
                    channels,
                    "get_channel",
                    return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}},
                ),
            ):
                self.assertFalse(youtube_upload.has_comments_scope("taaraf"))
                st = youtube_upload.get_auth_status("taaraf")
                self.assertTrue(st["connected"])
                self.assertFalse(st["has_comments_scope"])

    def test_post_youtube_comment_rejects_missing_scope(self):
        with mock.patch.object(youtube_upload, "has_comments_scope", return_value=False):
            with self.assertRaises(channels.ChannelError) as ctx:
                youtube_upload.post_youtube_comment("abc12345678", "Question?", channel_id="taaraf")
            self.assertEqual(ctx.exception.code, "YOUTUBE_SCOPE_MISSING")
            self.assertEqual(ctx.exception.status_code, 403)

    def test_post_youtube_comment_verifies_readback_and_reports_manual_pin(self):
        fake_yt = _FakeYouTube(
            uc_id="UC_TAARAF_TEST",
            comment_id="UgzTestComment1",
            thread_id="UgzTestThread1",
            readback_video_id="abc12345678",
            readback_author_uc="UC_TAARAF_TEST",
        )
        with (
            mock.patch.object(youtube_upload, "has_comments_scope", return_value=True),
            mock.patch.object(
                channels,
                "get_channel",
                return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}},
            ),
            mock.patch.object(channels, "assert_youtube_channel_unique", return_value=None),
        ):
            res = youtube_upload.post_youtube_comment(
                "abc12345678",
                "Which cave was deeper?",
                channel_id="taaraf",
                service=fake_yt,
            )
        self.assertTrue(res["verified"])
        self.assertEqual(res["id"], "UgzTestComment1")
        self.assertEqual(res["thread_id"], "UgzTestThread1")
        self.assertEqual(res["video_id"], "abc12345678")
        self.assertEqual(res["channel_id"], "taaraf")
        self.assertEqual(res["youtube_channel_id"], "UC_TAARAF_TEST")
        self.assertFalse(res["pinned"])
        self.assertEqual(res["pin_status"], "PIN_MANUAL_REQUIRED")
        self.assertEqual(res["url"], "https://www.youtube.com/watch?v=abc12345678&lc=UgzTestComment1")
        self.assertEqual(len(fake_yt.insert_calls), 1)
        self.assertEqual(len(fake_yt.comments_list_calls), 1)

    def test_post_youtube_comment_rejects_mismatched_readback_video_or_author(self):
        with (
            mock.patch.object(youtube_upload, "has_comments_scope", return_value=True),
            mock.patch.object(
                channels,
                "get_channel",
                return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}},
            ),
            mock.patch.object(channels, "assert_youtube_channel_unique", return_value=None),
        ):
            wrong_vid_yt = _FakeYouTube(
                uc_id="UC_TAARAF_TEST",
                comment_id="UgzBad1",
                thread_id="UgzThreadBad1",
                readback_video_id="WRONG_VIDEO",
                readback_author_uc="UC_TAARAF_TEST",
            )
            with self.assertRaises(channels.ChannelError) as ctx1:
                youtube_upload.post_youtube_comment("abc12345678", "Hello?", channel_id="taaraf", service=wrong_vid_yt)
            self.assertEqual(ctx1.exception.code, "PUBLISH_UNVERIFIED")
            self.assertEqual(ctx1.exception.status_code, 502)

            wrong_author_yt = _FakeYouTube(
                uc_id="UC_TAARAF_TEST",
                comment_id="UgzBad2",
                thread_id="UgzThreadBad2",
                readback_video_id="abc12345678",
                readback_author_uc="UC_OTHER_CHANNEL",
            )
            with self.assertRaises(channels.ChannelError) as ctx2:
                youtube_upload.post_youtube_comment("abc12345678", "Hello?", channel_id="taaraf", service=wrong_author_yt)
            self.assertEqual(ctx2.exception.code, "PUBLISH_UNVERIFIED")

    def test_post_youtube_comment_rejects_channel_mismatch_and_invalid_text(self):
        with (
            mock.patch.object(youtube_upload, "has_comments_scope", return_value=True),
            mock.patch.object(
                channels,
                "get_channel",
                return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC_EXPECTED"}},
            ),
            mock.patch.object(channels, "assert_youtube_channel_unique", return_value=None),
        ):
            yt = _FakeYouTube(uc_id="UC_WRONG")
            with self.assertRaises(channels.ChannelError) as ctx_mm:
                youtube_upload.post_youtube_comment("abc12345678", "Hi", channel_id="taaraf", service=yt)
            self.assertEqual(ctx_mm.exception.code, "YOUTUBE_CHANNEL_MISMATCH")
            self.assertEqual(ctx_mm.exception.status_code, 409)

            with self.assertRaises(channels.ChannelError) as ctx_txt:
                youtube_upload.post_youtube_comment("abc12345678", "   ", channel_id="taaraf", service=yt)
            self.assertEqual(ctx_txt.exception.code, "INVALID_TEXT")
            self.assertEqual(ctx_txt.exception.status_code, 400)
            self.assertEqual(len(yt.insert_calls), 0)

    def test_post_youtube_comment_falls_back_to_comment_threads_readback(self):
        with (
            mock.patch.object(youtube_upload, "has_comments_scope", return_value=True),
            mock.patch.object(
                channels,
                "get_channel",
                return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}},
            ),
            mock.patch.object(channels, "assert_youtube_channel_unique", return_value=None),
        ):
            yt = _FakeYouTube(
                uc_id="UC_TAARAF_TEST",
                comment_id="UgzFallback1",
                thread_id="UgzFallbackThread1",
                readback_video_id="abc12345678",
                readback_author_uc="UC_TAARAF_TEST",
                readback_items=[],
            )
            res = youtube_upload.post_youtube_comment("abc12345678", "Fallback test", channel_id="taaraf", service=yt)
        self.assertTrue(res["verified"])
        self.assertEqual(len(yt.comments_list_calls), 1)
        self.assertEqual(len(yt.threads_list_calls), 1)


class TestSocialPostsStore(unittest.TestCase):
    def setUp(self):
        import json
        import os
        import tempfile

        self._td = tempfile.TemporaryDirectory()
        self.reels_dir = self._td.name
        self._json = json
        self._os = os

    def tearDown(self):
        self._td.cleanup()

    def _make_reel(self, slug: str, *, channel_id: str = "taaraf", youtube_url: str = "", cover: bool = True):
        rdir = self._os.path.join(self.reels_dir, slug)
        self._os.makedirs(rdir, exist_ok=True)
        meta = {"reel_id": slug, "channel_id": channel_id, "title": f"Title {slug}"}
        if youtube_url:
            meta["youtube_url"] = youtube_url
            meta["status"] = "published"
        else:
            meta["status"] = "rendered"
        with open(self._os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            self._json.dump(meta, f)
        if cover:
            with open(self._os.path.join(rdir, "cover.jpg"), "wb") as f:
                f.write(b"fake-jpeg-bytes-" + slug.encode("utf-8"))
        return rdir

    def test_brand_leak_rejected_on_draft_and_send(self):
        import social_posts as sp

        self._make_reel("dt-ep1", channel_id="doodle_twist")
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.create_social_item(
                "dt-ep1",
                {"kind": "comment", "platform": "youtube", "text": "Check out @taaraf.eg too!"},
                actor="channel:doodle_twist",
                reels_dir=self.reels_dir,
            )
        self.assertEqual(ctx.exception.code, "CROSS_CHANNEL_BRAND_LEAK")
        self.assertEqual(ctx.exception.status_code, 400)

        # Clean draft -> approve -> inject leak on disk -> send must still reject!
        created = sp.create_social_item(
            "dt-ep1",
            {"kind": "comment", "platform": "youtube", "text": "Would you open the door?"},
            actor="channel:doodle_twist",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("dt-ep1", created["id"], actor="channel:doodle_twist", reels_dir=self.reels_dir)
        spath = self._os.path.join(self.reels_dir, "dt-ep1", sp.SOCIAL_POSTS_FILENAME)
        data = self._json.load(open(spath, "r", encoding="utf-8"))
        data["items"][0]["text"] = "Visit @taaraf.eg"
        with open(spath, "w", encoding="utf-8") as f:
            self._json.dump(data, f)
        with self.assertRaises(sp.SocialPostError) as ctx2:
            sp.send_social_item("dt-ep1", created["id"], actor="channel:doodle_twist", reels_dir=self.reels_dir)
        self.assertEqual(ctx2.exception.code, "CROSS_CHANNEL_BRAND_LEAK")

    def test_empty_and_oversized_text_rejected(self):
        import social_posts as sp

        self._make_reel("t-text", channel_id="taaraf")
        for bad in ("", "   ", "x" * 10001):
            with self.assertRaises(sp.SocialPostError) as ctx:
                sp.create_social_item(
                    "t-text",
                    {"kind": "comment", "platform": "youtube", "text": bad},
                    actor="mohamed",
                    reels_dir=self.reels_dir,
                )
            self.assertEqual(ctx.exception.code, "INVALID_TEXT")
            self.assertEqual(ctx.exception.status_code, 400)

    def test_non_youtube_platform_returns_disabled_or_unsupported(self):
        import social_posts as sp

        self._make_reel("t-plat", channel_id="taaraf")
        item = sp.create_social_item(
            "t-plat",
            {"kind": "teaser", "platform": "facebook", "text": "Coming soon!"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("t-plat", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        # Facebook is OFF for taaraf -> PLATFORM_DISABLED (403)
        with self.assertRaises(sp.SocialPostError) as ctx_off:
            sp.send_social_item("t-plat", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        self.assertEqual(ctx_off.exception.code, "PLATFORM_DISABLED")
        self.assertEqual(ctx_off.exception.status_code, 403)

        # Mock Facebook ON -> PLATFORM_UNSUPPORTED (501)
        fake_ch = dict(channels.get_channel("taaraf"))
        fake_ch["enabled_platforms"] = {"youtube": True, "facebook": True, "instagram": False, "tiktok": False}
        with mock.patch.object(channels, "get_channel", return_value=fake_ch):
            with self.assertRaises(sp.SocialPostError) as ctx_on:
                sp.send_social_item("t-plat", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        self.assertEqual(ctx_on.exception.code, "PLATFORM_UNSUPPORTED")
        self.assertEqual(ctx_on.exception.status_code, 501)

    def test_teaser_draft_warns_when_published_and_send_blocks_already_published(self):
        import social_posts as sp

        self._make_reel("t-pub", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        item = sp.create_social_item(
            "t-pub",
            {"kind": "teaser", "platform": "youtube", "text": "Soon!"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        self.assertIn("ALREADY_PUBLISHED", item["warnings"])
        sp.approve_social_item("t-pub", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item("t-pub", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        self.assertEqual(ctx.exception.code, "ALREADY_PUBLISHED")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_teaser_send_returns_post_unsupported_and_marks_terminal(self):
        import social_posts as sp

        self._make_reel("t-tease", channel_id="taaraf")
        item = sp.create_social_item(
            "t-tease",
            {"kind": "teaser", "platform": "youtube", "text": "New mystery tomorrow!"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        self.assertEqual(item["cover_file"], "cover.jpg")
        self.assertTrue(item["cover_hash"])
        sp.approve_social_item("t-tease", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item("t-tease", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        self.assertEqual(ctx.exception.code, "POST_UNSUPPORTED")
        self.assertEqual(ctx.exception.status_code, 501)
        self.assertEqual(ctx.exception.extra["manual_copy"]["text"], "New mystery tomorrow!")
        self.assertEqual(ctx.exception.extra["manual_copy"]["cover_file"], "cover.jpg")

        saved = sp.get_social_item("t-tease", item["id"], reels_dir=self.reels_dir)
        self.assertEqual(saved["status"], "unsupported")
        # Subsequent send remains unsupported/terminal
        with self.assertRaises(sp.SocialPostError) as ctx2:
            sp.send_social_item("t-tease", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        self.assertEqual(ctx2.exception.code, "POST_UNSUPPORTED")

    def test_edit_resets_approval_only_when_content_changes(self):
        import social_posts as sp

        self._make_reel("t-edit", channel_id="taaraf")
        item = sp.create_social_item(
            "t-edit",
            {"kind": "teaser", "platform": "youtube", "text": "Original teaser"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("t-edit", item["id"], actor="mohamed", reels_dir=self.reels_dir)

        # Updating only scheduled_for keeps approval intact
        same_content = sp.update_social_item(
            "t-edit",
            item["id"],
            {"scheduled_for": "2026-12-22T12:00:00Z", "text": "Original teaser"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        self.assertEqual(same_content["status"], "approved")
        self.assertEqual(same_content["approved_by"], "mohamed")

        # Changing text resets status to draft and clears approval
        changed = sp.update_social_item(
            "t-edit",
            item["id"],
            {"text": "Updated teaser copy"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        self.assertEqual(changed["status"], "draft")
        self.assertEqual(changed["approved_by"], "")
        self.assertEqual(changed["approved_at"], "")

    def test_send_requires_approval_and_ignores_caller_actor(self):
        import social_posts as sp

        self._make_reel("t-gate", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        item = sp.create_social_item(
            "t-gate",
            {"kind": "comment", "platform": "youtube", "text": "What do you think?", "created_by": "mohamed"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        self.assertEqual(item["created_by"], "channel:taaraf")
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item("t-gate", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        self.assertEqual(ctx.exception.code, "ITEM_NOT_APPROVED")
        self.assertEqual(ctx.exception.status_code, 409)

        approved = sp.approve_social_item("t-gate", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        self.assertEqual(approved["approved_by"], "channel:taaraf")

    def test_comment_send_idempotent_even_if_metadata_loses_url(self):
        import social_posts as sp

        rdir = self._make_reel("t-idem", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        calls = []

        def fake_poster(video_id, text, channel_id="taaraf"):
            calls.append((video_id, text, channel_id))
            return {
                "id": "UgzIdem1",
                "thread_id": "UgzIdemT1",
                "video_id": video_id,
                "channel_id": channel_id,
                "youtube_channel_id": "UCCOlY0iaVRZL1-FSpCHgEag",
                "url": f"https://www.youtube.com/watch?v={video_id}&lc=UgzIdem1",
                "verified": True,
                "pinned": False,
                "pin_status": "PIN_MANUAL_REQUIRED",
            }

        item = sp.create_social_item(
            "t-idem",
            {"kind": "comment", "platform": "youtube", "text": "Which clue surprised you?"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("t-idem", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        res1 = sp.send_social_item(
            "t-idem", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir, yt_poster=fake_poster
        )
        self.assertFalse(res1["deduplicated"])
        self.assertEqual(res1["item"]["status"], "sent")
        self.assertEqual(len(calls), 1)

        # Strip youtube_url from metadata.json; idempotent retry still returns verified receipt!
        mpath = self._os.path.join(rdir, "metadata.json")
        meta = self._json.load(open(mpath, "r", encoding="utf-8"))
        meta.pop("youtube_url", None)
        with open(mpath, "w", encoding="utf-8") as f:
            self._json.dump(meta, f)

        res2 = sp.send_social_item(
            "t-idem", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir, yt_poster=fake_poster
        )
        self.assertTrue(res2["deduplicated"])
        self.assertEqual(res2["item"]["receipt"]["id"], "UgzIdem1")
        self.assertEqual(len(calls), 1)

        # Fresh unsent comment without youtube_url fails NOT_PUBLISHED (409)
        fresh = sp.create_social_item(
            "t-idem",
            {"kind": "comment", "platform": "youtube", "text": "A brand new question"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("t-idem", fresh["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item(
                "t-idem", fresh["id"], actor="channel:taaraf", reels_dir=self.reels_dir, yt_poster=fake_poster
            )
        self.assertEqual(ctx.exception.code, "NOT_PUBLISHED")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_cross_reel_duplicate_comment_id_marks_unverified_and_blocks_retry(self):
        import social_posts as sp

        self._make_reel("r-one", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=11111111111")
        self._make_reel("r-two", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=22222222222")

        def dup_poster(video_id, text, channel_id="taaraf"):
            return {
                "id": "UgzDup1",
                "thread_id": "UgzDupT1",
                "video_id": video_id,
                "channel_id": channel_id,
                "url": f"https://www.youtube.com/watch?v={video_id}&lc=UgzDup1",
                "verified": True,
                "pinned": False,
                "pin_status": "PIN_MANUAL_REQUIRED",
            }

        i1 = sp.create_social_item("r-one", {"kind": "comment", "platform": "youtube", "text": "First"}, actor="mohamed", reels_dir=self.reels_dir)
        sp.approve_social_item("r-one", i1["id"], actor="mohamed", reels_dir=self.reels_dir)
        sp.send_social_item("r-one", i1["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=dup_poster)

        i2 = sp.create_social_item("r-two", {"kind": "comment", "platform": "youtube", "text": "Second"}, actor="mohamed", reels_dir=self.reels_dir)
        sp.approve_social_item("r-two", i2["id"], actor="mohamed", reels_dir=self.reels_dir)
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item("r-two", i2["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=dup_poster)
        self.assertEqual(ctx.exception.code, "PUBLISH_UNVERIFIED")
        self.assertEqual(ctx.exception.status_code, 502)
        saved = sp.get_social_item("r-two", i2["id"], reels_dir=self.reels_dir)
        self.assertEqual(saved["status"], "unverified")
        self.assertFalse(saved["receipt"]["verified"])

        with self.assertRaises(sp.SocialPostError) as ctx_retry:
            sp.send_social_item("r-two", i2["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=dup_poster)
        self.assertEqual(ctx_retry.exception.code, "ITEM_UNVERIFIED")
        self.assertEqual(ctx_retry.exception.status_code, 409)

    def test_failed_comment_retryable_in_place_and_dry_run_no_call(self):
        import social_posts as sp

        self._make_reel("t-retry", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        item = sp.create_social_item(
            "t-retry",
            {"kind": "comment", "platform": "youtube", "text": "Retry me"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("t-retry", item["id"], actor="mohamed", reels_dir=self.reels_dir)

        called = {"n": 0}

        def dry_fail(video_id, text, channel_id="taaraf"):
            called["n"] += 1
            raise AssertionError("yt_poster must not be called during dry_run")

        dry = sp.send_social_item(
            "t-retry", item["id"], actor="mohamed", dry_run=True, reels_dir=self.reels_dir, yt_poster=dry_fail
        )
        self.assertTrue(dry["dry_run"])
        self.assertTrue(dry["would_send"])
        self.assertEqual(called["n"], 0)
        self.assertEqual(sp.get_social_item("t-retry", item["id"], reels_dir=self.reels_dir)["status"], "approved")

        def boom(video_id, text, channel_id="taaraf"):
            raise RuntimeError("transient network error")

        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item("t-retry", item["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=boom)
        self.assertEqual(ctx.exception.code, "SEND_FAILED")
        self.assertEqual(sp.get_social_item("t-retry", item["id"], reels_dir=self.reels_dir)["status"], "failed")

        def ok_poster(video_id, text, channel_id="taaraf"):
            return {
                "id": "UgzOk1",
                "thread_id": "UgzOkT1",
                "video_id": video_id,
                "channel_id": channel_id,
                "url": f"https://www.youtube.com/watch?v={video_id}&lc=UgzOk1",
                "verified": True,
                "pinned": False,
                "pin_status": "PIN_MANUAL_REQUIRED",
            }

        res = sp.send_social_item("t-retry", item["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=ok_poster)
        self.assertEqual(res["item"]["status"], "sent")

    def test_cancel_blocks_terminal_and_allows_unsent(self):
        import social_posts as sp

        self._make_reel("t-cancel", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        item = sp.create_social_item(
            "t-cancel",
            {"kind": "comment", "platform": "youtube", "text": "Cancel me"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        cancelled = sp.cancel_social_item("t-cancel", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        self.assertEqual(cancelled["status"], "cancelled")
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.cancel_social_item("t-cancel", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        self.assertEqual(ctx.exception.code, "ITEM_TERMINAL")
        self.assertEqual(ctx.exception.status_code, 409)


class TestSocialPostsRoutesAndCleanup(unittest.TestCase):
    def setUp(self):
        import asyncio
        import json
        import os
        import tempfile

        self._asyncio = asyncio
        self._json = json
        self._os = os
        self._td = tempfile.TemporaryDirectory()
        self.reels_dir = self._td.name
        self.viedit_dir = os.path.join(self._td.name, "_viedit")
        os.makedirs(self.viedit_dir, exist_ok=True)

    def tearDown(self):
        self._td.cleanup()

    def _make_req(self, *, scoped_channel_id=None, agent_role="mohamed", body=None):
        req = mock.Mock()
        req.state = mock.Mock(scoped_channel_id=scoped_channel_id, agent_role=agent_role)
        req.headers = {}

        async def _json():
            return body if body is not None else {}

        req.json = _json
        return req

    def _make_reel(self, slug: str, *, channel_id: str = "taaraf", youtube_url: str = "", locked: bool = False):
        rdir = self._os.path.join(self.reels_dir, slug)
        self._os.makedirs(rdir, exist_ok=True)
        meta = {
            "reel_id": slug,
            "channel_id": channel_id,
            "title": slug,
            "status": "published" if youtube_url else "rendered",
        }
        if youtube_url:
            meta["youtube_url"] = youtube_url
        if locked:
            meta["locked"] = True
        with open(self._os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            self._json.dump(meta, f)
        with open(self._os.path.join(rdir, "final.mp4"), "wb") as f:
            f.write(b"mp4")
        with open(self._os.path.join(rdir, "broll_temp.bin"), "wb") as f:
            f.write(b"temp")
        return rdir

    def test_cleanup_preserves_social_posts_json(self):
        import reels_routes
        import social_posts as sp

        rdir = self._make_reel("pub-clean", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        sp.create_social_item(
            "pub-clean",
            {"kind": "comment", "platform": "youtube", "text": "Keep me!"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        with (
            mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir),
            mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir),
        ):
            manifest = reels_routes._cleanup_published_reel_disk_sync("pub-clean")
        self.assertIn("social_posts.json", manifest["kept_files"])
        self.assertTrue(self._os.path.isfile(self._os.path.join(rdir, "social_posts.json")))
        self.assertFalse(self._os.path.isfile(self._os.path.join(rdir, "broll_temp.bin")))

    def test_rest_social_items_bypass_reel_locked_and_full_flow(self):
        import reels_routes
        import youtube_upload

        self._make_reel(
            "locked-yt",
            channel_id="taaraf",
            youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k",
            locked=True,
        )
        fake_receipt = {
            "id": "UgzRest1",
            "thread_id": "UgzRestT1",
            "video_id": "SAj6gaZRa2k",
            "channel_id": "taaraf",
            "url": "https://www.youtube.com/watch?v=SAj6gaZRa2k&lc=UgzRest1",
            "verified": True,
            "pinned": False,
            "pin_status": "PIN_MANUAL_REQUIRED",
        }
        with (
            mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir),
            mock.patch.object(youtube_upload, "post_youtube_comment", return_value=fake_receipt),
        ):
            c_res = self._asyncio.run(
                reels_routes.api_create_social_item(
                    "locked-yt",
                    self._make_req(body={"kind": "comment", "platform": "youtube", "text": "Locked reel question?"}),
                )
            )
            self.assertEqual(c_res["status"], "ok")
            item_id = c_res["item"]["id"]

            a_res = self._asyncio.run(
                reels_routes.api_approve_social_item("locked-yt", item_id, self._make_req())
            )
            self.assertEqual(a_res["item"]["status"], "approved")

            s_res = self._asyncio.run(
                reels_routes.api_send_social_item("locked-yt", item_id, self._make_req(body={}))
            )
            self.assertEqual(s_res["item"]["status"], "sent")
            self.assertEqual(s_res["item"]["receipt"]["pin_status"], "PIN_MANUAL_REQUIRED")

            l_res = self._asyncio.run(
                reels_routes.api_list_social_items("locked-yt", self._make_req())
            )
            self.assertEqual(l_res["count"], 1)

    def test_rest_channel_isolation_and_server_derived_actor(self):
        import reels_routes

        self._make_reel("dt-iso", channel_id="doodle_twist", youtube_url="https://youtube.com/watch?v=rLlTpMNAiE4")
        self._make_reel("ta-iso", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")

        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir):
            # taaraf scoped key blocked from doodle_twist reel
            forb = self._asyncio.run(
                reels_routes.api_create_social_item(
                    "dt-iso",
                    self._make_req(
                        scoped_channel_id="taaraf",
                        agent_role="channel:taaraf",
                        body={"kind": "comment", "platform": "youtube", "text": "Nope"},
                    ),
                )
            )
            self.assertEqual(forb.status_code, 403)
            self.assertEqual(self._json.loads(forb.body.decode())["code"], "CHANNEL_FORBIDDEN")

            # Caller passing approved_by='mohamed' from channel:taaraf key must record 'channel:taaraf'
            c_res = self._asyncio.run(
                reels_routes.api_create_social_item(
                    "ta-iso",
                    self._make_req(
                        scoped_channel_id="taaraf",
                        agent_role="channel:taaraf",
                        body={"kind": "comment", "platform": "youtube", "text": "Honest audit", "created_by": "mohamed"},
                    ),
                )
            )
            self.assertEqual(c_res["item"]["created_by"], "channel:taaraf")
            a_res = self._asyncio.run(
                reels_routes.api_approve_social_item(
                    "ta-iso",
                    c_res["item"]["id"],
                    self._make_req(
                        scoped_channel_id="taaraf",
                        agent_role="channel:taaraf",
                        body={"approved_by": "mohamed"},
                    ),
                )
            )
            self.assertEqual(a_res["item"]["approved_by"], "channel:taaraf")

    def test_rest_agt_key_blocked_by_auth_middleware(self):
        import api_keys
        import server

        req = mock.Mock()
        req.method = "POST"
        req.url = mock.Mock(path="/reels/api/ta-iso/social-items")
        req.headers = {"X-Api-Key": "rsk_muse_fake"}
        req.cookies = {}
        req.client = mock.Mock(host="127.0.0.1")
        req.state = mock.Mock(scoped_channel_id=None, agent_role=None)

        async def _call_next(r):
            return mock.Mock(status_code=200)

        with mock.patch.object(
            api_keys,
            "resolve_key",
            return_value={
                "key_id": "rk_muse",
                "name": "muse",
                "channels": ["taaraf"],
                "scopes": ["agent:chat", "agent:tasks"],
                "is_master": False,
            },
        ):
            res = self._asyncio.run(server.auth_middleware(req, _call_next))
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self._json.loads(res.body.decode())["error_code"], "SCOPE_FORBIDDEN")


class TestSocialPostsMCPAndCapabilities(unittest.TestCase):
    def setUp(self):
        import asyncio
        import json
        import os
        import tempfile

        self._asyncio = asyncio
        self._json = json
        self._os = os
        self._td = tempfile.TemporaryDirectory()
        self.reels_dir = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def _make_reel(self, slug: str, *, channel_id: str = "taaraf", youtube_url: str = ""):
        rdir = self._os.path.join(self.reels_dir, slug)
        self._os.makedirs(rdir, exist_ok=True)
        meta = {"reel_id": slug, "channel_id": channel_id, "title": slug}
        if youtube_url:
            meta["youtube_url"] = youtube_url
            meta["status"] = "published"
        with open(self._os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            self._json.dump(meta, f)
        return rdir

    def test_mcp_social_tools_registered_and_capabilities_updated(self):
        import reels_capabilities
        import reels_mcp

        names = {t["name"] for t in reels_mcp.MCP_TOOLS_SPEC}
        expected = {
            "draft_social_post",
            "draft_social_comment",
            "update_social_item",
            "list_social_items",
            "approve_social_item",
            "send_social_item",
            "cancel_social_item",
            "post_youtube_comment",
        }
        self.assertTrue(expected.issubset(names), f"Missing MCP tools: {expected - names}")
        self.assertEqual(reels_capabilities.SERVER_CAPABILITIES["version"], reels_capabilities.STUDIO_VERSION)
        sp_cap = reels_capabilities.SERVER_CAPABILITIES["social_posts"]
        self.assertEqual(sp_cap["policy"], "youtube_api_only_no_browser_fallback")
        self.assertEqual(sp_cap["supported_platforms"], ["youtube"])

    def test_mcp_post_youtube_comment_requires_approved_comment_item(self):
        import reels_mcp
        import reels_routes
        import social_posts as sp

        self._make_reel("mcp-yt", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir):
            draft_c = self._asyncio.run(
                reels_mcp._dispatch_mcp_tool(
                    "draft_social_comment",
                    {"reel_id": "mcp-yt", "text": "Question?", "platform": "youtube"},
                    agent_role="mohamed",
                )
            )
            cid = draft_c["item"]["id"]
            with self.assertRaises(sp.SocialPostError) as ctx_unapp:
                self._asyncio.run(
                    reels_mcp._dispatch_mcp_tool(
                        "post_youtube_comment",
                        {"reel_id": "mcp-yt", "item_id": cid},
                        agent_role="mohamed",
                    )
                )
            self.assertEqual(ctx_unapp.exception.code, "ITEM_NOT_APPROVED")

            draft_t = self._asyncio.run(
                reels_mcp._dispatch_mcp_tool(
                    "draft_social_post",
                    {"reel_id": "mcp-yt", "text": "Teaser!", "platform": "youtube"},
                    agent_role="mohamed",
                )
            )
            tid = draft_t["item"]["id"]
            with self.assertRaises(sp.SocialPostError) as ctx_kind:
                self._asyncio.run(
                    reels_mcp._dispatch_mcp_tool(
                        "post_youtube_comment",
                        {"reel_id": "mcp-yt", "item_id": tid},
                        agent_role="mohamed",
                    )
                )
            self.assertEqual(ctx_kind.exception.code, "ITEM_NOT_YOUTUBE_COMMENT")

    def test_mcp_channel_isolation_and_agent_key_blocked(self):
        import reels_mcp
        import reels_routes

        self._make_reel("mcp-dt", channel_id="doodle_twist", youtube_url="https://youtube.com/watch?v=rLlTpMNAiE4")
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir):
            for tool, targs in (
                ("draft_social_comment", {"reel_id": "mcp-dt", "text": "Hi"}),
                ("approve_social_item", {"reel_id": "mcp-dt", "item_id": "sp_x"}),
                ("post_youtube_comment", {"reel_id": "mcp-dt", "item_id": "sp_x"}),
            ):
                with self.assertRaises(ValueError) as ctx_role:
                    self._asyncio.run(
                        reels_mcp._dispatch_mcp_tool(tool, targs, agent_role="muse")
                    )
                self.assertIn("ROLE_FORBIDDEN", str(ctx_role.exception))

            with self.assertRaises(ValueError) as ctx_ch:
                self._asyncio.run(
                    reels_mcp._dispatch_mcp_tool(
                        "draft_social_comment",
                        {"reel_id": "mcp-dt", "text": "Wrong channel"},
                        scoped_channel_id="taaraf",
                        agent_role="channel:taaraf",
                    )
                )
            self.assertIn("CHANNEL_FORBIDDEN", str(ctx_ch.exception))


class TestSocialPostsReviewFixes(unittest.TestCase):
    def setUp(self):
        import asyncio
        import json
        import os
        import tempfile
        import threading

        self._asyncio = asyncio
        self._json = json
        self._os = os
        self._threading = threading
        self._td = tempfile.TemporaryDirectory()
        self.reels_dir = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def _make_reel(self, slug: str, *, channel_id: str = "taaraf", youtube_url: str = ""):
        rdir = self._os.path.join(self.reels_dir, slug)
        self._os.makedirs(rdir, exist_ok=True)
        meta = {"reel_id": slug, "channel_id": channel_id, "title": slug}
        if youtube_url:
            meta["youtube_url"] = youtube_url
            meta["status"] = "published"
        with open(self._os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            self._json.dump(meta, f)
        return rdir

    def test_post_youtube_comment_omitted_video_id_falls_back_to_threads(self):
        with (
            mock.patch.object(youtube_upload, "has_comments_scope", return_value=True),
            mock.patch.object(
                channels,
                "get_channel",
                return_value={"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}},
            ),
            mock.patch.object(channels, "assert_youtube_channel_unique", return_value=None),
        ):
            yt_bad = _FakeYouTube(
                uc_id="UC_TAARAF_TEST",
                comment_id="UgzNoVid1",
                thread_id="UgzNoVidT1",
                readback_video_id="WRONG_VIDEO",
                readback_author_uc="UC_TAARAF_TEST",
                readback_items=[{"id": "UgzNoVid1", "snippet": {"authorChannelId": {"value": "UC_TAARAF_TEST"}}}],
            )
            with self.assertRaises(channels.ChannelError) as ctx:
                youtube_upload.post_youtube_comment("abc12345678", "No vid test", channel_id="taaraf", service=yt_bad)
            self.assertEqual(ctx.exception.code, "PUBLISH_UNVERIFIED")
            self.assertEqual(len(yt_bad.comments_list_calls), 1)
            self.assertEqual(len(yt_bad.threads_list_calls), 1)

    def test_mcp_handle_message_preserves_social_post_error_payload(self):
        import reels_mcp
        import reels_routes
        import social_posts as sp

        self._make_reel("mcp-err", channel_id="taaraf")
        item = sp.create_social_item(
            "mcp-err",
            {"kind": "teaser", "platform": "youtube", "text": "Teaser copy!"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("mcp-err", item["id"], actor="mohamed", reels_dir=self.reels_dir)

        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir):
            out = self._asyncio.run(
                reels_mcp._mcp_handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {
                            "name": "send_social_item",
                            "arguments": {"reel_id": "mcp-err", "item_id": item["id"]},
                        },
                    },
                    agent_role="mohamed",
                )
            )
        self.assertTrue(out["result"]["isError"])
        body = self._json.loads(out["result"]["content"][0]["text"])
        self.assertEqual(body["code"], "POST_UNSUPPORTED")
        self.assertEqual(body["error_code"], "POST_UNSUPPORTED")
        self.assertEqual(body["manual_copy"]["text"], "Teaser copy!")

    def test_concurrent_send_rejected_and_midflight_cancel_not_overwritten(self):
        import social_posts as sp

        self._make_reel("race-reel", channel_id="taaraf", youtube_url="https://youtube.com/watch?v=SAj6gaZRa2k")
        item = sp.create_social_item(
            "race-reel",
            {"kind": "comment", "platform": "youtube", "text": "Race test comment"},
            actor="mohamed",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("race-reel", item["id"], actor="mohamed", reels_dir=self.reels_dir)

        entered = self._threading.Event()
        release = self._threading.Event()
        calls = {"n": 0}
        errors = []

        def slow_poster(video_id, text, channel_id="taaraf"):
            calls["n"] += 1
            entered.set()
            release.wait(timeout=5)
            return {
                "id": "UgzRace1",
                "thread_id": "UgzRaceT1",
                "video_id": video_id,
                "channel_id": channel_id,
                "url": f"https://www.youtube.com/watch?v={video_id}&lc=UgzRace1",
                "verified": True,
                "pinned": False,
                "pin_status": "PIN_MANUAL_REQUIRED",
            }

        def run_first():
            try:
                sp.send_social_item(
                    "race-reel", item["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=slow_poster
                )
            except Exception as exc:
                errors.append(exc)

        t = self._threading.Thread(target=run_first)
        t.start()
        self.assertTrue(entered.wait(timeout=2))

        # Second concurrent send must fail SEND_IN_PROGRESS without calling slow_poster again
        with self.assertRaises(sp.SocialPostError) as ctx_dup:
            sp.send_social_item(
                "race-reel", item["id"], actor="mohamed", reels_dir=self.reels_dir, yt_poster=slow_poster
            )
        self.assertEqual(ctx_dup.exception.code, "SEND_IN_PROGRESS")
        self.assertEqual(ctx_dup.exception.status_code, 409)

        # Cancel mid-flight; finalizing must NOT overwrite status back to 'sent'
        sp.cancel_social_item("race-reel", item["id"], actor="mohamed", reels_dir=self.reels_dir)
        release.set()
        t.join(timeout=5)

        self.assertEqual(calls["n"], 1)
        saved = sp.get_social_item("race-reel", item["id"], reels_dir=self.reels_dir)
        self.assertEqual(saved["status"], "cancelled")
        self.assertEqual(saved["receipt"]["id"], "UgzRace1")


class TestSocialPostsMuseResiduals(unittest.TestCase):
    def setUp(self):
        import json
        import os
        import tempfile

        self._json = json
        self._os = os
        self._td = tempfile.TemporaryDirectory()
        self.reels_dir = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def _make_reel(self, slug: str, *, channel_id: str = "taaraf", youtube_url: str = ""):
        rdir = self._os.path.join(self.reels_dir, slug)
        self._os.makedirs(rdir, exist_ok=True)
        meta = {"reel_id": slug, "channel_id": channel_id, "title": slug}
        if youtube_url:
            meta["youtube_url"] = youtube_url
            meta["status"] = "published"
        with open(self._os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            self._json.dump(meta, f)
        return rdir

    def test_expanded_bidirectional_brand_leak_markers_on_create_and_update(self):
        import social_posts as sp

        self._make_reel("ta-leak", channel_id="taaraf")
        self._make_reel("dt-leak", channel_id="doodle_twist")

        # taaraf rejects bare channel_id, display_name, handles w/ & w/o @, and series name
        for bad in (
            "Coming soon on doodle_twist",
            "Inspired by Doodle Twist!",
            "New episode of The Polite Haunting tonight",
            "Follow @Doodle_Twist",
            "Follow @doodle_twist",
        ):
            for kind in ("teaser", "comment"):
                with self.assertRaises(sp.SocialPostError, msg=f"taaraf {kind} should reject {bad!r}") as ctx:
                    sp.create_social_item(
                        "ta-leak",
                        {"kind": kind, "platform": "youtube", "text": bad},
                        actor="channel:taaraf",
                        reels_dir=self.reels_dir,
                    )
                self.assertEqual(ctx.exception.code, "CROSS_CHANNEL_BRAND_LEAK")

        # Clean text and own @taaraf.eg pass; updating to Doodle Twist rejects
        ok_item = sp.create_social_item(
            "ta-leak",
            {"kind": "comment", "platform": "youtube", "text": "تابعونا على @taaraf.eg للمزيد"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        with self.assertRaises(sp.SocialPostError) as ctx_upd:
            sp.update_social_item(
                "ta-leak",
                ok_item["id"],
                {"text": "Watch Doodle Twist instead"},
                actor="channel:taaraf",
                reels_dir=self.reels_dir,
            )
        self.assertEqual(ctx_upd.exception.code, "CROSS_CHANNEL_BRAND_LEAK")

        # Reverse direction: doodle_twist rejects taaraf markers
        for bad_dt in ("Check out taaraf", "Visit Taaraf", "Follow @taaraf.eg", "Follow @taaraf_eg", "قناة تعرف"):
            with self.assertRaises(sp.SocialPostError, msg=f"doodle_twist should reject {bad_dt!r}") as ctx_dt:
                sp.create_social_item(
                    "dt-leak",
                    {"kind": "comment", "platform": "youtube", "text": bad_dt},
                    actor="channel:doodle_twist",
                    reels_dir=self.reels_dir,
                )
            self.assertEqual(ctx_dt.exception.code, "CROSS_CHANNEL_BRAND_LEAK")

        # Own doodle_twist branding passes
        own_ok = sp.create_social_item(
            "dt-leak",
            {"kind": "comment", "platform": "youtube", "text": "New episode of The Polite Haunting on @Doodle_Twist!"},
            actor="channel:doodle_twist",
            reels_dir=self.reels_dir,
        )
        self.assertEqual(own_ok["status"], "draft")

    def test_draft_creation_is_idempotent_unless_cancelled(self):
        import social_posts as sp

        self._make_reel("idem-draft", channel_id="taaraf")
        first = sp.create_social_item(
            "idem-draft",
            {"kind": "comment", "platform": "youtube", "text": "Same question twice"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        self.assertFalse(first.get("deduplicated", False))
        second = sp.create_social_item(
            "idem-draft",
            {"kind": "comment", "platform": "youtube", "text": "  Same   question twice  "},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        self.assertTrue(second.get("deduplicated"))
        self.assertEqual(second["id"], first["id"])
        listed = sp.list_social_items("idem-draft", reels_dir=self.reels_dir)
        self.assertEqual(listed["total_count"], 1)

        # After cancelling, re-drafting creates a fresh item
        sp.cancel_social_item("idem-draft", first["id"], actor="channel:taaraf", reels_dir=self.reels_dir)
        third = sp.create_social_item(
            "idem-draft",
            {"kind": "comment", "platform": "youtube", "text": "Same question twice"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        self.assertFalse(third.get("deduplicated", False))
        self.assertNotEqual(third["id"], first["id"])

    def test_comment_dry_run_on_unpublished_reel_returns_preview(self):
        import social_posts as sp

        self._make_reel("unpub-dry", channel_id="taaraf")
        item = sp.create_social_item(
            "unpub-dry",
            {"kind": "comment", "platform": "youtube", "text": "Which theory do you believe?"},
            actor="channel:taaraf",
            reels_dir=self.reels_dir,
        )
        sp.approve_social_item("unpub-dry", item["id"], actor="channel:taaraf", reels_dir=self.reels_dir)

        with mock.patch.object(youtube_upload, "has_comments_scope", return_value=True):
            dry = sp.send_social_item(
                "unpub-dry",
                item["id"],
                actor="channel:taaraf",
                dry_run=True,
                reels_dir=self.reels_dir,
            )
        self.assertTrue(dry["dry_run"])
        self.assertFalse(dry["would_send"])
        self.assertEqual(dry["reason_code"], "NOT_PUBLISHED")
        self.assertTrue(dry["has_comments_scope"])
        self.assertEqual(dry["brand_leaks"], [])
        self.assertEqual(dry["item"]["status"], "approved")

        # Non-dry-run still strictly raises NOT_PUBLISHED (409)
        with self.assertRaises(sp.SocialPostError) as ctx:
            sp.send_social_item(
                "unpub-dry",
                item["id"],
                actor="channel:taaraf",
                dry_run=False,
                reels_dir=self.reels_dir,
            )
        self.assertEqual(ctx.exception.code, "NOT_PUBLISHED")
        self.assertEqual(ctx.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
