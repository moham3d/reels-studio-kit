"""Tests for the Unified Deterministic Handwriting Lane (engine, REST, MCP, auth)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import wave

import pytest
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _make_synthetic_hand_bytes(fmt: str = "WEBP", size: tuple[int, int] = (320, 420)) -> bytes:
    """Create a transparent RGBA synthetic hand+pen cutout with tip around (100, 120)."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Pen shaft and nib tip at (100, 120)
    d.polygon([(100, 120), (132, 162), (118, 174)], fill=(216, 172, 84, 255))
    d.polygon([(122, 158), (250, 340), (220, 365), (108, 176)], fill=(20, 62, 52, 255))
    # Hand silhouette
    d.ellipse([135, 190, 290, 380], fill=(230, 175, 135, 255))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_opaque_rgb_bytes() -> bytes:
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_wav_file(path: str, duration_sec: float = 2.0, sample_rate: int = 16000) -> str:
    n_samples = int(duration_sec * sample_rate)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_samples)
    return path


def _probe_webm_corner_and_ink_alpha(webm_path: str, time_sec: float) -> tuple[int, int]:
    """Decode one frame of a VP9-alpha WebM via libvpx-vp9 and return (corner_alpha, max_alpha)."""
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-c:v", "libvpx-vp9",
        "-ss", f"{time_sec:.3f}",
        "-i", webm_path,
        "-frames:v", "1",
        "-f", "image2pipe", "-vcodec", "png", "-pix_fmt", "rgba", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    frame = Image.open(io.BytesIO(proc.stdout)).convert("RGBA")
    alpha = frame.getchannel("A")
    extrema = alpha.getextrema()
    return int(alpha.getpixel((2, 2))), int(extrema[1])


def test_guide_and_dependencies():
    import handwriting_renderer as hw

    guide = hw.get_handwriting_guide()
    assert guide["ok"] is True
    assert guide["dependencies"]["raqm"] is True
    assert guide["dependencies"]["fonttools"]["ok"] is True
    assert guide["dependencies"]["numpy"]["ok"] is True
    assert guide["dependencies"]["ffmpeg"]["ok"] is True
    assert guide["dependencies"]["ffmpeg"]["libvpx_vp9"] is True
    for preset in ("taaraf", "purificationjurney", "purification", "doodle_twist", "plain"):
        assert preset in guide["presets"]
    assert "upload_handwriting_hand" in guide["mcp_tools"]
    assert "/reels/api/handwriting/hands" in guide["endpoints"]["upload_hand"]
    assert len(guide["default_fonts"]) >= 2
    assert guide["defaults"]["overlay_format"] == "prores"
    assert set(guide["hand_tints"].keys()) == {"none", "warm", "paper", "grey"}
    assert guide["presets"]["taaraf"]["hand_tint"] == "warm"
    assert guide["presets"]["purificationjurney"]["hand_tint"] == "none"


def test_channel_presets_and_explicit_overrides():
    import handwriting_renderer as hw

    taaraf = hw.resolve_style("taaraf")
    # taaraf ink must be red (R strongly dominates G and B)
    assert taaraf.ink[0] > 140 and taaraf.ink[0] > taaraf.ink[1] * 2 and taaraf.ink[0] > taaraf.ink[2] * 2

    pj = hw.resolve_style("purificationjurney")
    pj_alias = hw.resolve_style("purification")
    assert pj.ink == pj_alias.ink
    # PurificationJourney ink must be gold (R and G high, B significantly lower)
    assert pj.ink[0] > 170 and pj.ink[1] > 120 and pj.ink[2] < 80

    dt = hw.resolve_style("doodle_twist")
    assert dt.hand is True

    plain = hw.resolve_style("plain")
    assert plain.hand is False
    assert plain.background is None

    # Explicit overrides always win
    custom = hw.resolve_style("taaraf", ink="#123456", background="transparent", no_hand=True)
    assert custom.ink == (0x12, 0x34, 0x56)
    assert custom.background is None
    assert custom.hand is False


