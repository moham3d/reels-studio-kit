"""Regression tests for motion_lane render routing and metadata persistence."""

import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import reels_mcp
import reels_routes


class _FakeRequest:
    def __init__(self, body=None):
        self._body = body
        self.headers = {}
        self.query_params = {}
        self.client = mock.Mock(host="127.0.0.1")

    async def json(self):
        return self._body


class MotionLaneRoutingTests(unittest.TestCase):
    def test_load_meta_preserves_render_lane_and_routes_to_motion_when_edit_plan_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            reels_dir = os.path.join(tmp, "reels")
            viedit_dir = os.path.join(tmp, "viedit_projects")
            slug = "teti-motion-routing"
            rdir = os.path.join(reels_dir, slug)
            work_dir = os.path.join(viedit_dir, slug, "work")
            os.makedirs(rdir, exist_ok=True)
            os.makedirs(work_dir, exist_ok=True)

            with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({"reel_id": slug, "status": "ready", "title": "Test"}, f)
            # Pre-existing Viedit edit_plan.json (plate lane)
            with open(os.path.join(work_dir, "edit_plan.json"), "w", encoding="utf-8") as f:
                json.dump({"scenes": []}, f)

            plan = {
                "style": "evidence-board",
                "lang": "ar",
                "beats": [
                    {"start_sec": 0.0, "end_sec": 2.0, "template": "polaroid", "text": "Beat 1"},
                ],
            }

            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", viedit_dir):
                saved = reels_routes._save_motion_plan_sync(slug, plan, auto_align=False)
                self.assertEqual(saved["render_lane"], "motion")

                loaded = reels_routes._load_meta(slug)
                self.assertEqual(loaded.get("render_lane"), "motion")
                self.assertEqual(loaded.get("motion_style"), "evidence-board")

                # Subsequent _save_meta must not wipe render_lane
                loaded["motion_qa"] = {"score": 95}
                reloaded = reels_routes._save_meta(slug, loaded)
                self.assertEqual(reloaded.get("render_lane"), "motion")
                self.assertEqual(reloaded.get("motion_style"), "evidence-board")
                self.assertEqual(reloaded.get("motion_qa"), {"score": 95})

                motion_mock = mock.AsyncMock(return_value={"status": "queued", "render_lane": "motion"})
                with mock.patch.object(reels_routes, "_render_motion_reel_impl", motion_mock):
                    rest_res = asyncio.run(
                        reels_routes.api_render_reel(slug, _FakeRequest({"review": "skip"}))
                    )
                    mcp_res = asyncio.run(
                        reels_mcp._dispatch_mcp_tool("render_reel", {"reel_id": slug, "review": "skip"})
                    )

                self.assertEqual(motion_mock.await_count, 2)
                self.assertEqual(rest_res.get("render_lane"), "motion")
                self.assertEqual(mcp_res.get("render_lane"), "motion")


if __name__ == "__main__":
    unittest.main()
