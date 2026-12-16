"""Regression tests for tester verification report follow-ups (2026-12-16)."""

import array
import asyncio
import json
import math
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import artcraft_renderer
import bgm_catalog
import motion_lane_renderer
import reels_capabilities
import reels_routes
import snippet_catalog


class _FakeRequest:
    def __init__(self, body=None):
        self._body = body
        self.headers = {}
        self.query_params = {}
        self.client = mock.Mock(host="127.0.0.1")

    async def json(self):
        return self._body

    async def body(self):
        return json.dumps(self._body or {}).encode("utf-8")


class TesterReportFollowupsTests(unittest.TestCase):
    def test_http_save_motion_plan_on_locked_reel_returns_423(self):
        with tempfile.TemporaryDirectory() as tmp:
            reels_dir = os.path.join(tmp, "reels")
            viedit_dir = os.path.join(tmp, "viedit_projects")
            slug = "locked-motion-reel"
            rdir = os.path.join(reels_dir, slug)
            pdir = os.path.join(viedit_dir, slug)
            os.makedirs(rdir, exist_ok=True)
            os.makedirs(pdir, exist_ok=True)
            with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
                json.dump({"reel_id": slug, "status": "rendered", "title": "Locked"}, f)
            with open(os.path.join(pdir, "final.mp4"), "wb") as f:
                f.write(b"fake")

            plan = {
                "style": "evidence-board",
                "lang": "en",
                "beats": [
                    {"start_sec": 0.0, "end_sec": 2.0, "template": "polaroid", "text": "Locked test"},
                ],
            }
            with mock.patch.object(reels_routes, "REELS_BASE", reels_dir), \
                 mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", viedit_dir):
                resp = asyncio.run(
                    reels_routes.api_save_motion_plan(slug, _FakeRequest({"plan": plan}))
                )
            self.assertEqual(resp.status_code, 423)
            body = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(body.get("code"), "REEL_LOCKED")

    def test_t_hit_sweep_sting_robust_across_windows(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not available")
        sweep_name = "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"
        fpath = os.path.join(bgm_catalog.BGM_DIR, sweep_name)
        if not os.path.isfile(fpath):
            self.skipTest(f"missing {fpath}")

        cat = bgm_catalog.public_catalog()
        by_name = {t["filename"]: t for t in cat["tracks"]}
        cat_t_hit = float(by_name[sweep_name]["t_hit"])

        sr = 22050
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", fpath, "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
            capture_output=True, timeout=30, check=True,
        )
        samples = array.array("h")
        usable = len(proc.stdout) - (len(proc.stdout) % 2)
        samples.frombytes(proc.stdout[:usable])
        hop = int(sr * 0.01)
        for win_sec in (0.01, 0.02, 0.05):
            win = max(1, int(sr * win_sec))
            best_t = 0.0
            best_rms = -1.0
            for i in range(0, len(samples) - win + 1, hop):
                seg = samples[i:i + win]
                rms = math.sqrt(sum(s * s for s in seg) / win)
                if rms > best_rms:
                    best_rms = rms
                    best_t = (i / sr) + (win / (2.0 * sr))
            self.assertLessEqual(
                abs(best_t - cat_t_hit),
                0.05,
                f"win={win_sec}s gave {best_t:.3f}s vs catalog {cat_t_hit:.2f}s",
            )

    def test_capabilities_and_guides_document_followup_fields(self):
        cap_json = json.dumps(reels_capabilities.SERVER_CAPABILITIES)
        self.assertIn("auto_sfx", cap_json)
        self.assertIn("duckDuringSpeech", cap_json)

        styles = motion_lane_renderer.list_motion_styles()
        self.assertFalse(styles["schema"]["auto_sfx"])
        self.assertIn("auto_sfx_note", styles["schema"])

        guide = snippet_catalog.DRAWING_GUIDANCE
        self.assertIn("palette_polarity", guide)
        self.assertIn("DARK", guide["palette_polarity"])
        self.assertIn("LIGHT", guide["palette_polarity"])

        art_guide = artcraft_renderer.guide_payload()
        self.assertIn("coordinate_mapping", art_guide)
        cm = json.dumps(art_guide["coordinate_mapping"])
        self.assertIn("1080", cm)
        self.assertIn("512", cm)

    def test_v45_changelog_sanity(self):
        cap = reels_capabilities.SERVER_CAPABILITIES
        self.assertEqual(cap["version"], "4.5")
        self.assertEqual(cap["changes"][0]["version"], "4.5")
        items_text = " ".join(cap["changes"][0]["items"]).lower()
        self.assertIn("auto_sfx", items_text)
        self.assertIn("qa_sheet", items_text)
        self.assertIn("423", items_text)


if __name__ == "__main__":
    unittest.main()
