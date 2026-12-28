"""Regression tests for coder inbox fixes:
- ci_0b4288cfde44: custom motion template image asset serving in Playwright + MCP base64 upload
- ci_7d76e5536586: paper_worker dynamic crease/highlight movement across unfolding frames
- ci_18dc44eed479 / ci_ff5180e734fd: word_lit vocalized script matching, ASR typo correction,
  no-bleed midpoint partitioning, and zero-music -14 LUFS audio mix
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

import numpy as np
import pytest
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import motion_lane_renderer as ml
import reels_mcp


def _make_solid_png_bytes(rgb: tuple[int, int, int], size: tuple[int, int] = (240, 240)) -> bytes:
    img = Image.new("RGB", size, rgb)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_temp_template(tid: str) -> None:
    ml.register_custom_motion_template({
        "id": tid,
        "name": "Asset Test Template",
        "description": "Temp template for asset serving regression test",
        "css": ".at-img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;}",
        "render_js": "const p = beat.props || {}; stage.innerHTML = `<img class='at-img' src='${p.plate || \"\"}' />`;",
        "sample_beat": {"text": "test"},
    })


def test_motion_server_serves_uploaded_template_asset():
    tid = "test-asset-serve-tmp"
    server = None
    try:
        _create_temp_template(tid)
        red_bytes = _make_solid_png_bytes((220, 20, 30))
        up = ml.upload_custom_motion_template_asset(tid, "plate", red_bytes, "image/png")
        asset_url = up["asset"]["url"]
        assert asset_url == f"/reels/api/motion/templates/{tid}/assets/plate.png"

        server, port = ml._start_motion_server()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{asset_url}", timeout=5) as resp:
            assert resp.status == 200
            assert "image/png" in (resp.headers.get("Content-Type") or "")
            body = resp.read()
        loaded = Image.open(io.BytesIO(body)).convert("RGB")
        r, g, b = loaded.getpixel((10, 10))
        assert r > 200 and g < 40 and b < 40
    finally:
        if server:
            server.shutdown()
            server.server_close()
        ml.delete_custom_motion_template(tid)
        shutil.rmtree(os.path.join(ml.CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR, tid), ignore_errors=True)


def test_motion_server_blocks_template_asset_traversal():
    tid = "test-asset-trav-tmp"
    server = None
    try:
        _create_temp_template(tid)
        server, port = ml._start_motion_server()
        bad_urls = [
            f"http://127.0.0.1:{port}/reels/api/motion/templates/{tid}/assets/../../server.py",
            f"http://127.0.0.1:{port}/reels/api/motion/templates/../custom_motion_templates.json",
            f"http://127.0.0.1:{port}/reels/api/motion/templates/{tid}/assets/%2e%2e/%2e%2e/server.py",
        ]
        for url in bad_urls:
            try:
                with urllib.request.urlopen(url, timeout=5) as resp:
                    raise AssertionError(f"Expected HTTP error for {url}, got {resp.status}")
            except urllib.error.HTTPError as exc:
                assert exc.code in (400, 403, 404)
    finally:
        if server:
            server.shutdown()
            server.server_close()
        ml.delete_custom_motion_template(tid)
        shutil.rmtree(os.path.join(ml.CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR, tid), ignore_errors=True)


def test_motion_template_asset_renders_in_playwright_and_plan_is_small(tmp_path):
    tid = "test-asset-render-tmp"
    try:
        _create_temp_template(tid)
        blue_bytes = _make_solid_png_bytes((20, 60, 230), (360, 640))
        ml.upload_custom_motion_template_asset(tid, "plate", blue_bytes, "image/png")

        plan = {
            "style": "custom",
            "lang": "en",
            "beats": [
                {"start_sec": 0.0, "end_sec": 3.0, "template": tid, "text": "b1", "props": {"plate": "asset:plate"}},
                {"start_sec": 3.0, "end_sec": 6.0, "template": tid, "text": "b2", "props": {"plate": "asset:plate"}},
            ],
        }
        assert len(json.dumps(plan).encode("utf-8")) < 100 * 1024

        res = ml.render_motion_stills(plan, str(tmp_path / "stills"), times=[0.5, 3.5], scale=0.25)
        assert len(res["stills"]) == 2
        for st in res["stills"]:
            img = Image.open(st["path"]).convert("RGB")
            r, g, b = img.getpixel((img.width // 2, img.height // 2))
            assert b > 200 and r < 50, f"Expected uploaded blue plate to render, got RGB=({r},{g},{b})"
    finally:
        ml.delete_custom_motion_template(tid)
        shutil.rmtree(os.path.join(ml.CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR, tid), ignore_errors=True)


def test_upload_motion_template_asset_mcp_data_base64():
    tid = "test-asset-mcp-tmp"
    try:
        _create_temp_template(tid)
        png_bytes = _make_solid_png_bytes((10, 180, 90), (64, 64))
        b64 = base64.b64encode(png_bytes).decode("ascii")
        res = asyncio.run(reels_mcp._dispatch_mcp_tool(
            "upload_motion_template_asset",
            {"template_id": tid, "name": "crease", "data_base64": b64, "content_type": "image/png"},
        ))
        assert res["ok"] is True
        assert res["asset"]["ref"] == "asset:crease"

        with pytest.raises(ValueError):
            asyncio.run(reels_mcp._dispatch_mcp_tool(
                "upload_motion_template_asset",
                {"template_id": tid, "name": "missing"},
            ))
    finally:
        ml.delete_custom_motion_template(tid)
        shutil.rmtree(os.path.join(ml.CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR, tid), ignore_errors=True)


def _extract_video_frame_np(mp4_path: str, frame_idx: int, width: int, height: int) -> np.ndarray:
    cmd = [
        "ffmpeg", "-v", "error",
        "-i", mp4_path,
        "-vf", f"select=eq(n\\,{frame_idx})",
        "-frames:v", "1",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-",
    ]
    raw = subprocess.check_output(cmd)
    return np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3)).astype(np.float32)


def test_paper_worker_creases_move_and_final_frame_matches_plate(tmp_path):
    gpu_py = os.path.join(ROOT, ".venv-gpu", "bin", "python")
    if not os.path.isfile(gpu_py):
        pytest.skip(".venv-gpu not available")

    w, h = 256, 256
    # Uniform mid-grey plate so crease highlights/shadows are measured directly without artwork noise.
    plate_arr = np.full((h, w, 3), 180, dtype=np.uint8)
    plate_path = str(tmp_path / "plate.png")
    Image.fromarray(plate_arr, mode="RGB").save(plate_path)

    # Asymmetric vertical crease ridge near x=96 plus broad low-frequency fold gradient.
    xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    ridge = np.exp(-((xs - 0.375) ** 2) / (2.0 * (0.03 ** 2))) * 85.0
    broad_fold = np.sin(xs * np.pi) * np.sin(ys * np.pi) * 40.0
    crease_arr = np.clip(128.0 + ridge + broad_fold, 0, 255).astype(np.uint8)
    crease_path = str(tmp_path / "crease.png")
    Image.fromarray(crease_arr, mode="L").save(crease_path)

    out_mp4 = str(tmp_path / "paper_out.mp4")
    worker = os.path.join(ROOT, "gpu_workers", "paper_worker.py")
    proc = subprocess.run(
        [
            gpu_py, worker,
            "--plate", plate_path,
            "--crease", crease_path,
            "--output", out_mp4,
            "--duration", "2.0",
            "--fps", "10",
            "--strength", "30",
            "--decay", "easeOutCubic",
            "--resolution", f"{w}x{h}",
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, f"paper_worker failed: {proc.stderr}"
    meta = json.loads(proc.stdout.strip().splitlines()[-1])
    assert meta["frames"] == 20

    f0 = _extract_video_frame_np(out_mp4, 0, w, h)     # 0.00 s
    f6 = _extract_video_frame_np(out_mp4, 6, w, h)     # 0.60 s
    f14 = _extract_video_frame_np(out_mp4, 14, w, h)   # 1.40 s
    f19 = _extract_video_frame_np(out_mp4, 19, w, h)   # 2.00 s

    # Measure mean luminance profile around center row band to track horizontal crease position.
    diff0 = np.abs(f0 - 180.0).mean(axis=2)
    diff6 = np.abs(f6 - 180.0).mean(axis=2)
    diff14 = np.abs(f14 - 180.0).mean(axis=2)
    diff19 = np.abs(f19 - 180.0).mean(axis=2)

    assert float(f0.max() - f0.min()) > 25.0, "Frame 0.00s must show visible crease highlights/shadows"
    assert float(diff0.mean()) > float(diff6.mean()) > float(diff14.mean()) > float(diff19.mean())
    assert float(diff19.mean()) < 1.5, f"Frame 2.00s must match flat plate, mean diff={diff19.mean():.2f}"

    # Verify the highlight ridge column actually moves between 0.00s and 0.60s (not pinned in place).
    band = slice(h // 3, (2 * h) // 3)
    prof0 = f0[band, :, :].mean(axis=(0, 2))
    prof6 = f6[band, :, :].mean(axis=(0, 2))
    x0 = float(np.argmax(prof0 - 180.0))
    x6 = float(np.argmax(prof6 - 180.0))
    assert abs(x6 - x0) >= 2.0, f"Crease highlight stayed pinned at x0={x0}, x6={x6}"


def test_word_lit_upgrades_tashkeel_from_script_and_ignores_asr_text(tmp_path):
    script = "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْهَمِّ وَالْحَزَنِ وَضَلَعِ الدَّيْنِ"
    (tmp_path / "script.txt").write_text(script, encoding="utf-8")
    norm = {
        "beats": [
            {"id": "b1", "start_sec": 0.0, "end_sec": 3.0, "caption_mode": "word_lit", "text": "وضلع الدين"},
        ],
    }
    # ASR supplies timing only; raw text has a typo ("وظلع") that must NEVER appear.
    asr = [
        {"text": "وظلع", "start": 0.5, "end": 1.4},
        {"text": "الدين", "start": 1.5, "end": 2.4},
    ]
    warnings = ml._align_word_lit_beats(norm, asr, reel_dir=str(tmp_path))
    assert warnings == []
    words = norm["beats"][0]["words"]
    assert [w["text"] for w in words] == ["وَضَلَعِ", "الدَّيْنِ"]
    assert words[0]["start"] == 0.5 and words[1]["end"] == 2.4


def test_word_lit_corrects_asr_consonant_typo_from_script_with_warning(tmp_path):
    script = "وَضَلَعِ الدَّيْنِ وَغَلَبَةِ الرِّجَالِ"
    (tmp_path / "script.txt").write_text(script, encoding="utf-8")
    norm = {
        "beats": [
            {"id": "b1", "start_sec": 0.0, "end_sec": 3.0, "caption_mode": "word_lit", "text": "وظلع الدين"},
        ],
    }
    asr = [
        {"text": "وظلع", "start": 0.4, "end": 1.1},
        {"text": "الدين", "start": 1.2, "end": 2.1},
    ]
    warnings = ml._align_word_lit_beats(norm, asr, reel_dir=str(tmp_path))
    words = norm["beats"][0]["words"]
    assert [w["text"] for w in words] == ["وَضَلَعِ", "الدَّيْنِ"]
    codes = [w["code"] for w in warnings]
    assert "WORD_LIT_SCRIPT_CORRECTED" in codes


def test_word_lit_warns_on_unmatched_script_mismatch(tmp_path):
    (tmp_path / "script.txt").write_text("الْحَمْدُ لِلَّهِ رَبِّ الْعَالَمِينَ", encoding="utf-8")
    norm = {
        "beats": [
            {"id": "b1", "start_sec": 0.0, "end_sec": 2.5, "caption_mode": "word_lit", "text": "كلام مختلف تماما"},
        ],
    }
    asr = [
        {"text": "كلام", "start": 0.2, "end": 0.8},
        {"text": "مختلف", "start": 0.9, "end": 1.5},
        {"text": "تماما", "start": 1.6, "end": 2.2},
    ]
    warnings = ml._align_word_lit_beats(norm, asr, reel_dir=str(tmp_path))
    assert any(w["code"] == "WORD_LIT_SCRIPT_MISMATCH" for w in warnings)
    # Must NOT silently overwrite with unrelated words from script.txt
    assert [w["text"] for w in norm["beats"][0]["words"]] == ["كلام", "مختلف", "تماما"]


def test_word_lit_warnings_and_no_bleed_midpoint_partition():
    norm = {
        "beats": [
            {"id": "b1", "start_sec": 0.0, "end_sec": 2.0, "caption_mode": "word_lit", "text": "كلمة أولى"},
            {"id": "b2", "start_sec": 2.0, "end_sec": 4.0, "caption_mode": "word_lit", "text": "كلمة ثانية"},
            {"id": "b3", "start_sec": 4.0, "end_sec": 6.0, "caption_mode": "word_lit", "text": ""},
            {"id": "b4", "start_sec": 6.0, "end_sec": 8.0, "caption_mode": "word_lit", "text": "بلا توقيت"},
        ],
    }
    # Boundary word mid=(1.9+2.3)/2=2.1 -> belongs strictly to b2 (not b1!).
    asr = [
        {"text": "x", "start": 0.3, "end": 1.0},
        {"text": "y", "start": 1.1, "end": 1.7},
        {"text": "boundary", "start": 1.9, "end": 2.3},
    ]
    warnings = ml._align_word_lit_beats(norm, asr)
    codes_by_beat = {w["beat_id"]: w["code"] for w in warnings}
    assert norm["beats"][0]["words"][-1]["end"] == 1.7
    assert codes_by_beat.get("b2") == "WORD_LIT_COUNT_MISMATCH"
    assert codes_by_beat.get("b3") == "WORD_LIT_NO_SCRIPT"
    assert codes_by_beat.get("b4") == "WORD_LIT_NO_ASR"


def test_mix_motion_audio_no_forced_bgm_and_loudnorm(tmp_path):
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    vo_wav = str(tmp_path / "vo.wav")
    # Quiet sine VO (-26 dBFS) so loudnorm must boost it cleanly to ~ -14 LUFS.
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3.0",
            "-af", "volume=-20dB",
            "-ar", "48000", "-ac", "2", vo_wav,
        ],
        check=True,
    )
    plan = {
        "style": "editorial-cutout",
        "lang": "ar",
        "beats": [{"start_sec": 0.0, "end_sec": 3.0, "template": "halftone-hook", "text": "اختبار"}],
    }
    out_wav = str(tmp_path / "mix.wav")
    mixed = ml.mix_motion_audio(str(tmp_path), plan, {"bgm_track": "", "bgm_segments": []}, out_wav)
    assert mixed == out_wav and os.path.isfile(out_wav)

    probe = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-i", out_wav,
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, check=True,
    )
    m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", probe.stderr)
    assert m, f"Expected loudnorm JSON in stderr: {probe.stderr[-400:]}"
    stats = json.loads(m.group(0))
    input_i = float(stats["input_i"])
    assert -16.0 <= input_i <= -12.0, f"Expected normalized output near -14 LUFS, got {input_i}"


class _FakeReplyRequest:
    def __init__(self, payload: dict, agent_role: str):
        self._payload = payload
        self.state = type("State", (), {"agent_role": agent_role})()

    async def json(self):
        return self._payload


def _seed_inbox(tmp_path, monkeypatch, msg_id: str = "ci_test_attr") -> str:
    import reels_routes
    inbox_file = str(tmp_path / "coder_inbox.json")
    with open(inbox_file, "w", encoding="utf-8") as fh:
        json.dump(
            [{
                "id": msg_id,
                "to": "Coder",
                "from": "channel:taaraf",
                "type": "feature",
                "body": "Test thread",
                "auth_role": "channel:taaraf",
                "created_at": "2026-12-28T20:00:00+00:00",
                "read": False,
                "read_at": None,
                "replies": [],
            }],
            fh,
        )
    monkeypatch.setattr(reels_routes, "_CODER_INBOX_PATH", inbox_file)
    return inbox_file


def test_reply_coder_inbox_defaults_sender_to_auth_role_not_coder(tmp_path, monkeypatch):
    import reels_routes
    _seed_inbox(tmp_path, monkeypatch)
    resp = asyncio.run(reels_routes.api_reply_coder_inbox(
        "ci_test_attr",
        _FakeReplyRequest({"body": "Agent note without explicit from"}, "channel:taaraf"),
    ))
    assert resp.status_code == 201
    data = json.loads(resp.body.decode("utf-8"))
    assert data["reply"]["from"] == "channel:taaraf"
    assert data["reply"]["auth_role"] == "channel:taaraf"


def test_reply_coder_inbox_blocks_non_master_spoofing_coder(tmp_path, monkeypatch):
    import reels_routes
    _seed_inbox(tmp_path, monkeypatch)
    for spoof in ("Coder", "coder", "  CoDeR  "):
        resp = asyncio.run(reels_routes.api_reply_coder_inbox(
            "ci_test_attr",
            _FakeReplyRequest({"from": spoof, "body": "Spoof attempt"}, "channel:unsealedtombs"),
        ))
        assert resp.status_code == 403
        data = json.loads(resp.body.decode("utf-8"))
        assert data["error_code"] == "SENDER_FORBIDDEN"


def test_reply_coder_inbox_preserves_explicit_agent_sender_and_auth_role(tmp_path, monkeypatch):
    import reels_routes
    _seed_inbox(tmp_path, monkeypatch)
    resp = asyncio.run(reels_routes.api_reply_coder_inbox(
        "ci_test_attr",
        _FakeReplyRequest({"from": "muse", "body": "Follow-up from muse"}, "channel:taaraf"),
    ))
    assert resp.status_code == 201
    data = json.loads(resp.body.decode("utf-8"))
    assert data["reply"]["from"] == "muse"
    assert data["reply"]["auth_role"] == "channel:taaraf"


def test_reply_coder_inbox_allows_master_coder_and_defaults_to_mohamed(tmp_path, monkeypatch):
    import reels_routes
    _seed_inbox(tmp_path, monkeypatch)
    r1 = asyncio.run(reels_routes.api_reply_coder_inbox(
        "ci_test_attr",
        _FakeReplyRequest({"from": "Coder", "body": "Deployed fix"}, "mohamed"),
    ))
    assert r1.status_code == 201
    d1 = json.loads(r1.body.decode("utf-8"))
    assert d1["reply"]["from"] == "Coder"
    assert d1["reply"]["auth_role"] == "mohamed"

    r2 = asyncio.run(reels_routes.api_reply_coder_inbox(
        "ci_test_attr",
        _FakeReplyRequest({"body": "Master note without from"}, "mohamed"),
    ))
    assert r2.status_code == 201
    d2 = json.loads(r2.body.decode("utf-8"))
    assert d2["reply"]["from"] == "mohamed"
    assert d2["reply"]["auth_role"] == "mohamed"

