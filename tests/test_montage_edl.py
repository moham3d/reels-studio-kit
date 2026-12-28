"""Tests for montage EDL validation, timeline word projection, SRT/VTT/ASS export, and sync gate."""

from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import montage_edl


def _make_speech_bursts_wav(path: str, *, duration: float = 4.0) -> str:
    """Create a synthetic 16 kHz mono WAV with audible bursts at [0.0..0.9] and [2.0..2.9]."""
    expr = "0.5*sin(2*PI*440*t)*(between(t,0.0,0.9)+between(t,2.0,2.9))"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=16000:d={duration}",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            path,
        ],
        check=True,
    )
    return path


def _valid_base_edl() -> dict:
    return {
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
                "take_id": "t1",
                "in_sec": 0.0,
                "out_sec": 1.2,
                "crop_9_16": {"x": 0.5, "y": 0.5},
                "crop_16_9": {"x": 0.5, "y": 0.5},
            },
        ],
        "dropped": [],
        "captions": [
            {
                "word": "ازيكم",
                "take_id": "t1",
                "src_start": 0.1,
                "src_end": 0.4,
                "verified_text": "ازيكم",
                "confidence": 0.92,
            },
        ],
    }


def test_validate_edl_rejects_out_of_bounds_and_unknown_take():
    takes_by_id = {"t1": {"take_id": "t1", "duration_sec": 3.0}}

    valid = _valid_base_edl()
    checked = montage_edl.validate_edl(valid, takes_by_id)
    assert checked["edl_version"] == 1
    assert checked["clips"][0]["out_sec"] == 1.2

    oob_edl = _valid_base_edl()
    oob_edl["clips"][0]["out_sec"] = 3.5
    with pytest.raises(montage_edl.EdlValidationError) as exc_oob:
        montage_edl.validate_edl(oob_edl, takes_by_id)
    assert "clips[0].out_sec" in exc_oob.value.field
    assert "clips[0].out_sec" in str(exc_oob.value)

    bad_take_edl = _valid_base_edl()
    bad_take_edl["clips"][0]["take_id"] = "missing_take"
    with pytest.raises(montage_edl.EdlValidationError) as exc_take:
        montage_edl.validate_edl(bad_take_edl, takes_by_id)
    assert "clips[0].take_id" in exc_take.value.field
    assert "clips[0].take_id" in str(exc_take.value)

    bad_ver = _valid_base_edl()
    bad_ver["edl_version"] = 2
    with pytest.raises(montage_edl.EdlValidationError) as exc_ver:
        montage_edl.validate_edl(bad_ver, takes_by_id)
    assert "edl_version" in exc_ver.value.field

    bool_ver = _valid_base_edl()
    bool_ver["edl_version"] = True
    with pytest.raises(montage_edl.EdlValidationError) as exc_bool:
        montage_edl.validate_edl(bool_ver, takes_by_id)
    assert "edl_version" in exc_bool.value.field

    bad_aspect = _valid_base_edl()
    bad_aspect["aspect_outputs"] = ["4:5"]
    with pytest.raises(montage_edl.EdlValidationError) as exc_aspect:
        montage_edl.validate_edl(bad_aspect, takes_by_id)
    assert "aspect_outputs" in exc_aspect.value.field

    bad_cf = _valid_base_edl()
    bad_cf["audio"]["crossfade_ms"] = 120
    with pytest.raises(montage_edl.EdlValidationError) as exc_cf:
        montage_edl.validate_edl(bad_cf, takes_by_id)
    assert "audio.crossfade_ms" in exc_cf.value.field

    bad_crop = _valid_base_edl()
    bad_crop["clips"][0]["crop_9_16"] = {"x": 1.2, "y": 0.5}
    with pytest.raises(montage_edl.EdlValidationError) as exc_crop:
        montage_edl.validate_edl(bad_crop, takes_by_id)
    assert "clips[0].crop_9_16" in exc_crop.value.field

    bad_drop = _valid_base_edl()
    bad_drop["dropped"] = [{"take_id": "t1", "in_sec": 1.5, "out_sec": 2.0, "reason": "bored"}]
    with pytest.raises(montage_edl.EdlValidationError) as exc_drop:
        montage_edl.validate_edl(bad_drop, takes_by_id)
    assert "dropped[0].reason" in exc_drop.value.field

    bad_conf = _valid_base_edl()
    bad_conf["captions"][0]["confidence"] = 1.5
    with pytest.raises(montage_edl.EdlValidationError) as exc_conf:
        montage_edl.validate_edl(bad_conf, takes_by_id)
    assert "captions[0].confidence" in exc_conf.value.field

    bad_cap_bounds = _valid_base_edl()
    bad_cap_bounds["captions"][0]["src_end"] = 3.2
    with pytest.raises(montage_edl.EdlValidationError) as exc_cap:
        montage_edl.validate_edl(bad_cap_bounds, takes_by_id)
    assert "captions[0].src_end" in exc_cap.value.field

    dup_clip = _valid_base_edl()
    dup_clip["clips"].append(dict(dup_clip["clips"][0]))
    with pytest.raises(montage_edl.EdlValidationError) as exc_dup:
        montage_edl.validate_edl(dup_clip, takes_by_id)
    assert "clips[1].clip_id" in exc_dup.value.field