def test_validate_spec_explicit_named_errors(tmp_path):
    import handwriting_renderer as hw

    # Unknown top-level field
    res = hw.validate_handwriting_spec({"text": "Hello", "no_hand": True, "bogusField99": 1})
    assert res["ok"] is False
    assert any(e["code"] == "INVALID_HANDWRITING_SPEC" and e["field"] == "bogusField99" for e in res["errors"])

    # Empty text
    res = hw.validate_handwriting_spec({"text": "   ", "no_hand": True})
    assert res["ok"] is False
    assert any(e["code"] == "EMPTY_TEXT" for e in res["errors"])

    # Missing font
    res = hw.validate_handwriting_spec({"text": "Hello", "no_hand": True, "fonts": ["/no/such/font.ttf"]})
    assert res["ok"] is False
    assert any(e["code"] == "FONT_NOT_FOUND" for e in res["errors"])

    # Uncovered glyph reports exact codepoint
    res = hw.validate_handwriting_spec({"text": "Hello \u4E2D", "no_hand": True})
    assert res["ok"] is False
    cov_errs = [e for e in res["errors"] if e["code"] == "GLYPH_NOT_COVERED"]
    assert cov_errs and "U+4E2D" in cov_errs[0]["message"]

    # Text overflow
    res = hw.validate_handwriting_spec({
        "text": "Supercalifragilisticexpialidocious",
        "no_hand": True,
        "canvas": "300x300",
        "font_size": 140,
    })
    assert res["ok"] is False
    assert any(e["code"] == "TEXT_OVERFLOW" for e in res["errors"])

    # Timing count mismatch
    res = hw.validate_handwriting_spec({
        "text": "one two",
        "no_hand": True,
        "words": [{"word": "one", "start": 0.1, "end": 0.5}],
    })
    assert res["ok"] is False
    assert any(e["code"] == "TIMING_COUNT_MISMATCH" for e in res["errors"])

    # Timing word mismatch
    res = hw.validate_handwriting_spec({
        "text": "one two",
        "no_hand": True,
        "words": [
            {"word": "one", "start": 0.1, "end": 0.5},
            {"word": "three", "start": 0.6, "end": 1.0},
        ],
    })
    assert res["ok"] is False
    assert any(e["code"] == "TIMING_WORD_MISMATCH" for e in res["errors"])

    # Timing overlap
    res = hw.validate_handwriting_spec({
        "text": "one two",
        "no_hand": True,
        "words": [
            {"word": "one", "start": 0.1, "end": 0.8},
            {"word": "two", "start": 0.5, "end": 1.2},
        ],
    })
    assert res["ok"] is False
    assert any(e["code"] == "TIMING_OVERLAP" for e in res["errors"])

    # Duration shorter than last word
    res = hw.validate_handwriting_spec({
        "text": "one",
        "no_hand": True,
        "duration": 0.4,
        "words": [{"word": "one", "start": 0.1, "end": 0.8}],
    })
    assert res["ok"] is False
    assert any(e["code"] == "DURATION_TOO_SHORT" for e in res["errors"])

    # Missing hand asset when hand is enabled
    res = hw.validate_handwriting_spec(
        {"text": "Hello", "preset": "taaraf", "hand": "nonexistent_hand_slug"},
        hands_dir=str(tmp_path / "hands"),
    )
    assert res["ok"] is False
    assert any(e["code"] == "HAND_ASSET_NOT_FOUND" for e in res["errors"])

    # Missing audio file
    res = hw.validate_handwriting_spec({
        "text": "Hello",
        "no_hand": True,
        "audio": str(tmp_path / "missing.wav"),
    })
    assert res["ok"] is False
    assert any(e["code"] == "AUDIO_NOT_FOUND" for e in res["errors"])

    # Invalid hand_tint rejected by name
    res = hw.validate_handwriting_spec({
        "text": "Hello",
        "no_hand": True,
        "hand_tint": "neon_purple",
    })
    assert res["ok"] is False
    assert any(e["code"] == "INVALID_HANDWRITING_SPEC" and e["field"] == "hand_tint" for e in res["errors"])


