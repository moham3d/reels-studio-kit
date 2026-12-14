"""End-to-end tests for Phase 3 isolated Headless-Chrome ProRes 4444 alpha overlay lane."""

from __future__ import annotations

import os
import tempfile
import unittest

import chrome_overlay_renderer


class ChromeOverlayLaneTests(unittest.TestCase):
    def test_template_routing_helper(self) -> None:
        self.assertTrue(chrome_overlay_renderer.is_chrome_template("pixi-god-rays"))
        self.assertTrue(chrome_overlay_renderer.is_chrome_template("three-artifact-spin"))
        self.assertTrue(chrome_overlay_renderer.is_chrome_template("ogl-paper-fold"))
        self.assertFalse(chrome_overlay_renderer.is_chrome_template("lens"))

    def test_render_prores_alpha_templates(self) -> None:
        templates_to_verify = (
            "pixi-god-rays",
            "three-artifact-spin",
            "ogl-paper-fold",
            "lottie-accent",
            "particles-sand",
        )
        with tempfile.TemporaryDirectory(prefix="chrome_ov_test_") as tmp:
            for tpl in templates_to_verify:
                out_mov = os.path.join(tmp, f"{tpl}.mov")
                res = chrome_overlay_renderer.render_chrome_overlay(
                    tpl,
                    {},
                    out_mov,
                    duration_sec=0.4,
                    width=360,
                    height=640,
                    fps=15,
                )
                self.assertTrue(res["alpha_verified"], f"{tpl} failed alpha check")
                self.assertEqual(res["renderer"], "chrome-lane")
                self.assertIn("yuva", res["pix_fmt"].lower())
                self.assertGreater(res["alpha_stats"]["opaque_pixels"], 0)
                self.assertGreater(res["alpha_stats"]["transparent_pixels"], 0)
                self.assertTrue(os.path.isfile(out_mov))


if __name__ == "__main__":
    unittest.main()
