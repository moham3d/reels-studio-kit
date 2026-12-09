"""Project-internal deterministic pre-render reviewer.

Collects a read-only packet from a reel folder + Viedit project and runs
zero-token deterministic checks (metadata, assets, edit_plan, captions, audio,
video dimensions, cover aspect, publishing, and copy provenance).
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import snippet_catalog

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

_lock = threading.RLock()

VALID_TEMPLATES = {
    "editorial-cover", "chapter-title", "stat-counter", "comparison-chart",
    "bar-chart", "donut-chart", "progress-steps", "quote-highlight",
    "subscribe-cta", "timeline-era", "funnel-chart", "bullet-chart",
    "explainer-flow", "lower-third", "grid-bg", "bokeh-bg",
}
VALID_FONTS = {"cairo", "amiri", "tajawal", "ibm-plex", "changa", "lalezar", "playpen", "markazi", "system"}
VALID_CAPTION_PRESETS = {"editorial", "word-pill", "boxed", "clean-shadow", "neon"}
VALID_CAPTION_STYLES = {
    "cairo_bottom_pop", "editorial_inline_no_box", "paper_tarot_serif",
    "science_clean_shadow", "neon_high_impact", "boxed_documentary", "none",
}
VALID_LAYERS = {"background", "below-captions", "above-captions"}
VALID_PLACEMENTS = {"top", "center", "bottom", "fullscreen"}


def _rr():
    import reels_routes
    return reels_routes


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _read_json(path: str) -> Optional[Dict[str, Any]]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_json(path: str, data: Dict[str, Any], mode: int = 0o600) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _probe_safe(path: Optional[str]) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    try:
        proc = subprocess.run(
            [FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        if proc.returncode != 0:
            return {}
        raw = json.loads(proc.stdout or "{}")
        streams = raw.get("streams") or []
        v = next((s for s in streams if s.get("codec_type") == "video"), {})
        a = next((s for s in streams if s.get("codec_type") == "audio"), None)
        fmt = raw.get("format") or {}
        fps = 0.0
        rate = str(v.get("r_frame_rate") or "")
        if "/" in rate:
            num, den = rate.split("/", 1)
            if float(den or 0) > 0:
                fps = round(float(num) / float(den), 2)
        return {
            "duration": round(float(fmt.get("duration") or 0), 2),
            "size_bytes": os.path.getsize(path),
            "width": int(v.get("width") or 0),
            "height": int(v.get("height") or 0),
            "fps": fps,
            "has_audio": a is not None,
        }
    except Exception:
        return {}


def _silence_stats(path: Optional[str]) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    proc = subprocess.run([
        FFMPEG, "-i", path,
        "-af", "silencedetect=noise=-35dB:d=0.35",
        "-f", "null", "-",
    ], capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
    text = proc.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", text)]
    pairs = list(zip(starts, ends + [None] * (len(starts) - len(ends))))
    total = 0.0
    longest = 0.0
    lead_in = 0.0
    for start, end in pairs:
        if end is None:
            continue
        length = max(0.0, end - start)
        total += length
        longest = max(longest, length)
        if start <= 0.05:
            lead_in = max(lead_in, length)
    return {
        "silence_count": len(pairs),
        "total_silence_sec": round(total, 2),
        "longest_silence_sec": round(longest, 2),
        "lead_in_sec": round(lead_in, 2),
        "last_silence_start": round(starts[-1], 2) if starts else None,
        "has_trailing_silence": bool(starts and len(starts) > len(ends)),
    }


def _image_dimensions(path: Optional[str]) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    probe = _probe_safe(path)
    return {
        "width": probe.get("width") or 0,
        "height": probe.get("height") or 0,
        "size_bytes": probe.get("size_bytes") or (os.path.getsize(path) if os.path.isfile(path) else 0),
        "format": os.path.splitext(path)[1].lstrip(".").lower(),
    }


def _check(checks: List[Dict[str, Any]], check_id: str, status: str, detail: str,
           evidence: Optional[Dict[str, Any]] = None, reason_code: str = "") -> None:
    if status not in ("pass", "warn", "fail"):
        status = "warn"
    code = (reason_code or check_id).upper()
    checks.append({
        "id": check_id,
        "reason_code": code,
        "status": status,
        "detail": detail,
        "evidence": evidence or {},
    })


def _extract_style_override(plan: Optional[Dict[str, Any]]) -> Optional[Any]:
    if not isinstance(plan, dict):
        return None
    raw = plan.get("style_override")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, dict) and str(raw.get("reason") or "").strip():
        return raw
    return None


def _max_visual_gap(plan: Dict[str, Any], vo_dur: float, *, vo_silence: Optional[Dict[str, Any]] = None,
                    include_brolls: bool = True, include_overlays: bool = True) -> Tuple[float, Dict[str, Any]]:
    """Measure the largest uncovered visual gap (seconds) across the spoken VO span."""
    sil = vo_silence or {}
    span_start = max(0.0, float(sil.get("lead_in_sec") or 0.0))
    span_end = float(vo_dur or 0.0)
    if sil.get("has_trailing_silence") and sil.get("last_silence_start") is not None:
        tail_start = float(sil["last_silence_start"])
        if tail_start > span_start:
            span_end = min(span_end, tail_start)
    if span_end <= span_start:
        return 0.0, {"span_start": 0.0, "span_end": 0.0, "max_gap_sec": 0.0, "interval_count": 0}

    raw_intervals: List[Tuple[float, float]] = []
    for item in (plan.get("hyperframes") or []):
        if isinstance(item, dict):
            s = max(span_start, float(item.get("startSec") or 0))
            e = min(span_end, float(item.get("endSec") or 0))
            if e > s:
                raw_intervals.append((s, e))
    if include_brolls:
        for item in (plan.get("brolls") or []):
            if isinstance(item, dict):
                s = max(span_start, float(item.get("startSec") or 0))
                e = min(span_end, float(item.get("endSec") or 0))
                if e > s:
                    raw_intervals.append((s, e))
    if include_overlays:
        for item in (plan.get("motionOverlays") or []):
            if isinstance(item, dict) and str(item.get("template") or "") not in ("grid-bg", "bokeh-bg"):
                s = max(span_start, float(item.get("startSec") or 0))
                e = min(span_end, float(item.get("endSec") or 0))
                if e > s:
                    raw_intervals.append((s, e))
    for item in (plan.get("snippets") or []):
        if isinstance(item, dict) and str(item.get("layer") or "below-captions") != "background":
            s = max(span_start, float(item.get("startSec") or 0))
            e = min(span_end, float(item.get("endSec") or 0))
            if e > s:
                raw_intervals.append((s, e))

    if not raw_intervals:
        gap = round(span_end - span_start, 2)
        return gap, {
            "span_start": round(span_start, 2),
            "span_end": round(span_end, 2),
            "max_gap_sec": gap,
            "interval_count": 0,
        }

    raw_intervals.sort()
    merged: List[List[float]] = [[raw_intervals[0][0], raw_intervals[0][1]]]
    for s, e in raw_intervals[1:]:
        if s <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    max_gap = max(merged[0][0] - span_start, span_end - merged[-1][1])
    for idx in range(1, len(merged)):
        max_gap = max(max_gap, merged[idx][0] - merged[idx - 1][1])
    max_gap = round(max(0.0, max_gap), 2)
    return max_gap, {
        "span_start": round(span_start, 2),
        "span_end": round(span_end, 2),
        "max_gap_sec": max_gap,
        "interval_count": len(merged),
    }


# ---------------------------------------------------------------- context


def build_context(slug: str) -> Dict[str, Any]:
    rr = _rr()
    rdir = rr._reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError("Reel not found.")
    meta = rr._load_meta(slug)
    proj = os.path.join(rr.VIEDIT_PROJECTS_DIR, slug)
    work = os.path.join(proj, "work")
    script = rr._read_text_safe(os.path.join(rdir, "script.txt"))
    thumb_prompt = rr._read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
    plan = _read_json(os.path.join(work, "edit_plan.json"))
    plan_mtime = os.path.getmtime(os.path.join(work, "edit_plan.json")) if os.path.isfile(os.path.join(work, "edit_plan.json")) else 0
    meta_mtime = os.path.getmtime(os.path.join(rdir, "metadata.json")) if os.path.isfile(os.path.join(rdir, "metadata.json")) else 0
    assets = meta.get("assets") or {}
    vo_path = os.path.join(rdir, assets["vo"]["name"]) if assets.get("vo") else None
    final_path = os.path.join(rdir, assets["video"]["name"]) if assets.get("video") else None
    thumb_path = os.path.join(rdir, assets["thumb"]["name"]) if assets.get("thumb") else None
    vo_probe = _probe_safe(vo_path)
    final_probe = _probe_safe(final_path)
    thumb_probe = _image_dimensions(thumb_path)
    duration = float(final_probe.get("duration") or vo_probe.get("duration") or 0)
    if plan and not duration:
        ends = []
        for key in ("brolls", "hyperframes", "motionOverlays", "captions"):
            for item in plan.get(key) or []:
                if isinstance(item, dict) and item.get("endSec"):
                    ends.append(float(item.get("endSec")))
        duration = max(ends) if ends else 0.0
    files = {}
    for name in os.listdir(rdir):
        path = os.path.join(rdir, name)
        if os.path.isfile(path):
            files[name] = {"size_bytes": os.path.getsize(path)}
    broll_files = []
    for bdir in (os.path.join(work, "brolls"), os.path.join(proj, "brolls")):
        if os.path.isdir(bdir):
            for name in os.listdir(bdir):
                path = os.path.join(bdir, name)
                if os.path.isfile(path):
                    broll_files.append({"name": name, "size_bytes": os.path.getsize(path)})
            break
    overlay_files = []
    overlays_dir = os.path.join(work, "overlays")
    if os.path.isdir(overlays_dir):
        for name in os.listdir(overlays_dir):
            path = os.path.join(overlays_dir, name)
            if os.path.isfile(path):
                overlay_files.append({"name": name, "size_bytes": os.path.getsize(path)})
    copy_analysis = _read_json(os.path.join(rdir, "copy_analysis.json"))
    copy_rewrite = _read_json(os.path.join(rdir, "copy_rewrite.json"))
    return {
        "slug": slug,
        "dir": rdir,
        "project_dir": proj,
        "work_dir": work,
        "meta": meta,
        "script": script,
        "thumb_prompt": thumb_prompt,
        "plan": plan,
        "plan_mtime": plan_mtime,
        "meta_mtime": meta_mtime,
        "assets": assets,
        "files": files,
        "broll_files": broll_files,
        "overlay_files": overlay_files,
        "vo_path": vo_path,
        "final_path": final_path,
        "thumb_path": thumb_path,
        "vo_probe": vo_probe,
        "final_probe": final_probe,
        "thumb_probe": thumb_probe,
        "duration": round(duration, 3),
        "vo_silence": _silence_stats(vo_path),
        "copy_analysis": copy_analysis,
        "copy_rewrite": copy_rewrite,
    }


# ---------------------------------------------------------------- deterministic checks


def deterministic_checks(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    meta = ctx["meta"]
    plan = ctx["plan"]
    duration = ctx["duration"]
    fmt = meta.get("format") or "reel"
    status = meta.get("status") or "draft"
    script = ctx["script"] or ""
    assets = ctx["assets"] or {}
    vo = ctx["vo_probe"] or {}
    final = ctx["final_probe"] or {}
    thumb = ctx["thumb_probe"] or {}

    # Metadata
    missing_meta = []
    if not str(meta.get("title") or "").strip():
        missing_meta.append("title")
    if not str(meta.get("description") or "").strip():
        missing_meta.append("description")
    if not str(meta.get("hashtags") or "").strip():
        missing_meta.append("hashtags")
    if not str(meta.get("category") or "").strip():
        missing_meta.append("category")
    _check(checks, "metadata", "fail" if missing_meta else "pass",
           "Missing metadata: " + ", ".join(missing_meta) if missing_meta else "Core metadata is present.",
           {"missing": missing_meta},
           reason_code="MISSING_METADATA" if missing_meta else "METADATA_OK")
    if meta.get("caption_style") and meta["caption_style"] not in VALID_CAPTION_STYLES:
        _check(checks, "metadata_caption_style", "warn", f"Unknown caption_style: {meta['caption_style']}",
               reason_code="UNKNOWN_CAPTION_STYLE")
    if not str(script).strip():
        _check(checks, "script", "fail", "script.txt is empty.", reason_code="EMPTY_SCRIPT")
    else:
        _check(checks, "script", "pass", f"Script present ({len(script)} chars).", reason_code="SCRIPT_OK")

    # Assets / status
    if status in ("ready", "rendered", "scheduled", "published") and not assets.get("vo"):
        _check(checks, "asset_vo", "fail", "Voiceover is missing for a ready/rendered/published reel.",
               reason_code="MISSING_VO")
    elif assets.get("vo"):
        _check(checks, "asset_vo", "pass", f"Voiceover present ({vo.get('duration', 0)}s).",
               reason_code="VO_PRESENT")
    else:
        _check(checks, "asset_vo", "warn", "No voiceover yet (draft).", reason_code="MISSING_VO_DRAFT")

    if status in ("rendered", "scheduled", "published") and not assets.get("video"):
        _check(checks, "asset_video", "fail", "final.mp4 is missing for a rendered/scheduled/published reel.",
               reason_code="MISSING_FINAL_VIDEO")
    elif assets.get("video"):
        _check(checks, "asset_video", "pass", f"Final video present ({final.get('duration', 0)}s).",
               reason_code="FINAL_VIDEO_PRESENT")
    else:
        _check(checks, "asset_video", "warn", "No final video yet.", reason_code="NO_FINAL_VIDEO_YET")

    if not assets.get("thumb"):
        _check(checks, "asset_thumb", "fail" if status in ("scheduled", "published") else "warn",
               "Thumbnail is missing.", reason_code="MISSING_THUMBNAIL")
    else:
        _check(checks, "asset_thumb", "pass", f"Thumbnail present ({thumb.get('width', 0)}×{thumb.get('height', 0)}).",
               reason_code="THUMBNAIL_PRESENT")

    # Plan existence / shape
    if not plan:
        _check(checks, "edit_plan", "fail" if status in ("rendered", "scheduled", "published") else "warn",
               "No work/edit_plan.json found.", reason_code="MISSING_EDIT_PLAN")
    else:
        _check(checks, "edit_plan", "pass", "edit_plan.json is valid JSON.", reason_code="EDIT_PLAN_OK")
        sources = [k for k in ("cuts", "brolls", "hyperframes", "motionOverlays", "snippets") if plan.get(k)]
        if not sources and not plan.get("ctaEndCard"):
            _check(checks, "plan_source", "fail", "The plan has no cuts, Brolls, HyperFrames, snippets, motionOverlays, or CTA end card.",
                   reason_code="EMPTY_EDIT_PLAN")
        else:
            _check(checks, "plan_source", "pass", "Visual sources: " + ", ".join(sources or ["ctaEndCard"]),
                   reason_code="PLAN_SOURCES_OK")

    # Captions
    captions = plan.get("captions") if isinstance(plan, dict) else None
    caption_style = (plan or {}).get("captionStyle") or {}
    no_captions = str(meta.get("caption_style") or "") == "none"
    if not captions and not no_captions:
        _check(checks, "captions", "warn", "No captions in the plan.")
    elif isinstance(captions, list):
        issues = []
        previous_end = -1.0
        for index, cap in enumerate(captions):
            if not isinstance(cap, dict):
                issues.append(f"caption {index} is not an object")
                continue
            text = str(cap.get("text") or "").strip()
            start = float(cap.get("startSec") or 0)
            end = float(cap.get("endSec") or 0)
            if not text:
                issues.append(f"caption {index} is empty")
            if end <= start:
                issues.append(f"caption {index} has end <= start")
            if start < previous_end - 0.05:
                issues.append(f"caption {index} overlaps the previous caption")
            minimum = max(0.9, len(text) / 22.0)
            if end - start < minimum:
                issues.append(f"caption {index} flashes too fast ({round(end - start, 2)}s for {len(text)} chars)")
            if duration and end > duration + 0.5:
                issues.append(f"caption {index} ends after the video ({end}s > {duration}s)")
            previous_end = max(previous_end, end)
        _check(checks, "captions_timing", "fail" if issues else "pass",
               "; ".join(issues[:6]) if issues else f"{len(captions)} captions are ordered and timed.",
               reason_code="CAPTION_TIMING_INVALID" if issues else "CAPTIONS_TIMING_OK")
        font = str(caption_style.get("font") or "")
        installed_fonts = set(VALID_FONTS)
        try:
            installed_fonts.update(str(f.get("id") or "") for f in _rr()._list_fonts_catalog() if f.get("id"))
        except Exception:
            pass
        if font and font not in installed_fonts:
            _check(checks, "caption_font", "warn", f"Unknown caption font: {font}")
        preset = str(caption_style.get("preset") or "")
        if preset and preset not in VALID_CAPTION_PRESETS:
            _check(checks, "caption_preset", "warn", f"Unknown caption preset: {preset}")
        if re.search(r"[؀-ۿ]", script) and caption_style.get("rtl") is False:
            _check(checks, "caption_rtl", "warn", "Arabic script has rtl=false in captionStyle.")

    # Audio sync, BGM mix & EditPlan duration governance
    vo_src_mtime = 0.0
    if vo and ctx.get("vo_path") and os.path.isfile(ctx["vo_path"]):
        vo_src_mtime = os.path.getmtime(ctx["vo_path"])
        brolls_vo = os.path.join(ctx["work_dir"], "brolls", "vo.wav")
        if not os.path.isfile(brolls_vo):
            _check(
                checks, "audio_sync", "fail",
                "work/brolls/vo.wav is missing — sync uploaded vo.* before rendering.",
                {"vo_path": ctx["vo_path"], "brolls_vo": brolls_vo},
                reason_code="AUDIO_OUT_OF_SYNC",
            )
        else:
            dst_mtime = os.path.getmtime(brolls_vo)
            if vo_src_mtime > dst_mtime + 2.0:
                _check(
                    checks, "audio_sync", "fail",
                    "Uploaded vo.* is newer than work/brolls/vo.wav — re-sync audio before rendering.",
                    {"vo_mtime": round(vo_src_mtime, 2), "brolls_vo_mtime": round(dst_mtime, 2)},
                    reason_code="AUDIO_OUT_OF_SYNC",
                )
            else:
                _check(checks, "audio_sync", "pass", "work/brolls/vo.wav is in sync with latest vo.*.",
                       reason_code="AUDIO_IN_SYNC")

        vo_dur = float(vo.get("duration") or 0)
        if plan and vo_dur > 0:
            plan_end = 0.0
            for grp in ("captions", "motionOverlays", "hyperframes", "brolls", "snippets"):
                for item in plan.get(grp) or []:
                    if isinstance(item, dict):
                        try:
                            plan_end = max(plan_end, float(item.get("endSec") or 0))
                        except Exception:
                            pass
            if plan_end > 0 and abs(plan_end - vo_dur) > 1.8:
                _check(
                    checks, "vo_plan_duration", "fail",
                    f"VO duration ({vo_dur:.2f}s) differs from edit_plan timeline ({plan_end:.2f}s) by >1.8s — update captions/scenes to match the new VO.",
                    {"vo_dur": round(vo_dur, 2), "plan_end": round(plan_end, 2)},
                    reason_code="VO_PLAN_DURATION_MISMATCH",
                )
            elif plan_end > 0:
                _check(checks, "vo_plan_duration", "pass", f"VO ({vo_dur:.2f}s) matches edit_plan ({plan_end:.2f}s).",
                       reason_code="VO_PLAN_DURATION_OK")

    if plan:
        audio_asset = str((plan.get("audioTrack") or {}).get("asset") or "").replace("\\", "/")
        vo_bgm_path = os.path.join(ctx["work_dir"], "brolls", "vo_bgm.wav")
        vo_bgm_exists = os.path.isfile(vo_bgm_path) and os.path.getsize(vo_bgm_path) > 0
        if audio_asset.endswith("vo_bgm.wav"):
            if not vo_bgm_exists:
                _check(
                    checks, "bgm_mix_file", "fail",
                    "edit_plan audioTrack.asset points to vo_bgm.wav, but work/brolls/vo_bgm.wav does not exist on disk.",
                    {"audio_asset": audio_asset, "vo_bgm_path": vo_bgm_path},
                    reason_code="BGM_FILE_MISSING",
                )
            elif vo_src_mtime and vo_src_mtime > os.path.getmtime(vo_bgm_path) + 2.0:
                _check(
                    checks, "bgm_mix_sync", "fail",
                    "work/brolls/vo_bgm.wav is older than uploaded vo.* — re-mix BGM before rendering.",
                    {"vo_mtime": round(vo_src_mtime, 2), "vo_bgm_mtime": round(os.path.getmtime(vo_bgm_path), 2)},
                    reason_code="BGM_OUT_OF_SYNC",
                )
            else:
                _check(checks, "bgm_mix", "pass", "work/brolls/vo_bgm.wav exists and is in sync with vo.*.",
                       reason_code="BGM_MIXED_OK")
        elif vo_bgm_exists:
            _check(
                checks, "bgm_mix_plan", "fail",
                f"work/brolls/vo_bgm.wav exists on disk, but edit_plan audioTrack.asset is '{audio_asset or 'missing'}' (expected brolls/vo_bgm.wav).",
                {"audio_asset": audio_asset, "vo_bgm_path": vo_bgm_path},
                reason_code="BGM_NOT_IN_PLAN",
            )

    # Audio
    if vo and final:
        vo_dur = float(vo.get("duration") or 0)
        final_dur = float(final.get("duration") or 0)
        if final_dur + 0.75 < vo_dur:
            _check(checks, "audio_duration", "fail", f"Final video ({final_dur}s) is shorter than the VO ({vo_dur}s).",
                   reason_code="FINAL_SHORTER_THAN_VO")
        elif final_dur > vo_dur + 3:
            _check(checks, "audio_duration", "warn", f"Final video ({final_dur}s) is much longer than the VO ({vo_dur}s).",
                   reason_code="FINAL_LONGER_THAN_VO")
        else:
            _check(checks, "audio_duration", "pass", f"Final {final_dur}s matches VO {vo_dur}s.",
                   reason_code="AUDIO_DURATION_OK")
        if not final.get("has_audio"):
            _check(checks, "audio_stream", "fail", "Final video has no audio stream.",
                   reason_code="NO_AUDIO_STREAM")
        else:
            _check(checks, "audio_stream", "pass", "Final video has an audio stream.",
                   reason_code="AUDIO_STREAM_OK")
        silence = ctx.get("vo_silence") or {}
        if silence.get("longest_silence_sec", 0) > 1.2:
            _check(checks, "audio_silence", "warn", f"Longest silence is {silence['longest_silence_sec']}s; tighten the VO.")
        if silence.get("lead_in_sec", 0) < 0.08:
            _check(checks, "audio_lead_in", "warn", "VO may start too abruptly (lead-in < 0.08s).")

    # Video specs
    if final:
        expected = (1080, 1920) if fmt == "reel" else (1920, 1080)
        width = int(final.get("width") or 0)
        height = int(final.get("height") or 0)
        if (width, height) != expected:
            _check(checks, "video_dimensions", "fail",
                   f"Final is {width}×{height}; expected {expected[0]}×{expected[1]} for {fmt}.",
                   reason_code="BAD_VIDEO_DIMENSIONS")
        else:
            _check(checks, "video_dimensions", "pass", f"Final is {width}×{height}.",
                   reason_code="VIDEO_DIMENSIONS_OK")
        fps = float(final.get("fps") or 0)
        if fps and abs(fps - 30) > 1:
            _check(checks, "video_fps", "warn", f"Final fps is {fps}; expected 30.")
        elif fps:
            _check(checks, "video_fps", "pass", "Final is 30fps.")

    # Cover
    if thumb:
        expected_ratio = 9 / 16 if fmt == "reel" else 16 / 9
        width = float(thumb.get("width") or 0)
        height = float(thumb.get("height") or 0)
        if width and height:
            ratio = width / height
            if abs(ratio - expected_ratio) > 0.06:
                _check(checks, "cover_aspect", "fail",
                       f"Cover is {int(width)}×{int(height)} ({ratio:.2f}); expected {fmt} ({expected_ratio:.2f}).",
                       reason_code="BAD_COVER_ASPECT")
            else:
                _check(checks, "cover_aspect", "pass", f"Cover aspect matches {fmt}.",
                       reason_code="COVER_ASPECT_OK")
        if thumb.get("size_bytes", 0) < 5000:
            _check(checks, "cover_quality", "warn", "Cover file is very small; verify it is not blank.")

    # Plan references and timing
    if plan:
        project = ctx["project_dir"]
        broll_dir = os.path.join(ctx["work_dir"], "brolls")
        issues = []
        for index, item in enumerate(plan.get("brolls") or []):
            if not isinstance(item, dict):
                continue
            asset = str(item.get("asset") or "")
            if asset and not os.path.isfile(os.path.join(project, asset)):
                issues.append(f"broll {index} missing: {asset}")
            start = float(item.get("startSec") or 0)
            end = float(item.get("endSec") or 0)
            if end <= start:
                issues.append(f"broll {index} has end <= start")
            if duration and end > duration + 0.5:
                issues.append(f"broll {index} ends after the video")
        _check(checks, "broll_refs", "fail" if issues else "pass",
               "; ".join(issues[:6]) if issues else "Broll references look valid.",
               reason_code="BROKEN_BROLL_REF" if issues else "BROLL_REFS_OK")
        issues = []
        overlay_names = {item["name"] for item in ctx.get("overlay_files") or []}
        for index, item in enumerate(plan.get("hyperframes") or []):
            if not isinstance(item, dict):
                continue
            scene = str(item.get("sceneId") or "")
            rendered = str(item.get("renderedPath") or "")
            html_path = str(item.get("htmlPath") or "")
            exists = (
                (rendered and os.path.isfile(os.path.join(project, rendered)))
                or (html_path and os.path.isfile(os.path.join(project, html_path)))
                or (scene and (scene + ".webm") in overlay_names)
            )
            if not exists:
                issues.append(f"hyperframe {index} has no rendered/html scene ({scene or '?'})")
            start = float(item.get("startSec") or 0)
            end = float(item.get("endSec") or 0)
            if end <= start:
                issues.append(f"hyperframe {index} has end <= start")
            if duration and end > duration + 0.5:
                issues.append(f"hyperframe {index} ends after the video")
        _check(checks, "hyperframe_refs", "fail" if issues else "pass",
               "; ".join(issues[:6]) if issues else "HyperFrame references look valid.",
               reason_code="BROKEN_HYPERFRAME_REF" if issues else "HYPERFRAME_REFS_OK")
        issues = []
        for index, item in enumerate(plan.get("motionOverlays") or []):
            if not isinstance(item, dict):
                continue
            template = str(item.get("template") or "")
            start = float(item.get("startSec") or 0)
            end = float(item.get("endSec") or 0)
            if template not in VALID_TEMPLATES:
                issues.append(f"motionOverlay {index} has unknown template {template}")
            if end <= start:
                issues.append(f"motionOverlay {index} has end <= start")
            if duration and end > duration + 0.5:
                issues.append(f"motionOverlay {index} ends after the video")
            if item.get("layer") and item["layer"] not in VALID_LAYERS:
                issues.append(f"motionOverlay {index} has invalid layer")
            if item.get("placement") and item["placement"] not in VALID_PLACEMENTS:
                issues.append(f"motionOverlay {index} has invalid placement")
        _check(checks, "motion_overlay_refs", "fail" if issues else "pass",
               "; ".join(issues[:6]) if issues else "Motion overlay references look valid.",
               reason_code="INVALID_MOTION_OVERLAY" if issues else "MOTION_OVERLAY_REFS_OK")

        snippets_list = [x for x in (plan.get("snippets") or []) if isinstance(x, dict)]
        if snippets_list:
            sn_issues = []
            unknown_ids = []
            for index, item in enumerate(snippets_list):
                sid = str(item.get("snippetId") or "").strip()
                if not sid or not snippet_catalog.has_snippet(sid):
                    unknown_ids.append(sid or "?")
                    sn_issues.append(f"snippet {index} unknown snippetId '{sid}'")
                start = float(item.get("startSec") or 0)
                end = float(item.get("endSec") or 0)
                if end <= start:
                    sn_issues.append(f"snippet {index} has end <= start")
                if duration and end > duration + 0.5:
                    sn_issues.append(f"snippet {index} ends after the video")
            _check(
                checks, "snippet_refs", "fail" if sn_issues else "pass",
                "; ".join(sn_issues[:6]) if sn_issues else f"{len(snippets_list)} modular snippet(s) validated.",
                {"unknown_ids": unknown_ids} if unknown_ids else {},
                reason_code="UNKNOWN_SNIPPET_ID" if unknown_ids else ("INVALID_SNIPPET_REF" if sn_issues else "SNIPPET_REFS_OK"),
            )

        # Strict template identity & speech-span visual gap governance (<= 7.0s)
        template_id = str(meta.get("template_id") or "").strip()
        style_override = _extract_style_override(plan)
        style_fail = "warn" if style_override else "fail"
        override_note = " (downgraded via style_override)" if style_override else ""
        hyperframes_list = [x for x in (plan.get("hyperframes") or []) if isinstance(x, dict)]
        fg_snippets = [x for x in snippets_list if str(x.get("layer") or "below-captions") != "background"]
        brolls_list = [x for x in (plan.get("brolls") or []) if isinstance(x, dict)]
        fg_overlays = [
            x for x in (plan.get("motionOverlays") or [])
            if isinstance(x, dict) and str(x.get("template") or "") not in ("grid-bg", "bokeh-bg")
        ]
        vo_dur_for_gap = float((vo or {}).get("duration") or duration or 0)
        rich_scenes_count = len(hyperframes_list) + len(fg_snippets) + len(brolls_list)

        if template_id == "paper-3d-motion":
            if rich_scenes_count == 0:
                _check(checks, "template_visual_snippets", style_fail,
                       f"Theme 'paper-3d-motion' requires rich scenes in snippets[], hyperframes[], or Stickman brolls[] (use GET /reels/api/catalog/search){override_note}.",
                       {"template_id": template_id, "style_override": style_override},
                       reason_code="MISSING_VISUAL_SNIPPETS")
            elif vo_dur_for_gap > 20.0 and rich_scenes_count < 3:
                _check(checks, "template_visual_variety", style_fail,
                       f"Reel > 20s ({vo_dur_for_gap:.1f}s) has only {rich_scenes_count} rich visual scene(s); include >= 3 varied snippets/hyperframes/brolls{override_note}.",
                       {"rich_scenes": rich_scenes_count, "vo_dur": round(vo_dur_for_gap, 2), "style_override": style_override},
                       reason_code="LOW_VISUAL_VARIETY")
            else:
                _check(checks, "template_visual_snippets", "pass",
                       f"Theme 'paper-3d-motion' has {len(fg_snippets)} modular snippet(s), {len(hyperframes_list)} HyperFrame(s), {len(brolls_list)} B-roll(s).",
                       reason_code="TEMPLATE_SNIPPETS_OK")
        elif template_id in ("flow-cinematic", "flow-images-ken-burns", "cinematic-flow"):
            if not brolls_list:
                _check(checks, "template_brolls", style_fail,
                       f"Theme '{template_id}' requires at least 1 B-roll scene (brolls[] is empty){override_note}.",
                       {"template_id": template_id, "style_override": style_override},
                       reason_code="MISSING_BROLLS")
            else:
                _check(checks, "template_brolls", "pass",
                       f"Theme '{template_id}' has {len(brolls_list)} B-roll scene(s).",
                       reason_code="TEMPLATE_BROLLS_OK")
        elif template_id == "smart-hybrid":
            if rich_scenes_count == 0:
                _check(checks, "template_hybrid_scenes", style_fail,
                       f"Template 'smart-hybrid' requires at least 1 HyperFrame, snippet, or B-roll scene{override_note}.",
                       {"template_id": template_id, "style_override": style_override},
                       reason_code="MISSING_VISUAL_SNIPPETS")
            if not fg_overlays and not fg_snippets:
                _check(checks, "template_hybrid_overlay", style_fail,
                       f"Template 'smart-hybrid' requires at least 1 foreground motionOverlay or snippet{override_note}.",
                       {"template_id": template_id, "style_override": style_override},
                       reason_code="MISSING_MOTION_OVERLAY")

        if vo_dur_for_gap > 8.0:
            max_gap, gap_ev = _max_visual_gap(
                plan, vo_dur_for_gap, vo_silence=ctx.get("vo_silence"), include_brolls=True, include_overlays=True
            )
            if style_override:
                gap_ev["style_override"] = style_override
            if max_gap > 7.0:
                _check(checks, "visual_continuity", style_fail,
                       f"Visual gap of {max_gap}s exceeds 7.0s limit across speech span ({gap_ev['span_start']}s..{gap_ev['span_end']}s){override_note}.",
                       gap_ev,
                       reason_code="VISUAL_GAP_TOO_LONG")
            else:
                _check(checks, "visual_continuity", "pass",
                       f"Max visual gap across speech span is {max_gap}s (<= 7.0s).",
                       gap_ev,
                       reason_code="VISUAL_CONTINUITY_OK")
        for field in ("audioTrack", "voiceover"):
            audio_asset = str((plan.get(field) or {}).get("asset") or "")
            if not audio_asset:
                continue
            found_audio = os.path.isfile(os.path.join(project, audio_asset)) or os.path.isfile(
                os.path.join(ctx["work_dir"], audio_asset)
            )
            _check(checks, "audio_asset" if field == "audioTrack" else "voiceover_asset",
                   "pass" if found_audio else "fail",
                   f"{field} asset: {audio_asset}")
        audio_asset = str((plan.get("audioTrack") or {}).get("asset") or "")
        if (plan.get("audioTrack") or {}).get("duckDuringSpeech") and audio_asset and (
            audio_asset.endswith("vo.wav") or audio_asset.endswith("vo_bgm.wav")
        ):
            _check(checks, "audio_ducking", "warn", "duckDuringSpeech is enabled on the voice track; verify it is not muting the VO.")

    # Publishing
    if status == "published":
        urls = [meta.get("youtube_url"), meta.get("facebook_url"), meta.get("instagram_url"), meta.get("tiktok_url")]
        if not any(urls):
            _check(checks, "publish_urls", "fail", "Status is published but no platform URL is saved.",
                   reason_code="MISSING_PUBLISH_URLS")
        else:
            _check(checks, "publish_urls", "pass", "At least one platform URL is saved.",
                   reason_code="PUBLISH_URLS_OK")
    if meta.get("scheduled_at"):
        try:
            datetime.fromisoformat(str(meta["scheduled_at"]))
            _check(checks, "schedule", "pass", "scheduled_at parses.", reason_code="SCHEDULE_OK")
        except Exception:
            _check(checks, "schedule", "fail", f"scheduled_at is not valid ISO-8601: {meta['scheduled_at']}",
                   reason_code="INVALID_SCHEDULE")
    if meta.get("publish_platforms"):
        _check(checks, "platforms", "pass", f"Target platforms: {meta['publish_platforms']}")

    # Copy rights
    if ctx.get("copy_analysis") or ctx.get("copy_rewrite"):
        rights = (meta.get("copy_source") or {}).get("rights_confirmed_at")
        _check(checks, "copy_rights", "pass" if rights else "fail",
               "Copy provenance has a rights confirmation." if rights else "Copy-derived reel has no rights confirmation.")
        overlap = (ctx.get("copy_rewrite") or {}).get("overlap")
        warning = (ctx.get("copy_rewrite") or {}).get("warning")
        if warning:
            _check(checks, "copy_overlap", "fail", f"Rewritten script has high overlap with the reference ({overlap}).")
        elif overlap is not None:
            _check(checks, "copy_overlap", "pass", f"Rewritten-script overlap is {overlap}.")

    return checks


# ---------------------------------------------------------------- Deterministic review


def run_review(slug: str, strict: bool = False) -> Dict[str, Any]:
    rr = _rr()
    slug = rr._sanitize_reel_id(slug)
    ctx = build_context(slug)
    checks = deterministic_checks(ctx)

    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    passes = [c for c in checks if c["status"] == "pass"]
    score = round(100 * (len(passes) + 0.5 * len(warns)) / max(len(checks), 1))
    blocking = bool(fails)
    verdict = "needs_changes" if blocking else "ok"
    summary = f"{len(passes)} passed, {len(warns)} warnings, {len(fails)} failures (deterministic)."

    errors = [c["detail"] for c in checks if c["status"] == "fail"]
    warnings = [c["detail"] for c in checks if c["status"] == "warn"]
    reason_codes = [c.get("reason_code") or c["id"].upper() for c in fails]
    style_override_val = _extract_style_override(ctx.get("plan"))
    result = {
        "reel_id": slug,
        "verdict": verdict,
        "ok": verdict == "ok",
        "score": score,
        "summary": summary,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "reason_codes": reason_codes,
        "style_override": style_override_val,
        "modifications": [],
        "blocking": blocking,
        "model": "deterministic",
        "provider_configured": False,
        "generated_at": _now_iso(),
        "generated_at_ts": time.time(),
    }
    rdir = ctx["dir"]
    with _lock:
        path = os.path.join(rdir, "review.json")
        if os.path.isfile(path):
            try:
                shutil.copy2(path, os.path.join(rdir, "review_prev.json"))
            except Exception:
                pass
        _write_json(path, result, mode=0o600)
    return result


def latest_review(slug: str) -> Optional[Dict[str, Any]]:
    rr = _rr()
    slug = rr._sanitize_reel_id(slug)
    return _read_json(os.path.join(rr._reel_dir(slug), "review.json"))


def is_fresh(slug: str, review: Optional[Dict[str, Any]]) -> bool:
    if not review:
        return False
    rr = _rr()
    rdir = rr._reel_dir(slug)
    plan_path = os.path.join(rr.VIEDIT_PROJECTS_DIR, slug, "work", "edit_plan.json")
    brolls_vo = os.path.join(rr.VIEDIT_PROJECTS_DIR, slug, "work", "brolls", "vo.wav")
    brolls_bgm = os.path.join(rr.VIEDIT_PROJECTS_DIR, slug, "work", "brolls", "vo_bgm.wav")
    latest = 0.0
    check_paths = [os.path.join(rdir, "metadata.json"), plan_path, brolls_vo, brolls_bgm]
    for ext in ("wav", "mp3", "m4a"):
        check_paths.append(os.path.join(rdir, f"vo.{ext}"))
    for path in check_paths:
        if os.path.isfile(path):
            latest = max(latest, os.path.getmtime(path))
    return float(review.get("generated_at_ts") or 0) >= latest


def gate(slug: str, review_mode: str = "require", force: bool = False) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Return (allowed, review). `review_mode` is require|skip."""
    if review_mode == "skip":
        return True, None
    rr = _rr()
    slug = rr._sanitize_reel_id(slug)
    review = latest_review(slug)
    if not is_fresh(slug, review):
        review = run_review(slug, strict=False)
    if force:
        return True, review
    if not review:
        return True, None
    if review.get("verdict") == "ok" and not review.get("blocking"):
        return True, review
    return False, review