def test_hand_registry_register_list_and_reject_opaque(tmp_path):
    import handwriting_renderer as hw

    hands_dir = str(tmp_path / "hands")
    # Opaque image without alpha must reject
    with pytest.raises(hw.HandwritingError) as exc_info:
        hw.register_hand_asset(
            "bad_opaque",
            image_bytes=_make_opaque_rgb_bytes(),
            filename="opaque.png",
            tip=(100, 100),
            hands_dir=hands_dir,
        )
    assert exc_info.value.code == "HAND_ASSET_NO_ALPHA"

    # Valid transparent cutout registers and resolves
    manifest = hw.register_hand_asset(
        "hand-cutout-final",
        image_bytes=_make_synthetic_hand_bytes("WEBP"),
        filename="hand-cutout-final.webp",
        tip=(100.0, 120.0),
        scale=0.40,
        rotate=-18.0,
        set_default=True,
        hands_dir=hands_dir,
    )
    assert manifest["slug"] == "hand-cutout-final"
    assert manifest["tip"] == [100.0, 120.0]
    assert manifest["scale"] == 0.40
    assert manifest["rotate"] == -18.0
    assert manifest["alpha_verified"] is True
    assert manifest["is_default"] is True

    listed = hw.list_hand_assets(hands_dir=hands_dir)
    assert len(listed) == 1
    assert listed[0]["slug"] == "hand-cutout-final"

    resolved = hw.resolve_hand_asset(None, hands_dir=hands_dir)
    assert resolved["slug"] == "hand-cutout-final"
    assert os.path.isfile(resolved["asset_path"])


def test_arabic_vocalization_and_hamzat_wasl_preserved():
    import handwriting_renderer as hw

    fonts = [hw.FontFace(p, 110) for p in hw.resolve_default_fonts()]
    _, ink_wasla = hw.layout("ٱلْحَمْدُ", fonts, (720, 400), 110, 40, [])
    _, ink_plain_alif = hw.layout("الْحَمْدُ", fonts, (720, 400), 110, 40, [])
    _, ink_unvocalized = hw.layout("الحمد", fonts, (720, 400), 110, 40, [])

    assert ink_wasla.tobytes() != ink_plain_alif.tobytes(), "همزة الوصل must not render identically to plain ألف"
    assert ink_wasla.tobytes() != ink_unvocalized.tobytes(), "تشكيل must be rendered in ink"


def test_hand_entry_exit_opacity_fades_cleanly():
    import handwriting_renderer as hw

    fonts = [hw.FontFace(p, 80) for p in hw.resolve_default_fonts()]
    words, _ = hw.layout("Hi", fonts, (640, 360), 80, 40, [])
    duration = hw.assign_timings(words, [{"word": "Hi", "start": 0.4, "end": 1.0}], 1.6, 950.0)
    segments = hw.build_segments(words)

    tip_start, lift_start, op_start = hw.pen_state(0.0, words, segments, duration)
    assert tip_start is not None
    assert op_start == pytest.approx(0.0, abs=0.05)

    tip_write, lift_write, op_write = hw.pen_state(0.7, words, segments, duration)
    assert tip_write is not None
    assert lift_write == pytest.approx(0.0, abs=1e-6)
    assert op_write == pytest.approx(1.0, abs=1e-6)

    tip_exit_mid, lift_exit_mid, op_exit_mid = hw.pen_state(1.3, words, segments, duration)
    assert tip_exit_mid is not None
    assert 0.1 < op_exit_mid < 0.9

    tip_after, _, op_after = hw.pen_state(1.6, words, segments, duration)
    assert tip_after is None
    assert op_after == 0.0


