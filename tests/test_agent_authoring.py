"""Tests for the agent-authoring surface: brief + validate (raw edit_plan contract)."""
import json
import os
import shutil
import tempfile
import unittest

import reel_review
import reels_routes as R

REEL = "airplane-food-taste"


def _has_reel() -> bool:
    return os.path.isdir(os.path.join(R.REELS_BASE, REEL))


def _good_plan():
    return {
        "aspectPreset": "9:16",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "backgroundColor": "#0D0C0A",
        "captions": [
            {
                "text": "ليه أكل الطيارة طعمه غريب؟",
                "startSec": 0.6,
                "endSec": 3.2,
            }
        ],
        "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop", "position": "bottom"},
        "brolls": [
            {"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.5, "mode": "fullscreen"},
        ],
        "scenes": [],
        "snippets": [],
        "sfx": [],
        "audioTrack": {"asset": "brolls/vo.wav", "startSec": 0},
    }


class AgentAuthoringTests(unittest.TestCase):
    def setUp(self):
        if not _has_reel():
            self.skipTest(f"reel {REEL} not present")

    def test_brief_exposes_design_context_in_one_call(self):
        brief = R._brief_payload(REEL)
        self.assertEqual(brief["reel_id"], REEL)
        self.assertTrue(brief["script"]["text"])
        self.assertIn("speech_phrases", brief["vo"])
        self.assertIn("recommended_scene_windows", brief["vo"])
        self.assertEqual(brief["constraints"]["bands"]["caption"], [1450, 1800])
        self.assertEqual(brief["constraints"]["caption_max_line_px"], 940.0)
        self.assertEqual(brief["constraints"]["fonts"], ["lalezar"])
        self.assertIn("catalog", brief["tools"])
        self.assertTrue(brief["reason_code_hints"]["TEXT_OVERFLOW"])
        self.assertTrue(brief["workflow"])

    def test_validate_does_not_touch_the_reel(self):
        rdir = R._reel_dir(REEL)
        plan_path = os.path.join(R.VIEDIT_PROJECTS_DIR, REEL, "work", "edit_plan.json")
        review_path = os.path.join(rdir, "review.json")
        before = {
            "plan": os.path.getmtime(plan_path) if os.path.isfile(plan_path) else None,
            "review": os.path.getmtime(review_path) if os.path.isfile(review_path) else None,
        }
        res = R._validate_plan_payload(REEL, _good_plan())
        after = {
            "plan": os.path.getmtime(plan_path) if os.path.isfile(plan_path) else None,
            "review": os.path.getmtime(review_path) if os.path.isfile(review_path) else None,
        }
        self.assertEqual(before, after)
        self.assertIn("ok", res)
        self.assertIn("failures", res)
        self.assertIn("pending_assets", res)

    def test_validate_flags_caption_overflow_with_hint(self):
        plan = _good_plan()
        plan["captions"] = [{
            "text": "هذا سطر تعليق طويل جداً جداً يتجاوز تسعمائة وأربعين بكسل بالتأكيد عند الرسم بالحجم الافتراضي " * 3,
            "startSec": 0.6,
            "endSec": 3.2,
        }]
        res = R._validate_plan_payload(REEL, plan)
        codes = {f["code"] for f in res["failures"]}
        self.assertIn("TEXT_OVERFLOW", codes)
        hint = next(f["hint"] for f in res["failures"] if f["code"] == "TEXT_OVERFLOW")
        self.assertIn("shorten", hint.lower())
        self.assertTrue(res["blocking"])

    def test_validate_separates_asset_gaps_from_plan_failures(self):
        res = R._validate_plan_payload(REEL, _good_plan())
        for entry in res["pending_assets"]:
            self.assertEqual(entry["phase"], "asset")
        for entry in res["failures"]:
            self.assertEqual(entry["phase"], "plan")

    def test_validate_rejects_non_object(self):
        with self.assertRaises(ValueError):
            R._validate_plan_payload(REEL, ["not", "a", "plan"])

    def test_render_refuses_to_scaffold_by_default(self):
        import asyncio, inspect
        sig = inspect.signature(R._render_reel_impl)
        self.assertFalse(sig.parameters["auto_plan"].default)

        slug = "airplane-food-taste"
        plan = os.path.join(R.VIEDIT_PROJECTS_DIR, slug, "work", "edit_plan.json")
        if os.path.isfile(plan):
            self.skipTest("reel already has a plan")
        res = asyncio.run(R._render_reel_impl(slug, "skip", False, auto_plan=False))
        self.assertEqual(getattr(res, "status_code", None), 400)
        body = json.loads(res.body.decode("utf-8"))
        self.assertIn("/brief", body["error"])
        self.assertIn("auto_plan", body["hint"] + body["error"])

    def test_render_still_runs_scaffold_when_opted_in(self):
        import asyncio
        slug = "airplane-food-taste"
        plan = os.path.join(R.VIEDIT_PROJECTS_DIR, slug, "work", "edit_plan.json")
        if os.path.isfile(plan):
            self.skipTest("reel already has a plan")

        called = {}

        def boom(*a, **k):
            called["hit"] = True
            raise RuntimeError("scaffold-sentinel")

        async def no_bg(*a, **k):
            return None

        orig_build, orig_bg = R._auto_build_plan_sync, R._ensure_flow_bg_for_auto_plan
        R._auto_build_plan_sync, R._ensure_flow_bg_for_auto_plan = boom, no_bg
        try:
            res = asyncio.run(R._render_reel_impl(slug, "skip", False, auto_plan=True))
        finally:
            R._auto_build_plan_sync, R._ensure_flow_bg_for_auto_plan = orig_build, orig_bg
        self.assertTrue(called.get("hit"), "scaffold was not invoked with auto_plan=true")
        body = json.loads(res.body.decode("utf-8"))
        self.assertIn("scaffold-sentinel", body["error"])

    def test_scaffold_plan_is_stamped_non_creative(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "auto_plan.py"), encoding="utf-8").read()
        self.assertIn('"generator": "heuristic_scaffold"', src)
        self.assertIn('"creative": False', src)

    def test_mcp_exposes_scaffold_alias(self):
        names = {t["name"] for t in R.MCP_TOOLS_SPEC}
        self.assertIn("build_reel_scaffold", names)
        self.assertIn("build_reel_plan", names)

    def test_preview_times_hook_mid_cta(self):
        times = R._resolve_preview_times(56.0)
        self.assertEqual(len(times), 3)
        self.assertAlmostEqual(times[0], 1.0, places=2)
        self.assertAlmostEqual(times[1], 28.0, places=2)
        self.assertAlmostEqual(times[2], 55.0, places=2)

    def test_preview_times_clamp_and_dedupe(self):
        short = R._resolve_preview_times(0.2)
        self.assertTrue(all(0.0 <= v < 0.2 for v in short), short)
        self.assertEqual(short, sorted(set(short)))
        self.assertEqual(R._resolve_preview_times(56.0, at=[-5, 999, 5, 5]), [0.0, 5.0, 55.95])

    def test_preview_times_explicit_at_wins(self):
        self.assertEqual(R._resolve_preview_times(30.0, frames=["hook"], at=[12.5]), [12.5])

    def test_preview_candidate_does_not_touch_the_reel(self):
        import asyncio
        slug = "white-desert-ancient-sea"
        plan_path = os.path.join(R.VIEDIT_PROJECTS_DIR, slug, "work", "edit_plan.json")
        if not os.path.isfile(plan_path):
            self.skipTest("no saved plan to compare against")
        rdir = R._reel_dir(slug)
        before = {p: os.path.getmtime(os.path.join(rdir, p))
                  for p in ("review.json", "metadata.json") if os.path.isfile(os.path.join(rdir, p))}
        plan_before = os.path.getmtime(plan_path)
        res = asyncio.run(R._preview_payload(slug, _good_plan(), None, ["mid"], 0.25))
        after = {p: os.path.getmtime(os.path.join(rdir, p))
                 for p in ("review.json", "metadata.json") if os.path.isfile(os.path.join(rdir, p))}
        self.assertEqual(before, after)
        self.assertEqual(plan_before, os.path.getmtime(plan_path))
        self.assertFalse(os.path.isfile(os.path.join(R.VIEDIT_PROJECTS_DIR, slug, "work", ".preview_plan.json")))
        self.assertTrue(res["frames"])
        self.assertTrue(res["frames"][0]["data_uri"].startswith("data:image/png;base64,"))

    def test_mcp_exposes_preview_tool(self):
        names = {t["name"] for t in R.MCP_TOOLS_SPEC}
        self.assertIn("preview_reel_plan", names)

    def test_plan_version_archiving_increments(self):
        tmp = tempfile.mkdtemp()
        orig = R.VIEDIT_PROJECTS_DIR
        R.VIEDIT_PROJECTS_DIR = tmp
        try:
            work = os.path.join(tmp, "demo", "work")
            os.makedirs(work, exist_ok=True)
            with open(os.path.join(work, "edit_plan.json"), "w", encoding="utf-8") as f:
                json.dump({"v": 1}, f)
            first = R._archive_plan_version("demo")
            self.assertTrue(first.endswith("plan_v1.json"))
            with open(os.path.join(work, "edit_plan.json"), "w", encoding="utf-8") as f:
                json.dump({"v": 2}, f)
            second = R._archive_plan_version("demo")
            self.assertTrue(second.endswith("plan_v2.json"))
            self.assertNotEqual(first, second)
        finally:
            R.VIEDIT_PROJECTS_DIR = orig
            shutil.rmtree(tmp, ignore_errors=True)

    def test_deterministic_review_accepts_plan_override(self):
        res = reel_review.deterministic_review(REEL, plan_override=_good_plan(), persist=False)
        self.assertEqual(res["model"], "deterministic")
        self.assertIn("checks", res)
        self.assertEqual(res["reel_id"], REEL)


if __name__ == "__main__":
    unittest.main()
