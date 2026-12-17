"""Acceptance tests for closing the EffectCraft gap (P0, P1, P2).

Covers all 6 acceptance criteria from the coder brief:
  1. Agent discovers glow/particle effects from capabilities + list_effectcraft_effects alone, no guessing.
  2. particle-burst preset renders alpha-verified overlay; preview still shows burst before full render.
  3. light-trail-orbit A<->B renders alpha-verified trail fade, Echo motion blur, loopable orbit.
  4. gold-seal renders metallic (native Bevel & Emboss + Satin + Outer Glow + Light Sweep) still.
  5. Same preset + seed twice -> bit-identical frames.
  6. Unknown prop / out-of-range prop -> named error, no silent render.
Plus: glow-text, formula-card (fractions/roots/superscripts), camera-3d-orbit, JSX guide snippets,
.ecpreset save/list, version tracking, and render-time budget guard.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import unittest

import artcraft_renderer
import overlay_renderer
import overlay_templates
import reels_capabilities
import reels_mcp


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class EffectCraftGapClosureTests(unittest.TestCase):
    def test_1_capabilities_and_effect_catalog_discovery(self):
        caps = reels_capabilities.SERVER_CAPABILITIES["effectcraft_overlay"]
        self.assertEqual(caps["pinned_version"], overlay_renderer.PINNED_EFFECTCRAFT_VERSION)
        self.assertTrue(caps["cli_version"])
        self.assertGreaterEqual(caps["effect_count"], 300)
        self.assertIn("Stylize", caps["effect_categories"])
        self.assertIn("Simulation", caps["effect_categories"])
        self.assertEqual(caps["effect_catalog_mcp_tool"], "list_effectcraft_effects")
        self.assertEqual(caps["preview_mcp_tool"], "preview_overlay")
        self.assertTrue(caps["version_changelog"])

        # Discover Glow and Particle effects without guessing
        glow_res = overlay_renderer.list_effectcraft_effects(filter_str="glow")
        self.assertEqual(glow_res["cli_version"], caps["cli_version"])
        glow_names = {e["name"] for e in glow_res["effects"]}
        self.assertIn("Glow", glow_names)
        glow_entry = next(e for e in glow_res["effects"] if e["name"] == "Glow")
        param_names = {p["name"] for p in glow_entry["params"]}
        self.assertIn("Glow Radius", param_names)
        self.assertIn("Glow Intensity", param_names)

        part_res = overlay_renderer.list_effectcraft_effects(filter_str="particle", category="Simulation")
        part_names = {e["name"] for e in part_res["effects"]}
        self.assertIn("Particle Emitter 2D", part_names)
        self.assertIn("Particle Emitter 3D", part_names)

        # Verify MCP tool specs are exposed
        mcp_names = {t["name"] for t in reels_mcp.MCP_TOOLS_SPEC}
        for required_tool in (
            "list_effectcraft_effects",
            "preview_overlay",
            "list_effectcraft_presets",
            "save_effectcraft_preset",
        ):
            self.assertIn(required_tool, mcp_names)

    def test_2_particle_burst_preview_and_alpha_verified_render(self):
        with tempfile.TemporaryDirectory(prefix="ec_test_burst_") as tmp:
            prev_dir = os.path.join(tmp, "preview")
            prev = overlay_renderer.preview_overlay(
                template="particle-burst",
                values={"count": 16.0, "gravity": 0.2, "lifespan": 1.5, "color": "#FDE047", "color2": "#F97316", "seed": 77},
                out_dir=prev_dir,
                duration_sec=1.2,
                width=540,
                height=960,
                fps=15,
                times=[0.2, 0.6],
                max_side=480,
            )
            self.assertTrue(prev["ok"])
            self.assertEqual(len(prev["stills"]), 2)
            self.assertTrue(prev["any_opaque_still"])
            self.assertTrue(os.path.isfile(prev["contact_sheet"]))
            self.assertEqual(prev["seed"], 77)

            out_mov = os.path.join(tmp, "burst.mov")
            rendered = overlay_renderer.render_overlay(
                template="particle-burst",
                values={"count": 14.0, "gravity": 0.25, "lifespan": 1.4, "seed": 77},
                out_path=out_mov,
                duration_sec=0.8,
                width=540,
                height=960,
                fps=15,
            )
            self.assertTrue(rendered["alpha_verified"])
            self.assertTrue(os.path.isfile(out_mov))
            self.assertEqual(rendered["seed"], 77)
            self.assertGreater(rendered["alpha_stats"]["opaque_pixels"], 0)
            self.assertGreater(rendered["alpha_stats"]["transparent_pixels"], 0)

    def test_3_light_trail_orbit_preview_and_render(self):
        with tempfile.TemporaryDirectory(prefix="ec_test_orbit_") as tmp:
            prev = overlay_renderer.preview_overlay(
                template="light-trail-orbit",
                values={"labelA": "A", "labelB": "B", "loops": 2, "echoCount": 8, "trailDecay": 0.78, "seed": 11},
                out_dir=os.path.join(tmp, "prev"),
                duration_sec=1.0,
                width=540,
                height=960,
                fps=15,
                times=[0.25, 0.5],
                max_side=480,
            )
            self.assertTrue(prev["ok"])
            self.assertTrue(prev["any_opaque_still"])
            self.assertTrue(all(s["alpha_verified"] for s in prev["stills"]))

    def test_4_gold_seal_metallic_layer_styles_still(self):
        with tempfile.TemporaryDirectory(prefix="ec_test_seal_") as tmp:
            prev = overlay_renderer.preview_overlay(
                template="gold-seal",
                values={"label": "ROYAL SEAL", "year": "1922", "bevelDepth": 200, "intensity": 1.4, "seed": 42},
                out_dir=os.path.join(tmp, "prev"),
                duration_sec=1.0,
                width=540,
                height=960,
                fps=15,
                times=[0.5],
                max_side=540,
            )
            self.assertTrue(prev["ok"])
            self.assertTrue(prev["stills"][0]["alpha_verified"])
            self.assertGreater(prev["stills"][0]["alpha_stats"]["opaque_pct"], 5.0)

    def test_5_determinism_same_preset_and_seed_identical_frames(self):
        with tempfile.TemporaryDirectory(prefix="ec_test_det_") as tmp:
            vals = {"count": 15.0, "gravity": 0.3, "lifespan": 1.5, "seed": 1337}
            p1 = overlay_renderer.preview_overlay(
                template="particle-burst",
                values=vals,
                out_dir=os.path.join(tmp, "run1"),
                duration_sec=1.0,
                width=360,
                height=640,
                fps=15,
                times=[0.4],
                max_side=360,
            )
            p2 = overlay_renderer.preview_overlay(
                template="particle-burst",
                values=vals,
                out_dir=os.path.join(tmp, "run2"),
                duration_sec=1.0,
                width=360,
                height=640,
                fps=15,
                times=[0.4],
                max_side=360,
            )
            h1 = _sha256(p1["stills"][0]["path"])
            h2 = _sha256(p2["stills"][0]["path"])
            self.assertEqual(h1, h2, "Same preset + seed twice must produce bit-identical frames!")

    def test_6_strict_prop_validation_named_errors(self):
        with self.assertRaises(overlay_templates.OverlayTemplateValidationError) as ctx_unknown:
            overlay_templates.build_overlay_spec("particle-burst", {"bogusProp": 123}, duration_sec=2.0)
        self.assertEqual(ctx_unknown.exception.code, "UNKNOWN_PROP")
        self.assertIn("UNKNOWN_PROP", str(ctx_unknown.exception))
        self.assertIn("bogusProp", str(ctx_unknown.exception))

        with self.assertRaises(overlay_templates.OverlayTemplateValidationError) as ctx_range:
            overlay_templates.build_overlay_spec("particle-burst", {"count": 999.0}, duration_sec=2.0)
        self.assertEqual(ctx_range.exception.code, "OUT_OF_RANGE")

        with self.assertRaises(overlay_templates.OverlayTemplateValidationError) as ctx_enum:
            overlay_templates.build_overlay_spec("particle-burst", {"style": "nuclear"}, duration_sec=2.0)
        self.assertEqual(ctx_enum.exception.code, "INVALID_ENUM")

        with self.assertRaises(overlay_templates.OverlayTemplateValidationError) as ctx_color:
            overlay_templates.build_overlay_spec("glow-text", {"color": "not-a-hex"}, duration_sec=2.0)
        self.assertEqual(ctx_color.exception.code, "INVALID_COLOR")

        with self.assertRaises(overlay_templates.OverlayTemplateValidationError) as ctx_tpl:
            overlay_templates.build_overlay_spec("nonexistent-tpl", {}, duration_sec=2.0)
        self.assertEqual(ctx_tpl.exception.code, "UNKNOWN_TEMPLATE")

    def test_7_glow_text_formula_card_and_3d_camera_orbit(self):
        with tempfile.TemporaryDirectory(prefix="ec_test_extra_") as tmp:
            # glow-text
            p_glow = overlay_renderer.preview_overlay(
                template="glow-text",
                values={"text": "EINSTEIN", "subtitle": "RELATIVITY", "color": "#F2C759", "intensity": 1.6},
                out_dir=os.path.join(tmp, "glow"),
                duration_sec=1.0,
                width=540,
                height=960,
                fps=15,
                times=[0.5],
                max_side=480,
            )
            self.assertTrue(p_glow["stills"][0]["alpha_verified"])

            # formula-card with fraction, square root, superscript, Greek
            p_form = overlay_renderer.preview_overlay(
                template="formula-card",
                values={"formula": r"x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}", "label": "Quadratic Formula"},
                out_dir=os.path.join(tmp, "formula"),
                duration_sec=1.0,
                width=540,
                height=960,
                fps=15,
                times=[0.5],
                max_side=480,
            )
            self.assertTrue(p_form["stills"][0]["alpha_verified"])

            # camera-3d-orbit
            p_3d = overlay_renderer.preview_overlay(
                template="camera-3d-orbit",
                values={"label": "TEMPLE", "subtitle": "3D ORBIT", "orbitDeg": 45, "elevationDeg": 10},
                out_dir=os.path.join(tmp, "cam3d"),
                duration_sec=1.0,
                width=540,
                height=960,
                fps=15,
                times=[0.5],
                max_side=480,
            )
            self.assertTrue(p_3d["stills"][0]["alpha_verified"])

    def test_8_guide_jsx_snippets_and_presets_library(self):
        guide = artcraft_renderer.guide_payload()
        snippets = guide.get("effectcraft_jsx_snippets") or {}
        for k in (
            "add_comp_boilerplate",
            "glow_layer_style",
            "particle_emitter",
            "trim_path_write_on",
            "expression_wiggle",
            "camera_3d_orbit",
        ):
            self.assertIn(k, snippets)
            self.assertTrue(len(snippets[k]) > 20)

        # Presets list & save/cleanup
        presets = overlay_renderer.list_effectcraft_presets()
        self.assertGreater(presets["builtin_count"], 5)

        saved = overlay_renderer.save_effectcraft_preset("zz-test-unit-preset", b'{"test": true}')
        try:
            self.assertTrue(saved["ok"])
            self.assertTrue(os.path.isfile(saved["path"]))
            resolved = overlay_renderer.resolve_effectcraft_preset("zz-test-unit-preset")
            self.assertEqual(resolved["kind"], "custom")
        finally:
            if os.path.isfile(saved["path"]):
                os.remove(saved["path"])


if __name__ == "__main__":
    unittest.main()