def test_project_captions_remaps_across_dropped_take_and_crossfade():
    takes_by_id = {
        "t1": {"take_id": "t1", "duration_sec": 5.0},
        "t2": {"take_id": "t2", "duration_sec": 4.0},
    }
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16", "16:9"],
        "audio": {
            "normalize_lufs": -14.0,
            "true_peak_db": -1.5,
            "crossfade_ms": 25,
        },
        "clips": [
            {"clip_id": "c1", "take_id": "t1", "in_sec": 0.5, "out_sec": 2.5},
            {"clip_id": "c2", "take_id": "t2", "in_sec": 1.0, "out_sec": 3.0},
        ],
        "dropped": [
            {"take_id": "t1", "in_sec": 2.5, "out_sec": 4.5, "reason": "false_start"},
        ],
        "captions": [
            {"word": "أول", "take_id": "t1", "src_start": 0.7, "src_end": 1.1, "verified_text": "أول", "confidence": 0.9},
            {"word": "ملغي", "take_id": "t1", "src_start": 2.8, "src_end": 3.3, "verified_text": "ملغي", "confidence": 0.8},
            {"word": "تاني", "take_id": "t2", "src_start": 1.2, "src_end": 1.7, "verified_text": "تاني", "confidence": 0.95},
            {"word": "حافة", "take_id": "t1", "src_start": 2.3, "src_end": 2.7, "verified_text": "حافة", "confidence": 0.7},
            {"word": "مرفوض", "take_id": "t1", "src_start": 0.2, "src_end": 0.4, "verified_text": "مرفوض", "confidence": 0.6},
        ],
    }

    validated = montage_edl.validate_edl(edl, takes_by_id)
    projected = montage_edl.project_captions(validated)

    words_out = [w["verified_text"] for w in projected]
    assert "ملغي" not in words_out
    assert "مرفوض" not in words_out
    assert words_out == ["أول", "حافة", "تاني"]

    clip1_dur = 2.5 - 0.5
    crossfade_sec = 0.025
    w0, w1, w2 = projected

    assert w0["timeline_start"] == pytest.approx(0.2, abs=1e-6)
    assert w0["timeline_end"] == pytest.approx(0.6, abs=1e-6)
    # Straddling word clamped cleanly to clip1 end (src 2.5 -> timeline 2.0)
    assert w1["timeline_start"] == pytest.approx(1.8, abs=1e-6)
    assert w1["timeline_end"] == pytest.approx(2.0, abs=1e-6)
    # Clip 2 starts at exact clip1_dur - 0.025 = 1.975
    expected_clip2_start = clip1_dur - crossfade_sec
    assert w2["timeline_start"] == pytest.approx(expected_clip2_start + 0.2, abs=1e-6)
    assert w2["timeline_end"] == pytest.approx(expected_clip2_start + 0.7, abs=1e-6)


