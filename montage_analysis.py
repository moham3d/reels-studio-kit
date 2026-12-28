"""Multi-take media probing, dead-air detection, and word-level ASR analysis for /montage."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import caption_asr
import caption_sync
import montage_store

ASR_TIMESTAMPS_NOT_WORD_LEVEL = "ASR_TIMESTAMPS_NOT_WORD_LEVEL"
TAKE_HAS_NO_AUDIO = "TAKE_HAS_NO_AUDIO"
_ANALYSIS_WARNING_CODES = frozenset({ASR_TIMESTAMPS_NOT_WORD_LEVEL, TAKE_HAS_NO_AUDIO})
_JSON_MODE = 0o600
_MIN_GAP_SEC = 0.05
_TIMESTAMP_RANK = {"none": 0, "segment": 1, "word": 2, "token": 3}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str:
        return 0.0
    raw = str(rate_str).strip()
    if not raw:
        return 0.0
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
        except (TypeError, ValueError):
            return 0.0
        return (num / den) if den > 0 else 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def _parse_positive_float(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return num if num > 0 else 0.0


def _extract_rotation_deg(video_stream: dict[str, Any] | None) -> int:
    if not video_stream:
        return 0
    for side_data in video_stream.get("side_data_list") or []:
        if isinstance(side_data, dict) and side_data.get("rotation") is not None:
            try:
                return int(round(float(side_data["rotation"])))
            except (TypeError, ValueError):
                continue
    tags = video_stream.get("tags") or {}
    if isinstance(tags, dict):
        for key, val in tags.items():
            if str(key).lower() == "rotate" and val is not None:
                try:
                    return int(round(float(val)))
                except (TypeError, ValueError):
                    continue
    return 0


def probe_take(video_path: str) -> dict[str, Any]:
    """Probe media metadata (including rotation side data/tags) via ffprobe."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    proc = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-print_format", "json",
            "-show_format", "-show_streams",
            video_path,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_sec = (
        _parse_positive_float(fmt.get("duration"))
        or _parse_positive_float(video_stream.get("duration") if video_stream else None)
        or _parse_positive_float(audio_stream.get("duration") if audio_stream else None)
    )

    fps = 0.0
    if video_stream:
        fps = _parse_fps(video_stream.get("avg_frame_rate")) or _parse_fps(video_stream.get("r_frame_rate"))

    sample_rate: int | None = None
    if audio_stream and audio_stream.get("sample_rate") is not None:
        try:
            sr = int(audio_stream["sample_rate"])
            sample_rate = sr if sr > 0 else None
        except (TypeError, ValueError):
            sample_rate = None

    codec = ""
    if video_stream and video_stream.get("codec_name"):
        codec = str(video_stream["codec_name"])
    elif audio_stream and audio_stream.get("codec_name"):
        codec = str(audio_stream["codec_name"])

    return {
        "duration_sec": round(duration_sec, 3),
        "width": int(video_stream.get("width") or 0) if video_stream else 0,
        "height": int(video_stream.get("height") or 0) if video_stream else 0,
        "rotation_deg": _extract_rotation_deg(video_stream),
        "fps": round(fps, 3),
        "has_audio": audio_stream is not None,
        "sample_rate": sample_rate,
        "codec": codec,
    }


