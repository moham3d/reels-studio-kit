import json
import os
import tempfile
import unittest
from unittest import mock

import chrome_overlay_renderer
import overlay_templates
import reel_review
import reels_routes
import snippet_catalog

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class VisualPolishAndDocsParityTests(unittest.TestCase):
    def test_chrome_templates_parity(self):
        expected = {
            "pixi-god-rays",
            "pixi-ink-bleed",
            "pixi-old-film",
            "pixi-ember-burst",
            "pixi-water-caustics",
            "three-artifact-spin",
            "three-compass-rose",
            "ogl-paper-fold",
            "ogl-heat-shimmer",
            "ogl-ink-wipe",
            "lottie-accent",
            "particles-sand",
        }
        self.assertEqual(set(chrome_overlay_renderer.CHROME_TEMPLATES), expected)
        caps = reels_routes.SERVER_CAPABILITIES["effectcraft_overlay"]
        self.assertEqual(set(caps["chrome_templates"]), expected)
        self.assertEqual(set(caps["chrome_template_props"].keys()), expected)

        render_tool = next(t for t in reels_routes.MCP_TOOLS_SPEC if t["name"] == "render_overlay")
        tpl_desc = render_tool["inputSchema"]["properties"]["template"]["description"]
        for name in expected:
            self.assertIn(name, tpl_desc)

    def test_effectcraft_templates_parity_and_jsx_build(self):
        expected = {
            "lens",
            "water",
            "strata",
            "map",
            "timeline",
            "number",
            "radar",
            "lightning",
            "rain",
            "snow",
            "sparks",
            "spotlight",
            "blueprint",
            "callout",
            "gauge",
            "progress",
            "frame",
            "quote",
            "glow-text",
            "light-trail-orbit",
            "particle-burst",
            "gold-seal",
            "formula-card",
            "camera-3d-orbit",
        }
        self.assertEqual(set(overlay_templates.OVERLAY_TEMPLATES), expected)
        self.assertEqual(set(overlay_templates.OVERLAY_TEMPLATE_PROPS.keys()), expected)
        caps = reels_routes.SERVER_CAPABILITIES["effectcraft_overlay"]
        self.assertEqual(set(caps["reusable_templates"]), expected)
        self.assertEqual(set(caps["effectcraft_template_props"].keys()), expected)

        render_tool = next(t for t in reels_routes.MCP_TOOLS_SPEC if t["name"] == "render_overlay")
        tpl_desc = render_tool["inputSchema"]["properties"]["template"]["description"]
        for name in expected:
            self.assertIn(name, tpl_desc)
            jsx = overlay_templates.build_overlay_jsx(name, {"seed": 42}, duration_sec=2.0)
            self.assertIn('app.project.items.addComp("Overlay"', jsx)
            self.assertIn('"ok";', jsx)

    def test_new_skia_snippets_registered_in_catalog_and_json(self):
        new_ids = {
            "skia-live-magnifier",
            "skia-before-after-wipe",
            "skia-chapter-ribbon",
            "skia-manuscript-quote",
        }
        cat_ids = {s["id"] for s in snippet_catalog.SKIA_SNIPPETS}
        for sid in new_ids:
            self.assertIn(sid, cat_ids)

        supported_path = os.path.join(ROOT_DIR, "catalog", "skia-supported-snippets.json")
        with open(supported_path, "r", encoding="utf-8") as fh:
            supported = set(json.load(fh))
        self.assertEqual(len(supported), 65)
        for sid in new_ids:
            self.assertIn(sid, supported)

    def test_capabilities_expose_all_new_visual_sections_and_presets(self):
        caps = reels_routes.SERVER_CAPABILITIES
        for key in (
            "ken_burns",
            "broll_transitions",
            "camera_and_depth",
            "color_and_video_effects",
            "retention_finishing",
            "finishing_presets",
        ):
            self.assertIn(key, caps)
        self.assertEqual(
            set(caps["finishing_presets"].keys()),
            {
                "parchment-documentary",
                "mystery-dramatic",
                "ancient-sea",
                "desert-epic",
                "clean-minimal",
            },
        )
        self.assertIn("ink-wash", caps["broll_transitions"]["types"])
        self.assertIn("paper-tear", caps["broll_transitions"]["types"])
        self.assertIn("between-bg-and-fg", caps["motion_overlay_common_options"]["layer"])
        self.assertIn("audioPulse", caps["visual_effects"])

    def test_review_emits_non_blocking_transition_and_ken_burns_advisories(self):
        plan = {
            "aspectPreset": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "brolls": [
                {"asset": "brolls/s1.jpg", "startSec": 0, "endSec": 4, "kenBurns": "zoom-in"},
                {"asset": "brolls/s2.jpg", "startSec": 4, "endSec": 8, "kenBurns": "zoom-in"},
                {"asset": "brolls/s3.jpg", "startSec": 8, "endSec": 12, "kenBurns": "zoom-in"},
            ],
            "captions": [{"startSec": 0.2, "endSec": 3.5, "text": "اختبار"}],
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop"},
            "snippets": [],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            reel_dir = os.path.join(tmpdir, "test_advisory")
            os.makedirs(reel_dir, exist_ok=True)
            with mock.patch.object(reels_routes, "_reel_dir", return_value=reel_dir):
                review = reel_review.deterministic_review("test_advisory", plan_override=plan, persist=False)
        warn_codes = {c.get("reason_code") for c in review["checks"] if c.get("status") == "warn"}
        self.assertIn("VISUAL_MOTION_NO_TRANSITIONS", warn_codes)
        self.assertIn("VISUAL_MOTION_FLAT_KENBURNS", warn_codes)

    def test_all_docs_and_playbooks_reference_new_visual_features(self):
        doc_files = [
            os.path.join(ROOT_DIR, "templates", "docs.html"),
            os.path.join(ROOT_DIR, "AGENT_PLAYBOOK.md"),
            os.path.join(ROOT_DIR, "SKILL.md"),
            os.path.join(ROOT_DIR, "README.md"),
            os.path.join(ROOT_DIR, "CLAUDE.md"),
            os.path.join(ROOT_DIR, "STACK_REPORT.md"),
            os.path.join(ROOT_DIR, "viedit", "AGENTS.md"),
            os.path.join(ROOT_DIR, "viedit", "docs", "ARCHITECTURE.md"),
        ]
        for path in doc_files:
            with open(path, "r", encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("ink-wash", content, f"Missing ink-wash in {path}")
            self.assertIn("between-bg-and-fg", content, f"Missing between-bg-and-fg in {path}")
            self.assertIn("skia-live-magnifier", content, f"Missing skia-live-magnifier in {path}")
            self.assertIn("audioPulse", content, f"Missing audioPulse in {path}")

    def test_mcp_flow_json_tools_and_hyphen_search(self):
        import asyncio
        import server

        built = asyncio.run(
            reels_routes._dispatch_mcp_tool(
                "build_flow_json_prompt",
                {"schema": "B", "title": "أبو سمبل", "subject": "معبد فرعوني"},
            )
        )
        self.assertTrue(built.get("ok"))
        self.assertIn("prompt", built)

        validated = asyncio.run(
            reels_routes._dispatch_mcp_tool(
                "validate_flow_json_prompt",
                {"prompt": built["prompt"]},
            )
        )
        self.assertIn("ok", validated)

        hits = snippet_catalog.search_snippets(q="before after")
        hit_ids = {s["id"] for s in hits["results"]}
        self.assertIn("skia-before-after-wipe", hit_ids)

        health = asyncio.run(server.health())
        self.assertEqual(health["capabilities_version"], reels_routes.STUDIO_VERSION)
        self.assertEqual(health["mcp_tool_count"], len(reels_routes.MCP_TOOLS_SPEC))
        self.assertEqual(health["skia_snippet_count"], 65)
        self.assertEqual(health["chrome_template_count"], 12)
        self.assertTrue(reels_routes.SERVER_CAPABILITIES.get("changes"))

    def test_review_chrome_motion_overlay_hint_and_caption_advisories(self):
        plan = {
            "aspectPreset": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "brolls": [{"asset": "brolls/s1.jpg", "startSec": 0, "endSec": 4}],
            "motionOverlays": [
                {"template": "pixi-god-rays", "startSec": 0, "endSec": 3, "layer": "between-bg-and-fg"}
            ],
            "captions": [
                {"startSec": 0.05, "endSec": 1.1, "text": "هذا نص عربي طويل جداً يتجاوز سرعة القراءة الطبيعية"},
            ],
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop"},
            "snippets": [],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            reel_dir = os.path.join(tmpdir, "test_hints")
            os.makedirs(reel_dir, exist_ok=True)
            with mock.patch.object(reels_routes, "_reel_dir", return_value=reel_dir):
                review = reel_review.deterministic_review("test_hints", plan_override=plan, persist=False)
        motion_chk = next(c for c in review["checks"] if c["id"] == "motion_overlay_refs")
        self.assertEqual(motion_chk["status"], "fail")
        self.assertIn("render_overlay", motion_chk["detail"])
        self.assertNotIn("invalid layer", motion_chk["detail"])

        warn_codes = {c.get("reason_code") for c in review["checks"] if c.get("status") == "warn"}
        self.assertIn("CAPTION_READING_SPEED_FAST", warn_codes)
        self.assertIn("CAPTION_LEAD_IN_EARLY", warn_codes)

    def test_enqueue_chrome_overlay_returns_job_id_and_updates_progress(self):
        import asyncio
        import job_queue

        async def _run():
            with tempfile.TemporaryDirectory() as tmpdir:
                reel_dir = os.path.join(tmpdir, "reel_ov")
                os.makedirs(reel_dir, exist_ok=True)
                q = job_queue.DualLaneQueue(persist_path=os.path.join(tmpdir, "q.json"))

                async def fake_render_impl(**kwargs):
                    cb = kwargs.get("on_progress")
                    if cb:
                        cb(50, "rendering", "frame 15/30")
                    return {
                        "status": "ok",
                        "reel_id": "reel_ov",
                        "scene_id": "scene_01",
                        "asset": "overlays/scene_01.mov",
                        "pix_fmt": "yuva444p12le",
                        "alpha_verified": True,
                    }

                with (
                    mock.patch.object(reels_routes, "_reel_dir", return_value=reel_dir),
                    mock.patch.object(reels_routes, "_render_overlay_impl", side_effect=fake_render_impl),
                    mock.patch.object(job_queue, "queue", q),
                ):
                    resp = await reels_routes._dispatch_mcp_tool(
                        "render_overlay",
                        {
                            "reel_id": "reel_ov",
                            "scene_id": "scene_01",
                            "duration_sec": 3.0,
                            "template": "pixi-god-rays",
                        },
                    )
                    self.assertEqual(resp["status"], "queued")
                    self.assertTrue(resp["job_id"])
                    self.assertEqual(resp["asset"], "overlays/scene_01.mov")
                    done = await q.wait_for(resp["job_id"], timeout=10.0)
                    self.assertIsNotNone(done)
                    self.assertEqual(done["status"], "done")
                    self.assertIn("alpha_verified=True", done["message"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