def test_project_captions_excludes_explicit_dropped_interval_inside_kept_clip():
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 0},
        "clips": [{"clip_id": "c1", "take_id": "t1", "in_sec": 0.0, "out_sec": 2.0}],
        "dropped": [{"take_id": "t1", "in_sec": 0.5, "out_sec": 1.0, "reason": "manual"}],
        "captions": [
            {"word": "قبل", "take_id": "t1", "src_start": 0.1, "src_end": 0.4, "confidence": 0.9},
            {"word": "محذوف", "take_id": "t1", "src_start": 0.6, "src_end": 0.9, "confidence": 0.9},
            {"word": "بعد", "take_id": "t1", "src_start": 1.1, "src_end": 1.5, "confidence": 0.9},
        ],
    }
    projected = montage_edl.project_captions(edl)
    assert [w["word"] for w in projected] == ["قبل", "بعد"]
    assert all(w["verified_text"] == w["word"] for w in projected)


def test_verbatim_arabic_text_and_srt_vtt_ass_export():
    phrase = "ازيكم عاملين ايه النهاردة"
    tokens = phrase.split(" ")
    projected_words = [
        {
            "word": tok,
            "verified_text": tok,
            "take_id": "t1",
            "clip_id": "c1",
            "src_start": round(0.1 + i * 0.4, 3),
            "src_end": round(0.4 + i * 0.4, 3),
            "timeline_start": round(0.1 + i * 0.4, 3),
            "timeline_end": round(0.4 + i * 0.4, 3),
            "confidence": 0.95,
        }
        for i, tok in enumerate(tokens)
    ]

    lines = montage_edl.group_caption_lines(projected_words, max_chars=38)
    assert len(lines) == 1
    assert lines[0]["text"].encode("utf-8") == phrase.encode("utf-8")

    # Tight wrap forces multiple lines without dropping or modifying words
    wrapped = montage_edl.group_caption_lines(projected_words, max_chars=14)
    assert len(wrapped) >= 2
    assert " ".join(line["text"] for line in wrapped).encode("utf-8") == phrase.encode("utf-8")

    srt = montage_edl.export_srt(lines)
    assert "00:00:00,100 --> 00:00:01,600" in srt
    assert phrase.encode("utf-8") in srt.encode("utf-8")
    assert re.search(r"\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}", srt)

    vtt = montage_edl.export_vtt(lines)
    assert vtt.startswith("WEBVTT\n")
    assert "00:00:00.100 --> 00:00:01.600" in vtt
    assert phrase.encode("utf-8") in vtt.encode("utf-8")
    assert re.search(r"\d{2}:\d{2}:\d{2}\.\d{3} --> \d{2}:\d{2}:\d{2}\.\d{3}", vtt)

    ass = montage_edl.export_ass(
        lines,
        width=1080,
        height=1920,
        font_family="Noto Naskh Arabic",
        highlight_hex="#FACC15",
    )
    assert "PlayResX: 1080" in ass
    assert "PlayResY: 1920" in ass
    assert "Noto Naskh Arabic" in ass
    # #FACC15 -> BGR &H15CCFA& (and &H0015CCFA style color)
    assert "&H15CCFA&" in ass
    assert "\\k" in ass
    assert "\\c&H15CCFA&" in ass
    # RTL bidi control marker present and every Arabic word stays byte-identical
    assert "\u202b" in ass and "\u202c" in ass
    for tok in tokens:
        assert tok.encode("utf-8") in ass.encode("utf-8")
    # Word highlight toggles on at relative start and off at relative end within line duration.
    # Word 0 starts at rel_start_ms=0 so it sets \c directly (avoiding libass ignoring \t(0,0,...)).
    # First word [0.1..0.4] inside line [0.1..1.6] -> [0ms..300ms]; second [0.5..0.8] -> [400ms..700ms].
    assert "\\k30\\c&H15CCFA&\\t(300,300,\\c&HFFFFFF&)" in ass
    assert "\\t(400,400,\\c&H15CCFA&)\\t(700,700,\\c&HFFFFFF&)" in ass


