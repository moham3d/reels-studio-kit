"""Acceptance tests for Creative Freedom Recommendations (2026-12-20): P0.1-3, P1.4-8, P2.9-13."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile

import caption_asr
import gpu_preprocess
import motion_lane_renderer as ml
import publish_all
import reel_review
import reels_capabilities
import reels_mcp
import reels_routes
import tester_reviews


def test_p0_1_fps_validation_and_schema():
    # Default fps is 30
    norm30 = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "beats": [{"text": "Hello", "start_sec": 0.0, "end_sec": 2.0}],
    })
    assert norm30["fps"] == 30

    # 60 fps accepted
    norm60 = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "fps": 60,
        "beats": [{"text": "Hello", "start_sec": 0.0, "end_sec": 2.0}],
    })
    assert norm60["fps"] == 60

    # Invalid fps values rejected with MOTION_FPS_UNSUPPORTED
    for bad_fps in (24, 120, "60", 29.97, True, False):
        try:
            ml.validate_and_normalize_plan({
                "style": "editorial-cutout",
                "fps": bad_fps,
                "beats": [{"text": "Hello", "start_sec": 0.0, "end_sec": 2.0}],
            })
            raise AssertionError(f"Expected MOTION_FPS_UNSUPPORTED for fps={bad_fps!r}")
        except ValueError as exc:
            assert "MOTION_FPS_UNSUPPORTED" in str(exc), f"Unexpected error for {bad_fps!r}: {exc}"

    # Exposed in capabilities & motion schema
    assert reels_capabilities.SERVER_CAPABILITIES["motion"]["fps_options"] == [30, 60]
    styles = ml.list_motion_styles()
    assert styles["fps_options"] == [30, 60]
    assert "fps" in styles["schema"]


def test_p0_2_asr_word_timings_and_caption_mode():
    asr_payload = {
        "duration_sec": 4.0,
        "segments": [
            {"index": 0, "start": 0.0, "end": 2.0, "text": "أهلاً بكم في مصر"},
            {"index": 1, "start": 2.1, "end": 3.8, "text": "تاريخ قديم جداً"},
        ],
    }
    words = caption_asr._extract_words_from_asr_dict(asr_payload, max_time=4.0)
    assert len(words) == 7
    # Monotonic non-overlapping
    for i in range(len(words)):
        assert {"text", "start", "end", "confidence"}.issubset(words[i].keys())
        assert words[i]["end"] >= words[i]["start"]
        if i > 0:
            assert words[i]["start"] >= words[i - 1]["end"]

    # Motion beat caption_mode validation
    norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "caption_mode": "word",
        "beats": [{"text": "أهلاً بكم", "start_sec": 0.0, "end_sec": 2.0}],
    })
    assert norm["caption_mode"] == "word"
    assert norm["beats"][0]["caption_mode"] == "word"

    norm_phrase = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "beats": [{"text": "أهلاً بكم", "start_sec": 0.0, "end_sec": 2.0}],
    })
    assert norm_phrase["caption_mode"] == "phrase"


def test_p0_3_auto_align_preservation_and_warnings():
    plan = {
        "style": "editorial-cutout",
        "lang": "ar",
        "auto_align": False,
        "beats": [
            {"id": "b1", "text": "بداية", "start_sec": 0.0, "end_sec": 3.0},
            {"id": "b2", "text": "نهاية", "start_sec": 3.0, "end_sec": 6.0},
        ],
    }
    norm = ml.validate_and_normalize_plan(plan)
    assert norm["auto_align"] is False
    assert norm["beats"][1]["start_sec"] == 3.0

    # Forced mismatch with align on emits MOTION_ALIGN_BEAT_MOVED
    asr_words = [
        {"word": "بداية", "norm": "بدايه", "start": 0.1, "end": 0.8},
        {"word": "نهاية", "norm": "نهايه", "start": 5.5, "end": 6.2},
    ]
    aligned = ml.align_plan_to_asr({**plan, "auto_align": True}, asr_words)
    warnings = (aligned.get("meta") or {}).get("align_warnings") or []
    assert any(w.get("code") == "MOTION_ALIGN_BEAT_MOVED" and w.get("beat_index") == 1 for w in warnings), warnings


def test_p1_4_brolls_mount_and_traversal_guard():
    norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "beats": [{"text": "Test", "start_sec": 0.0, "end_sec": 2.0, "props": {"image": "brolls/plate.jpg"}}],
    })
    assert norm["beats"][0]["props"]["image"] == "/reel-assets/work/brolls/plate.jpg"
    assert norm["beats"][0]["props"]["image_url"] == "/reel-assets/work/brolls/plate.jpg"

    # Data URI backward compatibility
    data_norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "beats": [{"text": "Test", "start_sec": 0.0, "end_sec": 2.0, "props": {"image": "data:image/png;base64,AAAA"}}],
    })
    assert data_norm["beats"][0]["props"]["image"].startswith("data:image/png;base64,")

    # Traversal and absolute paths rejected
    for bad_path in ("../other/plate.jpg", "brolls/../../secret.txt", "/etc/passwd", "file:///tmp/x.png"):
        try:
            ml.validate_and_normalize_plan({
                "style": "editorial-cutout",
                "beats": [{"text": "Test", "start_sec": 0.0, "end_sec": 2.0, "props": {"image": bad_path}}],
            })
            raise AssertionError(f"Expected MOTION_ASSET_PATH_FORBIDDEN for {bad_path!r}")
        except ValueError as exc:
            assert "MOTION_ASSET_PATH_FORBIDDEN" in str(exc), f"Unexpected error: {exc}"


def test_p1_5_6_7_8_draw_parallax_blur_overlay_transform():
    # P1.5 draw-on beat validation
    draw_norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "beats": [{
            "kind": "draw",
            "start_sec": 0.0,
            "end_sec": 2.5,
            "props": {
                "svg": "M10 10 L100 100 L200 50",
                "draw_duration": 1.5,
                "easing": "easeOutCubic",
                "fill_color": "#c9a24b",
                "fill_opacity": 0.25,
                "label": "القاهرة",
            },
        }],
    })
    assert draw_norm["beats"][0]["kind"] == "draw"
    assert draw_norm["beats"][0]["props"]["draw_duration"] == 1.5

    # Invalid/oversized SVG rejected with MOTION_SVG_INVALID
    try:
        ml.validate_and_normalize_plan({
            "style": "editorial-cutout",
            "beats": [{"kind": "draw", "start_sec": 0.0, "end_sec": 2.0, "props": {"svg": "not valid svg!!!"}}],
        })
        raise AssertionError("Expected MOTION_SVG_INVALID")
    except ValueError as exc:
        assert "MOTION_SVG_INVALID" in str(exc)

    # P1.6 parallax + P1.7 blur
    fx_norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "beats": [{
            "text": "Blur test",
            "start_sec": 0.0,
            "end_sec": 2.5,
            "parallax": {"direction": "right", "strength": 1.2, "focus": [0.3, 0.7], "zoom": 1.15},
            "blur": {"radius": 8, "region": "full", "animate_in": 0.6},
        }],
    })
    assert fx_norm["beats"][0]["parallax"]["direction"] == "right"
    assert fx_norm["beats"][0]["parallax"]["focus"] == [0.3, 0.7]
    assert fx_norm["beats"][0]["blur"]["radius"] == 8.0
    assert fx_norm["beats"][0]["blur"]["animate_in"] == 0.6

    # P1.8 overlay transform anchor top-right at scale 0.5
    ov_norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "width": 1080,
        "height": 1920,
        "beats": [{"text": "Overlay", "start_sec": 0.0, "end_sec": 3.0}],
        "overlays": [{
            "asset": "compass.webm",
            "start_sec": 0.0,
            "end_sec": 2.0,
            "transform": {"scale": 0.5, "anchor": [1.0, 0.0], "opacity": 0.85, "fade_in": 0.2, "fade_out": 0.2},
        }],
    })
    ov = ov_norm["overlays"][0]
    assert ov["scale"] == 0.5
    assert ov["offset_x"] == 540
    assert ov["offset_y"] == 0
    assert ov["opacity"] == 0.85

    # Over-budget gold-seal overlay fails fast with OVERLAY_BUDGET_ENVELOPE_EXCEEDED
    try:
        ml.validate_and_normalize_plan({
            "style": "editorial-cutout",
            "beats": [{"text": "Seal", "start_sec": 0.0, "end_sec": 5.0}],
            "overlays": [{
                "asset": "gold-seal.webm",
                "start_sec": 0.0,
                "end_sec": 4.0,
                "transform": {"scale": 0.6},
            }],
        })
        raise AssertionError("Expected OVERLAY_BUDGET_ENVELOPE_EXCEEDED")
    except ValueError as exc:
        assert "OVERLAY_BUDGET_ENVELOPE_EXCEEDED" in str(exc)

    # P1.6 depth cache path deterministic by content
    with tempfile.TemporaryDirectory() as td:
        p1 = os.path.join(td, "a.png")
        p2 = os.path.join(td, "b.png")
        with open(p1, "wb") as f:
            f.write(b"identical-image-bytes")
        with open(p2, "wb") as f:
            f.write(b"identical-image-bytes")
        assert gpu_preprocess._depth_cache_path(p1, "small", cache_dir=td) == gpu_preprocess._depth_cache_path(p2, "small", cache_dir=td)


def test_p2_9_tail_config_and_review_warning():
    norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "tail": {"seconds": 1.5, "fade": 2.2},
        "beats": [{"text": "Tail", "start_sec": 0.0, "end_sec": 2.0}],
    })
    assert norm["tail"] == {"seconds": 1.5, "fade": 2.2}

    with tempfile.TemporaryDirectory() as td:
        rdir = os.path.join(td, "reel_a")
        os.makedirs(rdir)
        # Short tail (0.08s)
        with open(os.path.join(rdir, "asr.json"), "w", encoding="utf-8") as f:
            json.dump({"words": [{"text": "نهاية", "start": 9.0, "end": 9.92}]}, f)
        ctx_short = {
            "dir": rdir,
            "work_dir": rdir,
            "project_dir": "",
            "duration": 10.0,
            "script": "تجربة",
            "cover_prompt": "",
            "meta": {"title": "Test", "description": "D", "hashtags": "#a"},
            "plan": {"duration_sec": 10.0},
            "assets": {},
            "has_vo": False,
            "has_final": False,
            "has_cover": False,
            "brolls": [],
            "broll_files": [],
            "vo_path": "",
            "vo_duration": 0.0,
            "template": "",
            "is_motion_lane": True,
            "motion_plan": None,
            "cleanup_manifest": None,
            "copy_analysis": None,
            "copy_rewrite": None,
            "render_lane": "motion",
            "vo_probe": None,
            "cover_probe": None,
            "final_probe": None,
            "post_probe": None,
            "aspect_ratio": "9:16",
            "slug": "reel_a",
            "reel_id": "reel_a",
            "format": "reel",
        }
        checks_short = reel_review.deterministic_checks(ctx_short)
        tail_short = [c for c in checks_short if c["id"] == "audio_tail"]
        assert tail_short and tail_short[0]["status"] == "warn"
        assert tail_short[0]["reason_code"] == "AUDIO_TAIL_TOO_SHORT"

        # Healthy tail (1.6s)
        ctx_ok = {**ctx_short, "duration": 11.52, "plan": {"duration_sec": 11.52}}
        checks_ok = reel_review.deterministic_checks(ctx_ok)
        tail_ok = [c for c in checks_ok if c["id"] == "audio_tail"]
        assert tail_ok and tail_ok[0]["status"] == "pass"


def test_p2_10_publish_receipt_honesty():
    with tempfile.TemporaryDirectory() as td:
        r1 = os.path.join(td, "reel_one")
        r2 = os.path.join(td, "reel_two")
        os.makedirs(r1)
        os.makedirs(r2)
        with open(os.path.join(r1, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"tiktok_url": "https://www.tiktok.com/@taaraf/video/123456789"}, f)
        dup = publish_all.verify_publish_receipt(
            "reel_two",
            "tiktok",
            {"url": "https://www.tiktok.com/@taaraf/video/123456789", "id": "123456789"},
            reels_dir=td,
            job_id="job_abc",
        )
        assert dup["verified"] is False
        assert dup["error_code"] == "PUBLISH_UNVERIFIED"
        assert dup["duplicate_of"] == "reel_one"

        fresh = publish_all.verify_publish_receipt(
            "reel_two",
            "tiktok",
            {"url": "https://www.tiktok.com/@taaraf/video/987654321", "id": "987654321"},
            reels_dir=td,
        )
        assert fresh["verified"] is True


def test_p2_11_capabilities_and_p2_12_deleted_template():
    caps = reels_capabilities.SERVER_CAPABILITIES
    assert caps["version"] == reels_capabilities.STUDIO_VERSION
    for field in ("fps", "caption_mode", "auto_align", "beats[].parallax", "beats[].blur", "overlays[].transform"):
        assert field in caps["motion"]["schema_fields"], field

    # Deleted / missing custom template fails with MOTION_TEMPLATE_NOT_FOUND
    try:
        ml.validate_and_normalize_plan({
            "style": "custom",
            "beats": [{"template": "nonexistent-deleted-tpl", "text": "Hi"}],
        })
        raise AssertionError("Expected MOTION_TEMPLATE_NOT_FOUND")
    except ValueError as exc:
        assert "MOTION_TEMPLATE_NOT_FOUND" in str(exc)


def test_p2_13_tester_reviews_lifecycle():
    with tempfile.TemporaryDirectory() as td:
        rdir = os.path.join(td, "demo_reel")
        os.makedirs(rdir)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"render_job": {"job_id": "rj_1"}}, f)
        with open(os.path.join(rdir, "motion_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"style": "editorial-cutout", "beats": [{"text": "v1"}]}, f)

        # Save first review
        r1 = tester_reviews.save_tester_review("demo_reel", {
            "tester": "muse",
            "verdict": "needs_changes",
            "score": 82,
            "notes": "Short tail on ending",
            "recommendations": [{"severity": "high", "time_range": "18-19s", "recommendation": "Extend tail to 1.5s"}],
        }, reels_dir=td, viedit_dir=td)
        assert r1["version_unknown"] is False

        # Save second review against a different plan hash (v2)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"render_job": {"job_id": "rj_2"}}, f)
        with open(os.path.join(rdir, "motion_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"style": "editorial-cutout", "beats": [{"text": "v2"}]}, f)

        r2 = tester_reviews.save_tester_review("demo_reel", {
            "tester": "user",
            "verdict": "publishable",
            "score": 96,
            "notes": "Looks crisp",
        }, reels_dir=td, viedit_dir=td)
        assert r2["version"]["render_job_id"] == "rj_2"

        # List newest first
        listed = tester_reviews.list_tester_reviews("demo_reel", reels_dir=td)
        assert listed["total_count"] == 2
        assert listed["open_recommendations_count"] == 1
        assert listed["reviews"][0]["review_id"] == r2["review_id"]
        assert listed["reviews"][1]["review_id"] == r1["review_id"]

        # Update recommendation status without mutating original text
        updated = tester_reviews.update_recommendation_status(
            "demo_reel", r1["review_id"], 0, "applied", decided_by="gemini", reels_dir=td
        )
        assert updated["status"] == "applied"
        assert updated["decided_by"] == "gemini"
        assert updated["recommendation"] == "Extend tail to 1.5s"

        # Unknown version hash saved and flagged REVIEW_VERSION_UNKNOWN
        r_unk = tester_reviews.save_tester_review("demo_reel", {
            "tester": "instinct",
            "verdict": "ok",
            "version": {"plan_hash": "deadbeef00000000"},
        }, reels_dir=td, viedit_dir=td)
        assert r_unk["version_unknown"] is True
        assert "REVIEW_VERSION_UNKNOWN" in r_unk["warnings"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS: {name}")
    print("ALL CREATIVE FREEDOM TESTS PASSED")
