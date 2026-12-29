"""FFmpeg proxy and dual-aspect (9:16 / 16:9) final renderer with caption sync metrics for /montage."""

from __future__ import annotations

import functools
import json
import math
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Sequence

import caption_asr
import montage_analysis
import montage_edl
import montage_store

_PROXY_SIZES: dict[str, tuple[int, int]] = {
    "9:16": (540, 960),
    "16:9": (960, 540),
}
_FINAL_SIZES: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
}
_ASPECT_META: dict[str, tuple[str, str]] = {
    "9:16": ("9x16", "crop_9_16"),
    "16:9": ("16x9", "crop_16_9"),
}
_TARGET_FPS = 30
_SAMPLE_RATE = 48000
_MIN_CROSSFADE_SEC = 0.005
_MAX_AV_DURATION_DIFF_SEC = 0.25
_JSON_MODE = 0o600
_PAD_SEC = 0.05
_RENDER_TIMEOUT_SEC = 1800
_NVENC_ERR_RE = re.compile(
    r"nvenc|cuda|no capable devices|out of memory|openencodesession|incompatible client key",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


def _emit_progress(
    on_progress: Callable[[int, str, str], None] | None,
    pct: int,
    stage: str,
    message: str,
) -> None:
    if on_progress is not None:
        on_progress(int(pct), stage, message)


def _escape_ffmpeg_filter_path(path: str) -> str:
    """Two-pass escape a filesystem path for unquoted FFmpeg filtergraph options (e.g. ass=...)."""
    # Level 1: filter option parser (\, :, ')
    escaped = path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    # Level 2: filtergraph parser (\, :, ', ,, [, ], ;)
    return (
        escaped.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace(",", "\\,")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(";", "\\;")
    )


def _escape_ffmpeg_drawtext(text: str) -> str:
    """Two-pass escape literal text for drawtext=text=... inside -filter_complex."""
    escaped = text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%")
    return (
        escaped.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace(",", "\\,")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(";", "\\;")
    )


@functools.lru_cache(maxsize=4)
def _ffmpeg_has_filter(filter_name: str, ffmpeg_bin: str = "ffmpeg") -> bool:
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    pattern = re.compile(rf"\b{re.escape(filter_name)}\b")
    return bool(pattern.search(proc.stdout or ""))


@functools.lru_cache(maxsize=2)
def _probe_nvenc_available(ffmpeg_bin: str = "ffmpeg") -> bool:
    try:
        enc_proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if enc_proc.returncode != 0 or not re.search(r"\bh264_nvenc\b", enc_proc.stdout or ""):
            return False
        test_proc = subprocess.run(
            [
                ffmpeg_bin, "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:r=30:d=0.1",
                "-c:v", "h264_nvenc",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return test_proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _select_video_encoder(ffmpeg_bin: str = "ffmpeg") -> str:
    return "h264_nvenc" if _probe_nvenc_available(ffmpeg_bin) else "libx264"


def _encoder_args(encoder: str, *, mode: Literal["proxy", "final"]) -> list[str]:
    if encoder == "h264_nvenc":
        if mode == "proxy":
            return ["-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "28", "-b:v", "0"]
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "20", "-b:v", "0"]
    if mode == "proxy":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]


def _job_rel_ref(job_rel: str, stored: dict[str, Any]) -> dict[str, Any]:
    return {
        "rel_path": job_rel,
        "storage_ref": stored["storage_ref"],
        "sha256": stored["sha256"],
        "bytes": stored["bytes"],
    }


def _resolve_takes_metadata(
    job_id: str,
    job: dict[str, Any],
    storage: montage_store.MontageStorage,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    takes_by_id: dict[str, dict[str, Any]] = {}
    take_paths: dict[str, str] = {}
    for take in job.get("takes") or []:
        take_id = str(take["take_id"])
        local_path = storage.get_local_path(f"{job_id}/{take['rel_path']}")
        probe = take.get("probe")
        dur = take.get("duration_sec")
        if not isinstance(probe, dict) or not dur or float(dur) <= 0.0:
            probe = montage_analysis.probe_take(local_path)
            dur = probe["duration_sec"]
        enriched = dict(take)
        enriched["probe"] = probe
        enriched["duration_sec"] = float(dur)
        takes_by_id[take_id] = enriched
        take_paths[take_id] = local_path
    return takes_by_id, take_paths


def _compute_expected_duration(
    clips: Sequence[dict[str, Any]],
    crossfade_ms: float,
) -> float:
    """Compute exact frame-snapped timeline duration matching xfade/acrossfade."""
    if not clips:
        return 0.0
    clip_frames_list = [
        max(1, int(round(max(0.001, float(c["out_sec"]) - float(c["in_sec"])) * _TARGET_FPS)))
        for c in clips
    ]
    if len(clip_frames_list) == 1:
        return clip_frames_list[0] / _TARGET_FPS
    crossfade_sec = max(_MIN_CROSSFADE_SEC, float(crossfade_ms) / 1000.0)
    desired_cf_frames = max(1, int(round(crossfade_sec * _TARGET_FPS)))
    acc_frames = clip_frames_list[0]
    for cur_frames in clip_frames_list[1:]:
        cf_frames = min(desired_cf_frames, max(0, acc_frames // 2), max(0, cur_frames // 2))
        acc_frames = acc_frames - cf_frames + cur_frames
    return acc_frames / _TARGET_FPS


def _clamp_caption_words(
    projected_words: Sequence[dict[str, Any]],
    max_duration_sec: float,
) -> list[dict[str, Any]]:
    """Clamp projected word end times to <= max_duration_sec (floored to 0.01s for ASS/SRT/VTT)."""
    if not projected_words:
        return []
    raw_limit = max(0.0, float(max_duration_sec))
    limit = math.floor(raw_limit * 100.0) / 100.0 if raw_limit >= 0.01 else raw_limit
    clamped: list[dict[str, Any]] = []
    for word in projected_words:
        start = max(0.0, float(word["timeline_start"]))
        end = max(start, float(word["timeline_end"]))
        if end > limit:
            if start >= limit:
                continue
            item = dict(word)
            item["timeline_end"] = round(limit, 3)
            clamped.append(item)
        else:
            clamped.append(dict(word))
    return clamped


def _build_filter_and_inputs(
    clips: Sequence[dict[str, Any]],
    takes_by_id: dict[str, dict[str, Any]],
    take_paths: dict[str, str],
    *,
    width: int,
    height: int,
    crop_key: str,
    crossfade_ms: float,
    normalize_lufs: float,
    true_peak_db: float,
    ass_path: str | None,
    proxy_label: str | None,
    use_drawtext: bool,
) -> tuple[list[str], str, float]:
    """Build FFmpeg input args and filter_complex graph locking video, audio, and crossfades."""
    input_args: list[str] = []
    filter_parts: list[str] = []
    clip_durs: list[float] = []
    clip_frames_list: list[int] = []
    any_audio = False

    for idx, clip in enumerate(clips):
        take_id = str(clip["take_id"])
        in_sec = float(clip["in_sec"])
        out_sec = float(clip["out_sec"])
        raw_dur = max(0.001, out_sec - in_sec)
        # Snap each clip to an exact integer number of _TARGET_FPS frames so video xfade
        # offsets always land on an existing frame boundary (prevents FFmpeg 8 xfade PTS reset).
        clip_frames = max(1, int(round(raw_dur * _TARGET_FPS)))
        dur = clip_frames / _TARGET_FPS
        clip_durs.append(dur)
        clip_frames_list.append(clip_frames)

        input_args += [
            "-ss", f"{in_sec:.6f}",
            "-t", f"{max(raw_dur, dur) + _PAD_SEC:.6f}",
            "-i", take_paths[take_id],
        ]

        crop = clip.get(crop_key) or {"x": 0.5, "y": 0.5}
        cx = max(0.0, min(1.0, float(crop["x"])))
        cy = max(0.0, min(1.0, float(crop["y"])))

        # FFmpeg decodes with autorotate enabled by default, so displaymatrix rotation is applied before scale/crop.
        filter_parts.append(
            f"[{idx}:v]"
            f"fps={_TARGET_FPS},"
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}:(iw-{width})*{cx:.6f}:(ih-{height})*{cy:.6f},"
            f"setsar=1,format=yuv420p,setpts=PTS-STARTPTS,"
            f"tpad=stop_mode=clone:stop_duration={_PAD_SEC:.3f},"
            f"trim=end_frame={clip_frames},setpts=PTS-STARTPTS,settb=AVTB"
            f"[v{idx}]"
        )

        has_audio = bool((takes_by_id[take_id].get("probe") or {}).get("has_audio", True))
        if has_audio:
            any_audio = True
            filter_parts.append(
                f"[{idx}:a]"
                f"aformat=sample_fmts=fltp:sample_rates={_SAMPLE_RATE}:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS,apad=pad_dur={_PAD_SEC:.3f},"
                f"atrim=duration={dur:.6f},asetpts=PTS-STARTPTS"
                f"[a{idx}]"
            )
        else:
            filter_parts.append(
                f"anullsrc=r={_SAMPLE_RATE}:cl=stereo,"
                f"atrim=duration={dur:.6f},asetpts=PTS-STARTPTS"
                f"[a{idx}]"
            )

    n_clips = len(clips)
    if n_clips == 1:
        cur_v = "v0"
        cur_a = "a0"
        expected_total = clip_durs[0]
    else:
        crossfade_sec = max(_MIN_CROSSFADE_SEC, float(crossfade_ms) / 1000.0)
        desired_cf_frames = max(1, int(round(crossfade_sec * _TARGET_FPS)))
        cur_v = "v0"
        cur_a = "a0"
        acc_frames = clip_frames_list[0]
        for idx in range(1, n_clips):
            cur_frames = clip_frames_list[idx]
            cf_frames = min(desired_cf_frames, max(0, acc_frames // 2), max(0, cur_frames // 2))
            if cf_frames >= 1:
                cf = cf_frames / _TARGET_FPS
                offset = (acc_frames - cf_frames) / _TARGET_FPS
                next_v = f"xv{idx}"
                next_a = f"xa{idx}"
                filter_parts.append(
                    f"[{cur_v}][v{idx}]xfade=transition=fade:duration={cf:.6f}:offset={offset:.6f}[{next_v}]"
                )
                filter_parts.append(
                    f"[{cur_a}][a{idx}]acrossfade=d={cf:.6f}:c1=tri:c2=tri[{next_a}]"
                )
                cur_v = next_v
                cur_a = next_a
                acc_frames = acc_frames - cf_frames + cur_frames
            else:
                next_v = f"xv{idx}"
                next_a = f"xa{idx}"
                filter_parts.append(f"[{cur_v}][v{idx}]concat=n=2:v=1:a=0[{next_v}]")
                filter_parts.append(f"[{cur_a}][a{idx}]concat=n=2:v=0:a=1[{next_a}]")
                cur_v = next_v
                cur_a = next_a
                acc_frames += cur_frames
        expected_total = acc_frames / _TARGET_FPS

    v_post: list[str] = [f"setpts=N/{_TARGET_FPS}/TB", f"trim=duration={expected_total:.6f}", "setpts=PTS-STARTPTS"]
    if ass_path:
        v_post.append(f"ass={_escape_ffmpeg_filter_path(ass_path)}")
    if proxy_label and use_drawtext:
        esc_label = _escape_ffmpeg_drawtext(proxy_label)
        v_post.append(
            f"drawtext=text='{esc_label}':x=18:y=18:fontsize=20:"
            f"fontcolor=white@0.85:box=1:boxcolor=black@0.45:boxborderw=6"
        )
    v_post.append("format=yuv420p")
    filter_parts.append(f"[{cur_v}]{','.join(v_post)}[vout]")

    if any_audio:
        filter_parts.append(
            f"[{cur_a}]loudnorm=I={normalize_lufs:.2f}:TP={true_peak_db:.2f}:LRA=11,"
            f"aresample={_SAMPLE_RATE},atrim=duration={expected_total:.6f}[aout]"
        )
    else:
        # FFmpeg 8 loudnorm emits NaN/+-Inf when flushing pure digital silence (anullsrc).
        filter_parts.append(
            f"[{cur_a}]aresample={_SAMPLE_RATE},atrim=duration={expected_total:.6f}[aout]"
        )

    return input_args, ";".join(filter_parts), expected_total


def _run_ffmpeg_render(
    input_args: list[str],
    filter_complex: str,
    out_path: str,
    *,
    mode: Literal["proxy", "final"],
    encoder: str,
    ffmpeg_bin: str = "ffmpeg",
    job_id_queue: str | None = None,
) -> str:
    audio_bitrate = "128k" if mode == "proxy" else "192k"
    _jq = None
    if job_id_queue:
        import job_queue as _jq_mod
        _jq = _jq_mod

    def _exec(enc: str) -> tuple[int, str]:
        cmd = [
            ffmpeg_bin, "-nostdin", "-loglevel", "error", "-y",
            *input_args,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", "[aout]",
            *_encoder_args(enc, mode=mode),
            "-pix_fmt", "yuv420p",
            "-r", str(_TARGET_FPS),
            "-c:a", "aac",
            "-b:a", audio_bitrate,
            "-ar", str(_SAMPLE_RATE),
            "-ac", "2",
            "-movflags", "+faststart",
            out_path,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        if job_id_queue and _jq is not None:
            _jq.queue.attach_process(job_id_queue, proc)
        try:
            _, err_s = proc.communicate(timeout=_RENDER_TIMEOUT_SEC)
            return proc.returncode, err_s or ""
        except subprocess.TimeoutExpired:
            caption_asr._terminate_proc_group(proc)
            raise RuntimeError(f"FFmpeg {mode} render timed out after {_RENDER_TIMEOUT_SEC}s")
        except BaseException:
            if proc.poll() is None:
                caption_asr._terminate_proc_group(proc)
            raise
        finally:
            if job_id_queue and _jq is not None:
                _jq.queue.detach_process(job_id_queue)

    rc, stderr = _exec(encoder)
    if rc == 0 and os.path.isfile(out_path):
        return encoder

    stderr = stderr.strip()
    if encoder == "h264_nvenc" and _NVENC_ERR_RE.search(stderr):
        fb_rc, fb_stderr = _exec("libx264")
        if fb_rc == 0 and os.path.isfile(out_path):
            return "libx264"
        stderr = (fb_stderr or stderr).strip()

    raise RuntimeError(f"FFmpeg {mode} render failed ({encoder}): {stderr[-1200:] or 'no output'}")


def _probe_stream_durations(video_path: str) -> dict[str, Any]:
    """Probe video and audio stream durations separately via ffprobe."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Rendered file not found: {video_path}")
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

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _pos_float(val: Any) -> float:
        try:
            num = float(val)
        except (TypeError, ValueError):
            return 0.0
        return num if num > 0.0 else 0.0

    video_frames = 0
    if v_stream and v_stream.get("nb_frames") is not None:
        try:
            video_frames = max(0, int(v_stream["nb_frames"]))
        except (TypeError, ValueError):
            video_frames = 0

    video_dur = _pos_float(v_stream.get("duration") if v_stream else None)
    if video_dur <= 0.0 and video_frames > 0:
        video_dur = video_frames / _TARGET_FPS

    audio_dur = _pos_float(a_stream.get("duration") if a_stream else None)
    format_dur = _pos_float(fmt.get("duration"))
    return {
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "video_duration_sec": round(video_dur, 3),
        "audio_duration_sec": round(audio_dur, 3),
        "format_duration_sec": round(format_dur, 3),
        "video_frames": video_frames,
    }


def _validate_rendered_av_sync(
    av_probe: dict[str, Any],
    *,
    expected_dur: float,
    mode: str,
    aspect: str,
    max_diff_sec: float = _MAX_AV_DURATION_DIFF_SEC,
) -> None:
    """Reject rendered outputs whose video and audio stream durations diverge or truncate."""
    if not av_probe.get("has_video"):
        raise RuntimeError(f"FFmpeg {mode} render ({aspect}) missing video stream")
    if not av_probe.get("has_audio"):
        raise RuntimeError(f"FFmpeg {mode} render ({aspect}) missing audio stream")
    v_dur = float(av_probe.get("video_duration_sec") or 0.0)
    a_dur = float(av_probe.get("audio_duration_sec") or 0.0)
    if v_dur <= 0.0 or a_dur <= 0.0:
        raise RuntimeError(
            f"FFmpeg {mode} render ({aspect}) invalid stream duration: "
            f"video={v_dur:.3f}s audio={a_dur:.3f}s expected={expected_dur:.3f}s"
        )
    if abs(v_dur - a_dur) > max_diff_sec:
        raise RuntimeError(
            f"FFmpeg {mode} render ({aspect}) A/V duration mismatch: "
            f"video={v_dur:.3f}s audio={a_dur:.3f}s expected={expected_dur:.3f}s "
            f"(diff={abs(v_dur - a_dur):.3f}s > {max_diff_sec:.2f}s)"
        )
    if expected_dur - v_dur > max_diff_sec:
        raise RuntimeError(
            f"FFmpeg {mode} render ({aspect}) video truncated: "
            f"video={v_dur:.3f}s expected={expected_dur:.3f}s"
        )


def _build_render_metrics(
    *,
    encode_sec: float,
    output_duration_sec: float,
    video_duration_sec: float,
    audio_duration_sec: float,
    input_duration_sec: float,
    dead_air_removed_sec: float,
    encoder: str,
    timestamp_kind: str,
    edl_revision: int,
    aspect_outputs: Sequence[str],
    per_aspect: dict[str, dict[str, Any]],
    caption_sync: dict[str, Any] | None = None,
) -> dict[str, Any]:
    safe_encode = round(max(0.001, encode_sec), 3)
    safe_out = round(max(0.0, output_duration_sec), 3)
    safe_in = round(max(0.0, input_duration_sec), 3)
    sec_per_min = round(safe_encode / (safe_out / 60.0), 3) if safe_out > 0.0 else 0.0
    metrics: dict[str, Any] = {
        "rendered_at": _now_iso(),
        "edl_revision": edl_revision,
        "aspect_outputs": list(aspect_outputs),
        "encoder": encoder,
        "encode_sec": safe_encode,
        "output_duration_sec": safe_out,
        "video_duration_sec": round(max(0.0, video_duration_sec), 3),
        "audio_duration_sec": round(max(0.0, audio_duration_sec), 3),
        "input_duration_sec": safe_in,
        "dead_air_removed_sec": round(max(0.0, dead_air_removed_sec), 3),
        "total_removed_sec": round(max(0.0, safe_in - safe_out), 3),
        "render_sec_per_output_min": sec_per_min,
        "timestamp_kind": timestamp_kind,
        "per_aspect": per_aspect,
    }
    if caption_sync is not None:
        metrics["caption_sync"] = caption_sync
    return metrics


def _apply_final_result(
    doc: dict[str, Any],
    *,
    edl_revision: int,
    final_files: dict[str, Any],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    doc["final_edl_revision"] = edl_revision
    if doc.get("edl_revision") == edl_revision:
        prev_metrics = doc.get("metrics") if isinstance(doc.get("metrics"), dict) else {}
        merged_metrics = dict(metrics)
        if "proxy" in prev_metrics:
            merged_metrics["proxy"] = prev_metrics["proxy"]
        doc["status"] = "rendered"
        doc["final_files"] = final_files
        doc["metrics"] = merged_metrics
    return doc


def render_montage(
    job_id: str,
    *,
    mode: Literal["proxy", "final"],
    storage: montage_store.MontageStorage | None = None,
    on_progress: Callable[[int, str, str], None] | None = None,
    job_id_queue: str | None = None,
) -> dict[str, Any]:
    """Render proxy or final MP4 outputs matching EDL aspect_outputs, sidecars, and metrics."""
    if mode not in ("proxy", "final"):
        raise ValueError("INVALID_RENDER_MODE")

    store = (
        storage
        if storage is not None
        else montage_store.LocalMontageStorage(montage_store.DEFAULT_MONTAGE_ROOT)
    )
    job = montage_store.load_job(job_id, storage=store)
    edl = montage_store.load_edl(job_id, storage=store)
    if edl is None:
        raise ValueError("EDL_MISSING")

    edl_revision = int(job.get("edl_revision") or 0)
    if mode == "proxy" and edl_revision < 1:
        raise ValueError("INVALID_EDL_REVISION")

    _emit_progress(on_progress, 5, "validate", "Validating takes and EDL")
    takes_by_id, take_paths = _resolve_takes_metadata(job_id, job, store)
    validated = montage_edl.validate_edl(edl, takes_by_id)
    clips = validated["clips"]
    if not clips:
        raise ValueError("NO_CLIPS_IN_EDL")

    aspect_outputs: list[str] = list(validated["aspect_outputs"])
    audio_cfg = validated["audio"]
    size_table = _PROXY_SIZES if mode == "proxy" else _FINAL_SIZES

    expected_timeline_dur = _compute_expected_duration(clips, float(audio_cfg["crossfade_ms"]))
    projected_words = montage_edl.project_captions(validated)
    render_words = _clamp_caption_words(projected_words, expected_timeline_dur)
    caption_lines = montage_edl.group_caption_lines(render_words, max_chars=38)

    input_duration_sec = sum(float(t["duration_sec"]) for t in takes_by_id.values())
    dead_air_removed_sec = sum(
        max(0.0, float(d["out_sec"]) - float(d["in_sec"]))
        for d in validated["dropped"]
        if d["reason"] == "dead_air"
    )
    timestamp_kind = str((job.get("analysis") or {}).get("timestamp_kind") or "unknown")
    use_drawtext = mode == "proxy" and _ffmpeg_has_filter("drawtext")
    proxy_label = f"PROXY rev {edl_revision}" if mode == "proxy" else None

    selected_encoder = _select_video_encoder()
    used_encoders: list[str] = []
    rendered_files: dict[str, dict[str, Any]] = {}
    per_aspect: dict[str, dict[str, Any]] = {}
    first_out_local: str | None = None
    first_out_dur = 0.0
    first_video_dur = 0.0
    first_audio_dur = 0.0
    total_encode_sec = 0.0

    with tempfile.TemporaryDirectory(prefix=f"montage_render_{job_id}_{mode}_") as tmp_dir:
        for aspect_idx, aspect in enumerate(aspect_outputs):
            aspect_key, crop_key = _ASPECT_META[aspect]
            target_w, target_h = size_table[aspect]

            pct_start = 10 + int(aspect_idx * (70 / max(1, len(aspect_outputs))))
            _emit_progress(on_progress, pct_start, f"render_{aspect_key}", f"Rendering {mode} {aspect}")

            ass_local: str | None = None
            if caption_lines:
                ass_local = os.path.join(tmp_dir, f"captions_{aspect_key}.ass")
                ass_text = montage_edl.export_ass(
                    caption_lines,
                    width=target_w,
                    height=target_h,
                )
                with open(ass_local, "w", encoding="utf-8") as fh:
                    fh.write(ass_text)

            input_args, filter_complex, expected_dur = _build_filter_and_inputs(
                clips,
                takes_by_id,
                take_paths,
                width=target_w,
                height=target_h,
                crop_key=crop_key,
                crossfade_ms=float(audio_cfg["crossfade_ms"]),
                normalize_lufs=float(audio_cfg["normalize_lufs"]),
                true_peak_db=float(audio_cfg["true_peak_db"]),
                ass_path=ass_local,
                proxy_label=proxy_label,
                use_drawtext=use_drawtext,
            )

            out_name = f"{mode}_{aspect_key}.mp4"
            out_local = os.path.join(tmp_dir, out_name)
            t0 = time.monotonic()
            actual_encoder = _run_ffmpeg_render(
                input_args,
                filter_complex,
                out_local,
                mode=mode,
                encoder=selected_encoder,
                job_id_queue=job_id_queue,
            )
            elapsed = time.monotonic() - t0
            total_encode_sec += elapsed
            selected_encoder = actual_encoder
            used_encoders.append(actual_encoder)

            av_probe = _probe_stream_durations(out_local)
            _validate_rendered_av_sync(
                av_probe,
                expected_dur=expected_dur,
                mode=mode,
                aspect=aspect,
            )
            video_dur = float(av_probe["video_duration_sec"])
            audio_dur = float(av_probe["audio_duration_sec"])
            out_dur = float(av_probe["format_duration_sec"]) or max(video_dur, audio_dur) or expected_dur

            folder = "proxy" if mode == "proxy" else "output"
            job_rel = f"{folder}/{out_name}"
            stored = store.put_file(f"{job_id}/{job_rel}", out_local)
            rendered_files[aspect] = _job_rel_ref(job_rel, stored)
            per_aspect[aspect] = {
                "width": target_w,
                "height": target_h,
                "encode_sec": round(max(0.001, elapsed), 3),
                "output_duration_sec": round(out_dur, 3),
                "video_duration_sec": round(video_dur, 3),
                "audio_duration_sec": round(audio_dur, 3),
                "video_frames": int(av_probe["video_frames"]),
                "expected_duration_sec": round(expected_dur, 3),
                "encoder": actual_encoder,
            }

            if first_out_local is None:
                first_out_local = out_local
                first_out_dur = out_dur
                first_video_dur = video_dur
                first_audio_dur = audio_dur

        final_encoder = "libx264" if "libx264" in used_encoders else used_encoders[0]

        if mode == "proxy":
            metrics = _build_render_metrics(
                encode_sec=total_encode_sec,
                output_duration_sec=first_out_dur,
                video_duration_sec=first_video_dur,
                audio_duration_sec=first_audio_dur,
                input_duration_sec=input_duration_sec,
                dead_air_removed_sec=dead_air_removed_sec,
                encoder=final_encoder,
                timestamp_kind=timestamp_kind,
                edl_revision=edl_revision,
                aspect_outputs=aspect_outputs,
                per_aspect=per_aspect,
            )
            montage_store.record_proxy_rendered(
                job_id,
                proxy_edl_revision=edl_revision,
                files=rendered_files,
                status="proxy_ready",
                metrics=metrics,
                storage=store,
            )
            _emit_progress(on_progress, 100, "done", "Proxy render complete")
            return {
                "job_id": job_id,
                "mode": "proxy",
                "status": "proxy_ready",
                "edl_revision": edl_revision,
                "files": rendered_files,
                "metrics": metrics,
            }

        # mode == "final": export SRT/VTT/ASS sidecars, score caption sync, and persist metrics.json
        _emit_progress(on_progress, 85, "sidecars", "Writing caption sidecars and checking sync")
        actual_video_durs = [
            float(per_aspect[a]["video_duration_sec"])
            for a in aspect_outputs
            if per_aspect[a].get("video_duration_sec", 0.0) > 0.0
        ]
        sidecar_limit = min(actual_video_durs) if actual_video_durs else expected_timeline_dur
        sidecar_words = _clamp_caption_words(projected_words, sidecar_limit)
        sidecar_lines = montage_edl.group_caption_lines(sidecar_words, max_chars=38)

        primary_aspect = aspect_outputs[0]
        primary_w, primary_h = _FINAL_SIZES[primary_aspect]
        srt_text = montage_edl.export_srt(sidecar_lines)
        vtt_text = montage_edl.export_vtt(sidecar_lines)
        ass_text = montage_edl.export_ass(sidecar_lines, width=primary_w, height=primary_h)

        srt_ref = store.put_bytes(f"{job_id}/output/captions.srt", srt_text.encode("utf-8"))
        vtt_ref = store.put_bytes(f"{job_id}/output/captions.vtt", vtt_text.encode("utf-8"))
        ass_ref = store.put_bytes(f"{job_id}/output/captions.ass", ass_text.encode("utf-8"))
        per_aspect_ass_refs: dict[str, dict[str, Any]] = {}
        if len(aspect_outputs) > 1:
            for aspect in aspect_outputs:
                aspect_key, _ = _ASPECT_META[aspect]
                aw, ah = _FINAL_SIZES[aspect]
                aspect_dur = float(per_aspect[aspect].get("video_duration_sec") or sidecar_limit)
                aspect_words = _clamp_caption_words(projected_words, aspect_dur)
                aspect_lines = montage_edl.group_caption_lines(aspect_words, max_chars=38)
                aspect_ass_text = (
                    ass_text
                    if aspect == primary_aspect and aspect_dur == sidecar_limit
                    else montage_edl.export_ass(aspect_lines, width=aw, height=ah)
                )
                aspect_rel = f"output/captions_{aspect_key}.ass"
                stored_aspect_ass = store.put_bytes(f"{job_id}/{aspect_rel}", aspect_ass_text.encode("utf-8"))
                per_aspect_ass_refs[f"captions_{aspect_key}_ass"] = _job_rel_ref(aspect_rel, stored_aspect_ass)

        assert first_out_local is not None
        sync_wav = os.path.join(tmp_dir, "rendered_sync.wav")
        montage_analysis.extract_analysis_wav(first_out_local, sync_wav)
        caption_sync = montage_edl.evaluate_caption_sync(sidecar_words, sync_wav)

        metrics = _build_render_metrics(
            encode_sec=total_encode_sec,
            output_duration_sec=first_out_dur,
            video_duration_sec=first_video_dur,
            audio_duration_sec=first_audio_dur,
            input_duration_sec=input_duration_sec,
            dead_air_removed_sec=dead_air_removed_sec,
            encoder=final_encoder,
            timestamp_kind=timestamp_kind,
            edl_revision=edl_revision,
            aspect_outputs=aspect_outputs,
            per_aspect=per_aspect,
            caption_sync=caption_sync,
        )
        metrics_ref = store.put_bytes(
            f"{job_id}/output/metrics.json",
            _canonical_json_bytes(metrics),
            mode=_JSON_MODE,
        )

        final_files = dict(rendered_files)
        final_files["captions_srt"] = _job_rel_ref("output/captions.srt", srt_ref)
        final_files["captions_vtt"] = _job_rel_ref("output/captions.vtt", vtt_ref)
        final_files["captions_ass"] = _job_rel_ref("output/captions.ass", ass_ref)
        final_files.update(per_aspect_ass_refs)
        final_files["metrics"] = _job_rel_ref("output/metrics.json", metrics_ref)

        def _apply_final(doc: dict[str, Any]) -> dict[str, Any]:
            return _apply_final_result(
                doc,
                edl_revision=edl_revision,
                final_files=final_files,
                metrics=metrics,
            )

        updated_job = montage_store.update_job(job_id, _apply_final, storage=store)

        _emit_progress(on_progress, 100, "done", "Final render complete")
        return {
            "job_id": job_id,
            "mode": "final",
            "status": updated_job.get("status", "rendered"),
            "edl_revision": edl_revision,
            "final_edl_revision": edl_revision,
            "files": final_files,
            "metrics": metrics,
        }
