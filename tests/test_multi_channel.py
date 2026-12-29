"""Comprehensive tests for multi-channel isolation, auth lock, platform toggles, and scoped keys."""

import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

from fastapi.responses import JSONResponse

import api_keys
import channels
import flow_json_prompt
import meta_upload
import publish_all
import reel_review
import reels_mcp
import reels_routes
import server
import youtube_upload


class _FakeRequest:
    def __init__(self, body=None, headers=None, scoped_channel_id=None):
        self._body = body
        self.headers = headers or {}
        self.state = mock.Mock(scoped_channel_id=scoped_channel_id)
        self.client = mock.Mock(host="127.0.0.1")

    async def json(self):
        if self._body is None:
            raise ValueError("empty body")
        return self._body


def _resp_status(res):
    return res.status_code if hasattr(res, "status_code") else 200


def _resp_json(res):
    return json.loads(res.body.decode("utf-8")) if hasattr(res, "body") else res


def _create_rest(reel_id, editor="tester", channel_id="", headers=None, title="Test"):
    return asyncio.run(
        reels_routes.api_create_reel(
            request=_FakeRequest(headers=headers or {}),
            reel_id=reel_id,
            editor=editor,
            channel_id=channel_id,
            title=title,
            category="",
            description="",
            hashtags="#shorts",
            script_text="",
            thumb_prompt="",
            post_prompt="",
            background_source="",
            bg_prompt="",
            art_style="",
            caption_style="lalezar_pop",
            audience_tone="curious-documentary",
            format="reel",
            template_id="",
            bgm_track="",
            bgm_offset_sec="0",
            cover_mode="keep",
            hook_line1="",
            hook_line2="",
            publish_mode="render_only",
            publish_platforms="",
            scheduled_at="",
            force=False,
            vo_file=None,
            script_file=None,
            thumb_prompt_file=None,
            thumb_file=None,
            video_file=None,
        )
    )


def _valid_cover_json(title: str, subtitle: str) -> str:
    return json.dumps(
        {
            "task": "image_generation",
            "aspect_ratio": "9:16",
            "coordinate_system": {
                "origin": "top_left",
                "range": "0.0_to_1.0",
                "box_format": "center_x, center_y, width, height",
            },
            "style": {"medium": "clean editorial illustration"},
            "elements": [
                {
                    "id": "top_headline",
                    "box": {"x": 0.5, "y": 0.06, "width": 0.86, "height": 0.08},
                    "text": title,
                    "styling": "large bold headline",
                },
                {
                    "id": "subtitle",
                    "box": {"x": 0.5, "y": 0.82, "width": 0.82, "height": 0.045},
                    "text": subtitle,
                    "styling": "smaller subtitle description",
                },
            ],
            "negative_prompt": ["watermark"],
        },
        ensure_ascii=False,
    )


class MultiChannelIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = os.path.join(self.tmp.name, "data")
        self.reels_dir = os.path.join(self.data_dir, "reels")
        self.viedit_dir = os.path.join(self.data_dir, "viedit_projects")
        self.creds_dir = os.path.join(self.tmp.name, "credentials")
        self.ch_creds_dir = os.path.join(self.creds_dir, "channels")
        self.ch_path = os.path.join(self.data_dir, "channels.json")
        self.keys_path = os.path.join(self.data_dir, "channel_keys.json")
        self.prompt_path = os.path.join(self.data_dir, "prompt_settings.json")
        os.makedirs(self.reels_dir, exist_ok=True)
        os.makedirs(self.viedit_dir, exist_ok=True)
        os.makedirs(self.creds_dir, exist_ok=True)

        # Seed legacy creds to verify non-destructive migration
        with open(os.path.join(self.creds_dir, "yt_token.json"), "w", encoding="utf-8") as f:
            json.dump({"token": "t", "refresh_token": "r", "scopes": youtube_upload.UPLOAD_SCOPES}, f)
        with open(os.path.join(self.creds_dir, "meta_token.json"), "w", encoding="utf-8") as f:
            json.dump({"page_id": "1", "page_access_token": "pt"}, f)
        with open(os.path.join(self.creds_dir, "google_client_secret.json"), "w", encoding="utf-8") as f:
            json.dump({"installed": {"client_id": "cid", "client_secret": "csec", "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}, f)

        self.patchers = [
            mock.patch.object(channels, "DATA_DIR", self.data_dir),
            mock.patch.object(channels, "CHANNELS_PATH", self.ch_path),
            mock.patch.object(api_keys, "DEFAULT_KEYS_PATH", self.keys_path),
            mock.patch.object(channels, "PROMPT_SETTINGS_PATH", self.prompt_path),
            mock.patch.object(channels, "CREDS_DIR", self.creds_dir),
            mock.patch.object(channels, "CHANNELS_CREDS_DIR", self.ch_creds_dir),
            mock.patch.object(youtube_upload, "CREDS_DIR", self.creds_dir),
            mock.patch.object(youtube_upload, "CLIENT_SECRET", os.path.join(self.creds_dir, "google_client_secret.json")),
            mock.patch.object(youtube_upload, "TOKEN_PATH", os.path.join(self.creds_dir, "yt_token.json")),
            mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir),
            mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir),
            mock.patch.object(publish_all, "REELS_DIR", self.reels_dir),
        ]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)
        youtube_upload._PENDING_OAUTH.clear()

    def tearDown(self):
        youtube_upload._PENDING_OAUTH.clear()
        for p in reversed(self.patchers):
            p.stop()
        self.tmp.cleanup()

    def test_bootstrap_migration_and_legacy_reel_defaults(self):
        ch = channels.get_channel("taaraf")
        self.assertEqual(ch["enabled_platforms"], {
            "youtube": True,
            "facebook": False,
            "instagram": False,
            "tiktok": False,
        })
        self.assertEqual(ch["language"], "ar")
        self.assertTrue(ch["rtl"])

        # Non-destructive credential copy + 0600 mode
        migrated_yt = os.path.join(self.ch_creds_dir, "taaraf", "yt_token.json")
        migrated_meta = os.path.join(self.ch_creds_dir, "taaraf", "meta_token.json")
        self.assertTrue(os.path.isfile(os.path.join(self.creds_dir, "yt_token.json")))
        self.assertTrue(os.path.isfile(migrated_yt))
        self.assertTrue(os.path.isfile(migrated_meta))
        self.assertEqual(os.stat(migrated_yt).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.ch_path).st_mode & 0o777, 0o600)

        # Legacy reel without channel_id normalizes to taaraf
        rdir = os.path.join(self.reels_dir, "legacy-egypt")
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": "legacy-egypt", "title": "Legacy"}, f)
        meta = reels_routes._load_meta("legacy-egypt")
        self.assertEqual(meta["channel_id"], "taaraf")
        self.assertFalse(youtube_upload.has_analytics_scope("taaraf"))

    def test_channel_required_and_header_fallback(self):
        r_bad = _create_rest("missing-ch")
        self.assertEqual(_resp_status(r_bad), 400)
        self.assertEqual(_resp_json(r_bad)["code"], "CHANNEL_REQUIRED")
        self.assertFalse(os.path.exists(os.path.join(self.reels_dir, "missing-ch")))

        # MCP create_reel also rejects missing channel_id
        mcp_bad = asyncio.run(
            reels_mcp._mcp_handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "create_reel", "arguments": {"reel_id": "mcp-no-ch", "editor": "codex"}},
                }
            )
        )
        self.assertTrue(mcp_bad["result"]["isError"])
        self.assertIn("CHANNEL_REQUIRED", mcp_bad["result"]["content"][0]["text"])

        # X-Reel-Channel header fallback works
        r_ok = _create_rest("hdr-reel", headers={"X-Reel-Channel": "taaraf"})
        self.assertEqual(_resp_status(r_ok), 200)
        self.assertEqual(_resp_json(r_ok)["reel"]["channel_id"], "taaraf")

    def test_create_channels_isolation_and_delete_protection(self):
        ch2 = channels.create_channel({
            "channel_id": "tech-pulse",
            "display_name": "Tech Pulse",
            "language": "en",
            "topic_summary": "Fast AI & systems explainers",
            "target_audience": "Global English-speaking engineers",
            "brand_handle": "@techpulse",
        })
        self.assertEqual(ch2["language"], "en")
        self.assertFalse(ch2["rtl"])
        self.assertEqual(ch2["prompts"]["thumb_prompt_prefix"], "")
        self.assertEqual(ch2["enabled_platforms"], {
            "youtube": True,
            "facebook": False,
            "instagram": False,
            "tiktok": False,
        })

        # Create a reel in Channel 2 and verify brief isolation
        _create_rest("ch2-ep1", channel_id="tech-pulse", title="How B-Trees Work")
        brief = reels_routes._brief_payload("ch2-ep1")
        self.assertEqual(brief["channel"]["channel_id"], "tech-pulse")
        self.assertEqual(brief["channel"]["language"], "en")
        self.assertEqual(brief["channel"]["bgm_style_rule"], "")

        # Cannot delete taaraf or a channel owning reels
        with self.assertRaises(channels.ChannelError) as ctx_def:
            channels.delete_channel("taaraf", reels_dir=self.reels_dir)
        self.assertEqual(ctx_def.exception.code, "CANNOT_DELETE_DEFAULT_CHANNEL")

        with self.assertRaises(channels.ChannelError) as ctx_has:
            channels.delete_channel("tech-pulse", reels_dir=self.reels_dir)
        self.assertEqual(ctx_has.exception.code, "CHANNEL_HAS_REELS")

        # Empty Channel 3 can be created and deleted cleanly
        channels.create_channel({"channel_id": "cinema-lab", "display_name": "Cinema Lab", "language": "en"})
        self.assertEqual(channels.delete_channel("cinema-lab", reels_dir=self.reels_dir)["deleted"], "cinema-lab")

        # Meta token fallback MUST NOT expose Taaraf's meta_token.json to Channel 2
        with self.assertRaises(FileNotFoundError):
            meta_upload.load_creds("tech-pulse")

    def test_scoped_channel_api_key_enforcement(self):
        channels.create_channel({"channel_id": "tech-pulse", "display_name": "Tech Pulse", "language": "en"})
        _create_rest("taaraf-ep1", channel_id="taaraf", title="Egypt")
        _create_rest("tech-ep1", channel_id="tech-pulse", title="Linux")
        with open(os.path.join(self.reels_dir, "taaraf-ep1", "script.txt"), "w", encoding="utf-8") as f:
            f.write("secret taaraf script")

        issued = api_keys.issue_key(
            name="ch2-agent",
            channels=["tech-pulse"],
            scopes=[
                "channels:read",
                "reels:read",
                "reels:create",
                "reels:edit",
            ],
        )
        self.assertTrue(issued["api_key"].startswith("rsk_"))

        def _mw_request(method: str, path: str, api_key: str):
            req = mock.Mock()
            req.method = method
            req.url = mock.Mock(path=path)
            req.headers = {"X-Api-Key": api_key}
            req.cookies = {}
            req.client = mock.Mock(host="127.0.0.1")
            req.state = mock.Mock(scoped_channel_id=None, agent_role=None, api_key_info=None)

            async def _call_next(r):
                return JSONResponse({"passed": True, "scoped_channel_id": r.state.scoped_channel_id})

            return req, asyncio.run(server.auth_middleware(req, _call_next))

        # Middleware allows own-channel calls and attaches scoped_channel_id
        req_ok, res_ok = _mw_request("GET", "/reels/api/list", issued["api_key"])
        self.assertEqual(res_ok.status_code, 200)
        self.assertEqual(req_ok.state.scoped_channel_id, "tech-pulse")

        # Allowed: list own channel & create auto-scopes to tech-pulse
        r_list = asyncio.run(reels_routes.api_list_reels(request=req_ok))
        self.assertEqual([r["reel_id"] for r in r_list["reels"]], ["tech-ep1"])
        r_create = asyncio.run(
            reels_routes.api_create_reel(
                request=req_ok,
                reel_id="tech-ep2",
                editor="ch2-bot",
                channel_id="",
                title="Ep2",
                category="",
                description="",
                hashtags="#shorts",
                script_text="",
                thumb_prompt="",
                post_prompt="",
                background_source="",
                bg_prompt="",
                art_style="",
                caption_style="lalezar_pop",
                audience_tone="curious-documentary",
                format="reel",
                template_id="",
                bgm_track="",
                bgm_offset_sec="0",
                cover_mode="keep",
                hook_line1="",
                hook_line2="",
                publish_mode="render_only",
                publish_platforms="",
                scheduled_at="",
                force=False,
                vo_file=None,
                script_file=None,
                thumb_prompt_file=None,
                thumb_file=None,
                video_file=None,
            )
        )
        self.assertEqual(_resp_status(r_create), 200)
        self.assertEqual(_resp_json(r_create)["reel"]["channel_id"], "tech-pulse")

        # Blocked: listing/reading taaraf or admin channel endpoints
        self.assertEqual(_resp_status(asyncio.run(reels_routes.api_list_reels(request=req_ok, channel_id="taaraf"))), 403)
        self.assertEqual(_resp_status(asyncio.run(reels_routes.api_get_reel("taaraf-ep1", request=req_ok))), 403)
        _, mw_file = _mw_request("GET", "/reels/files/taaraf-ep1/script.txt", issued["api_key"])
        self.assertEqual(mw_file.status_code, 403)
        _, mw_create_ch = _mw_request("POST", "/reels/api/channels", issued["api_key"])
        self.assertEqual(mw_create_ch.status_code, 403)
        _, mw_keys = _mw_request("GET", "/reels/api/keys", issued["api_key"])
        self.assertEqual(mw_keys.status_code, 403)

        # Revoke immediately denies access (401)
        self.assertTrue(api_keys.revoke_key(issued["key_id"]))
        _, mw_revoked = _mw_request("GET", "/reels/api/list", issued["api_key"])
        self.assertEqual(mw_revoked.status_code, 401)

    def test_platform_off_hard_blocks_and_enabled_only_locking(self):
        slug = "yt-only-reel"
        rdir = os.path.join(self.reels_dir, slug)
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": slug, "channel_id": "taaraf", "title": "YT Only"}, f)
        with open(os.path.join(rdir, "final.mp4"), "wb") as f:
            f.write(b"fake")
        with open(os.path.join(rdir, "cover.jpg"), "wb") as f:
            f.write(b"fake")

        # Explicit FB publish via API returns 403 PLATFORM_DISABLED
        r_fb = asyncio.run(reels_routes.api_publish_platform(slug, "facebook", _FakeRequest(body={})))
        self.assertEqual(_resp_status(r_fb), 403)
        self.assertEqual(_resp_json(r_fb)["code"], "PLATFORM_DISABLED")

        # Explicit FB/IG/TT in publish_unified are hard-blocked without touching CDP
        with mock.patch.object(publish_all, "_publish_facebook_cdp") as fb_cdp, \
             mock.patch.object(publish_all, "_publish_instagram_cdp") as ig_cdp, \
             mock.patch.object(publish_all, "_publish_tiktok") as tt_cdp, \
             mock.patch.object(meta_upload, "ensure_publish_copy", side_effect=RuntimeError("skip")), \
             mock.patch.object(youtube_upload, "upload_video", return_value={"id": "abc12345678", "url": "https://youtube.com/watch?v=abc12345678"}):
            res = publish_all.publish_unified(slug, platforms=["youtube", "facebook", "instagram", "tiktok"])
            self.assertEqual(res["facebook"]["code"], "PLATFORM_DISABLED")
            self.assertEqual(res["instagram"]["code"], "PLATFORM_DISABLED")
            self.assertEqual(res["tiktok"]["code"], "PLATFORM_DISABLED")
            self.assertEqual(res["youtube"]["url"], "https://youtube.com/watch?v=abc12345678")
            fb_cdp.assert_not_called()
            ig_cdp.assert_not_called()
            tt_cdp.assert_not_called()

        # Because only YT is ON, reel is now all_platforms_published=True and locked=True
        meta_after = reels_routes._load_meta(slug)
        self.assertTrue(meta_after["all_platforms_published"])
        self.assertTrue(meta_after["locked"])
        self.assertFalse(meta_after["partially_published"])

        # Missing YouTube token on Channel 2 NEVER opens Chrome CDP
        channels.create_channel({"channel_id": "ch2", "display_name": "Ch2", "language": "en"})
        slug2 = "ch2-no-tok"
        rdir2 = os.path.join(self.reels_dir, slug2)
        os.makedirs(rdir2, exist_ok=True)
        with open(os.path.join(rdir2, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": slug2, "channel_id": "ch2", "title": "Ch2"}, f)
        with open(os.path.join(rdir2, "final.mp4"), "wb") as f:
            f.write(b"fake")
        with mock.patch.object(meta_upload, "ensure_publish_copy", side_effect=RuntimeError("skip")):
            res2 = publish_all.publish_unified(slug2, platforms=["youtube"])
        self.assertEqual(res2["youtube"]["code"], "YOUTUBE_NOT_AUTHORIZED")
        self.assertNotIn("browser_opened", res2["youtube"])

    def test_youtube_oauth_duplicate_brand_account_blocked_and_upload_mismatch_guard(self):
        channels.create_channel({"channel_id": "ch2", "display_name": "Ch2", "language": "en"})
        channels.lock_youtube_channel_id("taaraf", "UC_TAARAF_111", {"title": "Taaraf"})

        # OAuth flow attempting to bind UC_TAARAF_111 to ch2 must fail BEFORE saving token
        fake_creds = mock.Mock(scopes=youtube_upload.FULL_SCOPES, to_json=lambda: json.dumps({"token": "x", "refresh_token": "r", "scopes": youtube_upload.FULL_SCOPES}))
        fake_flow = mock.Mock()
        fake_flow.code_verifier = "pkce"
        fake_flow.authorization_url.return_value = ("https://accounts.google.com/o/oauth2/auth?x=1", "st123")
        fake_flow.credentials = fake_creds

        with mock.patch.object(youtube_upload.InstalledAppFlow, "from_client_secrets_file", return_value=fake_flow), \
             mock.patch.object(youtube_upload, "fetch_authenticated_channel_info", return_value={"id": "UC_TAARAF_111", "title": "Taaraf"}):
            start = youtube_upload.start_oauth_flow("ch2")
            self.assertEqual(start["state"], "st123")
            with self.assertRaises(channels.ChannelError) as ctx:
                youtube_upload.complete_oauth_flow("ch2", "http://localhost:8765/?code=abc&state=st123")
            self.assertEqual(ctx.exception.code, "DUPLICATE_YOUTUBE_CHANNEL")
            self.assertFalse(os.path.isfile(os.path.join(self.ch_creds_dir, "ch2", "yt_token.json")))

        # Pre-upload guard blocks upload if taaraf's token returns wrong UC... ID
        with mock.patch.object(youtube_upload, "get_service", return_value=mock.Mock()), \
             mock.patch.object(youtube_upload, "fetch_authenticated_channel_info", return_value={"id": "UC_WRONG_999", "title": "Wrong"}):
            with self.assertRaises(RuntimeError) as uctx:
                youtube_upload.upload_video("dummy.mp4", {"title": "x", "description": "y"}, channel_id="taaraf")
            self.assertIn("YOUTUBE_CHANNEL_MISMATCH", str(uctx.exception))

    def test_language_aware_cover_and_cross_channel_brand_leak_gate(self):
        channels.create_channel({
            "channel_id": "tech-pulse",
            "display_name": "Tech Pulse",
            "language": "en",
            "brand_handle": "@techpulse",
            "website_url": "https://techpulse.dev",
        })
        en_cover = _valid_cover_json("How CPUs Predict Branches", "A 60-second visual explainer")
        ar_cover = _valid_cover_json("كيف تتوقع المعالجات المسار", "شرح بصري في دقيقة واحدة")

        self.assertTrue(flow_json_prompt.validate_strict_flow_json(en_cover, require_arabic_text=False, language="en", role="cover")["ok"])
        bad_lang = flow_json_prompt.validate_strict_flow_json(ar_cover, require_arabic_text=False, language="en", role="cover")
        self.assertFalse(bad_lang["ok"])
        self.assertEqual(bad_lang["code"], "COVER_LANGUAGE_MISMATCH")
        self.assertFalse(flow_json_prompt.validate_strict_flow_json(en_cover, require_arabic_text=True, language="ar", role="cover")["ok"])

        # CROSS_CHANNEL_BRAND_LEAK in deterministic_review
        slug = "ch2-leak-test"
        rdir = os.path.join(self.reels_dir, slug)
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({
                "reel_id": slug,
                "channel_id": "tech-pulse",
                "title": "CPU Branch Prediction",
                "description": "Follow @taaraf.eg for more!",
                "hashtags": "#cpu #shorts",
                "template_id": "snippet-only",
            }, f)
        with open(os.path.join(rdir, "cover_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(en_cover)
        rev = reel_review.deterministic_review(slug, persist=False)
        self.assertIn("CROSS_CHANNEL_BRAND_LEAK", rev["reason_codes"])

        # Clean metadata passes brand isolation check and English cover check
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({
                "reel_id": slug,
                "channel_id": "tech-pulse",
                "title": "CPU Branch Prediction",
                "description": "Follow @techpulse for more!",
                "hashtags": "#cpu #shorts",
                "template_id": "snippet-only",
            }, f)
        rev_clean = reel_review.deterministic_review(slug, persist=False)
        self.assertNotIn("CROSS_CHANNEL_BRAND_LEAK", rev_clean["reason_codes"])
        cover_chk = next(c for c in rev_clean["checks"] if c["id"] == "cover_prompt")
        self.assertEqual(cover_chk["status"], "pass")


if __name__ == "__main__":
    unittest.main()
