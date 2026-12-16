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

    def test_f04_bgm_segments_reject_same_kind_overlap_and_fade_exceeding_segment(self):
        # Overlapping beds rejected
        with self.assertRaises(ValueError) as ctx_ov:
            bgm_catalog.validate_bgm_segments([
                {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 0.0, "end_sec": 5.0},
                {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 4.0, "end_sec": 8.0},
            ])
        self.assertIn("Overlapping bed", str(ctx_ov.exception))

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
        latest_text = " ".join(cap["changes"][0]["items"]).lower()
        self.assertIn("webm", latest_text)
        self.assertIn("backdrop", latest_text)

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


if __name__ == "__main__":
    unittest.main()
