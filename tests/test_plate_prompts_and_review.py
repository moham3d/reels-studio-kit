import json
import os
import tempfile
import unittest
from unittest.mock import patch

import flow_media
import plate_prompt
import reel_review


class PlatePromptAndReviewTests(unittest.TestCase):
    def test_plate_prompt_builder_and_validator(self):
        p = plate_prompt.build_plate_prompt("Antique brass microscope")
        res = plate_prompt.validate_plate_prompt(p)
        self.assertTrue(res["valid"], res)
        self.assertTrue(res["is_json"])
        self.assertTrue(res["has_no_text"])
        self.assertTrue(res["has_canvas"])
        self.assertTrue(res["has_bands"])
        self.assertEqual(p["canvas"], {"width": 1080, "height": 1920})
        self.assertEqual(p["bands"]["title"]["y_min"], 0)
        self.assertEqual(p["bands"]["title"]["y_max"], 260)
        self.assertEqual(p["bands"]["art"]["y_min"], 260)
        self.assertEqual(p["bands"]["art"]["y_max"], 1450)
        self.assertEqual(p["bands"]["caption"]["y_min"], 1450)
        self.assertEqual(p["bands"]["caption"]["y_max"], 1800)
        self.assertEqual(p["bands"]["bottom_margin"]["y_min"], 1800)
        self.assertEqual(p["bands"]["bottom_margin"]["y_max"], 1920)
        self.assertIn("centre", p["objects"][0])
        self.assertIn("bbox", p["objects"][0])

        # Prose prompt fails
        prose_res = plate_prompt.validate_plate_prompt("A microscope on a wooden desk, no text.")
        self.assertFalse(prose_res["valid"])
        self.assertFalse(prose_res["is_json"])
        self.assertFalse(prose_res["has_no_text"])

        # JSON lacking no_text fails
        no_nt = dict(p)
        no_nt.pop("no_text")
        nt_res = plate_prompt.validate_plate_prompt(no_nt)
        self.assertFalse(nt_res["valid"])
        self.assertFalse(nt_res["has_no_text"])

        # Malformed canvas dimensions must be rejected, never raise.
        bad_canvas = dict(p)
        bad_canvas["canvas"] = {"width": "1080px", "height": 1920}
        bc_res = plate_prompt.validate_plate_prompt(bad_canvas)
        self.assertFalse(bc_res["valid"])
        self.assertFalse(bc_res["has_canvas"])

        # flow_media.apply_unified_visual_style preserves JSON
        styled = flow_media.apply_unified_visual_style(json.dumps(p))
        parsed = json.loads(styled)
        self.assertEqual(parsed["canvas"], p["canvas"])
        self.assertIn("no_text", parsed)

    def _run_review_on_plan(self, plan: dict, meta_extra: dict | None = None) -> dict:
        import reels_routes
        with tempfile.TemporaryDirectory() as tmp:
            reel_dir = os.path.join(tmp, "reels", "test_reel")
            proj_root = os.path.join(tmp, "viedit_projects")
            work_dir = os.path.join(proj_root, "test_reel", "work")
            brolls_dir = os.path.join(work_dir, "brolls")
            os.makedirs(reel_dir, exist_ok=True)
            os.makedirs(brolls_dir, exist_ok=True)
            with open(os.path.join(reel_dir, "script.txt"), "w", encoding="utf-8") as f:
                f.write("هذا نص تجريبي قصير للمراجعة.")
            meta = {
                "id": "test_reel",
                "title": "Test Reel",
                "format": "reel",
                "template_id": "flow-images",
                "caption_style": "lalezar_pop",
            }
            if meta_extra:
                meta.update(meta_extra)
            with open(os.path.join(reel_dir, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f)
            with open(os.path.join(work_dir, "edit_plan.json"), "w", encoding="utf-8") as f:
                json.dump(plan, f)

            with patch.object(reels_routes, "_reel_dir", return_value=reel_dir), \
                 patch.object(reels_routes, "_load_meta", return_value=meta), \
                 patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", proj_root):
                ctx = reel_review.build_context("test_reel")
                checks = reel_review.deterministic_checks(ctx)
            reason_codes = [c["reason_code"] for c in checks if c.get("reason_code")]
            return {"checks": checks, "reason_codes": reason_codes}

    def test_review_detects_new_reason_codes(self):
        self.assertGreaterEqual(reel_review.REVIEW_VERSION, 9)
        bad_plan = {
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "title": "سطر أول\nسطر ثاني طويل جداً يتجاوز تسعمائة وأربعين بكسل بكثير عند القياس بخط لالزار",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {
                "font": "cairo",
                "preset": "word-pill",
                "animation": "pop",
                "position": "top",
                "fontSize": 62,
            },
            "captions": [
                {
                    "startSec": 0.0,
                    "endSec": 3.0,
                    "text": "هذا سطر تعليق طويل جداً جداً يتجاوز تسعمائة وأربعين بكسل بالتأكيد عند الرسم بالحجم الافتراضي " * 3,
                }
            ],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [
                {
                    "id": "s1",
                    "start_sec": 0.0,
                    "end_sec": 3.0,
                    "background": {"asset": "brolls/p1.jpg", "prompt": "Prose prompt without JSON or no-text"},
                }
            ],
            "snippets": [],
        }
        review = self._run_review_on_plan(bad_plan)
        codes = set(review.get("reason_codes") or [])
        self.assertIn("PLATE_PROMPT_LACKS_NO_TEXT", codes)
        self.assertIn("TEXT_OUT_OF_BAND", codes)
        self.assertIn("TEXT_OVERFLOW", codes)
        self.assertIn("INVALID_CAPTION_FONT", codes)

    def test_apply_prompt_prefix_is_idempotent(self):
        import reels_routes as R
        pref = R.DEFAULT_THUMB_PROMPT_PREFIX
        once, _ = R._apply_prompt_prefix("a whale skeleton in the desert", pref, "9:16")
        self.assertTrue(once.startswith(pref))
        twice, _ = R._apply_prompt_prefix(once, pref, "9:16")
        self.assertEqual(once, twice)

    def test_apply_prompt_prefix_accepts_near_identical_prefix(self):
        import reels_routes as R
        pref = R.DEFAULT_THUMB_PROMPT_PREFIX
        variant = pref.replace("vintage card", "vintage tarot card") + " a whale skeleton"
        out, _ = R._apply_prompt_prefix(variant, pref, "9:16")
        self.assertEqual(out, variant)

    def test_unified_style_skipped_when_medium_declared(self):
        import flow_media as F
        p = "Vertical card illustration drawn in rich colored ink and watercolor on parchment."
        self.assertEqual(F.apply_unified_visual_style(p), p)

    def test_unified_style_appended_for_bare_subject(self):
        import flow_media as F
        self.assertTrue(F.apply_unified_visual_style("a whale skeleton").endswith(F.UNIFIED_STYLE_SUFFIX))

    def test_flow_prompt_payload_matches_generation(self):
        import os, tempfile
        import reels_routes as R, flow_media as F
        d = tempfile.mkdtemp()
        saved = R.DEFAULT_THUMB_PROMPT_PREFIX.replace("vintage card", "vintage tarot card") + " a whale skeleton"
        with open(os.path.join(d, "thumb_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(saved)
        payload = R._flow_prompt_payload(d, {"format": "reel", "post_prompt": "A whale poster"}, R._load_prompt_settings())
        cover = payload["cover"]
        self.assertFalse(cover["prefix_applied"])
        self.assertEqual(cover["final_prompt"], F.apply_unified_visual_style(cover["flow_prompt"]))
        self.assertEqual(cover["final_prompt"], saved.strip())
        self.assertEqual(cover["final_chars"], cover["saved_chars"])

    def test_self_described_prompt_is_not_prefixed(self):
        import reels_routes as R
        pref = R.DEFAULT_THUMB_PROMPT_PREFIX
        prompt = ("Vertical 9:16 thumbnail plate, warm parchment and hand-inked engraving style, "
                  "ornate decorative frame at the border, one bold focal subject: a giant whale skeleton.")
        out, _ = R._apply_prompt_prefix(prompt, pref, "9:16")
        self.assertEqual(out, prompt)

    def test_bare_subject_still_gets_prefix(self):
        import reels_routes as R
        pref = R.DEFAULT_THUMB_PROMPT_PREFIX
        out, _ = R._apply_prompt_prefix("a whale skeleton in desert sand", pref, "9:16")
        self.assertTrue(out.startswith(pref))

    def test_cover_downloads_prompt_verbatim(self):
        """thumb_prompt.txt is sent to Flow as-is: no prefix, no style suffix, no stamping."""
        import asyncio, os, tempfile
        import flow_media as F
        calls = []
        original = F.generate_flow_image

        async def fake_gen(prompt, out_path, aspect_ratio="9:16", enforce_style=True):
            calls.append((prompt, out_path, aspect_ratio, enforce_style))
            with open(out_path, "wb") as fh:
                fh.write(b"\xff\xd8\xff\xd9")
            return out_path

        d = tempfile.mkdtemp()
        saved = "Vertical 9:16 thumbnail plate, hand-inked engraving style. Text: آخر حيتان."
        F.generate_flow_image = fake_gen
        try:
            res = asyncio.run(F.generate_reel_cover(d, saved, aspect_ratio="9:16"))
        finally:
            F.generate_flow_image = original

        self.assertEqual(len(calls), 1)
        prompt, out_path, aspect, enforce_style = calls[0]
        self.assertEqual(prompt, saved)
        self.assertFalse(enforce_style)
        self.assertEqual(os.path.basename(out_path), "cover.jpg")
        self.assertEqual(res["cover"], "cover.jpg")
        self.assertEqual(res["prompt_sent"], saved)
        self.assertFalse(os.path.isfile(os.path.join(d, "cover_bg.jpg")))

    def test_auto_plan_normalizes_bg_prompt(self):
        """A stored JSON bg_prompt must never be re-wrapped as the drawing subject."""
        import auto_plan
        original = plate_prompt.build_plate_prompt("Antique brass microscope")
        for value in (original, json.dumps(original, ensure_ascii=False)):
            p = auto_plan._as_plate_prompt(value, "fallback subject")
            self.assertTrue(plate_prompt.validate_plate_prompt(p)["valid"])
            self.assertEqual(p["objects"][0]["name"], "Antique brass microscope")

        legacy = dict(original)
        legacy.pop("no_text")
        repaired = auto_plan._as_plate_prompt(legacy, "fallback subject")
        self.assertTrue(plate_prompt.validate_plate_prompt(repaired)["valid"])
        self.assertEqual(repaired["objects"][0]["name"], "Antique brass microscope")

        prose = auto_plan._as_plate_prompt("A microscope on a wooden desk", "fallback subject")
        self.assertEqual(prose["objects"][0]["name"], "A microscope on a wooden desk")

    def test_review_allows_caption_the_renderer_shrinks(self):
        """Reviewer must mirror fitTextToWidth instead of wrapping at the requested size."""
        plan = {
            "width": 1080, "height": 1920, "fps": 30,
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop",
                             "position": "bottom", "fontSize": 62},
            "captions": [{
                "startSec": 0.0, "endSec": 3.0,
                "text": "هذا نص تعليق عربي طويل جدا جدا جدا يختبر حدود الباند السفلي ويحتوي على كلمات كثيرة جدا لقياس التقليص والالتفاف على سطرين فقط في التعليق",
            }],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [], "snippets": [],
        }
        review = self._run_review_on_plan(plan)
        codes = set(review.get("reason_codes") or [])
        self.assertNotIn("TEXT_OVERFLOW", codes)

    def test_layout_ts_bands_match_python_contract(self):
        """PLATE_BANDS in viedit/src/skia/layout.ts must equal CANONICAL_BANDS here."""
        import re
        layout_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "viedit", "src", "skia", "layout.ts",
        )
        with open(layout_path, "r", encoding="utf-8") as f:
            ts = f.read()
        band_block = ts[ts.index("export const PLATE_BANDS"):]
        band_block = band_block[:band_block.index("} as const;")]
        for py_name, ts_name in (
            ("title", "title"), ("art", "art"),
            ("caption", "caption"), ("bottom_margin", "bottomMargin"),
        ):
            m = re.search(rf"{ts_name}:\s*\{{\s*yMin:\s*(\d+),\s*yMax:\s*(\d+)\s*\}}", band_block)
            self.assertIsNotNone(m, f"{ts_name} missing from PLATE_BANDS")
            py_band = plate_prompt.CANONICAL_BANDS[py_name]
            self.assertEqual(
                (int(m.group(1)), int(m.group(2))),
                (py_band["y_min"], py_band["y_max"]),
                f"band '{py_name}' drifted between layout.ts and plate_prompt.py",
            )
        max_line = re.search(r"maxLineWidth:\s*(\d+)", band_block)
        self.assertEqual(int(max_line.group(1)), int(plate_prompt.MAX_LINE_WIDTH_PX))

    def test_review_passes_valid_json_prompt_and_bands(self):
        good_prompt = plate_prompt.build_plate_prompt("Antique brass microscope")
        good_plan = {
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "title": "سر الميكروسكوب",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {
                "font": "lalezar",
                "preset": "word-pill",
                "animation": "pop",
                "position": "bottom",
                "fontSize": 52,
            },
            "captions": [
                {"startSec": 0.0, "endSec": 3.0, "text": "أهلاً بكم في رحلة العلم"}
            ],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [
                {
                    "id": "s1",
                    "start_sec": 0.0,
                    "end_sec": 3.0,
                    "background": {"asset": "brolls/p1.jpg", "prompt": good_prompt},
                }
            ],
            "snippets": [],
        }
        review = self._run_review_on_plan(good_plan)
        codes = set(review.get("reason_codes") or [])
        self.assertIn("PLATE_PROMPTS_OK", codes)
        self.assertIn("TEXT_BANDS_OK", codes)
        self.assertIn("TEXT_WIDTH_OK", codes)
        self.assertNotIn("PLATE_PROMPT_LACKS_NO_TEXT", codes)
        self.assertNotIn("TEXT_OUT_OF_BAND", codes)
        self.assertNotIn("TEXT_OVERFLOW", codes)
        self.assertNotIn("INVALID_CAPTION_FONT", codes)


    def test_prose_prompt_with_no_text_clause_satisfies_contract(self):
        prose = (
            "Vertical 9:16 editorial plate on parchment: a chalk mushroom rock, sepia ink "
            "hatching, ornate border. No text, no letters, no words anywhere in the image."
        )
        plan = {
            "width": 1080, "height": 1920, "fps": 30,
            "title": "عنوان",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop",
                             "position": "bottom", "fontSize": 52},
            "captions": [{"startSec": 0.0, "endSec": 3.0, "text": "أهلاً بكم"}],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [{"id": "s1", "start_sec": 0.0, "end_sec": 3.0,
                        "background": {"asset": "brolls/p1.jpg", "prompt": prose}}],
            "snippets": [],
        }
        codes = set(self._run_review_on_plan(plan).get("reason_codes") or [])
        self.assertIn("PLATE_PROMPTS_OK", codes)
        self.assertNotIn("PLATE_PROMPT_LACKS_NO_TEXT", codes)

    def test_prose_prompt_without_no_text_clause_still_fails(self):
        prose = "Vertical 9:16 plate: a chalk mushroom rock, sepia ink hatching, ornate border."
        plan = {
            "width": 1080, "height": 1920, "fps": 30,
            "title": "عنوان",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop",
                             "position": "bottom", "fontSize": 52},
            "captions": [{"startSec": 0.0, "endSec": 3.0, "text": "أهلاً بكم"}],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [{"id": "s1", "start_sec": 0.0, "end_sec": 3.0,
                        "background": {"asset": "brolls/p1.jpg", "prompt": prose}}],
            "snippets": [],
        }
        codes = set(self._run_review_on_plan(plan).get("reason_codes") or [])
        self.assertIn("PLATE_PROMPT_LACKS_NO_TEXT", codes)

    def test_absent_overlay_layer_warns_but_declared_broken_overlay_fails(self):
        prose = "A chalk rock. No text, no letters."
        base = {
            "width": 1080, "height": 1920, "fps": 30,
            "title": "عنوان",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop",
                             "position": "bottom", "fontSize": 52},
            "captions": [{"startSec": 0.0, "endSec": 3.0, "text": "أهلاً بكم"}],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "snippets": [],
        }
        # no overlay declared anywhere -> warning, not a failure
        absent = dict(base, scenes=[{"id": "s1", "start_sec": 0.0, "end_sec": 3.0,
                                     "background": {"asset": "brolls/p1.jpg", "prompt": prose}}])
        r_absent = self._run_review_on_plan(absent)
        self.assertIn("OVERLAYS_ABSENT", set(r_absent.get("reason_codes") or []))
        self.assertNotIn("OVERLAY_MISSING", set(r_absent.get("reason_codes") or []))

        # overlay declared but its asset is missing -> still a hard failure
        broken = dict(base, scenes=[{"id": "s1", "start_sec": 0.0, "end_sec": 3.0,
                                     "background": {"asset": "brolls/p1.jpg", "prompt": prose},
                                     "overlay": {"asset": "brolls/nope.mov", "duration_sec": 3.0}}])
        r_broken = self._run_review_on_plan(broken)
        self.assertIn("OVERLAY_MISSING", set(r_broken.get("reason_codes") or []))


    def test_flow_json_schema_b_validates_and_box_is_centre_anchored(self):
        import flow_json_prompt as fj
        prompt = {
            "task": "image_generation",
            "aspect_ratio": "9:16",
            "coordinate_system": dict(fj.COORDINATE_SYSTEM),
            "elements": [
                {"id": "border", "box": {"x": 0.5, "y": 0.5, "width": 0.96, "height": 0.98},
                 "description": "ornate frame on all four edges"},
                {"id": "headline", "box": {"x": 0.5, "y": 0.08, "width": 0.8, "height": 0.06},
                 "text": "الصحراء البيضاء في مصر... كانت قاع بحر من ٨٠ مليون سنة!",
                 "styling": "bold Arabic, dark sepia ink"},
            ],
            "negative_prompt": ["black gradient bar"],
        }
        res = fj.validate_flow_json_prompt(prompt)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["schema"], "B")
        self.assertTrue(res["has_text"])
        self.assertTrue(res["has_no_text"])
        # x,y is the CENTRE: y=0.08 h=0.06 -> 0.05..0.11 (1920px: 96..211)
        span = fj.box_span(prompt["elements"][1]["box"])
        self.assertAlmostEqual(span[1], 0.05, places=6)
        self.assertAlmostEqual(span[3], 0.11, places=6)
        # and it is inside the title band
        self.assertLessEqual(span[3], fj.BANDS["title"]["yMax"])

    def test_flow_json_rejects_text_out_of_band(self):
        import flow_json_prompt as fj
        prompt = {
            "task": "image_generation", "aspect_ratio": "9:16",
            "coordinate_system": dict(fj.COORDINATE_SYSTEM),
            "elements": [
                {"id": "headline", "box": {"x": 0.5, "y": 0.5, "width": 0.8, "height": 0.06},
                 "text": "عنوان", "styling": "bold"},
            ],
            "negative_prompt": [],
        }
        res = fj.validate_flow_json_prompt(prompt)
        self.assertFalse(res["valid"])
        self.assertTrue(res["text_out_of_band"])

    def test_flow_json_rejects_empty_typography_and_missing_coordinate_system(self):
        import flow_json_prompt as fj
        empty_text = {
            "task": "image_generation", "aspect_ratio": "9:16",
            "coordinate_system": dict(fj.COORDINATE_SYSTEM),
            "elements": [
                {"id": "banner", "box": {"x": 0.5, "y": 0.08, "width": 0.8, "height": 0.06},
                 "text": "", "styling": "ornate scroll"},
            ],
            "negative_prompt": [],
        }
        r1 = fj.validate_flow_json_prompt(empty_text)
        self.assertTrue(r1["typography_empty"])
        self.assertFalse(r1["has_no_text"])

        no_cs = {
            "task": "image_generation", "aspect_ratio": "9:16",
            "elements": [{"id": "x", "box": {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5},
                          "description": "something"}],
        }
        r2 = fj.validate_flow_json_prompt(no_cs)
        self.assertTrue(r2["missing_coordinate_system"])
        self.assertFalse(r2["valid"])

    def test_mcp_exposes_flow_json_tools(self):
        import reels_routes as R
        names = {t.get("name") for t in R.MCP_TOOLS_SPEC}
        for name in ("get_flow_json_prompt_guide", "build_flow_json_prompt", "validate_flow_json_prompt"):
            self.assertIn(name, names)

    def test_review_accepts_declared_typography_on_a_plate(self):
        import flow_json_prompt as fj
        prompt = fj.build_flow_json_prompt(
            "B",
            title="الصحراء البيضاء في مصر",
            cta="تحب الحلقة الجاية عن مكان غريب تاني في مصر؟",
            subject="wind-eroded white chalk mushroom rock on a desert plain",
            ground="rippled sand dunes",
            sky="clean hand-sketched clouds",
        )
        plan = {
            "width": 1080, "height": 1920, "fps": 30,
            "title": "الصحراء البيضاء في مصر",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop",
                             "position": "bottom", "fontSize": 52},
            "captions": [{"startSec": 0.0, "endSec": 3.0, "text": "أهلاً بكم"}],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [{"id": "s1", "start_sec": 0.0, "end_sec": 3.0,
                        "background": {"asset": "brolls/p1.jpg", "prompt": prompt}}],
            "snippets": [],
        }
        codes = set(self._run_review_on_plan(plan).get("reason_codes") or [])
        self.assertIn("PLATE_TYPOGRAPHY_OK", codes)
        self.assertNotIn("PLATE_PROMPT_LACKS_NO_TEXT", codes)
        self.assertNotIn("FLOW_JSON_TEXT_OUT_OF_BAND", codes)


    def test_flow_json_task_types_are_validated(self):
        import flow_json_prompt as fj
        base = {
            "aspect_ratio": "9:16",
            "coordinate_system": dict(fj.COORDINATE_SYSTEM),
            "elements": [{"id": "b", "box": {"x": 0.5, "y": 0.5, "width": 0.9, "height": 0.9},
                          "description": "frame"}],
        }
        # unknown task must not silently fall through to generation
        bad = dict(base, task="image_edit_and_restorationn")
        r_bad = fj.validate_flow_json_prompt(bad)
        self.assertFalse(r_bad["valid"])
        self.assertIn("Unknown task", " ".join(r_bad["errors"]))

        # edit task without a source image is rejected on purpose
        no_src = dict(base, task="image_edit_and_restoration")
        r_src = fj.validate_flow_json_prompt(no_src)
        self.assertTrue(r_src["edit_task"])
        self.assertFalse(r_src["edit_source_declared"])
        self.assertFalse(r_src["valid"])

        # edit task WITH a source image is accepted
        with_src = dict(base, task="image_edit_and_restoration", source_image="scenes/scene_09.jpg")
        r_ok = fj.validate_flow_json_prompt(with_src)
        self.assertTrue(r_ok["edit_source_declared"])
        self.assertTrue(r_ok["valid"], r_ok["errors"])
        # ...but this server cannot execute it, and says so instead of silently
        # generating a fresh take over an approved plate.
        self.assertFalse(r_ok["executable"])
        self.assertIn("image-upload", r_ok["execution_blocker"])
        caps = fj.guide_payload()["server_capabilities"]
        self.assertFalse(caps["edit_task_executable"])

        # generation needs no source
        gen = dict(base, task="image_generation")
        self.assertTrue(fj.validate_flow_json_prompt(gen)["valid"])


    def test_review_flags_baked_headline_unless_title_suppressed(self):
        import flow_json_prompt as fj
        prompt = fj.build_flow_json_prompt("B", title="الصحراء البيضاء في مصر",
                                           subject="white chalk mushroom rock")
        base = {
            "width": 1080, "height": 1920, "fps": 30,
            "title": "الصحراء البيضاء في مصر",
            "titleStyle": {"fontSize": 64},
            "captionStyle": {"font": "lalezar", "preset": "word-pill", "animation": "pop",
                             "position": "bottom", "fontSize": 52},
            "captions": [{"startSec": 0.0, "endSec": 3.0, "text": "أهلاً بكم"}],
            "brolls": [{"asset": "brolls/p1.jpg", "startSec": 0.0, "endSec": 3.0, "mode": "fullscreen"}],
            "scenes": [{"id": "s1", "start_sec": 0.0, "end_sec": 3.0,
                        "background": {"asset": "brolls/p1.jpg", "prompt": prompt}}],
            "snippets": [],
        }
        # default titleMode=auto -> the renderer would print the title twice
        r_auto = self._run_review_on_plan(base)
        self.assertIn("TITLE_DOUBLE_PRINT", set(r_auto.get("reason_codes") or []))

        # titleMode='plate' -> suppressed, and the builder told us to do exactly this
        self.assertEqual((prompt.get("plan_hints") or {}).get("titleMode"), "plate")
        r_plate = self._run_review_on_plan(dict(base, titleMode="plate"))
        codes = set(r_plate.get("reason_codes") or [])
        self.assertIn("TITLE_SUPPRESSED_OK", codes)
        self.assertNotIn("TITLE_DOUBLE_PRINT", codes)


if __name__ == "__main__":
    unittest.main()
