"""Editable EDL validation, source-to-timeline word projection, SRT/VTT/ASS export, and sync gate."""

from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

import caption_sync

ALLOWED_ASPECTS = ("9:16", "16:9")
ALLOWED_DROP_REASONS = ("false_start", "dead_air", "repeated_take", "manual")
MAX_CROSSFADE_MS = 100.0
_MIN_LUFS = -70.0
_MAX_LUFS = 0.0
_MIN_TRUE_PEAK_DB = -20.0
_MAX_TRUE_PEAK_DB = 0.0
_HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
_RLE = "\u202b"
_PDF = "\u202c"


class EdlValidationError(ValueError):
    """Raised when an EDL violates schema, bounds, or referential integrity rules."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


def _require_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EdlValidationError(field, "must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise EdlValidationError(field, "must be a finite number")
    return num


def _require_non_empty_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EdlValidationError(field, "must be a non-empty string")
    return value.strip()


def _take_duration(
    take_id: str,
    takes_by_id: Mapping[str, Mapping[str, Any]],
    field_prefix: str,
) -> float:
    if take_id not in takes_by_id:
        raise EdlValidationError(f"{field_prefix}.take_id", f"unknown take_id '{take_id}'")
    take = takes_by_id[take_id]
    if not isinstance(take, Mapping):
        raise EdlValidationError(f"{field_prefix}.take_id", f"invalid take metadata for '{take_id}'")
    dur = _require_number(take.get("duration_sec"), f"{field_prefix}.take_id")
    if dur <= 0.0:
        raise EdlValidationError(f"{field_prefix}.take_id", f"take '{take_id}' duration_sec must be > 0")
    return dur


def _validate_crop(crop: Any, field: str) -> dict[str, float]:
    if not isinstance(crop, Mapping):
        raise EdlValidationError(field, "must be an object with normalized x and y in [0, 1]")
    x = _require_number(crop.get("x"), f"{field}.x")
    y = _require_number(crop.get("y"), f"{field}.y")
    if not (0.0 <= x <= 1.0):
        raise EdlValidationError(f"{field}.x", "must be in [0, 1]")
    if not (0.0 <= y <= 1.0):
        raise EdlValidationError(f"{field}.y", "must be in [0, 1]")
    return {"x": x, "y": y}


def validate_edl(edl: dict[str, Any], takes_by_id: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Validate and return a normalized copy of an EDL against probed take metadata."""
    if not isinstance(edl, Mapping):
        raise EdlValidationError("edl", "must be an object")

    edl_version = edl.get("edl_version")
    if isinstance(edl_version, bool) or not isinstance(edl_version, int) or edl_version != 1:
        raise EdlValidationError("edl_version", "must be 1")

    raw_aspects = edl.get("aspect_outputs")
    if not isinstance(raw_aspects, (list, tuple)) or not raw_aspects:
        raise EdlValidationError("aspect_outputs", "must be a non-empty list of aspects")
    aspect_outputs: list[str] = []
    seen_aspects: set[str] = set()
    for i, aspect in enumerate(raw_aspects):
        if not isinstance(aspect, str) or aspect not in ALLOWED_ASPECTS:
            raise EdlValidationError(
                f"aspect_outputs[{i}]",
                f"must be one of {', '.join(ALLOWED_ASPECTS)}",
            )
        if aspect in seen_aspects:
            raise EdlValidationError(f"aspect_outputs[{i}]", f"duplicate aspect '{aspect}'")
        seen_aspects.add(aspect)
        aspect_outputs.append(aspect)

    raw_audio = edl.get("audio")
    if not isinstance(raw_audio, Mapping):
        raise EdlValidationError("audio", "must be an object")
    normalize_lufs = _require_number(raw_audio.get("normalize_lufs"), "audio.normalize_lufs")
    if not (_MIN_LUFS <= normalize_lufs <= _MAX_LUFS):
        raise EdlValidationError(
            "audio.normalize_lufs",
            f"must be in [{_MIN_LUFS}, {_MAX_LUFS}]",
        )
    true_peak_db = _require_number(raw_audio.get("true_peak_db"), "audio.true_peak_db")
    if not (_MIN_TRUE_PEAK_DB <= true_peak_db <= _MAX_TRUE_PEAK_DB):
        raise EdlValidationError(
            "audio.true_peak_db",
            f"must be in [{_MIN_TRUE_PEAK_DB}, {_MAX_TRUE_PEAK_DB}]",
        )
    crossfade_ms = _require_number(raw_audio.get("crossfade_ms"), "audio.crossfade_ms")
    if not (0.0 <= crossfade_ms <= MAX_CROSSFADE_MS):
        raise EdlValidationError("audio.crossfade_ms", f"must be in [0, {int(MAX_CROSSFADE_MS)}]")

    raw_clips = edl.get("clips")
    if not isinstance(raw_clips, list):
        raise EdlValidationError("clips", "must be a list")
    clips: list[dict[str, Any]] = []
    seen_clip_ids: set[str] = set()
    for i, raw_clip in enumerate(raw_clips):
        prefix = f"clips[{i}]"
        if not isinstance(raw_clip, Mapping):
            raise EdlValidationError(prefix, "must be an object")
        clip_id = _require_non_empty_id(raw_clip.get("clip_id"), f"{prefix}.clip_id")
        if clip_id in seen_clip_ids:
            raise EdlValidationError(f"{prefix}.clip_id", f"duplicate clip_id '{clip_id}'")
        seen_clip_ids.add(clip_id)

        take_id = _require_non_empty_id(raw_clip.get("take_id"), f"{prefix}.take_id")
        take_dur = _take_duration(take_id, takes_by_id, prefix)

        in_sec = _require_number(raw_clip.get("in_sec"), f"{prefix}.in_sec")
        out_sec = _require_number(raw_clip.get("out_sec"), f"{prefix}.out_sec")
        if in_sec < 0.0:
            raise EdlValidationError(f"{prefix}.in_sec", "must be >= 0")
        if out_sec <= in_sec:
            raise EdlValidationError(f"{prefix}.out_sec", "must be > in_sec")
        if out_sec > take_dur:
            raise EdlValidationError(
                f"{prefix}.out_sec",
                f"exceeds take '{take_id}' duration_sec ({take_dur})",
            )

        clip_out: dict[str, Any] = {
            "clip_id": clip_id,
            "take_id": take_id,
            "in_sec": in_sec,
            "out_sec": out_sec,
        }
        for crop_key in ("crop_9_16", "crop_16_9"):
            if raw_clip.get(crop_key) is not None:
                clip_out[crop_key] = _validate_crop(raw_clip[crop_key], f"{prefix}.{crop_key}")
        clips.append(clip_out)

    raw_dropped = edl.get("dropped")
    if raw_dropped is None:
        raw_dropped = []
    if not isinstance(raw_dropped, list):
        raise EdlValidationError("dropped", "must be a list")
    dropped: list[dict[str, Any]] = []
    for i, raw_drop in enumerate(raw_dropped):
        prefix = f"dropped[{i}]"
        if not isinstance(raw_drop, Mapping):
            raise EdlValidationError(prefix, "must be an object")
        take_id = _require_non_empty_id(raw_drop.get("take_id"), f"{prefix}.take_id")
        take_dur = _take_duration(take_id, takes_by_id, prefix)
        in_sec = _require_number(raw_drop.get("in_sec"), f"{prefix}.in_sec")
        out_sec = _require_number(raw_drop.get("out_sec"), f"{prefix}.out_sec")
        if in_sec < 0.0:
            raise EdlValidationError(f"{prefix}.in_sec", "must be >= 0")
        if out_sec <= in_sec:
            raise EdlValidationError(f"{prefix}.out_sec", "must be > in_sec")
        if out_sec > take_dur:
            raise EdlValidationError(
                f"{prefix}.out_sec",
                f"exceeds take '{take_id}' duration_sec ({take_dur})",
            )
        reason = raw_drop.get("reason")
        if not isinstance(reason, str) or reason not in ALLOWED_DROP_REASONS:
            raise EdlValidationError(
                f"{prefix}.reason",
                f"must be one of {', '.join(ALLOWED_DROP_REASONS)}",
            )
        dropped.append({
            "take_id": take_id,
            "in_sec": in_sec,
            "out_sec": out_sec,
            "reason": reason,
        })

    raw_captions = edl.get("captions")
    if raw_captions is None:
        raw_captions = []
    if not isinstance(raw_captions, list):
        raise EdlValidationError("captions", "must be a list")
    captions: list[dict[str, Any]] = []
    for i, raw_cap in enumerate(raw_captions):
        prefix = f"captions[{i}]"
        if not isinstance(raw_cap, Mapping):
            raise EdlValidationError(prefix, "must be an object")
        word = raw_cap.get("word")
        if not isinstance(word, str) or not word.strip():
            raise EdlValidationError(f"{prefix}.word", "must be a non-empty string")
        take_id = _require_non_empty_id(raw_cap.get("take_id"), f"{prefix}.take_id")
        take_dur = _take_duration(take_id, takes_by_id, prefix)
        src_start = _require_number(raw_cap.get("src_start"), f"{prefix}.src_start")
        src_end = _require_number(raw_cap.get("src_end"), f"{prefix}.src_end")
        if src_start < 0.0:
            raise EdlValidationError(f"{prefix}.src_start", "must be >= 0")
        if src_end < src_start:
            raise EdlValidationError(f"{prefix}.src_end", "must be >= src_start")
        if src_end > take_dur:
            raise EdlValidationError(
                f"{prefix}.src_end",
                f"exceeds take '{take_id}' duration_sec ({take_dur})",
            )
        confidence = _require_number(raw_cap.get("confidence"), f"{prefix}.confidence")
        if not (0.0 <= confidence <= 1.0):
            raise EdlValidationError(f"{prefix}.confidence", "must be in [0, 1]")

        cap_out: dict[str, Any] = {
            "word": word,
            "take_id": take_id,
            "src_start": src_start,
            "src_end": src_end,
            "confidence": confidence,
        }
        if "verified_text" in raw_cap and raw_cap["verified_text"] is not None:
            verified = raw_cap["verified_text"]
            if not isinstance(verified, str):
                raise EdlValidationError(f"{prefix}.verified_text", "must be a string")
            cap_out["verified_text"] = verified
        captions.append(cap_out)

    normalized = dict(edl)
    normalized.update({
        "edl_version": 1,
        "aspect_outputs": aspect_outputs,
        "audio": {
            "normalize_lufs": normalize_lufs,
            "true_peak_db": true_peak_db,
            "crossfade_ms": crossfade_ms,
        },
        "clips": clips,
        "dropped": dropped,
        "captions": captions,
    })
    return normalized


