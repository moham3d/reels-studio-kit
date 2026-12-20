import asyncio
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import wave
from unittest import mock

from PIL import Image

import chrome_overlay_renderer
import motion_lane_renderer
import overlay_renderer
import reel_review
import reels_routes


def _make_wav(path: str, duration_sec: float = 4.0, lead_in_silence_sec: float = 0.05, sr: int = 16000) -> None:
    """Create a mono 16-bit PCM WAV with optional leading silence followed by a 440Hz tone."""
    import math
    n_total = int(sr * duration_sec)
    n_sil = int(sr * lead_in_silence_sec)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_total):
            if i < n_sil:
                sample = 0
            else:
                sample = int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sr))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))


def _make_cover_jpg(path: str, w: int = 540, h: int = 960) -> None:
    img = Image.new("RGB", (w, h), (20, 40, 80))
    img.save(path, format="JPEG")


def _make_synthetic_mp4(path: str, w: int = 180, h: int = 320, dur: float = 2.0, fps: int = 15, color: str = "0x102030", textured: bool = False) -> None:
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    lavfi = f"testsrc2=size={w}x{h}:duration={dur}:rate={fps}" if textured else f"color=c={color}:s={w}x{h}:d={dur}:r={fps}"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", lavfi,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", path,
        ],
        check=True, capture_output=True, stdin=subprocess.DEVNULL,
    )


