"""Regression tests for motion_lane render routing and metadata persistence."""

import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import job_queue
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

    def test_motion_render_updates_job_queue_progress_for_live_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            reels_dir = os.path.join(tmp, "reels")
            slug = "motion-progress-test"
            rdir = os.path.join(reels_dir, slug)
            os.makedirs(rdir, exist_ok=True)
            with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({"reel_id": slug, "status": "ready", "title": "Progress Test"}, f)
            plan = {
                "style": "evidence-board",
                "lang": "en",
                "beats": [
                    {"start_sec": 0.0, "end_sec": 2.0, "template": "polaroid", "text": "Beat 1"},
                ],
            }
            motion_plan_path = os.path.join(rdir, "motion_plan.json")
            with open(motion_plan_path, "w", encoding="utf-8") as f:
                json.dump(plan, f)

            observed_progress = []

            def _fake_render_motion_video(norm_plan, out_mp4, audio_path=None, reel_dir=None, on_progress=None):
                if on_progress:
                    on_progress(42, "rendering", "motion_lane (evidence-board): frame 100/200")
                    observed_progress.append(reels_routes._load_meta(slug)["render_job"].get("progress"))
                return {"qa": {"score": 95}}

            q = job_queue.DualLaneQueue(persist_path=os.path.join(tmp, "queue.json"))

            async def _run():
                res = await reels_routes._render_motion_reel_impl(
                    slug, motion_plan_path, rdir, reels_routes._load_meta(slug)
                )
                jid = res["job_id"]
                for _ in range(100):
                    j = q.get_job(jid)
                    if j and j.get("status") in ("done", "failed"):
                        break
                    await asyncio.sleep(0.02)
                return res

            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(job_queue, "queue", q), \
                 mock.patch.object(reels_routes.motion_lane_renderer, "mix_motion_audio", return_value=None), \
                 mock.patch.object(reels_routes.motion_lane_renderer, "render_motion_video", side_effect=_fake_render_motion_video):
                asyncio.run(_run())

            self.assertEqual(observed_progress, [42])


if __name__ == "__main__":
    unittest.main()
