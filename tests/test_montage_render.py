"""Tests for FFmpeg proxy and dual-aspect 9:16/16:9 final montage renderer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import montage_render
import montage_store


def _make_multitone_mp4(
    path: str,
    *,
    width: int = 1280,
    height: int = 720,
    duration: float = 3.5,
    color: str = "navy",
    tone_expr: str = "0.5*sin(2*PI*440*t)",
    fps: int = 25,
    rotation: int | None = None,
    with_audio: bool = True,
) -> str:
    base = f"{path}.base.mp4" if rotation is not None else path
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:r={fps}:d={duration}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"aevalsrc='{tone_expr}':s=48000:d={duration}", "-ac", "2"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast"]
    if with_audio:
        cmd += ["-c:a", "aac", "-b:a", "128k"]
    cmd += ["-shortest", base]
    subprocess.run(cmd, check=True)

    if rotation is not None:
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-display_rotation:v:0", str(rotation),
                "-i", base,
                "-c", "copy",
                path,
            ],
            check=True,
        )
        os.unlink(base)
    return path


def _make_split_color_mp4(path: str, *, width: int = 640, height: int = 360, duration: float = 1.0) -> str:
    """Left half pure red, right half pure blue."""
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=red:s={width // 2}x{height}:r=30:d={duration}",
            "-f", "lavfi", "-i", f"color=c=blue:s={width // 2}x{height}:r=30:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}",
            "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
            "-map", "[v]", "-map", "2:a",
            "-ac", "2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac",
            "-shortest",
            path,
        ],
        check=True,
    )
    return path


def _ffprobe_streams(path: str) -> tuple[dict, dict | None, float]:
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-print_format", "json",
            "-show_format", "-show_streams",
            path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    streams = data["streams"]
    v = next(s for s in streams if s["codec_type"] == "video")
    a = next((s for s in streams if s["codec_type"] == "audio"), None)
    dur = float(data["format"]["duration"])
    return v, a, dur


def _parse_fps(rate_str: str) -> float:
    num, den = rate_str.split("/")
    return float(num) / float(den)


def _sample_center_rgb(video_path: str, t_sec: float = 0.2) -> tuple[int, int, int]:
    proc = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-ss", str(t_sec), "-i", video_path,
            "-frames:v", "1",
            "-vf", "crop=2:2:(iw-2)/2:(ih-2)/2",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    data = proc.stdout
    return data[0], data[1], data[2]


def test_render_proxy_and_final_dual_aspect_with_metrics_and_sidecars(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Dual Aspect Montage", storage=storage)
    job_id = job["job_id"]

    take1_path = _make_multitone_mp4(
        str(tmp_path / "take1.mp4"),
        width=1280,
        height=720,
        duration=3.5,
        color="navy",
        tone_expr="0.5*sin(2*PI*440*t)*(between(t,0.0,1.1)+between(t,1.2,2.4)+between(t,2.5,3.4))",
        fps=25,
        rotation=90,
    )
    take2_path = _make_multitone_mp4(
        str(tmp_path / "take2.mp4"),
        width=1280,
        height=720,
        duration=3.0,
        color="darkgreen",
        tone_expr="0.5*sin(2*PI*660*t)*between(t,0.2,2.3)",
        fps=30,
    )

    t1 = montage_store.add_take(job_id, "take1.mp4", take1_path, storage=storage)
    t2 = montage_store.add_take(job_id, "take2.mp4", take2_path, storage=storage)

    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16", "16:9"],
        "audio": {
            "normalize_lufs": -14.0,
            "true_peak_db": -1.5,
            "crossfade_ms": 25,
        },
        "clips": [
            {
                "clip_id": "c1",
                "take_id": t1["take_id"],
                "in_sec": 0.0,
                "out_sec": 1.0,
                "crop_9_16": {"x": 0.5, "y": 0.5},
                "crop_16_9": {"x": 0.5, "y": 0.5},
            },
            {
                "clip_id": "c2",
                "take_id": t1["take_id"],
                "in_sec": 2.5,
                "out_sec": 3.4,
                "crop_9_16": {"x": 0.3, "y": 0.5},
                "crop_16_9": {"x": 0.5, "y": 0.4},
            },
            {
                "clip_id": "c3",
                "take_id": t2["take_id"],
                "in_sec": 0.3,
                "out_sec": 1.8,
                "crop_9_16": {"x": 0.6, "y": 0.5},
                "crop_16_9": {"x": 0.5, "y": 0.5},
            },
        ],
        "dropped": [
            {"take_id": t1["take_id"], "in_sec": 1.2, "out_sec": 2.4, "reason": "false_start"},
            {"take_id": t2["take_id"], "in_sec": 2.3, "out_sec": 3.0, "reason": "dead_air"},
        ],
        "captions": [
            {"word": "ازيكم", "take_id": t1["take_id"], "src_start": 0.1, "src_end": 0.45, "verified_text": "ازيكم", "confidence": 0.95},
            {"word": "غلط", "take_id": t1["take_id"], "src_start": 1.4, "src_end": 1.8, "verified_text": "غلط", "confidence": 0.8},
            {"word": "عاملين", "take_id": t1["take_id"], "src_start": 2.6, "src_end": 3.0, "verified_text": "عاملين", "confidence": 0.9},
            {"word": "ايه", "take_id": t2["take_id"], "src_start": 0.45, "src_end": 0.8, "verified_text": "ايه", "confidence": 0.92},
            {"word": "النهاردة", "take_id": t2["take_id"], "src_start": 0.9, "src_end": 1.5, "verified_text": "النهاردة", "confidence": 0.97},
        ],
    }
    montage_store.save_edl_version(job_id, edl, storage=storage)

    expected_dur = (1.0 - 0.0) + (3.4 - 2.5) + (1.8 - 0.3) - 0.025 * 2

    proxy_events: list[tuple[int, str, str]] = []
    proxy_res = montage_render.render_montage(
        job_id,
        mode="proxy",
        storage=storage,
        on_progress=lambda pct, stage, msg: proxy_events.append((pct, stage, msg)),
    )
    assert proxy_res["mode"] == "proxy"
    assert proxy_events and proxy_events[-1][0] == 100
    assert [e[0] for e in proxy_events] == sorted(e[0] for e in proxy_events)

    job_after_proxy = montage_store.load_job(job_id, storage=storage)
    assert job_after_proxy["proxy_edl_revision"] == 1
    assert job_after_proxy["status"] == "proxy_ready"
    assert job_after_proxy["approved_edl_revision"] is None

    for rel, exp_w, exp_h in [
        ("proxy/proxy_9x16.mp4", 540, 960),
        ("proxy/proxy_16x9.mp4", 960, 540),
    ]:
        p = storage.get_local_path(f"{job_id}/{rel}")
        assert os.path.isfile(p)
        v, a, dur = _ffprobe_streams(p)
        assert int(v["width"]) == exp_w
        assert int(v["height"]) == exp_h
        assert _parse_fps(v["avg_frame_rate"]) == pytest.approx(30.0, abs=0.1)
        assert v["pix_fmt"] == "yuv420p"
        assert a is not None
        assert dur == pytest.approx(expected_dur, abs=0.08)

    final_events: list[tuple[int, str, str]] = []
    final_res = montage_render.render_montage(
        job_id,
        mode="final",
        storage=storage,
        on_progress=lambda pct, stage, msg: final_events.append((pct, stage, msg)),
    )
    assert final_res["mode"] == "final"
    assert final_events and final_events[-1][0] == 100

    for rel, exp_w, exp_h in [
        ("output/final_9x16.mp4", 1080, 1920),
        ("output/final_16x9.mp4", 1920, 1080),
    ]:
        p = storage.get_local_path(f"{job_id}/{rel}")
        assert os.path.isfile(p)
        v, a, dur = _ffprobe_streams(p)
        assert int(v["width"]) == exp_w
        assert int(v["height"]) == exp_h
        assert _parse_fps(v["avg_frame_rate"]) == pytest.approx(30.0, abs=0.1)
        assert v["pix_fmt"] == "yuv420p"
        assert a is not None
        assert dur == pytest.approx(expected_dur, abs=0.08)

    srt_text = open(storage.get_local_path(f"{job_id}/output/captions.srt"), encoding="utf-8").read()
    vtt_text = open(storage.get_local_path(f"{job_id}/output/captions.vtt"), encoding="utf-8").read()
    ass_text = open(storage.get_local_path(f"{job_id}/output/captions.ass"), encoding="utf-8").read()
    ass_9x16_text = open(storage.get_local_path(f"{job_id}/output/captions_9x16.ass"), encoding="utf-8").read()
    ass_16x9_text = open(storage.get_local_path(f"{job_id}/output/captions_16x9.ass"), encoding="utf-8").read()
    assert "PlayResX: 1080" in ass_text and "PlayResY: 1920" in ass_text
    assert "PlayResX: 1080" in ass_9x16_text and "PlayResY: 1920" in ass_9x16_text
    assert "PlayResX: 1920" in ass_16x9_text and "PlayResY: 1080" in ass_16x9_text
    for word in ("ازيكم", "عاملين", "ايه", "النهاردة"):
        assert word.encode("utf-8") in srt_text.encode("utf-8")
        assert word.encode("utf-8") in vtt_text.encode("utf-8")
        assert word.encode("utf-8") in ass_text.encode("utf-8")
        assert word.encode("utf-8") in ass_9x16_text.encode("utf-8")
        assert word.encode("utf-8") in ass_16x9_text.encode("utf-8")
    assert "غلط" not in srt_text
    assert "غلط" not in vtt_text
    assert vtt_text.startswith("WEBVTT\n")

    metrics_path = storage.get_local_path(f"{job_id}/output/metrics.json")
    metrics = json.loads(open(metrics_path, encoding="utf-8").read())
    assert metrics["render_sec_per_output_min"] > 0
    assert metrics["encode_sec"] > 0
    assert metrics["output_duration_sec"] == pytest.approx(expected_dur, abs=0.08)
    assert metrics["input_duration_sec"] == pytest.approx(6.5, abs=0.15)
    assert metrics["dead_air_removed_sec"] == pytest.approx(0.7, abs=0.01)
    assert metrics["encoder"] in ("h264_nvenc", "libx264")
    assert "timestamp_kind" in metrics
    assert metrics["caption_sync"]["passed"] is True
    assert metrics["caption_sync"]["on_speech_ratio"] >= 0.90

    job_after_final = montage_store.load_job(job_id, storage=storage)
    assert job_after_final["status"] == "rendered"
    assert job_after_final["status"] != "published"
    assert "9:16" in job_after_final["final_files"]
    assert "16:9" in job_after_final["final_files"]
    assert "captions_9x16_ass" in job_after_final["final_files"]
    assert "captions_16x9_ass" in job_after_final["final_files"]
    assert job_after_final["final_files"]["captions_9x16_ass"]["rel_path"] == "output/captions_9x16.ass"
    assert job_after_final["final_files"]["captions_16x9_ass"]["rel_path"] == "output/captions_16x9.ass"
    assert job_after_final["metrics"]["render_sec_per_output_min"] > 0
    assert job_after_final["metrics"]["proxy"]["render_sec_per_output_min"] > 0


def test_render_single_clip_silent_take_and_libx264_fallback(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Silent Single Clip", storage=storage)
    job_id = job["job_id"]

    silent_path = _make_multitone_mp4(
        str(tmp_path / "silent.mp4"),
        width=640,
        height=360,
        duration=1.5,
        color="purple",
        with_audio=False,
    )
    t1 = montage_store.add_take(job_id, "silent.mp4", silent_path, storage=storage)
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25},
        "clips": [{"clip_id": "c1", "take_id": t1["take_id"], "in_sec": 0.0, "out_sec": 1.5}],
        "dropped": [],
        "captions": [],
    }
    montage_store.save_edl_version(job_id, edl, storage=storage)

    with mock.patch("montage_render._probe_nvenc_available", return_value=False):
        res = montage_render.render_montage(job_id, mode="final", storage=storage)

    assert res["metrics"]["encoder"] == "libx264"
    out_path = storage.get_local_path(f"{job_id}/output/final_9x16.mp4")
    v, a, dur = _ffprobe_streams(out_path)
    assert int(v["width"]) == 1080
    assert int(v["height"]) == 1920
    assert _parse_fps(v["avg_frame_rate"]) == pytest.approx(30.0, abs=0.1)
    assert v["pix_fmt"] == "yuv420p"
    assert a is not None
    assert int(a["sample_rate"]) == 48000
    assert dur == pytest.approx(1.5, abs=0.08)
    assert not storage.exists(f"{job_id}/output/final_16x9.mp4")


def test_render_respects_crop_offset_and_special_chars_in_ass_path(tmp_path):
    tricky_dir = tmp_path / "dir [a,b]; c'd:e"
    tricky_dir.mkdir(parents=True)
    tricky_ass = tricky_dir / "cap,test [1]'x.ass"
    tricky_ass.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Noto Naskh Arabic,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,2,1,2,10,10,10,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:00.50,Default,,0,0,0,,يمين\n",
        encoding="utf-8",
    )
    esc = montage_render._escape_ffmpeg_filter_path(str(tricky_ass))
    esc_proc = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=320x180:r=10:d=0.5",
            "-filter_complex", f"[0:v]ass={esc}[v]",
            "-map", "[v]", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
    )
    assert esc_proc.returncode == 0, esc_proc.stderr

    storage = montage_store.LocalMontageStorage(str(tricky_dir / "store"))
    job = montage_store.create_job("Crop Offset", storage=storage)
    job_id = job["job_id"]

    split_path = _make_split_color_mp4(str(tmp_path / "split.mp4"))
    t1 = montage_store.add_take(job_id, "split.mp4", split_path, storage=storage)

    edl_left = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 0},
        "clips": [{
            "clip_id": "c1",
            "take_id": t1["take_id"],
            "in_sec": 0.0,
            "out_sec": 0.8,
            "crop_9_16": {"x": 0.0, "y": 0.5},
        }],
        "dropped": [],
        "captions": [
            {"word": "يمين", "take_id": t1["take_id"], "src_start": 0.1, "src_end": 0.5, "confidence": 0.9},
        ],
    }
    montage_store.save_edl_version(job_id, edl_left, storage=storage)
    montage_render.render_montage(job_id, mode="proxy", storage=storage)
    left_rgb = _sample_center_rgb(storage.get_local_path(f"{job_id}/proxy/proxy_9x16.mp4"))
    assert left_rgb[0] > 180 and left_rgb[2] < 60

    edl_right = dict(edl_left)
    edl_right["clips"] = [{
        "clip_id": "c1",
        "take_id": t1["take_id"],
        "in_sec": 0.0,
        "out_sec": 0.8,
        "crop_9_16": {"x": 1.0, "y": 0.5},
    }]
    montage_store.save_edl_version(job_id, edl_right, storage=storage)
    montage_render.render_montage(job_id, mode="proxy", storage=storage)
    right_rgb = _sample_center_rgb(storage.get_local_path(f"{job_id}/proxy/proxy_9x16.mp4"))
    assert right_rgb[2] > 180 and right_rgb[0] < 60


def test_proxy_rerender_invalidates_prior_approval(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Re-render Approval", storage=storage)
    job_id = job["job_id"]

    path = _make_multitone_mp4(str(tmp_path / "t.mp4"), width=640, height=360, duration=1.0)
    t1 = montage_store.add_take(job_id, "t.mp4", path, storage=storage)
    montage_store.save_edl_version(
        job_id,
        {
            "edl_version": 1,
            "aspect_outputs": ["9:16"],
            "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25},
            "clips": [{"clip_id": "c1", "take_id": t1["take_id"], "in_sec": 0.0, "out_sec": 1.0}],
            "dropped": [],
            "captions": [],
        },
        storage=storage,
    )
    montage_render.render_montage(job_id, mode="proxy", storage=storage)
    approved = montage_store.approve_proxy(job_id, reviewer="mohamed", storage=storage)
    assert approved["approved_edl_revision"] == 1

    montage_render.render_montage(job_id, mode="proxy", storage=storage)
    after = montage_store.load_job(job_id, storage=storage)
    assert after["approved_edl_revision"] is None
    assert after["proxy_approval"] is None
    assert after["proxy_edl_revision"] == 1


def test_render_rejects_invalid_mode_and_empty_clips(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Invalid Render", storage=storage)
    job_id = job["job_id"]
    with pytest.raises(ValueError, match="INVALID_RENDER_MODE"):
        montage_render.render_montage(job_id, mode="publish", storage=storage)  # type: ignore[arg-type]

    montage_store.save_edl_version(
        job_id,
        {
            "edl_version": 1,
            "aspect_outputs": ["9:16"],
            "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25},
            "clips": [],
            "dropped": [],
            "captions": [],
        },
        storage=storage,
    )
    with pytest.raises(ValueError, match="NO_CLIPS_IN_EDL"):
        montage_render.render_montage(job_id, mode="proxy", storage=storage)


def test_atomic_job_updates_preserve_concurrent_edl_and_approval(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Atomic Update", storage=storage)
    job_id = job["job_id"]

    # Simulate a concurrent EDL revision bump and approval before update_job runs.
    storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"fake")
    montage_store.record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={"9:16": {"rel_path": "proxy/proxy_9x16.mp4"}},
        status="proxy_ready",
        metrics={"encode_sec": 0.5, "render_sec_per_output_min": 5.0},
        storage=storage,
    )
    updated_proxy = montage_store.load_job(job_id, storage=storage)
    assert updated_proxy["status"] == "proxy_ready"
    assert updated_proxy["metrics"]["proxy"]["encode_sec"] == 0.5
    assert updated_proxy["approved_edl_revision"] is None

    # Record EDL v1 + approve, then bump to v2 via update_job path preservation check.
    def _simulate_final_write(doc: dict) -> dict:
        prev_metrics = doc.get("metrics") if isinstance(doc.get("metrics"), dict) else {}
        doc["status"] = "rendered"
        doc["metrics"] = {"encode_sec": 1.2, "proxy": prev_metrics["proxy"]}
        return doc

    montage_store.update_job(
        job_id,
        lambda d: {**d, "edl_revision": 2, "approved_edl_revision": 2},
        storage=storage,
    )
    after_final = montage_store.update_job(job_id, _simulate_final_write, storage=storage)
    assert after_final["edl_revision"] == 2
    assert after_final["approved_edl_revision"] == 2
    assert after_final["status"] == "rendered"
    assert after_final["metrics"]["proxy"]["encode_sec"] == 0.5

    # Concurrent EDL bump to rev 3 before record_proxy_rendered(rev=2) must NOT be clobbered.
    montage_store.update_job(job_id, lambda d: {**d, "edl_revision": 3}, storage=storage)
    after_stale_proxy = montage_store.record_proxy_rendered(
        job_id,
        proxy_edl_revision=2,
        files={"9:16": {"rel_path": "proxy/proxy_9x16.mp4"}},
        status="proxy_ready",
        metrics={"encode_sec": 0.7, "render_sec_per_output_min": 7.0},
        storage=storage,
    )
    assert after_stale_proxy["edl_revision"] == 3
    assert after_stale_proxy["proxy_edl_revision"] == 2
    assert after_stale_proxy["approved_edl_revision"] is None
    assert after_stale_proxy["status"] == "proxy_ready"
    assert after_stale_proxy["metrics"]["proxy"]["encode_sec"] == 0.7


def test_apply_final_preserves_status_when_edl_advanced_mid_render(tmp_path):
    # Direct helper check: stale revision records final_edl_revision without flipping status or clobbering files/metrics.
    stale_doc = {
        "job_id": "mt_000000000001",
        "edl_revision": 2,
        "status": "proxy_ready",
        "final_files": {},
        "metrics": {"proxy": {"encode_sec": 0.4}},
    }
    res_stale = montage_render._apply_final_result(
        stale_doc,
        edl_revision=1,
        final_files={"9:16": {"rel_path": "output/final_9x16.mp4"}},
        metrics={"encode_sec": 1.1},
    )
    assert res_stale["final_edl_revision"] == 1
    assert res_stale["status"] == "proxy_ready"
    assert res_stale["final_files"] == {}
    assert res_stale["metrics"] == {"proxy": {"encode_sec": 0.4}}

    # End-to-end render_montage check when edl_revision advances mid-render + queue attach/detach hook check.
    import job_queue

    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Stale Final Render", storage=storage)
    job_id = job["job_id"]
    vid = _make_multitone_mp4(str(tmp_path / "t.mp4"), width=640, height=360, duration=1.0)
    t1 = montage_store.add_take(job_id, "t.mp4", vid, storage=storage)
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25},
        "clips": [{"clip_id": "c1", "take_id": t1["take_id"], "in_sec": 0.0, "out_sec": 1.0}],
        "dropped": [],
        "captions": [],
    }
    montage_store.save_edl_version(job_id, edl, storage=storage)
    storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"proxy")
    montage_store.record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={"9:16": {"rel_path": "proxy/proxy_9x16.mp4"}},
        status="proxy_ready",
        metrics={"encode_sec": 0.3},
        storage=storage,
    )

    orig_eval = montage_render.montage_edl.evaluate_caption_sync
    attached: list[str] = []
    detached: list[str] = []

    def _bump_edl_mid_render(*args, **kwargs):
        montage_store.update_job(job_id, lambda d: {**d, "edl_revision": 2}, storage=storage)
        return orig_eval(*args, **kwargs)

    with (
        mock.patch("montage_render._probe_nvenc_available", return_value=False),
        mock.patch.object(montage_render.montage_edl, "evaluate_caption_sync", side_effect=_bump_edl_mid_render),
        mock.patch.object(job_queue.queue, "attach_process", side_effect=lambda qid, _proc: attached.append(qid)),
        mock.patch.object(job_queue.queue, "detach_process", side_effect=lambda qid: detached.append(qid)),
    ):
        result = montage_render.render_montage(
            job_id,
            mode="final",
            storage=storage,
            job_id_queue="q_test_render",
        )

    assert attached == ["q_test_render"]
    assert detached == ["q_test_render"]
    assert result["final_edl_revision"] == 1
    assert result["status"] == "proxy_ready"
    after = montage_store.load_job(job_id, storage=storage)
    assert after["edl_revision"] == 2
    assert after["final_edl_revision"] == 1
    assert after["status"] == "proxy_ready"
    assert after["final_files"] == {}
    assert after["metrics"]["proxy"]["encode_sec"] == 0.3


def test_multiclip_subframe_crossfade_keeps_video_audio_synced_and_first_caption_anchored(tmp_path):
    """Regression: crossfade_ms=25 (< 1/30s) across 4+ clips must not reset xfade PTS or truncate video."""
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Subframe Crossfade Sync", storage=storage)
    job_id = job["job_id"]

    take_path = _make_multitone_mp4(
        str(tmp_path / "take_multi.mp4"),
        width=640,
        height=360,
        duration=12.0,
        color="darkblue",
        tone_expr="0.4*sin(2*PI*440*t)",
        fps=30,
    )
    t1 = montage_store.add_take(job_id, "take_multi.mp4", take_path, storage=storage)

    # Use non-frame-aligned clip bounds that previously left last frame < offset with 25ms crossfade.
    raw_clips = [
        ("c1", 0.168, 4.280),
        ("c2", 4.559, 7.490),
        ("c3", 7.792, 9.425),
        ("c4", 9.669, 11.785),
    ]
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25},
        "clips": [
            {"clip_id": cid, "take_id": t1["take_id"], "in_sec": s, "out_sec": e}
            for cid, s, e in raw_clips
        ],
        "dropped": [],
        "captions": [
            {"word": "اول", "take_id": t1["take_id"], "src_start": 0.168, "src_end": 0.60, "verified_text": "اول", "confidence": 0.9},
            {"word": "كليب", "take_id": t1["take_id"], "src_start": 0.60, "src_end": 1.10, "verified_text": "كليب", "confidence": 0.9},
            {"word": "تاني", "take_id": t1["take_id"], "src_start": 4.60, "src_end": 5.20, "verified_text": "تاني", "confidence": 0.9},
            {"word": "تالت", "take_id": t1["take_id"], "src_start": 7.90, "src_end": 8.50, "verified_text": "تالت", "confidence": 0.9},
        ],
    }
    montage_store.save_edl_version(job_id, edl, storage=storage)

    res = montage_render.render_montage(job_id, mode="proxy", storage=storage)
    out_path = storage.get_local_path(f"{job_id}/proxy/proxy_9x16.mp4")
    v, a, _fmt_dur = _ffprobe_streams(out_path)
    assert a is not None

    expected_frames = sum(max(1, int(round((e - s) * 30))) for _, s, e in raw_clips) - (len(raw_clips) - 1)
    expected_dur = expected_frames / 30.0
    v_dur = float(v["duration"])
    a_dur = float(a["duration"])
    nb_frames = int(v["nb_frames"])

    assert abs(v_dur - a_dur) <= 0.25
    assert v_dur == pytest.approx(expected_dur, abs=0.10)
    assert nb_frames == pytest.approx(expected_frames, abs=2)

    m = res["metrics"]
    assert m["video_duration_sec"] == pytest.approx(v_dur, abs=0.01)
    assert m["audio_duration_sec"] == pytest.approx(a_dur, abs=0.01)
    pa = m["per_aspect"]["9:16"]
    assert pa["video_duration_sec"] == pytest.approx(v_dur, abs=0.01)
    assert pa["audio_duration_sec"] == pytest.approx(a_dur, abs=0.01)
    assert pa["video_frames"] == nb_frames

    projected = montage_render.montage_edl.project_captions(edl)
    assert projected[0]["clip_id"] == "c1"
    assert projected[0]["word"] == "اول"
    assert projected[0]["timeline_start"] == pytest.approx(0.0, abs=0.01)


def test_validate_rendered_av_sync_rejects_mismatch_and_truncation():
    with pytest.raises(RuntimeError, match="A/V duration mismatch"):
        montage_render._validate_rendered_av_sync(
            {
                "has_video": True,
                "has_audio": True,
                "video_duration_sec": 4.567,
                "audio_duration_sec": 24.623,
                "format_duration_sec": 24.623,
                "video_frames": 137,
            },
            expected_dur=24.623,
            mode="proxy",
            aspect="9:16",
        )

    with pytest.raises(RuntimeError, match="video truncated"):
        montage_render._validate_rendered_av_sync(
            {
                "has_video": True,
                "has_audio": True,
                "video_duration_sec": 4.567,
                "audio_duration_sec": 4.567,
                "format_duration_sec": 4.567,
                "video_frames": 137,
            },
            expected_dur=24.623,
            mode="proxy",
            aspect="9:16",
        )

    montage_render._validate_rendered_av_sync(
        {
            "has_video": True,
            "has_audio": True,
            "video_duration_sec": 24.533,
            "audio_duration_sec": 24.550,
            "format_duration_sec": 24.550,
            "video_frames": 736,
        },
        expected_dur=24.533,
        mode="proxy",
        aspect="9:16",
    )


def _parse_ts_sec(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    assert len(parts) == 3, f"Invalid timestamp: {ts}"
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def _extract_caption_spans(text: str, fmt: str) -> list[tuple[float, float]]:
    import re

    spans: list[tuple[float, float]] = []
    if fmt == "ass":
        for line in text.splitlines():
            if line.startswith("Dialogue:"):
                fields = line.split(",", 9)
                spans.append((_parse_ts_sec(fields[1]), _parse_ts_sec(fields[2])))
    else:
        for match in re.finditer(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})", text):
            spans.append((_parse_ts_sec(match.group(1)), _parse_ts_sec(match.group(2))))
    return spans


def test_clamp_caption_words_trims_tail_and_drops_post_end():
    words = [
        {"word": "Hello", "timeline_start": 0.1, "timeline_end": 0.5},
        {"word": "Stay", "timeline_start": 24.1, "timeline_end": 24.4},
        {"word": "safe.", "timeline_start": 24.4, "timeline_end": 24.87},
        {"word": "ghost", "timeline_start": 24.6, "timeline_end": 24.9},
    ]
    clamped = montage_render._clamp_caption_words(words, 24.504)
    assert [w["word"] for w in clamped] == ["Hello", "Stay", "safe."]
    assert clamped[-1]["timeline_start"] == pytest.approx(24.4)
    assert clamped[-1]["timeline_end"] == pytest.approx(24.50)
    assert clamped[-1]["timeline_start"] < clamped[-1]["timeline_end"]


def test_final_caption_sidecars_never_exceed_rendered_video_duration(tmp_path):
    """Regression: last caption extending past actual ffprobe video duration must be clamped in ASS/SRT/VTT."""
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Caption Tail Clamp", storage=storage)
    job_id = job["job_id"]

    take_path = _make_multitone_mp4(
        str(tmp_path / "take_clamp.mp4"),
        width=640,
        height=360,
        duration=4.0,
        color="teal",
        tone_expr="0.4*sin(2*PI*440*t)",
        fps=30,
    )
    t1 = montage_store.add_take(job_id, "take_clamp.mp4", take_path, storage=storage)

    # Multiple clips with 100ms crossfade where the raw last caption runs past the rendered timeline.
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16", "16:9"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 100},
        "clips": [
            {"clip_id": "c1", "take_id": t1["take_id"], "in_sec": 0.0, "out_sec": 1.0},
            {"clip_id": "c2", "take_id": t1["take_id"], "in_sec": 1.0, "out_sec": 2.0},
            {"clip_id": "c3", "take_id": t1["take_id"], "in_sec": 2.0, "out_sec": 3.0},
        ],
        "dropped": [],
        "captions": [
            {"word": "First", "take_id": t1["take_id"], "src_start": 0.1, "src_end": 0.5, "verified_text": "First", "confidence": 0.95},
            {"word": "Stay", "take_id": t1["take_id"], "src_start": 2.2, "src_end": 2.5, "verified_text": "Stay", "confidence": 0.95},
            {"word": "safe.", "take_id": t1["take_id"], "src_start": 2.5, "src_end": 3.0, "verified_text": "safe.", "confidence": 0.95},
        ],
    }
    montage_store.save_edl_version(job_id, edl, storage=storage)

    # Inject a simulated overshoot matching the 24.87s vs 24.50s bug report (0.37s past video end).
    orig_project = montage_render.montage_edl.project_captions

    def _overshoot_project(validated_edl):
        words = orig_project(validated_edl)
        words[-1] = dict(words[-1], timeline_end=round(words[-1]["timeline_end"] + 0.37, 3))
        return words

    with (
        mock.patch("montage_render._probe_nvenc_available", return_value=False),
        mock.patch.object(montage_render.montage_edl, "project_captions", side_effect=_overshoot_project),
    ):
        montage_render.render_montage(job_id, mode="final", storage=storage)

    v9, _, _ = _ffprobe_streams(storage.get_local_path(f"{job_id}/output/final_9x16.mp4"))
    v16, _, _ = _ffprobe_streams(storage.get_local_path(f"{job_id}/output/final_16x9.mp4"))
    dur_9 = float(v9["duration"])
    dur_16 = float(v16["duration"])
    shared_limit = min(dur_9, dur_16)

    for rel, fmt, max_dur in [
        ("output/captions.srt", "srt", shared_limit),
        ("output/captions.vtt", "vtt", shared_limit),
        ("output/captions.ass", "ass", shared_limit),
        ("output/captions_9x16.ass", "ass", dur_9),
        ("output/captions_16x9.ass", "ass", dur_16),
    ]:
        content = open(storage.get_local_path(f"{job_id}/{rel}"), encoding="utf-8").read()
        spans = _extract_caption_spans(content, fmt)
        assert spans, f"No caption spans found in {rel}"
        for start, end in spans:
            assert start < end, f"Invalid span {start} >= {end} in {rel}"
            assert end <= max_dur + 1e-6, f"Caption end {end} exceeds video duration {max_dur} in {rel}"