def _make_synthetic_vp9_alpha_webm(path: str, w: int = 180, h: int = 320, dur: float = 1.5, fps: int = 15) -> None:
    """Create a real VP9 yuva420p transparent WebM with a solid red square in the center."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    tmp_png = path + ".frame.png"
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for y in range(h // 3, 2 * h // 3):
        for x in range(w // 3, 2 * w // 3):
            img.putpixel((x, y), (240, 30, 30, 220))
    img.save(tmp_png, format="PNG")
    try:
        subprocess.run(
            [
                ffmpeg, "-y", "-v", "error",
                "-loop", "1", "-framerate", str(fps), "-t", str(dur), "-i", tmp_png,
                "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
                "-b:v", "0", "-crf", "28", "-cpu-used", "4", path,
            ],
            check=True, capture_output=True, stdin=subprocess.DEVNULL,
        )
    finally:
        if os.path.exists(tmp_png):
            os.remove(tmp_png)


class MotionLaneReportFixesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reels_dir = os.path.join(self.tmp.name, "reels")
        self.viedit_dir = os.path.join(self.tmp.name, "viedit_projects")
        os.makedirs(self.reels_dir, exist_ok=True)
        os.makedirs(self.viedit_dir, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _create_motion_reel(
        self,
        slug: str,
        *,
        status: str = "rendered",
        with_motion_plan: bool = True,
        with_asr: bool = True,
        with_cover: bool = True,
        cover_mode: str = "keep",
        lead_in_sec: float = 0.06,
        captions_mode: str = "",
    ) -> str:
        rdir = os.path.join(self.reels_dir, slug)
        pdir = os.path.join(self.viedit_dir, slug)
        os.makedirs(rdir, exist_ok=True)
        os.makedirs(os.path.join(pdir, "work"), exist_ok=True)

        meta = {
            "reel_id": slug,
            "title": "Test Motion Reel",
            "description": "Test description",
            "hashtags": "#test",
            "category": "history",
            "format": "reel",
            "status": status,
            "render_lane": "motion",
            "motion_style": "evidence-board",
            "cover_mode": cover_mode,
            "publish_platforms": "youtube",
            **({"youtube_url": "https://youtube.com/watch?v=test123"} if status == "published" else {}),
            "render_job": {"status": "done", "job_id": "abc123", "message": "Rendered motion_lane (evidence-board)"},
        }
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write("هذه تجربة نص عربي قصير")
        _make_wav(os.path.join(rdir, "vo.wav"), duration_sec=4.0, lead_in_silence_sec=lead_in_sec)
        _make_synthetic_mp4(os.path.join(rdir, "final.mp4"), w=1080, h=1920, dur=4.0, fps=30, textured=True)
        if with_cover:
            _make_cover_jpg(os.path.join(rdir, "cover.jpg"), w=540, h=960)
        if with_motion_plan:
            mp = {
                "style": "evidence-board",
                "lang": "ar",
                "dir": "rtl",
                "fps": 30,
                "beats": [
                    {"id": "b1", "start_sec": 0.0, "end_sec": 2.0, "template": "polaroid", "text": "الافتتاحية"},
                    {"id": "b2", "start_sec": 2.0, "end_sec": 4.0, "template": "report", "text": "النتيجة"},
                ],
            }
            if captions_mode:
                mp["captions"] = captions_mode
            with open(os.path.join(rdir, "motion_plan.json"), "w", encoding="utf-8") as f:
                json.dump(mp, f, ensure_ascii=False)
        if with_asr:
            asr = {
                "segments": [
                    {"start": 0.06, "end": 1.4, "text": "هذه تجربة", "words": [{"word": "هذه", "start": 0.06, "end": 0.7}, {"word": "تجربة", "start": 0.75, "end": 1.4}]},
                    {"start": 1.45, "end": 2.8, "text": "نص عربي قصير", "words": [{"word": "نص", "start": 1.45, "end": 1.9}, {"word": "عربي", "start": 1.95, "end": 2.35}, {"word": "قصير", "start": 2.4, "end": 2.8}]},
                ]
            }
            with open(os.path.join(pdir, "work", "asr.json"), "w", encoding="utf-8") as f:
                json.dump(asr, f, ensure_ascii=False)
        return rdir

    def test_p0_motion_lane_review_passes_without_edit_plan(self):
        slug = "ut-motion-ok"
        self._create_motion_reel(slug, status="rendered", lead_in_sec=0.15)
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
             mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir):
            rev = reel_review.deterministic_review(slug, persist=False)

        codes = {c["id"]: (c["status"], c.get("reason_code")) for c in rev["checks"]}
        self.assertEqual(codes["motion_plan"], ("pass", "MOTION_PLAN_OK"))
        self.assertNotIn("edit_plan", codes)
        self.assertEqual(codes["cover_prompt"], ("pass", "COVER_MODE_KEEP_OK"))
        self.assertEqual(codes["audio_sync"], ("pass", "MOTION_AUDIO_SYNC_OK"))
        self.assertEqual(codes["captions"], ("pass", "MOTION_ASR_CAPTIONS_OK"))
        self.assertNotIn("audio_lead_in", codes)  # 0.15s >= 0.03s clipping threshold
        self.assertEqual(rev["verdict"], "ok")
        self.assertGreaterEqual(rev["score"], 95)

    def test_p0_motion_lane_missing_and_wrong_lane_plan(self):
        slug = "ut-motion-wrong-lane"
        self._create_motion_reel(slug, status="draft", with_motion_plan=False, with_asr=False)
        # Put a plate edit_plan.json on a motion-lane reel
        with open(os.path.join(self.viedit_dir, slug, "work", "edit_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"brolls": []}, f)
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
             mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir):
            rev = reel_review.deterministic_review(slug, persist=False)

        codes = {c["id"]: (c["status"], c.get("reason_code")) for c in rev["checks"]}
        self.assertEqual(codes["motion_plan"], ("warn", "WRONG_LANE_PLAN"))
        self.assertEqual(codes["captions"], ("warn", "MOTION_CAPTIONS_MISSING"))

    def test_p0_publish_cleanup_then_review_has_zero_false_failures(self):
        slug = "ut-motion-published"
        self._create_motion_reel(slug, status="published", lead_in_sec=0.06)
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
             mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir):
            cleanup_res = reels_routes._cleanup_published_reel_disk_sync(slug)
            rev = reel_review.deterministic_review(slug, persist=False)

        self.assertTrue(cleanup_res["removed_viedit_dir"])
        self.assertIn("cover.jpg", cleanup_res["kept_files"])
        self.assertIn("motion_plan.json", cleanup_res["kept_files"])
        self.assertIn("cleanup.json", cleanup_res["kept_files"])
        self.assertEqual(rev["verdict"], "ok")
        self.assertEqual(rev["errors"], [])

    def test_p1_audio_lead_in_reports_measured_value_below_threshold(self):
        slug = "ut-motion-clip-leadin"
        self._create_motion_reel(slug, status="rendered", lead_in_sec=0.0, captions_mode="panel-text", with_asr=False)
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
             mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir):
            rev = reel_review.deterministic_review(slug, persist=False)

        lead_chk = next(c for c in rev["checks"] if c["id"] == "audio_lead_in")
        self.assertEqual(lead_chk["status"], "warn")
        self.assertEqual(lead_chk["reason_code"], "AUDIO_LEAD_IN")
        self.assertIn("lead_in_sec", lead_chk["evidence"])
        self.assertLess(lead_chk["evidence"]["lead_in_sec"], 0.03)
        cap_chk = next(c for c in rev["checks"] if c["id"] == "captions")
        self.assertEqual(cap_chk["reason_code"], "MOTION_CAPTIONS_PANEL_TEXT")

    def test_p1_motion_overlay_validation_named_errors(self):
        rdir = os.path.join(self.reels_dir, "ut-ov-val")
        os.makedirs(os.path.join(rdir, "overlays"), exist_ok=True)
        ov_path = os.path.join(rdir, "overlays", "red.webm")
        _make_synthetic_vp9_alpha_webm(ov_path, w=180, h=320, dur=1.5, fps=15)

        base_plan = {
            "style": "evidence-board",
            "beats": [{"id": "b1", "start_sec": 0.0, "end_sec": 4.0, "template": "polaroid", "text": "Test"}],
        }

        # Missing asset
        with self.assertRaisesRegex(ValueError, "OVERLAY_ASSET_MISSING"):
            motion_lane_renderer.validate_and_normalize_plan(
                {**base_plan, "overlays": [{"asset": "overlays/nope.webm", "start_sec": 0.0, "end_sec": 1.0}]},
                reel_dir=rdir,
            )

        # Window out of range
        with self.assertRaisesRegex(ValueError, "OVERLAY_WINDOW_OUT_OF_RANGE"):
            motion_lane_renderer.validate_and_normalize_plan(
                {**base_plan, "overlays": [{"asset": "overlays/red.webm", "start_sec": 3.0, "end_sec": 6.0}]},
                reel_dir=rdir,
            )

        # Duration mismatch (window 3.0s > overlay 1.5s)
        with self.assertRaisesRegex(ValueError, "OVERLAY_DURATION_MISMATCH"):
            motion_lane_renderer.validate_and_normalize_plan(
                {**base_plan, "overlays": [{"asset": "overlays/red.webm", "start_sec": 0.5, "end_sec": 3.5}]},
                reel_dir=rdir,
            )

        # Unknown blend
        with self.assertRaisesRegex(ValueError, "UNKNOWN_OVERLAY_BLEND"):
            motion_lane_renderer.validate_and_normalize_plan(
                {**base_plan, "overlays": [{"asset": "overlays/red.webm", "start_sec": 0.0, "end_sec": 1.0, "blend": "multiply"}]},
                reel_dir=rdir,
            )

        # Valid overlay
        norm = motion_lane_renderer.validate_and_normalize_plan(
            {**base_plan, "overlays": [{"asset": "overlays/red.webm", "start_sec": 0.5, "end_sec": 1.8, "blend": "screen", "opacity": 0.85, "fade_in_sec": 0.2, "fade_out_sec": 0.2}]},
            reel_dir=rdir,
        )
        self.assertEqual(len(norm["overlays"]), 1)
        self.assertEqual(norm["overlays"][0]["blend"], "screen")

    def test_p1_motion_overlay_ffmpeg_composite_and_still_preview(self):
        rdir = os.path.join(self.reels_dir, "ut-ov-comp")
        os.makedirs(os.path.join(rdir, "overlays"), exist_ok=True)
        ov_path = os.path.join(rdir, "overlays", "red.webm")
        _make_synthetic_vp9_alpha_webm(ov_path, w=180, h=320, dur=1.5, fps=15)

        base_mp4 = os.path.join(rdir, "base.mp4")
        _make_synthetic_mp4(base_mp4, w=180, h=320, dur=2.0, fps=15, color="0x102030")

        for blend in ("normal", "screen"):
            out_mp4 = os.path.join(rdir, f"out_{blend}.mp4")
            overlays = [{
                "asset": "overlays/red.webm",
                "start_sec": 0.2,
                "end_sec": 1.5,
                "blend": blend,
                "opacity": 0.9,
                "fade_in_sec": 0.1,
                "fade_out_sec": 0.1,
                "scale": 1.0,
                "offset_x": 0,
                "offset_y": 0,
            }]
            motion_lane_renderer.composite_motion_overlays(
                base_mp4, overlays, out_mp4,
                audio_path=None, vw=180, vh=320, fps=15, reel_dir=rdir, use_nvenc=False,
            )
            self.assertTrue(os.path.isfile(out_mp4))
            self.assertGreater(os.path.getsize(out_mp4), 1000)

            # Extract center pixel at t=0.8s and verify red overlay was composited onto dark blue base
            ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
            frame_png = os.path.join(rdir, f"check_{blend}.png")
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-ss", "0.8", "-i", out_mp4, "-frames:v", "1", frame_png],
                check=True, capture_output=True, stdin=subprocess.DEVNULL,
            )
            im = Image.open(frame_png).convert("RGB")
            r, g, b = im.getpixel((90, 160))
            self.assertGreater(r, 150, f"Expected red overlay pixel for blend={blend}, got {(r, g, b)}")
            # Corner pixel should remain dark blue (transparent overlay region)
            cr, cg, cb = im.getpixel((5, 5))
            self.assertLess(cr, 50, f"Expected transparent corner for blend={blend}, got {(cr, cg, cb)}")

        # Also test preview still compositing
        still_png = os.path.join(rdir, "still.png")
        Image.new("RGB", (180, 320), (16, 32, 48)).save(still_png, format="PNG")
        motion_lane_renderer._composite_overlays_on_still(
            still_png,
            [{"asset": "overlays/red.webm", "start_sec": 0.2, "end_sec": 1.5, "blend": "normal", "opacity": 0.9, "fade_in_sec": 0.0, "fade_out_sec": 0.0, "scale": 1.0, "offset_x": 0, "offset_y": 0}],
            0.8, 180, 320, 1.0, rdir,
        )
        im_still = Image.open(still_png).convert("RGB")
        sr, sg, sb = im_still.getpixel((90, 160))
        self.assertGreater(sr, 150)

    def test_p1_chrome_overlay_format_validation(self):
        with self.assertRaisesRegex(ValueError, "INVALID_OUTPUT_FORMAT"):
            chrome_overlay_renderer.render_chrome_overlay(
                "pixi-water-caustics", {}, "/tmp/bad.mp4", output_format="mp4"
            )

    def test_p2_gold_seal_budget_envelope_and_wait_timeout_semantics(self):
        # 3.6s @ size 0.55 fails fast with named error
        with self.assertRaisesRegex(overlay_renderer.OverlayRenderBudgetError, "OVERLAY_BUDGET_ENVELOPE_EXCEEDED"):
            overlay_renderer.check_render_budget_envelope("gold-seal", {"size": 0.55}, 3.6, fps=30)

        # 3.0s @ size 0.50 passes
        overlay_renderer.check_render_budget_envelope("gold-seal", {"size": 0.50}, 3.0, fps=30)

        # wait=True on a slow render returns job_id + running status instead of timing out with unknown state
        slug = "ut-wait-sem"
        rdir = os.path.join(self.reels_dir, slug)
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": slug, "status": "draft", "title": "Wait Test"}, f)

        async def _slow_render(*args, **kwargs):
            await asyncio.sleep(0.5)
            return {
                "asset": "overlays/ov1.webm", "pix_fmt": "yuva420p", "alpha_verified": True,
                "template": "glow-text", "mode": "template", "comp": "Overlay",
                "duration_sec": 2.0, "alpha_stats": {}, "size_bytes": 100,
            }

        async def _run():
            with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
                 mock.patch.object(reels_routes, "_render_overlay_impl", side_effect=_slow_render), \
                 mock.patch.dict(os.environ, {"REELS_OVERLAY_WAIT_SEC": "0.05"}):
                return await reels_routes._enqueue_overlay_render(
                    slug=slug,
                    scene_id="ov1",
                    duration_sec=2.0,
                    template="glow-text",
                    values={"text": "مرحبا"},
                    output_format="webm",
                    wait=True,
                )

        res = asyncio.run(_run())
        self.assertTrue(res.get("timed_out_waiting"))
        self.assertIn(res.get("status"), ("queued", "running"))
        self.assertTrue(res.get("job_id"))
        self.assertEqual(res.get("asset"), "overlays/ov1.webm")


if __name__ == "__main__":
    unittest.main()