def test_unified_sample_overlay_preview_determinism_and_audio(tmp_path):
    import handwriting_renderer as hw

    hands_dir = str(tmp_path / "hands")
    hw.register_hand_asset(
        "test-hand",
        image_bytes=_make_synthetic_hand_bytes("WEBP"),
        filename="test-hand.webp",
        tip=(100.0, 120.0),
        scale=0.35,
        rotate=-18.0,
        set_default=True,
        hands_dir=hands_dir,
    )
    wav_path = _make_wav_file(str(tmp_path / "voice.wav"), duration_sec=2.4)

    spec = {
        "text": "مَرْحَبًا 123 — Hello",
        "words": [
            {"word": "مَرْحَبًا", "start": 0.25, "end": 0.90},
            {"word": "123", "start": 1.00, "end": 1.30},
            {"word": "—", "start": 1.35, "end": 1.50},
            {"word": "Hello", "start": 1.60, "end": 2.00},
        ],
        "timing_source": "simulated",
        "duration": 2.4,
        "preset": "purificationjurney",
        "canvas": "720x405",
        "font_size": 58,
        "margin": 36,
        "fps": 10,
        "hand": "test-hand",
        "audio": wav_path,
        "overlay_format": "webm",
        "export_frames": True,
        "render_preview_mp4": True,
        "render_contact_sheet": True,
    }

    out_dir_1 = tmp_path / "run1"
    res1 = hw.render_handwriting_spec(spec, output_dir=str(out_dir_1), hands_dir=hands_dir)

    assert res1["ok"] is True
    assert res1["timing_source"] == "simulated"
    assert res1["overlay"] == "transparent"
    assert res1["alpha_verified"] is True
    assert os.path.isfile(res1["outputs"]["webm"])
    assert os.path.isfile(res1["outputs"]["mp4"])
    assert os.path.isfile(res1["outputs"]["contact_sheet"])
    assert os.path.isfile(res1["outputs"]["meta"])
    assert os.path.isdir(res1["outputs"]["frames_dir"])

    # Verify VP9 alpha transparency on the rendered overlay.webm
    corner_a, max_a = _probe_webm_corner_and_ink_alpha(res1["outputs"]["webm"], time_sec=2.1)
    assert corner_a == 0, f"expected transparent corner in overlay.webm, got alpha={corner_a}"
    assert max_a > 200, f"expected opaque ink pixels in overlay.webm, got max_alpha={max_a}"

    # Verify preview.mp4 has both video and muxed audio stream with expected duration
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", res1["outputs"]["mp4"]],
        capture_output=True, text=True, check=True,
    )
    info = json.loads(probe.stdout)
    codec_types = {s["codec_type"] for s in info["streams"]}
    assert codec_types == {"video", "audio"}
    assert abs(float(info["format"]["duration"]) - 2.4) < 0.25

    # Verify word directions in meta
    wmap = {w["word"]: w["direction"] for w in res1["words"]}
    assert wmap["مَرْحَبًا"] == "rtl"
    assert wmap["123"] == "ltr"
    assert wmap["Hello"] == "ltr"

    # Determinism: fast contact-sheet preview twice produces byte-identical PNGs
    p1 = hw.preview_handwriting_spec(spec, output_dir=str(tmp_path / "prev1"), hands_dir=hands_dir)
    p2 = hw.preview_handwriting_spec(spec, output_dir=str(tmp_path / "prev2"), hands_dir=hands_dir)
    assert open(p1["contact_sheet"], "rb").read() == open(p2["contact_sheet"], "rb").read()


def test_long_mixed_line_wrap_taaraf_red_ink(tmp_path):
    import handwriting_renderer as hw

    long_text = (
        "نقطة صغيرة على ورق أبيض، بدأت بحكاية عام 1952 في London "
        "وتحولت إلى قصة علمية كاملة يقرأها الجميع اليوم بوضوح."
    )
    res = hw.preview_handwriting_spec(
        {
            "text": long_text,
            "preset": "taaraf",
            "no_hand": True,
            "canvas": "1080x1920",
            "font_size": 86,
            "margin": 80,
            "fps": 10,
            "allow_auto_timings": True,
        },
        output_dir=str(tmp_path / "wrap"),
    )
    assert res["ok"] is True
    assert max(w["line"] for w in res["words"]) >= 3
    assert res["timing_source"] == "simulated"
    assert any("AUTO_TIMINGS_SIMULATED" in w for w in res["warnings"])
    assert os.path.isfile(res["contact_sheet"])


def test_align_vocalized_text_to_asr_never_substitutes_raw_asr():
    import handwriting_renderer as hw

    asr_words = [
        {"word": "مرحبا", "start": 0.20, "end": 0.65},
        {"word": "بكم", "start": 0.80, "end": 1.20},
        {"word": "ظلع", "start": 1.35, "end": 1.90},  # deliberate ASR typo
    ]
    aligned, warnings = hw.align_text_to_asr_words("مَرْحَبًا بِكُمْ ضَلَعِ", asr_words)
    assert [w["word"] for w in aligned] == ["مَرْحَبًا", "بِكُمْ", "ضَلَعِ"]
    assert aligned[0]["start"] == pytest.approx(0.20, abs=0.05)
    assert aligned[2]["start"] == pytest.approx(1.35, abs=0.05)
    assert 1.80 <= aligned[2]["end"] <= 1.90
    for a, b in zip(aligned, aligned[1:]):
        assert b["start"] >= a["end"]


