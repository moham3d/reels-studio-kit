"""Regression tests verifying that rendered reels remain unlocked and editable."""

import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import reels_mcp
import reels_routes


class _FakeRequest:
    def __init__(self, body=None, headers=None):
        self._body = body
        self.headers = headers or {}
        self.query_params = {}
        self.client = mock.Mock(host="127.0.0.1")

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


if __name__ == "__main__":
    unittest.main()