def _is_fully_dropped(
    src_start: float,
    src_end: float,
    dropped_ranges: Sequence[tuple[float, float]],
) -> bool:
    for d_in, d_out in dropped_ranges:
        if d_in <= src_start and src_end <= d_out:
            return True
    return False


def project_captions(edl: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Map source-anchored caption words onto output timeline seconds with crossfade overlap."""
    audio = edl.get("audio") or {}
    crossfade_sec = max(0.0, float(audio.get("crossfade_ms", 0.0)) / 1000.0)
    clips = edl.get("clips") or []
    captions = edl.get("captions") or []

    dropped_by_take: dict[str, list[tuple[float, float]]] = {}
    for drop in edl.get("dropped") or []:
        tid = str(drop.get("take_id", ""))
        dropped_by_take.setdefault(tid, []).append((float(drop["in_sec"]), float(drop["out_sec"])))

    caps_by_take: dict[str, list[tuple[int, Mapping[str, Any]]]] = {}
    for word_idx, cap in enumerate(captions):
        tid = str(cap.get("take_id", ""))
        caps_by_take.setdefault(tid, []).append((word_idx, cap))

    projected: list[tuple[tuple[float, float, int, int], dict[str, Any]]] = []
    cursor = 0.0
    for clip_idx, clip in enumerate(clips):
        clip_in = float(clip["in_sec"])
        clip_out = float(clip["out_sec"])
        clip_dur = max(0.0, clip_out - clip_in)
        clip_start = cursor
        cursor += max(0.0, clip_dur - crossfade_sec)

        take_id = str(clip["take_id"])
        take_drops = dropped_by_take.get(take_id, ())
        for word_idx, cap in caps_by_take.get(take_id, ()):
            src_start = float(cap["src_start"])
            src_end = float(cap["src_end"])
            if _is_fully_dropped(src_start, src_end, take_drops):
                continue

            if src_end > src_start:
                ov_start = max(src_start, clip_in)
                ov_end = min(src_end, clip_out)
                if ov_end <= ov_start:
                    continue
            else:
                if not (clip_in <= src_start <= clip_out):
                    continue
                ov_start = src_start
                ov_end = src_end

            tl_start = round(clip_start + (ov_start - clip_in), 3)
            tl_end = round(clip_start + (ov_end - clip_in), 3)
            raw_word = str(cap["word"])
            verified = cap.get("verified_text")
            verbatim = str(verified) if verified is not None else raw_word

            entry = {
                "word": raw_word,
                "verified_text": verbatim,
                "text": verbatim,
                "take_id": take_id,
                "clip_id": str(clip["clip_id"]),
                "src_start": src_start,
                "src_end": src_end,
                "timeline_start": tl_start,
                "timeline_end": tl_end,
                "confidence": float(cap.get("confidence", 1.0)),
            }
            projected.append(((tl_start, tl_end, clip_idx, word_idx), entry))

    projected.sort(key=lambda item: item[0])
    return [entry for _, entry in projected]


def _word_display_text(item: Mapping[str, Any]) -> str:
    verified = item.get("verified_text")
    if verified is not None:
        return str(verified)
    text = item.get("text")
    if text is not None:
        return str(text)
    return str(item.get("word", ""))


def group_caption_lines(
    projected_words: Sequence[Mapping[str, Any]],
    *,
    max_chars: int = 38,
) -> list[dict[str, Any]]:
    """Group projected words into readable subtitle lines without modifying any word text."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if not projected_words:
        return []

    lines: list[dict[str, Any]] = []
    current_words: list[dict[str, Any]] = []
    current_len = 0

    def _flush() -> None:
        nonlocal current_words, current_len
        if not current_words:
            return
        text = " ".join(_word_display_text(w) for w in current_words)
        start = round(float(current_words[0]["timeline_start"]), 3)
        end = round(max(float(w["timeline_end"]) for w in current_words), 3)
        lines.append({
            "text": text,
            "timeline_start": start,
            "timeline_end": end,
            "words": current_words,
        })
        current_words = []
        current_len = 0

    for word in projected_words:
        w_text = _word_display_text(word)
        added = len(w_text) if not current_words else len(w_text) + 1
        if current_words and current_len + added > max_chars:
            _flush()
            added = len(w_text)
        current_words.append(dict(word))
        current_len += added

    _flush()
    return lines


def _format_ms_ts(sec: float, ms_sep: str) -> str:
    total_ms = max(0, int(round(float(sec) * 1000.0)))
    hh, rem = divmod(total_ms, 3_600_000)
    mm, rem = divmod(rem, 60_000)
    ss, ms = divmod(rem, 1000)
    return f"{hh:02d}:{mm:02d}:{ss:02d}{ms_sep}{ms:03d}"


def _format_ass_ts(sec: float) -> str:
    total_cs = max(0, int(round(float(sec) * 100.0)))
    hh, rem = divmod(total_cs, 360_000)
    mm, rem = divmod(rem, 6000)
    ss, cs = divmod(rem, 100)
    return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"


def _format_ass_bgr(hex_color: str, *, include_alpha: bool = False) -> str:
    match = _HEX_COLOR_RE.match(str(hex_color).strip())
    if not match:
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    digits = match.group(1).upper()
    rr, gg, bb = digits[0:2], digits[2:4], digits[4:6]
    if include_alpha:
        return f"&H00{bb}{gg}{rr}"
    return f"&H{bb}{gg}{rr}&"


def _sanitize_ass_text(text: str) -> str:
    return (
        text.replace("\r\n", r"\N")
        .replace("\n", r"\N")
        .replace("{", "(")
        .replace("}", ")")
    )


def export_srt(lines: Sequence[Mapping[str, Any]]) -> str:
    """Export grouped caption lines as SubRip (SRT) with comma millisecond separators."""
    if not lines:
        return ""
    blocks: list[str] = []
    for idx, line in enumerate(lines, start=1):
        start = _format_ms_ts(float(line["timeline_start"]), ",")
        end = _format_ms_ts(float(line["timeline_end"]), ",")
        blocks.append(f"{idx}\n{start} --> {end}\n{line['text']}")
    return "\n\n".join(blocks) + "\n"


def export_vtt(lines: Sequence[Mapping[str, Any]]) -> str:
    """Export grouped caption lines as WebVTT with dot millisecond separators."""
    if not lines:
        return "WEBVTT\n"
    blocks: list[str] = []
    for line in lines:
        start = _format_ms_ts(float(line["timeline_start"]), ".")
        end = _format_ms_ts(float(line["timeline_end"]), ".")
        blocks.append(f"{start} --> {end}\n{line['text']}")
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"


def export_ass(
    lines: Sequence[Mapping[str, Any]],
    *,
    width: int,
    height: int,
    font_family: str = "Noto Naskh Arabic",
    font_size: int | None = None,
    highlight_hex: str = "#FACC15",
) -> str:
    """Export grouped caption lines as RTL-safe ASS with word-level \\k/\\c highlights."""
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive integers")
    highlight_inline = _format_ass_bgr(highlight_hex, include_alpha=False)
    resolved_size = (
        int(font_size)
        if font_size is not None
        else max(24, int(round(min(width, height) * 0.056)))
    )
    margin_lr = max(20, int(round(width * 0.06)))
    margin_v = int(round(height * (0.14 if height > width else 0.08)))
    outline = max(2, int(round(resolved_size * 0.06)))
    safe_font = _sanitize_ass_text(str(font_family))

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{safe_font},{resolved_size},&H00FFFFFF,&H00FFFFFF,"
            f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},1,"
            f"2,{margin_lr},{margin_lr},{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    events: list[str] = []
    for line in lines:
        line_start = float(line["timeline_start"])
        line_end = max(line_start, float(line["timeline_end"]))
        line_dur_ms = max(0, int(round((line_end - line_start) * 1000.0)))
        start_ts = _format_ass_ts(line_start)
        end_ts = _format_ass_ts(line_end)

        words = line.get("words") or []
        if words:
            parts: list[str] = []
            cursor_sec = line_start
            for word in words:
                w_start = max(line_start, min(line_end, float(word["timeline_start"])))
                w_end = max(w_start, min(line_end, float(word["timeline_end"])))
                rel_start_ms = max(0, min(line_dur_ms, int(round((w_start - line_start) * 1000.0))))
                rel_end_ms = max(
                    rel_start_ms,
                    min(line_dur_ms, int(round((w_end - line_start) * 1000.0))),
                )
                gap_cs = max(0, int(round((w_start - cursor_sec) * 100.0)))
                dur_cs = max(0, int(round((w_end - w_start) * 100.0)))
                cursor_sec = max(cursor_sec, w_end)

                token = _sanitize_ass_text(_word_display_text(word))
                gap_tag = f"{{\\k{gap_cs}}}" if gap_cs > 0 else ""
                if rel_end_ms > rel_start_ms:
                    if rel_start_ms == 0:
                        hl_tag = (
                            f"{{\\k{dur_cs}\\c{highlight_inline}"
                            f"\\t({rel_end_ms},{rel_end_ms},\\c&HFFFFFF&)}}"
                        )
                    else:
                        hl_tag = (
                            f"{{\\k{dur_cs}\\c&HFFFFFF&"
                            f"\\t({rel_start_ms},{rel_start_ms},\\c{highlight_inline})"
                            f"\\t({rel_end_ms},{rel_end_ms},\\c&HFFFFFF&)}}"
                        )
                else:
                    hl_tag = f"{{\\k{dur_cs}}}"
                parts.append(f"{gap_tag}{hl_tag}{token}")
            body = f"{_RLE}{' '.join(parts)}{_PDF}"
        else:
            line_dur_cs = max(0, int(round((line_end - line_start) * 100.0)))
            safe_text = _sanitize_ass_text(str(line["text"]))
            body = f"{_RLE}{{\\k{line_dur_cs}}}{safe_text}{_PDF}"

        events.append(f"Dialogue: 0,{start_ts},{end_ts},Default,,0,0,0,,{body}")

    return "\n".join([*header, *events]) + "\n"


