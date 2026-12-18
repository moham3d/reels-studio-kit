"""Regression tests for the 2026-12-15/16 testing agent report (F-01..F-20, C-01..C-08)."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest

import artcraft_renderer
import bgm_catalog
import caption_asr
import motion_lane_renderer
import reels_capabilities
import reels_mcp
import reels_routes


class ReportFixes20261216Tests(unittest.TestCase):
    def test_f02_motion_preview_urls_and_custom_template_url(self):
        styles = motion_lane_renderer.list_motion_styles()
        for tpl in styles.get("custom_templates") or []:
            purl = tpl.get("preview_url") or ""
            self.assertTrue(
                purl.startswith("/reels/templates-assets/"),
                f"Expected /reels/templates-assets/ URL, got {purl!r}",
            )

    def test_f03_motion_beats_overlap_and_invalid_bounds_rejected(self):
        with self.assertRaises(ValueError) as ctx_end:
            motion_lane_renderer.validate_and_normalize_plan({
                "style": "neon-glow",
                "beats": [
                    {"id": "b1", "start_sec": 2.0, "end_sec": 2.0, "text": "test"},
                ],
            })
        self.assertIn("start_sec < end_sec", str(ctx_end.exception))

        with self.assertRaises(ValueError) as ctx_ov:
            motion_lane_renderer.validate_and_normalize_plan({
                "style": "neon-glow",
                "beats": [
                    {"id": "b1", "start_sec": 0.0, "end_sec": 3.0, "text": "one"},
                    {"id": "b2", "start_sec": 2.5, "end_sec": 5.0, "text": "two"},
                ],
            })
        self.assertIn("Overlapping motion beats", str(ctx_ov.exception))

    def test_f04_bgm_segments_allow_same_kind_overlap_and_reject_fade_exceeding_segment(self):
        # Overlapping beds allowed (mixed natively by FFmpeg amix)
        ov_segs = bgm_catalog.validate_bgm_segments([
            {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 0.0, "end_sec": 5.0, "fade_out_sec": 1.0},
            {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 4.0, "end_sec": 8.0, "fade_in_sec": 1.0},
        ])
        self.assertEqual(len(ov_segs), 2)
        self.assertEqual(ov_segs[0]["end_sec"], 5.0)
        self.assertEqual(ov_segs[1]["start_sec"], 4.0)

        # Fade longer than segment rejected
        with self.assertRaises(ValueError) as ctx_fade:
            bgm_catalog.validate_bgm_segments([
                {
                    "track": "Drifting-Choir-Heartbeat.mp3",
                    "start_sec": 0.0,
                    "end_sec": 1.0,
                    "fade_in_sec": 0.8,
                    "fade_out_sec": 0.8,
                },
            ])
        self.assertIn("fade durations", str(ctx_fade.exception))

        # Sting over bed still allowed
        segs = bgm_catalog.validate_bgm_segments([
            {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 0.0, "end_sec": 5.0, "fade_in_sec": 0.2, "fade_out_sec": 0.2},
            {"track": "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3", "start_sec": 1.0, "end_sec": 4.0, "fade_in_sec": 0.0, "fade_out_sec": 0.3},
        ])
        self.assertEqual(len(segs), 2)

    def test_f05_mcp_validation_errors_surface_as_tool_is_error_not_opaque_rpc(self):
        msg = {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "tools/call",
            "params": {
                "name": "place_sting",
                "arguments": {"sting": "totally-nonexistent-sting-xyz", "reveal_sec": 10.0},
            },
        }
        resp = asyncio.run(reels_mcp._mcp_handle_message(msg))
        self.assertIn("result", resp)
        self.assertTrue(resp["result"]["isError"])
        body_text = resp["result"]["content"][0]["text"]
        self.assertIn("totally-nonexistent-sting-xyz", body_text)

    def test_f06_invalid_reel_id_rejected_without_creating_draft(self):
        with self.assertRaises(ValueError) as ctx:
            reels_routes._validate_reel_id("invalid id with spaces")
        self.assertIn("invalid id with spaces", str(ctx.exception))

        # MCP create_reel must reject and NOT create directory
        msg = {
            "jsonrpc": "2.0",
            "id": 43,
            "method": "tools/call",
            "params": {
                "name": "create_reel",
                "arguments": {"reel_id": "bad reel id spaces"},
            },
        }
        resp = asyncio.run(reels_mcp._mcp_handle_message(msg))
        self.assertTrue(resp["result"]["isError"])
        self.assertFalse(os.path.isdir(os.path.join(reels_routes.REELS_BASE, "bad-reel-id-spaces")))

    def test_f08_capabilities_version_matches_newest_changelog(self):
        cap = reels_capabilities.SERVER_CAPABILITIES
        self.assertEqual(cap["version"], reels_capabilities.STUDIO_VERSION)
        self.assertEqual(cap["changes"][0]["version"], cap["version"])
        v44 = next((c for c in cap["changes"] if c["version"] == "4.4"), None)
        self.assertIsNotNone(v44)
        v44_text = " ".join(v44["items"]).lower()
        self.assertIn("webm", v44_text)
        self.assertIn("backdrop", v44_text)

    def test_f09_sweep_sting_t_hit_and_notes_agree_and_volume_calibrated(self):
        cat = bgm_catalog.public_catalog()
        by_name = {t["filename"]: t for t in cat["tracks"]}
        sweep = by_name["alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"]
        placed = bgm_catalog.place_sting("panned-sweep", reveal_sec=20.0)
        self.assertEqual(sweep["t_hit"], placed["t_hit"])
        self.assertIn(f"t_hit={sweep['t_hit']:.2f}s", sweep.get("notes") or "")
        self.assertLessEqual(sweep["suggested_volume"], 0.25)
        self.assertGreaterEqual(sweep["suggested_volume"], 0.15)

    def test_f10_vectorcraft_normalize_prepends_file_new_with_dimensions(self):
        norm = artcraft_renderer._normalize_vc_steps(
            [{"command": "shape.rectangle", "params": {"x": 10, "y": 10, "width": 100, "height": 100}}],
            width=512,
            height=512,
        )
        self.assertEqual(norm[0]["command"], "file.new")
        self.assertEqual(norm[0]["params"]["width"], 512)
        self.assertEqual(norm[0]["params"]["height"], 512)

    def test_f17_artcraft_guide_accuracy(self):
        g = artcraft_renderer.guide_payload()
        ec = " ".join(g["critical_syntax_gotchas"]["effectcraft"])
        vc = " ".join(g["critical_syntax_gotchas"]["vectorcraft"])
        ani = " ".join(g["critical_syntax_gotchas"]["anicraft"])
        self.assertIn("shape.rectangle", vc)
        self.assertIn("yuva444p12le", ec)
        self.assertIn("addComp", ec)
        self.assertIn("transform/scale", ec)
        self.assertIn("normalizes both", ani)
        self.assertIn("coordinate_mapping", g)
        cm = json.dumps(g["coordinate_mapping"])
        self.assertIn("1080", cm)
        self.assertIn("512", cm)

    def test_f18_auto_import_svg_false_fails_fast(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "out.json")
            with self.assertRaises(ValueError) as ctx:
                artcraft_renderer.render_artcraft_pipeline(
                    output_path=out_path,
                    output_format="lottie",
                    width=512,
                    height=512,
                    vector_assets=["lucide:compass"],
                    anicraft_steps=[{"cmd": "timeline.goto", "params": {"frame": 0}}],
                    auto_import_svg=False,
                )
            self.assertIn("auto_import_svg=false", str(ctx.exception))

    def test_f16_asr_max_end_detects_truncation(self):
        self.assertAlmostEqual(
            caption_asr._asr_max_end({"segments": [{"start": 0.0, "end": 20.05, "text": "hello"}]}),
            20.05,
        )

    def test_followup_sprite_sheet_plus_qa_sheet_under_systemd_path(self):
        """Sprite-sheet + qa_sheet=True must succeed even when ~/.local/bin is missing from PATH."""
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = "/usr/local/bin:/usr/bin:/bin"
            with tempfile.TemporaryDirectory() as tmp:
                out_png = os.path.join(tmp, "sprite.png")
                qa_png = os.path.join(tmp, "qa_sheet.png")
                res = artcraft_renderer.render_artcraft_pipeline(
                    output_path=out_png,
                    output_format="sprite-sheet",
                    width=256,
                    height=256,
                    fps=10,
                    duration_sec=0.5,
                    vector_assets=["lucide:compass"],
                    anicraft_steps=[{"cmd": "timeline.goto", "params": {"frame": 0}}],
                    qa_sheet_path=qa_png,
                )
                self.assertTrue(os.path.isfile(out_png) and os.path.getsize(out_png) > 0)
                self.assertTrue(os.path.isfile(qa_png) and os.path.getsize(qa_png) > 0)
                self.assertEqual(res.get("qa_sheet_path"), qa_png)
                self.assertIn("sprite_grid", res)
                self.assertGreaterEqual(res["sprite_grid"]["cols"], 1)
        finally:
            os.environ["PATH"] = old_path

    def test_followup_review_triggers_contrast_scaffolding_and_asr_truncated(self):
        """Live-trigger TEXT_CONTRAST_LOW, SCRIPT_SCAFFOLDING_DETECTED, and ASR_TRUNCATED via deterministic_review."""
        import shutil
        import subprocess
        from PIL import Image
        import reel_review

        slug = "ut-followup-review-triggers"
        rdir = reels_routes._reel_dir(slug)
        wdir = os.path.join(reels_routes.VIEDIT_PROJECTS_DIR, slug, "work")
        try:
            os.makedirs(os.path.join(wdir, "brolls"), exist_ok=True)
            os.makedirs(rdir, exist_ok=True)
            with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "id": slug, "format": "reel", "title": "Test", "caption_style": "lalezar",
                    "assets": {"vo": {"name": "vo.mp3"}},
                }, f)
            with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
                f.write("[0:00-0:04] SCENE 1: Hello world\n[0:04-0:10] SCENE 2: Second line\n")
            # 12s silent WAV voiceover so vo duration > 8s
            vo_path = os.path.join(rdir, "vo.mp3")
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "12", "-c:a", "libmp3lame", vo_path],
                check=True, capture_output=True,
            )
            # Truncated ASR ending at 2.5s vs 12.0s VO
            with open(os.path.join(wdir, "asr.json"), "w", encoding="utf-8") as f:
                json.dump({"segments": [{"start": 0.0, "end": 2.5, "text": "Hello world", "words": [{"start": 0.0, "end": 1.0, "word": "Hello"}, {"start": 1.1, "end": 2.5, "word": "world"}]}]}, f)
            # Light parchment plate
            Image.new("RGB", (540, 960), (242, 232, 210)).save(os.path.join(wdir, "brolls", "light_plate.png"))

            # Candidate 1: light-palette snippet on dark canvas (no broll) -> TEXT_CONTRAST_LOW
            plan_light_on_dark = {
                "width": 1080, "height": 1920, "fps": 30,
                "backgroundColor": "#0B1220",
                "snippets": [{
                    "snippetId": "rve-big-stat", "startSec": 0.0, "endSec": 3.0,
                    "placement": "center",
                    "props": {"palette": "parchment", "value": "99%", "label": "Test"},
                }],
            }
            rev1 = reel_review.deterministic_review(slug, plan_override=plan_light_on_dark, persist=False)
            codes1 = {c.get("reason_code") for c in rev1["checks"]}
            self.assertIn("TEXT_CONTRAST_LOW", codes1)
            self.assertIn("SCRIPT_SCAFFOLDING_DETECTED", codes1)
            self.assertIn("ASR_TRUNCATED", codes1)

            # Candidate 2: light-ink (dark palette) snippet on bright parchment plate -> TEXT_CONTRAST_LOW
            plan_dark_on_light_plate = {
                "width": 1080, "height": 1920, "fps": 30,
                "brolls": [{"asset": "brolls/light_plate.png", "startSec": 0.0, "endSec": 4.0, "mode": "fullscreen"}],
                "snippets": [{
                    "snippetId": "rve-big-stat", "startSec": 0.5, "endSec": 3.5,
                    "placement": "center",
                    "props": {"palette": "dark", "value": "99%", "label": "Test"},
                }],
            }
            rev2 = reel_review.deterministic_review(slug, plan_override=plan_dark_on_light_plate, persist=False)
            codes2 = {c.get("reason_code") for c in rev2["checks"]}
            self.assertIn("TEXT_CONTRAST_LOW", codes2)

            # Candidate 3: dark-ink parchment snippet on bright parchment plate -> high contrast, NO TEXT_CONTRAST_LOW
            plan_good_contrast = {
                "width": 1080, "height": 1920, "fps": 30,
                "brolls": [{"asset": "brolls/light_plate.png", "startSec": 0.0, "endSec": 4.0, "mode": "fullscreen"}],
                "snippets": [{
                    "snippetId": "rve-big-stat", "startSec": 0.5, "endSec": 3.5,
                    "placement": "center",
                    "props": {"palette": "parchment", "value": "99%", "label": "Test"},
                }],
            }
            rev3 = reel_review.deterministic_review(slug, plan_override=plan_good_contrast, persist=False)
            codes3 = {c.get("reason_code") for c in rev3["checks"]}
            self.assertNotIn("TEXT_CONTRAST_LOW", codes3)
        finally:
            shutil.rmtree(rdir, ignore_errors=True)
            shutil.rmtree(os.path.join(reels_routes.VIEDIT_PROJECTS_DIR, slug), ignore_errors=True)

    def test_followup_queued_artcraft_returns_qa_sheet_url_immediately(self):
        """Queued ArtCraft render with qa_sheet=True returns qa_sheet_url in both top-level response and job.extra."""
        import asyncio
        import job_queue

        async def _run():
            # Enqueue with wait=False and inspect the immediate queued response
            resp = await reels_routes._enqueue_artcraft_render(
                output_format="sprite-sheet",
                width=256,
                height=256,
                fps=10,
                duration_sec=0.5,
                vector_assets=["lucide:compass"],
                anicraft_steps=[{"cmd": "timeline.goto", "params": {"frame": 0}}],
                qa_sheet=True,
                wait=False,
            )
            self.assertEqual(resp.get("status"), "queued")
            self.assertTrue(resp.get("qa_sheet_url"), f"Missing top-level qa_sheet_url in {resp}")
            self.assertEqual(resp["job"]["extra"].get("qa_sheet_url"), resp["qa_sheet_url"])
            self.assertEqual(resp["job"]["extra"].get("url"), resp["url"])
            # Cancel so test doesn't leave background work running
            job_queue.queue.cancel(resp["job_id"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
