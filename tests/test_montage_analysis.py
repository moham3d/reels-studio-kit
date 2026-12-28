"""Tests for word-level transcribe_cpp capture and multi-take montage analysis."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import wave
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import caption_asr
import montage_analysis
import montage_store


def _make_tone_silence_tone_mp4(path: str, *, duration: float = 3.0) -> str:
    """Create a synthetic MP4 with audible tone [0..1s], silence [1..2s], tone [2..3s]."""
    expr = "0.5*sin(2*PI*440*t)*(between(t,0,1.0)+between(t,2.0,3.0))"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=navy:s=320x240:r=30:d={duration}",
            "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=48000:d={duration}",
            "-ac", "2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            path,
        ],
        check=True,
    )
    return path


def _make_rotated_mp4(path: str, *, rotation: int = 90) -> str:
    base = f"{path}.base.mp4"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=teal:s=320x240:r=25:d=1.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac",
            "-shortest",
            base,
        ],
        check=True,
    )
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


def _write_fake_transcribe_cpp(mod_dir: str) -> None:
    fake_mod = os.path.join(mod_dir, "transcribe_cpp.py")
    with open(fake_mod, "w", encoding="utf-8") as fh:
        fh.write(
            "import json, os\n"
            "from types import SimpleNamespace\n"
            "\n"
            "def transcribe(model_path, pcm, **kwargs):\n"
            "    capture = os.environ.get('CAPTURE_KWARGS_PATH')\n"
            "    if capture:\n"
            "        with open(capture, 'w', encoding='utf-8') as f:\n"
            "            json.dump({'model_path': model_path, 'kwargs': kwargs, 'samples': int(len(pcm))}, f)\n"
            "    tokens = [\n"
            "        SimpleNamespace(text=' از', id=10, p=0.8, t0_ms=100, t1_ms=250, seg_index=0, word_index=0),\n"
            "        SimpleNamespace(text='يكم', id=11, p=0.6, t0_ms=250, t1_ms=420, seg_index=0, word_index=0),\n"
            "        SimpleNamespace(text=' عاملين', id=12, p=0.0, t0_ms=500, t1_ms=800, seg_index=0, word_index=1),\n"
            "    ]\n"
            "    words = [\n"
            "        SimpleNamespace(text='ازيكم', t0_ms=100, t1_ms=420, seg_index=0, first_token=0, n_tokens=2),\n"
            "        SimpleNamespace(text='عاملين', t0_ms=500, t1_ms=800, seg_index=0, first_token=2, n_tokens=1),\n"
            "    ]\n"
            "    segments = [\n"
            "        SimpleNamespace(text='ازيكم عاملين', t0_ms=100, t1_ms=800),\n"
            "    ]\n"
            "    return SimpleNamespace(\n"
            "        language='ar',\n"
            "        timestamp_kind='word',\n"
            "        text='ازيكم عاملين',\n"
            "        segments=segments,\n"
            "        words=words,\n"
            "        tokens=tokens,\n"
            "    )\n"
        )


def test_transcribe_snippet_forwards_timestamps_and_extracts_native_words(tmp_path):
    mod_dir = str(tmp_path / "fakemod")
    os.makedirs(mod_dir)
    _write_fake_transcribe_cpp(mod_dir)
    capture_path = str(tmp_path / "kwargs.json")

    env = os.environ.copy()
    env["PYTHONPATH"] = mod_dir + os.pathsep + env.get("PYTHONPATH", "")
    env["CAPTURE_KWARGS_PATH"] = capture_path

    # 1600 float32 samples = 0.1s at 16 kHz
    pcm_bytes = b"\x00\x00\x00\x00" * 1600
    proc = subprocess.run(
        [sys.executable, "-c", caption_asr._TRANSCRIBE_SNIPPET, "/tmp/fake.gguf", "cuda", "ar", "word"],
        input=pcm_bytes,
        capture_output=True,
        env=env,
        check=True,
    )
    payload = json.loads(proc.stdout.decode("utf-8"))
    captured = json.loads(open(capture_path, encoding="utf-8").read())

    assert captured["kwargs"]["timestamps"] == "word"
    assert captured["kwargs"]["language"] == "ar"
    assert payload["timestamp_kind"] == "word"
    assert len(payload["words"]) == 2
    assert payload["words"][0]["text"] == "ازيكم"
    assert payload["words"][0]["start"] == 0.1
    assert payload["words"][0]["end"] == 0.42
    assert payload["words"][0]["seg_index"] == 0
    assert payload["words"][0]["first_token"] == 0
    assert payload["words"][0]["n_tokens"] == 2
    assert payload["words"][0]["confidence"] == pytest.approx(0.7, abs=1e-3)
    # p=0.0 must be preserved, not treated as falsy and replaced by 1.0
    assert payload["words"][1]["confidence"] == 0.0
    assert len(payload["tokens"]) == 3
    assert payload["tokens"][2]["p"] == 0.0
    assert payload["requested_timestamps"] == "word"
    assert payload["effective_timestamps"] == "word"


def test_transcribe_snippet_downgrades_only_unsupported_timestamp_granularity(tmp_path):
    mod_dir = str(tmp_path / "fakemod_ts")
    os.makedirs(mod_dir)
    with open(os.path.join(mod_dir, "transcribe_cpp.py"), "w", encoding="utf-8") as fh:
        fh.write(
            "import json, os\n"
            "from types import SimpleNamespace\n"
            "\n"
            "class UnsupportedRequest(Exception):\n"
            "    pass\n"
            "\n"
            "def transcribe(model_path, pcm, **kwargs):\n"
            "    mode = os.environ.get('FAKE_MODE', 'ts')\n"
            "    if mode == 'other':\n"
            "        raise UnsupportedRequest('unsupported task')\n"
            "    if kwargs.get('timestamps') == 'word':\n"
            "        raise UnsupportedRequest('transcribe_run: unsupported timestamp granularity (status 12)')\n"
            "    return SimpleNamespace(\n"
            "        language='ar',\n"
            "        timestamp_kind='segment',\n"
            "        text='اهلا',\n"
            "        segments=[SimpleNamespace(text='اهلا', t0_ms=0, t1_ms=500)],\n"
            "        words=[],\n"
            "        tokens=[],\n"
            "    )\n"
        )

    env = os.environ.copy()
    env["PYTHONPATH"] = mod_dir + os.pathsep + env.get("PYTHONPATH", "")
    pcm_bytes = b"\x00\x00\x00\x00" * 1600

    proc = subprocess.run(
        [sys.executable, "-c", caption_asr._TRANSCRIBE_SNIPPET, "/tmp/fake.gguf", "cuda", "ar", "word"],
        input=pcm_bytes,
        capture_output=True,
        env=env,
        check=True,
    )
    payload = json.loads(proc.stdout.decode("utf-8"))
    assert payload["requested_timestamps"] == "word"
    assert payload["effective_timestamps"] == "auto"
    assert payload["timestamp_kind"] == "segment"
    assert payload["words"] == []

    env_other = dict(env, FAKE_MODE="other")
    proc_err = subprocess.run(
        [sys.executable, "-c", caption_asr._TRANSCRIBE_SNIPPET, "/tmp/fake.gguf", "cuda", "ar", "word"],
        input=pcm_bytes,
        capture_output=True,
        env=env_other,
    )
    assert proc_err.returncode != 0
    assert b"unsupported task" in proc_err.stderr


def test_transcribe_local_whisper_forwards_timestamps_and_preserves_native_words(tmp_path):
    wav_path = str(tmp_path / "sample.wav")
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)

    fake_model = str(tmp_path / "fake.gguf")
    open(fake_model, "wb").write(b"fake")

    seen_cmd = {}
    native_out = json.dumps({
        "engine": "transcribe_cpp",
        "model": fake_model,
        "backend": "vulkan",
        "language": "ar",
        "duration_sec": 0.1,
        "timestamp_kind": "word",
        "text": "ازيكم",
        "segments": [{"index": 0, "start": 0.0, "end": 0.1, "t0_ms": 0, "t1_ms": 100, "text": "ازيكم"}],
        "words": [{
            "text": "ازيكم",
            "start": 0.01,
            "end": 0.09,
            "t0_ms": 10,
            "t1_ms": 90,
            "seg_index": 0,
            "first_token": 0,
            "n_tokens": 1,
            "confidence": 0.75,
        }],
        "tokens": [{"index": 0, "text": "ازيكم", "id": 1, "p": 0.75, "t0_ms": 10, "t1_ms": 90, "start": 0.01, "end": 0.09, "seg_index": 0, "word_index": 0}],
    }).encode("utf-8")

    class _FakeProc:
        pid = 999998
        returncode = 0

        def communicate(self, input=None, timeout=None):
            return native_out, b""

        def poll(self):
            return 0

    real_popen = caption_asr.subprocess.Popen

    def _selective_popen(cmd, *args, **kwargs):
        if cmd and cmd[0] == sys.executable:
            seen_cmd["cmd"] = list(cmd)
            return _FakeProc()
        return real_popen(cmd, *args, **kwargs)

    with mock.patch("caption_asr.subprocess.Popen", side_effect=_selective_popen):
        res = caption_asr.transcribe_local_whisper(
            wav_path,
            language="ar",
            timestamps="word",
            model_path=fake_model,
            python_bin=sys.executable,
            use_vram_lock=False,
        )

    assert seen_cmd["cmd"][6] == "word"
    assert res["timestamp_kind"] == "word"
    assert res["words"][0]["seg_index"] == 0
    assert res["words"][0]["first_token"] == 0
    assert res["words"][0]["n_tokens"] == 1
    assert res["words"][0]["confidence"] == 0.75
    assert len(res["tokens"]) == 1


def test_probe_take_reads_rotation_metadata(tmp_path):
    rotated = _make_rotated_mp4(str(tmp_path / "rotated.mp4"), rotation=90)
    info = montage_analysis.probe_take(rotated)

    assert info["rotation_deg"] != 0
    assert abs(info["rotation_deg"]) in (90, 270)
    assert info["width"] == 320
    assert info["height"] == 240
    assert info["fps"] == pytest.approx(25.0, abs=0.5)
    assert info["duration_sec"] == pytest.approx(1.0, abs=0.2)
    assert info["has_audio"] is True
    assert info["sample_rate"] == 44100
    assert info["codec"]


def test_extract_analysis_wav_produces_16k_mono_pcm(tmp_path):
    src = _make_tone_silence_tone_mp4(str(tmp_path / "src.mp4"), duration=1.5)
    out_wav = str(tmp_path / "nested" / "analysis.wav")
    returned = montage_analysis.extract_analysis_wav(src, out_wav)

    assert returned == out_wav
    assert os.path.isfile(out_wav)
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=codec_name,sample_rate,channels",
            "-of", "json", out_wav,
        ],
        capture_output=True, text=True, check=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert stream["codec_name"] == "pcm_s16le"
    assert int(stream["sample_rate"]) == 16000
    assert int(stream["channels"]) == 1


def test_analyze_job_merges_takes_silences_and_warns_non_word_timestamps(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Raw Takes Test", storage=storage)
    job_id = job["job_id"]

    clip1 = _make_tone_silence_tone_mp4(str(tmp_path / "take1.mp4"), duration=3.0)
    clip2 = _make_tone_silence_tone_mp4(str(tmp_path / "take2.mp4"), duration=3.0)
    t1 = montage_store.add_take(job_id, "take1.mp4", clip1, storage=storage)
    t2 = montage_store.add_take(job_id, "take2.mp4", clip2, storage=storage)

    calls = []

    def stub_asr(wav_path: str, *, language: str = "ar", timestamps: str = "word") -> dict:
        calls.append({"wav_path": wav_path, "language": language, "timestamps": timestamps})
        return {
            "engine": "stub",
            "language": language,
            "timestamp_kind": "segment",
            "text": "ازيكم عاملين ايه النهاردة",
            "segments": [
                {"index": 0, "start": 0.0, "end": 0.9, "text": "ازيكم عاملين"},
                {"index": 1, "start": 2.1, "end": 2.9, "text": "ايه النهاردة"},
            ],
            "words": [
                {"text": "ازيكم", "start": 0.0, "end": 0.4, "confidence": 0.9},
                {"text": "عاملين", "start": 0.4, "end": 0.9, "confidence": 0.85},
                {"text": "ايه", "start": 2.1, "end": 2.4, "confidence": 0.8},
                {"text": "النهاردة", "start": 2.4, "end": 2.9, "confidence": 0.95},
            ],
        }

    analysis = montage_analysis.analyze_job(job_id, language="ar", storage=storage, asr_fn=stub_asr)

    assert len(calls) == 2
    assert all(c["timestamps"] == "word" for c in calls)
    assert storage.exists(f"{job_id}/analysis/{t1['take_id']}_asr.json")
    assert storage.exists(f"{job_id}/analysis/{t2['take_id']}_asr.json")
    assert storage.exists(f"{job_id}/analysis/analysis.json")
    assert analysis["timestamp_kind"] == "segment"
    assert "ASR_TIMESTAMPS_NOT_WORD_LEVEL" in analysis["warnings"]
    assert len(analysis["takes"]) == 2

    for take_doc in analysis["takes"]:
        assert take_doc["timestamp_kind"] == "segment"
        assert len(take_doc["speech_segments"]) >= 2
        long_silences = [s for s in take_doc["silences"] if s["duration_sec"] >= 0.8]
        assert long_silences, f"Expected >= 0.8s silence gap in {take_doc}"
        assert long_silences[0]["start"] == pytest.approx(1.0, abs=0.2)
        assert long_silences[0]["end"] == pytest.approx(2.0, abs=0.2)

    loaded_job = montage_store.load_job(job_id, storage=storage)
    assert loaded_job["status"] == "analyzed"
    assert "ASR_TIMESTAMPS_NOT_WORD_LEVEL" in loaded_job["warnings"]
    assert loaded_job["edl_revision"] == 1
    assert all("duration_sec" in t and t["duration_sec"] > 0 for t in loaded_job["takes"])

    draft_edl = montage_store.load_edl(job_id, storage=storage)
    assert draft_edl is not None
    assert draft_edl["edl_version"] == 1
    assert draft_edl["aspect_outputs"] == ["9:16", "16:9"]
    assert draft_edl["audio"]["crossfade_ms"] == 25
    assert len(draft_edl["clips"]) >= 4
    takes_by_id = {t["take_id"]: t for t in loaded_job["takes"]}
    for clip in draft_edl["clips"]:
        take_dur = takes_by_id[clip["take_id"]]["duration_sec"]
        assert 0.0 <= clip["in_sec"] < clip["out_sec"] <= take_dur
        # None of the kept clips may span across the dead-air gap center at 1.5s
        assert not (clip["in_sec"] < 1.5 < clip["out_sec"])
    assert any(d["reason"] == "dead_air" for d in draft_edl["dropped"])

    # Source-anchored normalized caption schema preserving verbatim text
    assert len(draft_edl["captions"]) == 8
    for cap in draft_edl["captions"]:
        assert {"word", "take_id", "src_start", "src_end", "verified_text", "confidence"}.issubset(cap.keys())
        assert cap["verified_text"] == cap["word"]
        assert cap["take_id"] in takes_by_id

    # Re-analyzing must NOT overwrite an existing EDL
    custom_edl = dict(draft_edl)
    custom_edl["clips"] = [draft_edl["clips"][0]]
    montage_store.save_edl_version(job_id, custom_edl, storage=storage)
    montage_analysis.analyze_job(job_id, language="ar", storage=storage, asr_fn=stub_asr)
    reloaded_edl = montage_store.load_edl(job_id, storage=storage)
    assert len(reloaded_edl["clips"]) == 1
    assert montage_store.load_job(job_id, storage=storage)["edl_revision"] == 2


def test_analyze_job_word_level_omits_timestamp_warning(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Word Level Test", storage=storage)
    clip = _make_tone_silence_tone_mp4(str(tmp_path / "take1.mp4"), duration=3.0)
    montage_store.add_take(job["job_id"], "take1.mp4", clip, storage=storage)

    def stub_word_asr(wav_path: str, *, language: str = "ar", timestamps: str = "word") -> dict:
        return {
            "engine": "stub",
            "language": language,
            "timestamp_kind": "word",
            "text": "أهلا",
            "segments": [{"index": 0, "start": 0.0, "end": 0.5, "text": "أهلا"}],
            "words": [{"text": "أهلا", "start": 0.0, "end": 0.5, "confidence": 0.99}],
        }

    analysis = montage_analysis.analyze_job(job["job_id"], storage=storage, asr_fn=stub_word_asr)
    assert analysis["timestamp_kind"] == "word"
    assert "ASR_TIMESTAMPS_NOT_WORD_LEVEL" not in analysis["warnings"]


def test_analyze_job_mixed_none_and_word_reports_none_and_warns(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Mixed Timestamp Test", storage=storage)
    clip1 = _make_tone_silence_tone_mp4(str(tmp_path / "take1.mp4"), duration=3.0)
    clip2 = _make_tone_silence_tone_mp4(str(tmp_path / "take2.mp4"), duration=3.0)
    montage_store.add_take(job["job_id"], "take1.mp4", clip1, storage=storage)
    montage_store.add_take(job["job_id"], "take2.mp4", clip2, storage=storage)

    kinds = iter(["none", "word"])

    def stub_mixed_asr(wav_path: str, *, language: str = "ar", timestamps: str = "word") -> dict:
        kind = next(kinds)
        return {
            "engine": "stub",
            "language": language,
            "timestamp_kind": kind,
            "text": "أهلا",
            "segments": [{"index": 0, "start": 0.0, "end": 0.5, "text": "أهلا"}],
            "words": [{"text": "أهلا", "start": 0.0, "end": 0.5, "confidence": 0.99}],
        }

    analysis = montage_analysis.analyze_job(job["job_id"], storage=storage, asr_fn=stub_mixed_asr)
    assert montage_analysis._overall_timestamp_kind(["none", "word"]) == "none"
    assert montage_analysis._overall_timestamp_kind([]) == "none"
    assert analysis["timestamp_kind"] == "none"
    assert "ASR_TIMESTAMPS_NOT_WORD_LEVEL" in analysis["warnings"]


def test_analyze_job_preserves_concurrent_take_and_edl_fields(tmp_path):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "store"))
    job = montage_store.create_job("Concurrent Merge Test", storage=storage)
    job_id = job["job_id"]
    clip1 = _make_tone_silence_tone_mp4(str(tmp_path / "take1.mp4"), duration=1.5)
    clip2 = _make_tone_silence_tone_mp4(str(tmp_path / "take2.mp4"), duration=1.5)
    t1 = montage_store.add_take(job_id, "take1.mp4", clip1, storage=storage)
    added_during_asr: dict[str, dict] = {}

    def stub_asr_with_concurrent_write(wav_path: str, *, language: str = "ar", timestamps: str = "word") -> dict:
        added_during_asr["t2"] = montage_store.add_take(job_id, "take2.mp4", clip2, storage=storage)
        montage_store.update_job(
            job_id,
            lambda d: {
                **d,
                "edl_revision": 4,
                "approved_edl_revision": 4,
                "review": {"publish_ready": False, "reviewer": "mohamed", "notes": "hold"},
            },
            storage=storage,
        )
        return {
            "engine": "stub",
            "language": language,
            "timestamp_kind": "word",
            "text": "أهلا",
            "segments": [{"index": 0, "start": 0.0, "end": 0.5, "text": "أهلا"}],
            "words": [{"text": "أهلا", "start": 0.0, "end": 0.5, "confidence": 0.99}],
        }

    # Pre-seed an EDL so analyze_job does not call save_edl_version after ASR (which would clear approval).
    montage_store.save_edl_version(
        job_id,
        {"edl_version": 1, "aspect_outputs": ["9:16"], "audio": {"normalize_lufs": -14.0, "true_peak_db": -1.5, "crossfade_ms": 25}, "clips": [], "dropped": [], "captions": []},
        storage=storage,
    )
    montage_analysis.analyze_job(job_id, storage=storage, asr_fn=stub_asr_with_concurrent_write)

    loaded = montage_store.load_job(job_id, storage=storage)
    assert loaded["status"] == "analyzed"
    take_ids = [t["take_id"] for t in loaded["takes"]]
    assert take_ids == [t1["take_id"], added_during_asr["t2"]["take_id"]]
    assert loaded["takes"][0]["duration_sec"] > 0
    assert isinstance(loaded["takes"][0]["probe"], dict)
    assert "probe" not in loaded["takes"][1]
    assert loaded["edl_revision"] == 4
    assert loaded["approved_edl_revision"] == 4
    assert loaded["review"]["notes"] == "hold"


def test_analyze_job_uses_speech_segment_whisper_when_default_asr(tmp_path, monkeypatch):
    storage = montage_store.LocalMontageStorage(str(tmp_path / "montage"))
    job = montage_store.create_job("Segment Whisper Test", storage=storage)
    job_id = job["job_id"]

    raw_mp4 = tmp_path / "burst.mp4"
    _make_tone_silence_tone_mp4(str(raw_mp4))
    montage_store.add_take(job_id, "burst.mp4", str(raw_mp4), storage=storage)

    seen: dict = {}

    def fake_seg_whisper(wav_path, segments, **kwargs):
        seen["count"] = len(segments)
        seen["segments"] = segments
        return {
            "engine": "transcribe_cpp",
            "language": kwargs.get("language", "ar"),
            "requested_timestamps": "word",
            "effective_timestamps": "speech_segment",
            "timestamp_kind": "segment",
            "text": "كلمة",
            "segments": [{"index": 0, "start": segments[0]["start"], "end": segments[0]["end"], "text": "كلمة"}],
            "words": [{"text": "كلمة", "start": segments[0]["start"], "end": segments[0]["end"], "confidence": 0.85}],
        }

    monkeypatch.setattr(caption_asr, "transcribe_segments_local_whisper", fake_seg_whisper)
    analysis = montage_analysis.analyze_job(job_id, storage=storage)
    assert seen["count"] >= 1
    assert analysis["timestamp_kind"] == "segment"
    assert "ASR_TIMESTAMPS_NOT_WORD_LEVEL" in analysis["warnings"]
    assert len(analysis["takes"][0]["words"]) == 1
