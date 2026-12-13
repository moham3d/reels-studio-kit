import json
import os
import tempfile
import unittest

import reel_review
import snippet_catalog


class VisualEnrichmentTests(unittest.TestCase):
    def test_catalog_has_all_52_snippets_with_intent_metadata(self):
        all_items = snippet_catalog.all_snippets()
        ids = {s["id"] for s in all_items}
        self.assertGreaterEqual(len(ids), 52)

        expected_new = [
            "skia-spotlight-loupe",
            "skia-date-stamp",
            "skia-map-pin",
            "skia-highlighter-card",
            "skia-scale-compare",
            "skia-split-frame",
            "skia-pip-card",
            "skia-sticker-pop",
            "skia-chat-thread",
            "skia-verdict-stamp",
            "skia-alert-toast",
            "skia-pointer-callout",
        ]
        for sid in expected_new:
            self.assertIn(sid, ids, f"Missing new snippet: {sid}")
            entry = snippet_catalog.get_snippet(sid)
            self.assertIsNotNone(entry)
            self.assertTrue(entry["rtl_ready"])
            self.assertTrue(isinstance(entry["narrative_role"], list) and len(entry["narrative_role"]) >= 1)
            self.assertIn(entry["safe_zone"], {"top", "center", "lower-third", "fullscreen", "anchored"})

    def test_search_snippets_filters_by_narrative_role(self):
        loc = snippet_catalog.search_snippets(narrative_role="location")
        loc_ids = {s["id"] for s in loc["results"]}
        self.assertIn("skia-map-pin", loc_ids)

        tj = snippet_catalog.search_snippets(narrative_role="time-jump")
        tj_ids = {s["id"] for s in tj["results"]}
        self.assertIn("skia-date-stamp", tj_ids)

        hooks = snippet_catalog.search_snippets(narrative_role="hook")
        hook_ids = {s["id"] for s in hooks["results"]}
        self.assertIn("skia-alert-toast", hook_ids)
        self.assertIn("skia-chat-thread", hook_ids)

    def test_visual_beat_budget_advisory_checks(self):
        from unittest.mock import patch
        import reels_routes

        def _run(plan):
            with tempfile.TemporaryDirectory() as tmp:
                reel_dir = os.path.join(tmp, "reels", "beat_budget_test")
                proj_root = os.path.join(tmp, "viedit_projects")
                work_dir = os.path.join(proj_root, "beat_budget_test", "work")
                os.makedirs(reel_dir, exist_ok=True)
                os.makedirs(work_dir, exist_ok=True)
                meta = {
                    "id": "beat_budget_test",
                    "title": "Test",
                    "format": "reel",
                    "template_id": "flow-images",
                    "caption_style": "lalezar_pop",
                }
                with open(os.path.join(work_dir, "edit_plan.json"), "w", encoding="utf-8") as fh:
                    json.dump(plan, fh)
                with patch.object(reels_routes, "_reel_dir", return_value=reel_dir), \
                     patch.object(reels_routes, "_load_meta", return_value=meta), \
                     patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", proj_root):
                    ctx = reel_review.build_context("beat_budget_test")
                    checks = reel_review.deterministic_checks(ctx)
                return {c.get("reason_code") for c in checks if c.get("reason_code")}

        bad_codes = _run({
            "aspectPreset": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "brolls": [{"asset": "plate.png", "startSec": 0, "endSec": 12}],
            "snippets": [
                {"snippetId": "skia-date-stamp", "startSec": 0.5, "endSec": 3.0, "transparent": True, "props": {"date": "40M BC"}},
                {"snippetId": "skia-date-stamp", "startSec": 3.5, "endSec": 6.0, "transparent": True, "props": {"date": "TODAY"}},
            ],
        })
        self.assertIn("VISUAL_BEAT_BACK_TO_BACK_REPEAT", bad_codes)
        self.assertIn("VISUAL_BEAT_TIGHT_SPACING", bad_codes)

        good_codes = _run({
            "aspectPreset": "9:16",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "brolls": [{"asset": "plate.png", "startSec": 0, "endSec": 14}],
            "snippets": [
                {"snippetId": "skia-alert-toast", "startSec": 0.5, "endSec": 3.0, "transparent": True, "props": {"title": "Hook"}},
                {"snippetId": "skia-map-pin", "startSec": 5.5, "endSec": 8.5, "transparent": True, "props": {"label": "Wadi Al-Hitan"}},
                {"snippetId": "skia-verdict-stamp", "startSec": 11.0, "endSec": 13.5, "transparent": True, "props": {"verdict": "FACT"}},
            ],
        })
        self.assertIn("VISUAL_BEAT_BUDGET_OK", good_codes)
        self.assertNotIn("VISUAL_BEAT_BACK_TO_BACK_REPEAT", good_codes)
        self.assertNotIn("VISUAL_BEAT_TIGHT_SPACING", good_codes)


if __name__ == "__main__":
    unittest.main()
