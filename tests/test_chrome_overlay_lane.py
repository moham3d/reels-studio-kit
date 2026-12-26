"""End-to-end tests for Phase 3 isolated Headless-Chrome ProRes 4444 alpha overlay lane."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import chrome_overlay_renderer


class ChromeOverlayLaneTests(unittest.TestCase):
    def test_template_routing_helper(self) -> None:
        self.assertTrue(chrome_overlay_renderer.is_chrome_template("pixi-god-rays"))
        self.assertTrue(chrome_overlay_renderer.is_chrome_template("three-artifact-spin"))
        self.assertTrue(chrome_overlay_renderer.is_chrome_template("ogl-paper-fold"))
        self.assertFalse(chrome_overlay_renderer.is_chrome_template("lens"))

    def test_resolve_local_model_security_and_hashing(self) -> None:
        self.assertEqual(
            chrome_overlay_renderer.resolve_local_model("https://example.com/a.glb"),
            (None, None),
        )
        with self.assertRaises(chrome_overlay_renderer.ChromeOverlayError) as ctx:
            chrome_overlay_renderer.resolve_local_model("../etc/passwd")
        self.assertIn("MODEL_PATH_FORBIDDEN", str(ctx.exception))

        with self.assertRaises(chrome_overlay_renderer.ChromeOverlayError) as ctx:
            chrome_overlay_renderer.resolve_local_model("/etc/passwd")
        self.assertIn("MODEL_PATH_FORBIDDEN", str(ctx.exception))

        with self.assertRaises(chrome_overlay_renderer.ChromeOverlayError) as ctx:
            chrome_overlay_renderer.resolve_local_model("does_not_exist_model")
        self.assertIn("MODEL_NOT_FOUND", str(ctx.exception))

        with tempfile.TemporaryDirectory(prefix="model_hash_test_") as tmp:
            fake_glb = os.path.join(tmp, "sample.glb")
            with open(fake_glb, "wb") as fh:
                fh.write(b"glTF-v1")
            with mock.patch.object(chrome_overlay_renderer, "MODELS_LIB_DIR", tmp):
                path1, sha1 = chrome_overlay_renderer.resolve_local_model("sample")
                self.assertEqual(path1, os.path.realpath(fake_glb))
                with open(fake_glb, "wb") as fh:
                    fh.write(b"glTF-v2")
                path2, sha2 = chrome_overlay_renderer.resolve_local_model("sample.glb")
                self.assertEqual(path2, path1)
                self.assertNotEqual(sha1, sha2)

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

    def test_render_sculta_local_glb_with_ink_outline(self) -> None:
        model_path, sha = chrome_overlay_renderer.resolve_local_model("brass_astrolabe")
        self.assertIsNotNone(model_path)
        self.assertIsNotNone(sha)
        with tempfile.TemporaryDirectory(prefix="sculta_glb_test_") as tmp:
            out_mov = os.path.join(tmp, "astrolabe.mov")
            res = chrome_overlay_renderer.render_chrome_overlay(
                "three-artifact-spin",
                {
                    "modelUrl": "brass_astrolabe",
                    "inkOutline": True,
                    "outlineColor": "#2B1810",
                    "rotations": 0.5,
                    "tiltX": 10,
                },
                out_mov,
                duration_sec=0.4,
                width=360,
                height=640,
                fps=15,
            )
            self.assertTrue(res["alpha_verified"])
            self.assertIn("yuva", res["pix_fmt"].lower())
            self.assertGreater(res["alpha_stats"]["opaque_pixels"], 0)
            self.assertGreater(res["alpha_stats"]["transparent_pixels"], 0)
            self.assertTrue(os.path.isfile(out_mov))


if __name__ == "__main__":
    unittest.main()