def test_reel_attached_render_lock_and_channel_isolation(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import channels as _ch
    import handwriting_renderer as hw
    import reels_routes
    import server

    hands_dir = str(tmp_path / "hands")
    hw_out_dir = str(tmp_path / "handwriting_jobs")
    reels_dir = tmp_path / "reels"
    viedit_dir = tmp_path / "viedit_projects"
    rdir = reels_dir / "hw-test-reel"
    rdir.mkdir(parents=True)
    (viedit_dir / "hw-test-reel" / "work").mkdir(parents=True)
    (rdir / "metadata.json").write_text(
        json.dumps({
            "reel_id": "hw-test-reel",
            "channel_id": "purificationjurney",
            "format": "reel",
            "locked": False,
            "scenes": [],
        }),
        encoding="utf-8",
    )

    monkeypatch.setattr(hw, "HANDS_LIB_DIR", hands_dir)
    monkeypatch.setattr(reels_routes, "HANDWRITING_DIR", hw_out_dir)
    monkeypatch.setattr(reels_routes, "REELS_BASE", str(reels_dir))
    monkeypatch.setattr(reels_routes, "VIEDIT_PROJECTS_DIR", str(viedit_dir))

    # Mock unified scoped key resolution without touching production data/api_keys.json
    import api_keys as _ak

    def _fake_resolve_key(cand: str):
        if cand == "rsk_taaraf_testkey":
            return {
                "key_id": "rk_taaraf",
                "name": "taaraf",
                "channels": ["taaraf"],
                "scopes": ["render:handwriting", "render:status", "reels:read", "reels:edit"],
                "is_master": False,
            }
        if cand == "rsk_purificationjurney_testkey":
            return {
                "key_id": "rk_pj",
                "name": "pj",
                "channels": ["purificationjurney"],
                "scopes": ["render:handwriting", "render:status", "reels:read", "reels:edit"],
                "is_master": False,
            }
        return None

    monkeypatch.setattr(_ak, "resolve_key", _fake_resolve_key)

    client = TestClient(server.app)
    pj_headers = {"X-Api-Key": "rsk_purificationjurney_testkey"}
    taaraf_headers = {"X-Api-Key": "rsk_taaraf_testkey"}

    # 1. Multipart upload of calibrated hand cutout
    r_up = client.post(
        "/reels/api/handwriting/hands",
        headers=pj_headers,
        files={"file": ("hand-cutout-final.webp", _make_synthetic_hand_bytes("WEBP"), "image/webp")},
        data={"slug": "hand-cutout-final", "tip_x": "100", "tip_y": "120", "scale": "0.35", "rotate": "-18", "set_default": "true"},
    )
    assert r_up.status_code == 200, r_up.text
    assert r_up.json()["hand"]["slug"] == "hand-cutout-final"

    # 2. Cross-channel reel render blocked with 403 CHANNEL_FORBIDDEN
    r_forbid = client.post(
        "/reels/api/handwriting/render",
        headers=taaraf_headers,
        json={
            "reel_id": "hw-test-reel",
            "scene_id": "scene_01",
            "text": "مَرْحَبًا",
            "words": [{"word": "مَرْحَبًا", "start": 0.2, "end": 0.7}],
            "timing_source": "simulated",
            "canvas": "540x360",
            "font_size": 54,
            "fps": 10,
            "wait": True,
        },
    )
    assert r_forbid.status_code == 403
    assert r_forbid.json()["code"] == "CHANNEL_FORBIDDEN"

    # 3. Own-channel reel render succeeds, mirrors to work/overlays/, registers in metadata.json
    r_ok = client.post(
        "/reels/api/handwriting/render",
        headers=pj_headers,
        json={
            "reel_id": "hw-test-reel",
            "scene_id": "scene_01",
            "text": "مَرْحَبًا",
            "words": [{"word": "مَرْحَبًا", "start": 0.2, "end": 0.7}],
            "timing_source": "simulated",
            "duration": 1.1,
            "canvas": "540x360",
            "font_size": 54,
            "fps": 10,
            "wait": True,
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    body = r_ok.json()
    assert body["preset"] == "purificationjurney"
    assert body["asset"] == "overlays/scene_01.mov"
    assert (rdir / "overlays" / "scene_01.mov").is_file()
    assert (viedit_dir / "hw-test-reel" / "work" / "overlays" / "scene_01.mov").is_file()
    saved_meta = json.loads((rdir / "metadata.json").read_text(encoding="utf-8"))
    assert any(
        sc.get("scene_id") == "scene_01" and sc.get("overlay", {}).get("renderer") == "handwriting"
        for sc in saved_meta.get("scenes", [])
    )

    # 4. Standalone preview owned by purificationjurney: readable by pj key, 403 to taaraf key
    r_pj_prev = client.post(
        "/reels/api/handwriting/preview",
        headers=pj_headers,
        json={
            "text": "Hello",
            "words": [{"word": "Hello", "start": 0.2, "end": 0.6}],
            "timing_source": "simulated",
            "no_hand": True,
            "canvas": "480x320",
            "font_size": 48,
            "fps": 10,
        },
    )
    assert r_pj_prev.status_code == 200, r_pj_prev.text
    cs_url = r_pj_prev.json()["contact_sheet_url"]
    assert client.get(cs_url, headers=pj_headers).status_code == 200
    assert client.get(cs_url, headers=taaraf_headers).status_code == 403

    # 5. Published/locked reel blocks render (423 REEL_LOCKED) while allowing read-only preview (200)
    saved_meta["youtube_url"] = "https://youtube.com/watch?v=test1234567"
    (rdir / "metadata.json").write_text(json.dumps(saved_meta), encoding="utf-8")
    r_locked = client.post(
        "/reels/api/handwriting/render",
        headers=pj_headers,
        json={
            "reel_id": "hw-test-reel",
            "scene_id": "scene_02",
            "text": "Hello",
            "words": [{"word": "Hello", "start": 0.2, "end": 0.6}],
            "timing_source": "simulated",
            "no_hand": True,
            "wait": True,
        },
    )
    assert r_locked.status_code == 423
    assert r_locked.json()["code"] == "REEL_LOCKED"

    r_prev_locked = client.post(
        "/reels/api/handwriting/preview",
        headers=pj_headers,
        json={
            "reel_id": "hw-test-reel",
            "text": "Hello",
            "words": [{"word": "Hello", "start": 0.2, "end": 0.6}],
            "timing_source": "simulated",
            "no_hand": True,
            "canvas": "480x320",
            "font_size": 48,
            "fps": 10,
        },
    )
    assert r_prev_locked.status_code == 200


def test_mcp_capabilities_and_rest_routes_end_to_end(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import handwriting_renderer as hw
    import reels_capabilities
    import reels_mcp
    import reels_routes
    import server

    # Verify capabilities and MCP registration
    assert reels_capabilities.STUDIO_VERSION == "4.17"
    assert "handwriting" in reels_capabilities.SERVER_CAPABILITIES
    tool_names = {t["name"] for t in reels_mcp.MCP_TOOLS_SPEC}
    for expected in (
        "get_handwriting_guide",
        "list_handwriting_hands",
        "upload_handwriting_hand",
        "validate_handwriting_spec",
        "preview_handwriting",
        "render_handwriting",
    ):
        assert expected in tool_names

    # Isolate disk dirs to tmp_path so tests never touch production data/libraries
    hands_dir = str(tmp_path / "hands")
    hw_out_dir = str(tmp_path / "handwriting_jobs")
    monkeypatch.setattr(hw, "HANDS_LIB_DIR", hands_dir)
    monkeypatch.setattr(reels_routes, "HANDWRITING_DIR", hw_out_dir)

    client = TestClient(server.app)
    headers = {"X-Api-Key": server.API_KEY}

    # 1. Guide
    r = client.get("/reels/api/handwriting/guide", headers=headers)
    assert r.status_code == 200
    assert r.json()["ok"] is True

    # 2. Upload calibrated hand via JSON base64
    hand_b64 = base64.b64encode(_make_synthetic_hand_bytes("WEBP")).decode("ascii")
    r = client.post(
        "/reels/api/handwriting/hands",
        headers=headers,
        json={
            "slug": "test-hand",
            "filename": "hand-cutout-final.webp",
            "data_base64": hand_b64,
            "tip_x": 100,
            "tip_y": 120,
            "scale": 0.40,
            "rotate": -18,
            "set_default": True,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["hand"]["slug"] == "test-hand"

    # 3. List hands
    r = client.get("/reels/api/handwriting/hands", headers=headers)
    assert r.status_code == 200
    assert any(h["slug"] == "test-hand" for h in r.json()["hands"])

    # 4. Validate (valid + invalid)
    r = client.post(
        "/reels/api/handwriting/validate",
        headers=headers,
        json={
            "text": "مَرْحَبًا Hello",
            "words": [
                {"word": "مَرْحَبًا", "start": 0.2, "end": 0.7},
                {"word": "Hello", "start": 0.8, "end": 1.2},
            ],
            "timing_source": "simulated",
            "preset": "taaraf",
        },
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True

    r_bad = client.post(
        "/reels/api/handwriting/validate",
        headers=headers,
        json={"text": "Hello", "bogus": True},
    )
    assert r_bad.status_code == 200
    assert r_bad.json()["ok"] is False

    # 5. Preview (fast contact sheet)
    r_prev = client.post(
        "/reels/api/handwriting/preview",
        headers=headers,
        json={
            "text": "مَرْحَبًا Hello",
            "words": [
                {"word": "مَرْحَبًا", "start": 0.2, "end": 0.7},
                {"word": "Hello", "start": 0.8, "end": 1.2},
            ],
            "timing_source": "simulated",
            "preset": "taaraf",
            "canvas": "540x960",
            "font_size": 56,
            "fps": 10,
        },
    )
    assert r_prev.status_code == 200, r_prev.text
    prev_data = r_prev.json()
    assert prev_data["ok"] is True
    assert prev_data["contact_sheet_url"].startswith("/reels/files/handwriting/")

    # Serve contact sheet back via HTTP
    r_img = client.get(prev_data["contact_sheet_url"], headers=headers)
    assert r_img.status_code == 200
    assert r_img.headers["content-type"].startswith("image/png")

    # 6. Render standalone (wait=True)
    r_ren = client.post(
        "/reels/api/handwriting/render",
        headers=headers,
        json={
            "text": "مَرْحَبًا",
            "words": [{"word": "مَرْحَبًا", "start": 0.2, "end": 0.8}],
            "timing_source": "simulated",
            "duration": 1.2,
            "preset": "purificationjurney",
            "canvas": "540x360",
            "font_size": 60,
            "fps": 10,
            "wait": True,
        },
    )
    assert r_ren.status_code == 200, r_ren.text
    ren_data = r_ren.json()
    assert ren_data["ok"] is True
    assert ren_data["alpha_verified"] is True
    assert ren_data["urls"]["mov"].startswith("/reels/files/handwriting/")
    assert ren_data["urls"]["mp4"].startswith("/reels/files/handwriting/")
    assert ren_data["urls"]["contact_sheet"].startswith("/reels/files/handwriting/")

    # 7. MCP dispatch sanity check
    mcp_guide = asyncio.run(reels_mcp._dispatch_mcp_tool("get_handwriting_guide", {}))
    assert mcp_guide["ok"] is True
    mcp_hands = asyncio.run(reels_mcp._dispatch_mcp_tool("list_handwriting_hands", {}))
    assert any(h["slug"] == "test-hand" for h in mcp_hands["hands"])


def test_prores_default_compositing_and_hand_tint_modes(tmp_path):
    import numpy as np
    import handwriting_renderer as hw
    import overlay_renderer

    # Build a colorful synthetic hand (vivid blue pen + saturated green hand) with transparent background
    img = Image.new("RGBA", (320, 420), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    d.polygon([(100, 120), (132, 162), (118, 174)], fill=(30, 80, 240, 255))
    d.polygon([(122, 158), (250, 340), (220, 365), (108, 176)], fill=(20, 190, 90, 255))
    d.ellipse([135, 190, 290, 380], fill=(230, 120, 180, 255))
    buf = io.BytesIO()
    img.save(buf, format="WEBP")

    hands_dir = str(tmp_path / "hands")
    reg = hw.register_hand_asset(
        "colorful-hand",
        image_bytes=buf.getvalue(),
        filename="colorful-hand.webp",
        tip=(100.0, 120.0),
        scale=0.5,
        rotate=0.0,
        set_default=True,
        hands_dir=hands_dir,
    )

    # 1. Verify hand_tint defaults per preset
    v_taaraf = hw.validate_handwriting_spec({"text": "مرحبا", "preset": "taaraf"}, hands_dir=hands_dir)
    assert v_taaraf["ok"] is True
    assert v_taaraf["resolved"]["overlay_format"] == "prores"
    assert v_taaraf["resolved"]["hand"]["tint"] == "warm"

    v_pj = hw.validate_handwriting_spec({"text": "مرحبا", "preset": "purificationjurney"}, hands_dir=hands_dir)
    assert v_pj["ok"] is True
    assert v_pj["resolved"]["hand"]["tint"] == "none"

    v_override = hw.validate_handwriting_spec(
        {"text": "مرحبا", "preset": "taaraf", "hand_tint": "grey"},
        hands_dir=hands_dir,
    )
    assert v_override["ok"] is True
    assert v_override["resolved"]["hand"]["tint"] == "grey"

    # 2. Verify actual pixel tinting preserves alpha and shifts RGB properly
    h_none = hw.Hand(reg["asset_path"], (100.0, 120.0), 0.5, 0.0, tint="none")
    h_warm = hw.Hand(reg["asset_path"], (100.0, 120.0), 0.5, 0.0, tint="warm")
    h_paper = hw.Hand(reg["asset_path"], (100.0, 120.0), 0.5, 0.0, tint="paper")
    h_grey = hw.Hand(reg["asset_path"], (100.0, 120.0), 0.5, 0.0, tint="grey")

    a_none = np.asarray(h_none.img)
    a_warm = np.asarray(h_warm.img)
    a_paper = np.asarray(h_paper.img)
    a_grey = np.asarray(h_grey.img)

    # Alpha band must remain identical across all tints
    assert np.array_equal(a_none[:, :, 3], a_warm[:, :, 3])
    assert np.array_equal(a_none[:, :, 3], a_paper[:, :, 3])
    assert np.array_equal(a_none[:, :, 3], a_grey[:, :, 3])

    vis = a_none[:, :, 3] > 200
    assert int(vis.sum()) > 100
    # Warm & paper duotones have R >= G >= B on every visible pixel (no vivid blue/green spikes)
    assert bool(np.all(a_warm[vis, 0] >= a_warm[vis, 1]))
    assert bool(np.all(a_warm[vis, 1] >= a_warm[vis, 2]))
    assert bool(np.all(a_paper[vis, 0] >= a_paper[vis, 1]))
    assert bool(np.all(a_paper[vis, 1] >= a_paper[vis, 2]))
    assert not np.array_equal(a_warm[vis, :3], a_paper[vis, :3])
    assert not np.array_equal(a_none[vis, :3], a_warm[vis, :3])
    # Grey tint is strictly neutral monochrome
    assert int(np.max(np.abs(a_grey[vis, 0].astype(int) - a_grey[vis, 1].astype(int)))) <= 1
    assert int(np.max(np.abs(a_grey[vis, 1].astype(int) - a_grey[vis, 2].astype(int)))) <= 1

    # 3. Default render produces ProRes 4444 .mov that composites over magenta with default ffmpeg (no decoder flags!)
    res = hw.render_handwriting_spec(
        {
            "text": "مرحبا",
            "words": [{"word": "مرحبا", "start": 0.15, "end": 0.65}],
            "timing_source": "simulated",
            "duration": 1.0,
            "preset": "taaraf",
            "canvas": "540x360",
            "font_size": 58,
            "fps": 10,
            "render_preview_mp4": False,
            "render_contact_sheet": False,
        },
        output_dir=str(tmp_path / "prores_default"),
        hands_dir=hands_dir,
    )
    assert res["ok"] is True
    assert res["hand"]["tint"] == "warm"
    assert res["alpha_verified"] is True
    mov_path = res["outputs"]["mov"]
    assert os.path.isfile(mov_path)
    assert "webm" not in res["outputs"]

    # Must pass Reels Studio's own overlay_renderer.verify_overlay_alpha()
    ov_check = overlay_renderer.verify_overlay_alpha(mov_path)
    assert ov_check["ok"] is True
    assert "yuva" in ov_check["pix_fmt"].lower()
    assert ov_check["top_left_rgba"][3] == 0

    # Standard ffmpeg overlay over magenta WITHOUT any decoder flag must show magenta background
    comp = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=magenta:s=540x360:d=1",
            "-i", mov_path,
            "-filter_complex", "[0:v][1:v]overlay",
            "-frames:v", "1",
            "-f", "image2pipe", "-vcodec", "png", "-",
        ],
        capture_output=True, check=True,
    )
    comp_im = Image.open(io.BytesIO(comp.stdout)).convert("RGB")
    r_c, g_c, b_c = comp_im.getpixel((5, 5))
    assert r_c > 230 and g_c < 20 and b_c > 230, f"Expected magenta bg through ProRes alpha, got {(r_c, g_c, b_c)}"
