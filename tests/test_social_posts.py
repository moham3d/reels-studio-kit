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
        self.assertEqual(
            youtube_upload.COMMENTS_SCOPE,
            "https://www.googleapis.com/auth/youtube.force-ssl",
        )
        self.assertIn(youtube_upload.COMMENTS_SCOPE, youtube_upload.FULL_SCOPES)
        with (
            mock.patch.object(
                youtube_upload,
                "get_token_scopes",
                return_value=["https://www.googleapis.com/auth/youtube.upload"],
            ),
            mock.patch.object(youtube_upload, "has_credentials", return_value=True),
            mock.patch.object(
                youtube_upload.os.path,
                "isfile",
                side_effect=lambda p: "yt_token.json" in str(p),
            ),
        ):
            self.assertFalse(youtube_upload.has_comments_scope("taaraf"))
            st = youtube_upload.get_auth_status("taaraf")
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


if __name__ == "__main__":
    unittest.main()