def extract_analysis_wav(video_path: str, out_wav: str) -> str:
    """Extract 16 kHz mono signed 16-bit PCM WAV for speech/ASR analysis."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")
    abs_out = os.path.abspath(out_wav)
    parent = os.path.dirname(abs_out)
    os.makedirs(parent, exist_ok=True)
    tmp_wav = f"{abs_out}.tmp.wav"
    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                "-i", video_path,
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                tmp_wav,
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or not os.path.isfile(tmp_wav):
            err = (proc.stderr or "").strip()
            raise RuntimeError(f"ffmpeg WAV extraction failed: {err or 'no output'}")
        os.replace(tmp_wav, abs_out)
    except BaseException:
        try:
            if os.path.exists(tmp_wav):
                os.unlink(tmp_wav)
        except OSError:
            pass
        raise
    return out_wav


def _compute_silences(segments: Sequence[caption_sync.Segment], total_duration: float) -> list[dict[str, float]]:
    silences: list[dict[str, float]] = []
    cursor = 0.0
    for seg in segments:
        s = max(0.0, min(total_duration, seg.start))
        e = max(s, min(total_duration, seg.end))
        if s - cursor > _MIN_GAP_SEC:
            silences.append({
                "start": round(cursor, 3),
                "end": round(s, 3),
                "duration_sec": round(s - cursor, 3),
            })
        cursor = max(cursor, e)
    if total_duration - cursor > _MIN_GAP_SEC:
        silences.append({
            "start": round(cursor, 3),
            "end": round(total_duration, 3),
            "duration_sec": round(total_duration - cursor, 3),
        })
    return silences


def _normalize_words_for_edl(
    take_id: str,
    asr_data: dict[str, Any],
    take_duration_sec: float,
) -> list[dict[str, Any]]:
    raw_words = asr_data.get("words")
    if not (isinstance(raw_words, list) and raw_words):
        raw_words = caption_asr._extract_words_from_asr_dict(asr_data, max_time=take_duration_sec)

    normalized: list[dict[str, Any]] = []
    for item in raw_words:
        if not isinstance(item, dict):
            continue
        txt = str(item.get("text") if item.get("text") is not None else (item.get("word") or "")).strip()
        if not txt:
            continue
        try:
            src_start = max(0.0, float(item.get("start", item.get("src_start", 0.0))))
            src_end = max(src_start, float(item.get("end", item.get("src_end", src_start))))
            conf_raw = item.get("confidence", item.get("prob", 1.0))
            conf = 1.0 if conf_raw is None else float(conf_raw)
        except (TypeError, ValueError):
            continue
        if take_duration_sec > 0 and src_start >= take_duration_sec:
            continue
        clamped_end = min(take_duration_sec, src_end) if take_duration_sec > 0 else src_end
        normalized.append({
            "word": txt,
            "take_id": take_id,
            "src_start": round(src_start, 3),
            "src_end": round(max(src_start, clamped_end), 3),
            "verified_text": txt,
            "confidence": round(max(0.0, min(1.0, conf)), 3),
        })
    return normalized


def _overall_timestamp_kind(kinds: Sequence[str]) -> str:
    meaningful = [k for k in kinds if k]
    if not meaningful:
        return "none"
    if len(set(meaningful)) == 1:
        return meaningful[0]
    return min(meaningful, key=lambda k: _TIMESTAMP_RANK.get(k, -1))


def _build_draft_edl(analyzed_takes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    clips: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    captions: list[dict[str, Any]] = []
    clip_idx = 1

    for take in analyzed_takes:
        take_id = take["take_id"]
        take_dur = float(take["duration_sec"])
        for seg in take.get("speech_segments") or []:
            in_sec = round(max(0.0, min(take_dur, float(seg["start"]))), 3)
            out_sec = round(max(0.0, min(take_dur, float(seg["end"]))), 3)
            if out_sec <= in_sec:
                continue
            clips.append({
                "clip_id": f"c{clip_idx}",
                "take_id": take_id,
                "in_sec": in_sec,
                "out_sec": out_sec,
                "crop_9_16": {"x": 0.5, "y": 0.5},
                "crop_16_9": {"x": 0.5, "y": 0.5},
            })
            clip_idx += 1
        for sil in take.get("silences") or []:
            in_sec = round(max(0.0, min(take_dur, float(sil["start"]))), 3)
            out_sec = round(max(0.0, min(take_dur, float(sil["end"]))), 3)
            if out_sec <= in_sec:
                continue
            dropped.append({
                "take_id": take_id,
                "in_sec": in_sec,
                "out_sec": out_sec,
                "reason": "dead_air",
            })
        captions.extend(take.get("words") or [])

    return {
        "edl_version": 1,
        "aspect_outputs": ["9:16", "16:9"],
        "audio": {
            "normalize_lufs": -14.0,
            "true_peak_db": -1.5,
            "crossfade_ms": 25,
        },
        "clips": clips,
        "dropped": dropped,
        "captions": captions,
    }


def _dedupe_preserve_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def analyze_job(
    job_id: str,
    *,
    language: str = "ar",
    storage: montage_store.MontageStorage | None = None,
    job_id_queue: str | None = None,
    asr_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Probe all takes, detect silences, run word-level ASR, and seed draft EDL if absent."""
    store = storage if storage is not None else montage_store.LocalMontageStorage(montage_store.DEFAULT_MONTAGE_ROOT)
    job = montage_store.load_job(job_id, storage=store)
    takes = list(job.get("takes") or [])
    if not takes:
        raise ValueError("NO_TAKES")

    analyzed_takes: list[dict[str, Any]] = []
    updated_takes: list[dict[str, Any]] = []
    warnings: list[str] = []
    audio_ts_kinds: list[str] = []
    total_input_dur = 0.0
    total_speech_dur = 0.0
    total_silence_dur = 0.0

    with tempfile.TemporaryDirectory(prefix=f"montage_analysis_{job_id}_") as tmp_dir:
        for take in takes:
            take_id = take["take_id"]
            video_key = f"{job_id}/{take['rel_path']}"
            video_path = store.get_local_path(video_key)
            meta = probe_take(video_path)
            take_dur = float(meta["duration_sec"])
            total_input_dur += take_dur

            take_warnings: list[str] = []
            speech_dicts: list[dict[str, float]] = []
            silence_dicts: list[dict[str, float]] = []
            normalized_words: list[dict[str, Any]] = []
            asr_ref: dict[str, Any] | None = None
            wav_ref: dict[str, Any] | None = None
            transcript_text = ""
            timestamp_kind = "none"

            if meta["has_audio"]:
                wav_local = os.path.join(tmp_dir, f"{take_id}.wav")
                extract_analysis_wav(video_path, wav_local)
                wav_key = f"{job_id}/analysis/{take_id}.wav"
                wav_ref = store.put_file(wav_key, wav_local)

                segs = caption_sync.speech_segments(wav_local, duration=take_dur)
                for seg in segs:
                    s = round(max(0.0, min(take_dur, seg.start)), 3)
                    e = round(max(s, min(take_dur, seg.end)), 3)
                    if e > s:
                        dur = round(e - s, 3)
                        speech_dicts.append({"start": s, "end": e, "duration_sec": dur})
                        total_speech_dur += dur

                silence_dicts = _compute_silences(segs, take_dur)
                total_silence_dur += sum(item["duration_sec"] for item in silence_dicts)

                if asr_fn is not None:
                    asr_data = asr_fn(wav_local, language=language, timestamps="word")
                elif speech_dicts:
                    asr_data = caption_asr.transcribe_segments_local_whisper(
                        wav_local,
                        speech_dicts,
                        language=language,
                        use_vram_lock=(job_id_queue is None),
                        job_id=job_id_queue,
                    )
                else:
                    asr_data = caption_asr.transcribe_local_whisper(
                        wav_local,
                        language=language,
                        timestamps="word",
                        use_vram_lock=(job_id_queue is None),
                        job_id=job_id_queue,
                    )

                asr_key = f"{job_id}/analysis/{take_id}_asr.json"
                asr_ref = store.put_bytes(asr_key, _canonical_json_bytes(asr_data), mode=_JSON_MODE)
                transcript_text = str(asr_data.get("text") or "").strip()
                timestamp_kind = str(asr_data.get("timestamp_kind") or "")
                audio_ts_kinds.append(timestamp_kind or "unknown")
                if timestamp_kind not in ("word", "token"):
                    take_warnings.append(ASR_TIMESTAMPS_NOT_WORD_LEVEL)
                    warnings.append(ASR_TIMESTAMPS_NOT_WORD_LEVEL)

                normalized_words = _normalize_words_for_edl(take_id, asr_data, take_dur)
            else:
                take_warnings.append(TAKE_HAS_NO_AUDIO)
                warnings.append(TAKE_HAS_NO_AUDIO)

            analyzed_takes.append({
                "take_id": take_id,
                "filename": take.get("filename"),
                "rel_path": take.get("rel_path"),
                "duration_sec": take_dur,
                "probe": meta,
                "wav": wav_ref,
                "asr": asr_ref,
                "timestamp_kind": timestamp_kind,
                "text": transcript_text,
                "speech_segments": speech_dicts,
                "silences": silence_dicts,
                "words": normalized_words,
                "warnings": _dedupe_preserve_order(take_warnings),
            })

            updated_take = dict(take)
            updated_take["duration_sec"] = take_dur
            updated_take["probe"] = meta
            updated_takes.append(updated_take)

    overall_ts_kind = _overall_timestamp_kind(audio_ts_kinds)
    merged_warnings = _dedupe_preserve_order(warnings)

    analysis: dict[str, Any] = {
        "job_id": job_id,
        "language": language,
        "analyzed_at": _now_iso(),
        "timestamp_kind": overall_ts_kind,
        "warnings": merged_warnings,
        "takes": analyzed_takes,
        "total_input_duration_sec": round(total_input_dur, 3),
        "total_speech_duration_sec": round(total_speech_dur, 3),
        "total_silence_duration_sec": round(total_silence_dur, 3),
    }

    analysis_key = f"{job_id}/analysis/analysis.json"
    stored_analysis = store.put_bytes(analysis_key, _canonical_json_bytes(analysis), mode=_JSON_MODE)

    if montage_store.load_edl(job_id, storage=store) is None:
        draft_edl = _build_draft_edl(analyzed_takes)
        montage_store.save_edl_version(job_id, draft_edl, storage=store)

    probed_by_id = {
        str(t["take_id"]): {"duration_sec": t["duration_sec"], "probe": t["probe"]}
        for t in updated_takes
    }

    def _merge_analysis(doc: dict[str, Any]) -> dict[str, Any]:
        preserved_warnings = [
            w for w in (doc.get("warnings") or []) if w not in _ANALYSIS_WARNING_CODES
        ]
        merged_takes: list[dict[str, Any]] = []
        for existing in doc.get("takes") or []:
            if isinstance(existing, dict) and str(existing.get("take_id") or "") in probed_by_id:
                t_copy = dict(existing)
                probed = probed_by_id[str(existing["take_id"])]
                t_copy["duration_sec"] = probed["duration_sec"]
                t_copy["probe"] = probed["probe"]
                merged_takes.append(t_copy)
            else:
                merged_takes.append(existing)
        doc["status"] = "analyzed"
        doc["takes"] = merged_takes
        doc["analysis"] = {
            "rel_path": "analysis/analysis.json",
            "storage_ref": stored_analysis["storage_ref"],
            "sha256": stored_analysis["sha256"],
            "bytes": stored_analysis["bytes"],
            "timestamp_kind": overall_ts_kind,
            "take_count": len(analyzed_takes),
        }
        doc["warnings"] = _dedupe_preserve_order([*preserved_warnings, *merged_warnings])
        return doc

    montage_store.update_job(job_id, _merge_analysis, storage=store)

    return analysis