def _nearest_speech_distance(t: float, segments: Sequence[caption_sync.Segment]) -> float:
    best = math.inf
    for seg in segments:
        if seg.start <= t <= seg.end:
            return 0.0
        best = min(best, abs(t - seg.start), abs(t - seg.end))
    return best


def evaluate_caption_sync(
    projected_words: Sequence[Mapping[str, Any]],
    rendered_audio_path: str,
) -> dict[str, Any]:
    """Score projected word starts against rendered audio using caption_sync."""
    if not projected_words:
        raw_empty = caption_sync.caption_audio_score([], rendered_audio_path)
        return {
            "checked": 0,
            "on_speech": 0,
            "on_speech_ratio": 1.0,
            "max_drift_sec": 0.0,
            "max_drift_tolerance_sec": caption_sync.MAX_DRIFT_SEC,
            "min_on_speech_ratio": caption_sync.MIN_ON_SPEECH_RATIO,
            "passed": True,
            "offenders": [],
            "raw_audio_score": raw_empty,
        }

    segs = caption_sync.speech_segments(rendered_audio_path)
    adapted = [
        {
            "startSec": float(w["timeline_start"]),
            "endSec": float(w["timeline_end"]),
            "text": _word_display_text(w),
        }
        for w in projected_words
    ]
    raw_score = caption_sync.caption_audio_score(adapted, rendered_audio_path, segments=segs)

    if not segs:
        try:
            fallback_drift = max(caption_sync.probe_duration(rendered_audio_path), 1.0)
        except Exception:
            fallback_drift = max(max(item["endSec"] for item in adapted), 1.0)
        fallback_drift = round(float(fallback_drift), 3)
        offenders = [
            {
                "index": idx,
                "start": round(item["startSec"], 3),
                "drift_sec": fallback_drift,
                "text": item["text"][:40],
            }
            for idx, item in enumerate(adapted, start=1)
        ]
        return {
            "checked": len(adapted),
            "on_speech": 0,
            "on_speech_ratio": 0.0,
            "max_drift_sec": fallback_drift,
            "max_drift_tolerance_sec": caption_sync.MAX_DRIFT_SEC,
            "min_on_speech_ratio": caption_sync.MIN_ON_SPEECH_RATIO,
            "passed": False,
            "offenders": offenders,
            "raw_audio_score": raw_score,
        }

    audio_offenders = {int(o["index"]) for o in raw_score.get("offenders", [])}
    on_speech = 0
    max_drift = 0.0
    offenders: list[dict[str, Any]] = []
    for idx, item in enumerate(adapted, start=1):
        drift = _nearest_speech_distance(item["startSec"], segs)
        max_drift = max(max_drift, drift)
        if idx not in audio_offenders and drift <= caption_sync.MAX_DRIFT_SEC:
            on_speech += 1
        else:
            offenders.append({
                "index": idx,
                "start": round(item["startSec"], 3),
                "drift_sec": round(drift, 3),
                "text": item["text"][:40],
            })

    on_speech_ratio = round(on_speech / len(adapted), 3)
    return {
        "checked": len(adapted),
        "on_speech": on_speech,
        "on_speech_ratio": on_speech_ratio,
        "max_drift_sec": round(max_drift, 3),
        "max_drift_tolerance_sec": caption_sync.MAX_DRIFT_SEC,
        "min_on_speech_ratio": caption_sync.MIN_ON_SPEECH_RATIO,
        "passed": on_speech_ratio >= caption_sync.MIN_ON_SPEECH_RATIO,
        "offenders": offenders,
        "raw_audio_score": raw_score,
    }
