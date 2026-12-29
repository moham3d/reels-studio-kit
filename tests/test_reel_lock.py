"""Regression tests verifying that rendered reels remain unlocked and editable."""

import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import channels
import reels_mcp
import reels_routes


class _FakeState:
    def __init__(self, api_key_info=None, agent_role=None):
        self.api_key_info = api_key_info
        self.agent_role = agent_role


class _FakeRequest:
    def __init__(self, body=None, headers=None, state=None):
        self._body = body
        self.headers = headers or {}
        self.query_params = {}
        self.client = mock.Mock(host="127.0.0.1")
        if state is not None:
            self.state = state

    async def json(self):
        if self._body is None:
            raise ValueError("empty body")
        return self._body

    async def body(self):
        return json.dumps(self._body or {}).encode("utf-8")


class ReelUnlockedAfterRenderTests(unittest.TestCase):
    def test_rendered_and_legacy_locked_reels_stay_unlocked_and_editable(self):
        with tempfile.TemporaryDirectory() as tmp:
            reels_dir = os.path.join(tmp, "reels")
            viedit_dir = os.path.join(tmp, "viedit_projects")
            slug = "rendered-reel"
            rdir = os.path.join(reels_dir, slug)
            os.makedirs(rdir, exist_ok=True)
            os.makedirs(os.path.join(viedit_dir, slug), exist_ok=True)
            with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({"reel_id": slug, "status": "rendered", "title": "Rendered", "locked": True}, f)
            with open(os.path.join(rdir, "final.mp4"), "wb") as f:
                f.write(b"fake-video")

            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", viedit_dir):
                meta = reels_routes._load_meta(slug)
                self.assertFalse(meta["locked"])
                self.assertFalse(reels_routes._is_reel_locked(slug))

                # REST update succeeds on rendered reel
                r_put = asyncio.run(
                    reels_routes.api_update_reel(slug, _FakeRequest({"title": "Updated After Render"}))
                )
                self.assertEqual(r_put["title"], "Updated After Render")
                self.assertFalse(r_put["locked"])

                # MCP update succeeds on rendered reel
                mcp_res = asyncio.run(
                    reels_mcp._dispatch_mcp_tool(
                        "create_reel",
                        {"reel_id": slug, "title": "MCP Updated", "editor": "tester"},
                    )
                )
                self.assertEqual(reels_routes._load_meta(slug).get("title"), "MCP Updated")
                self.assertFalse(reels_routes._load_meta(slug).get("locked", False))

                # Lock endpoint removed
                self.assertFalse(hasattr(reels_routes, "api_toggle_reel_lock"))

    def test_all_platform_published_reel_is_locked_while_partial_stays_unlocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            reels_dir = os.path.join(tmp, "reels")
            viedit_dir = os.path.join(tmp, "viedit_projects")
            os.makedirs(reels_dir, exist_ok=True)
            os.makedirs(viedit_dir, exist_ok=True)

            # 1. Partially published reel (3/4 platforms) -> unlocked
            partial_slug = "partial-reel"
            os.makedirs(os.path.join(reels_dir, partial_slug), exist_ok=True)
            with open(os.path.join(reels_dir, partial_slug, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "reel_id": partial_slug,
                    "status": "published",
                    "title": "Partial",
                    "youtube_url": "https://youtube.com/watch?v=1",
                    "facebook_url": "https://facebook.com/reel/1",
                    "instagram_url": "https://instagram.com/reel/1",
                    "tiktok_url": "",
                }, f)

            # 2. All-platform published reel (4/4 platforms) -> locked
            full_slug = "full-reel"
            os.makedirs(os.path.join(reels_dir, full_slug), exist_ok=True)
            with open(os.path.join(reels_dir, full_slug, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "reel_id": full_slug,
                    "status": "published",
                    "title": "Full",
                    "youtube_url": "https://youtube.com/watch?v=2",
                    "facebook_url": "https://facebook.com/reel/2",
                    "instagram_url": "https://instagram.com/reel/2",
                    "tiktok_url": "https://tiktok.com/@x/video/2",
                }, f)

            # 3. All-platform published long video (2/2 platforms) -> locked
            long_slug = "full-long"
            os.makedirs(os.path.join(reels_dir, long_slug), exist_ok=True)
            with open(os.path.join(reels_dir, long_slug, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "reel_id": long_slug,
                    "format": "long",
                    "status": "published",
                    "title": "Full Long",
                    "youtube_url": "https://youtube.com/watch?v=3",
                    "facebook_url": "https://facebook.com/watch/3",
                }, f)

            ch_path = os.path.join(tmp, "channels.json")
            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", viedit_dir), \
                 mock.patch.object(channels, "CHANNELS_PATH", ch_path):
                channels.ensure_channels_initialized()
                channels.update_channel("taaraf", {
                    "enabled_platforms": {"youtube": True, "facebook": True, "instagram": True, "tiktok": True}
                })
                partial_meta = reels_routes._load_meta(partial_slug)
                self.assertFalse(partial_meta["locked"])
                self.assertFalse(partial_meta["all_platforms_published"])
                self.assertTrue(partial_meta["partially_published"])
                self.assertFalse(reels_routes._is_reel_locked(partial_slug))

                full_meta = reels_routes._load_meta(full_slug)
                self.assertTrue(full_meta["locked"])
                self.assertTrue(full_meta["all_platforms_published"])
                self.assertFalse(full_meta["partially_published"])
                self.assertTrue(reels_routes._is_reel_locked(full_slug))

                self.assertTrue(reels_routes._is_reel_locked(long_slug))

                # Update on partial succeeds
                r_partial = asyncio.run(
                    reels_routes.api_update_reel(partial_slug, _FakeRequest({"title": "Partial Updated"}))
                )
                self.assertEqual(r_partial["title"], "Partial Updated")

                # Update on all-platform published returns 423 REEL_LOCKED
                r_full = asyncio.run(
                    reels_routes.api_update_reel(full_slug, _FakeRequest({"title": "Should Fail"}))
                )
                self.assertEqual(r_full.status_code, 423)
                self.assertIn("REEL_LOCKED", r_full.body.decode("utf-8"))

                with self.assertRaises(reels_routes.ReelLockedError):
                    reels_routes._assert_reel_unlocked(full_slug)

                # Separate list filters
                all_pub_list = asyncio.run(reels_routes.api_list_reels(status="all_published"))
                self.assertEqual({r["reel_id"] for r in all_pub_list["reels"]}, {full_slug, long_slug})
                partial_list = asyncio.run(reels_routes.api_list_reels(status="partially_published"))
                self.assertEqual({r["reel_id"] for r in partial_list["reels"]}, {partial_slug})
                self.assertEqual(partial_list["stats"]["counts"]["all_published"], 2)
                self.assertEqual(partial_list["stats"]["counts"]["partially_published"], 1)

    def test_delete_published_locked_reel_only_allowed_with_master_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            reels_dir = os.path.join(tmp, "reels")
            viedit_dir = os.path.join(tmp, "viedit_projects")
            os.makedirs(reels_dir, exist_ok=True)
            os.makedirs(viedit_dir, exist_ok=True)

            full_slug = "full-reel-delete"
            full_dir = os.path.join(reels_dir, full_slug)
            os.makedirs(full_dir, exist_ok=True)
            with open(os.path.join(full_dir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "reel_id": full_slug,
                    "status": "published",
                    "title": "Full Published",
                    "youtube_url": "https://youtube.com/watch?v=2",
                    "facebook_url": "https://facebook.com/reel/2",
                    "instagram_url": "https://instagram.com/reel/2",
                    "tiktok_url": "https://tiktok.com/@x/video/2",
                }, f)

            ch_path = os.path.join(tmp, "channels.json")
            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", viedit_dir), \
                 mock.patch.object(channels, "CHANNELS_PATH", ch_path):
                channels.ensure_channels_initialized()
                channels.update_channel("taaraf", {
                    "enabled_platforms": {"youtube": True, "facebook": True, "instagram": True, "tiktok": True}
                })
                self.assertTrue(reels_routes._is_reel_locked(full_slug))

                # No auth state -> blocked (fail-closed)
                r_no_state = asyncio.run(reels_routes.api_delete_reel(full_slug, _FakeRequest()))
                self.assertEqual(r_no_state.status_code, 423)
                self.assertTrue(os.path.isdir(full_dir))

                # Scoped non-master key -> blocked
                scoped_req = _FakeRequest(state=_FakeState(
                    api_key_info={"key_id": "rk_scoped", "is_master": False},
                    agent_role="key:rk_scoped",
                ))
                r_scoped = asyncio.run(reels_routes.api_delete_reel(full_slug, scoped_req))
                self.assertEqual(r_scoped.status_code, 423)
                self.assertIn("REEL_LOCKED", r_scoped.body.decode("utf-8"))
                self.assertIn("master key", r_scoped.body.decode("utf-8").lower())
                self.assertTrue(os.path.isdir(full_dir))

                # MCP delete_reel -> still blocked even with confirm=True
                with self.assertRaises(ValueError):
                    asyncio.run(reels_mcp._dispatch_mcp_tool(
                        "delete_reel",
                        {"reel_id": full_slug, "confirm": True},
                    ))
                self.assertTrue(os.path.isdir(full_dir))

                # Master key -> allowed and deletes directory
                master_req = _FakeRequest(state=_FakeState(
                    api_key_info={"key_id": "master", "is_master": True},
                    agent_role="mohamed",
                ))
                r_master = asyncio.run(reels_routes.api_delete_reel(full_slug, master_req))
                self.assertEqual(r_master, {"status": "deleted", "reel_id": full_slug})
                self.assertFalse(os.path.isdir(full_dir))


if __name__ == "__main__":
    unittest.main()