def test_export_ass_word_highlight_renders_strictly_in_libass(tmp_path):
    words = [
        {"word": "ازيكم", "verified_text": "ازيكم", "timeline_start": 0.1, "timeline_end": 0.4},
        {"word": "عاملين", "verified_text": "عاملين", "timeline_start": 0.5, "timeline_end": 0.8},
    ]
    lines = montage_edl.group_caption_lines(words)
    ass = montage_edl.export_ass(lines, width=640, height=360, highlight_hex="#FACC15")
    ass_path = str(tmp_path / "highlight.ass")
    with open(ass_path, "w", encoding="utf-8") as fh:
        fh.write(ass)

    def _yellow_white_counts(t_sec: float) -> tuple[int, int]:
        out_raw = str(tmp_path / f"frame_{t_sec:.2f}.rgb")
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=640x360:r=20:d=1.2",
                "-vf", f"ass={ass_path}",
                "-ss", str(t_sec), "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", "rgb24", out_raw,
            ],
            check=True,
        )
        data = open(out_raw, "rb").read()
        yellow = sum(
            1 for i in range(0, len(data), 3)
            if data[i] > 200 and data[i + 1] > 160 and data[i + 2] < 80
        )
        white = sum(
            1 for i in range(0, len(data), 3)
            if data[i] > 200 and data[i + 1] > 200 and data[i + 2] > 200
        )
        return yellow, white

    y_w0, w_w0 = _yellow_white_counts(0.15)
    y_gap, w_gap = _yellow_white_counts(0.45)
    y_w1, w_w1 = _yellow_white_counts(0.55)
    assert y_w0 > 0 and w_w0 > 0
    assert y_gap == 0 and w_gap > 0
    assert y_w1 > 0 and w_w1 > 0


def test_evaluate_caption_sync_passes_aligned_and_fails_shifted(tmp_path):
    wav_path = _make_speech_bursts_wav(str(tmp_path / "bursts.wav"), duration=4.0)

    aligned_words = [
        {"word": "ازيكم", "verified_text": "ازيكم", "timeline_start": 0.05, "timeline_end": 0.30},
        {"word": "عاملين", "verified_text": "عاملين", "timeline_start": 0.35, "timeline_end": 0.60},
        {"word": "ايه", "verified_text": "ايه", "timeline_start": 2.05, "timeline_end": 2.35},
        {"word": "النهاردة", "verified_text": "النهاردة", "timeline_start": 2.40, "timeline_end": 2.80},
    ]
    res_ok = montage_edl.evaluate_caption_sync(aligned_words, wav_path)
    assert res_ok["passed"] is True
    assert res_ok["on_speech_ratio"] >= 0.90
    assert res_ok["max_drift_sec"] <= 0.20

    shifted_words = [
        {
            **w,
            "timeline_start": round(w["timeline_start"] + 0.80, 3),
            "timeline_end": round(w["timeline_end"] + 0.80, 3),
        }
        for w in aligned_words
    ]
    res_bad = montage_edl.evaluate_caption_sync(shifted_words, wav_path)
    assert res_bad["passed"] is False
    assert res_bad["on_speech_ratio"] < 0.90
    assert res_bad["max_drift_sec"] > 0.20


def test_project_captions_preserves_clip_order_across_crossfade():
    edl = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25},
        "clips": [
            {"clip_id": "c1", "take_id": "t1", "in_sec": 2.0, "out_sec": 6.0},
            {"clip_id": "c2", "take_id": "t1", "in_sec": 9.0, "out_sec": 11.0},
        ],
        "dropped": [],
        "captions": [
            {"word": "نهاية", "take_id": "t1", "src_start": 5.99, "src_end": 6.0, "verified_text": "نهاية", "confidence": 0.9},
            {"word": "بداية", "take_id": "t1", "src_start": 9.0, "src_end": 9.3, "verified_text": "بداية", "confidence": 0.9},
        ],
    }
    projected = montage_edl.project_captions(edl)
    assert [w["word"] for w in projected] == ["نهاية", "بداية"]
    assert projected[0]["clip_id"] == "c1"
    assert projected[1]["clip_id"] == "c2"
