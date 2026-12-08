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
           evidence: Optional[Dict[str, Any]] = None) -> None:
    if status not in ("pass", "warn", "fail"):
        status = "warn"
    checks.append({
        "id": check_id,
        "status": status,
        "detail": detail,
        "evidence": evidence or {},
    })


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
           {"missing": missing_meta})
    if meta.get("caption_style") and meta["caption_style"] not in VALID_CAPTION_STYLES:
        _check(checks, "metadata_caption_style", "warn", f"Unknown caption_style: {meta['caption_style']}")
    if not str(script).strip():
        _check(checks, "script", "fail", "script.txt is empty.")
    else:
        _check(checks, "script", "pass", f"Script present ({len(script)} chars).")

    # Assets / status
    if status in ("ready", "rendered", "scheduled", "published") and not assets.get("vo"):
        _check(checks, "asset_vo", "fail", "Voiceover is missing for a ready/rendered/published reel.")
    elif assets.get("vo"):
        _check(checks, "asset_vo", "pass", f"Voiceover present ({vo.get('duration', 0)}s).")
    else:
        _check(checks, "asset_vo", "warn", "No voiceover yet (draft).")

    if status in ("rendered", "scheduled", "published") and not assets.get("video"):
        _check(checks, "asset_video", "fail", "final.mp4 is missing for a rendered/scheduled/published reel.")
    elif assets.get("video"):
        _check(checks, "asset_video", "pass", f"Final video present ({final.get('duration', 0)}s).")
    else:
        _check(checks, "asset_video", "warn", "No final video yet.")

    if not assets.get("thumb"):
        _check(checks, "asset_thumb", "fail" if status in ("scheduled", "published") else "warn",
               "Thumbnail is missing.")
    else:
        _check(checks, "asset_thumb", "pass", f"Thumbnail present ({thumb.get('width', 0)}×{thumb.get('height', 0)}).")

    # Plan existence / shape
    if not plan:
        _check(checks, "edit_plan", "fail" if status in ("rendered", "scheduled", "published") else "warn",
               "No work/edit_plan.json found.")
    else:
        _check(checks, "edit_plan", "pass", "edit_plan.json is valid JSON.")
        sources = [k for k in ("cuts", "brolls", "hyperframes", "motionOverlays") if plan.get(k)]
        if not sources and not plan.get("ctaEndCard"):
            _check(checks, "plan_source", "fail", "The plan has no cuts, Brolls, HyperFrames, motionOverlays, or CTA end card.")
        else:
            _check(checks, "plan_source", "pass", "Visual sources: " + ", ".join(sources or ["ctaEndCard"]))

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
               "; ".join(issues[:6]) if issues else f"{len(captions)} captions are ordered and timed.")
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

    # Audio sync & EditPlan duration governance
    if vo and ctx.get("vo_path") and os.path.isfile(ctx["vo_path"]):
        brolls_vo = os.path.join(ctx["work_dir"], "brolls", "vo.wav")
        if os.path.isfile(brolls_vo):
            src_mtime = os.path.getmtime(ctx["vo_path"])
            dst_mtime = os.path.getmtime(brolls_vo)
            if src_mtime > dst_mtime + 2.0:
                _check(
                    checks, "audio_sync", "fail",
                    "Uploaded vo.* is newer than work/brolls/vo.wav — re-sync audio before rendering.",
                )
            else:
                _check(checks, "audio_sync", "pass", "work/brolls/vo.wav is in sync with latest vo.*.")

        vo_dur = float(vo.get("duration") or 0)
        if plan and vo_dur > 0:
            plan_end = 0.0
            for grp in ("captions", "motionOverlays", "hyperframes", "brolls"):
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
                )
            elif plan_end > 0:
                _check(checks, "vo_plan_duration", "pass", f"VO ({vo_dur:.2f}s) matches edit_plan ({plan_end:.2f}s).")

    # Audio
    if vo and final:
        vo_dur = float(vo.get("duration") or 0)
        final_dur = float(final.get("duration") or 0)
        if final_dur + 0.75 < vo_dur:
            _check(checks, "audio_duration", "fail", f"Final video ({final_dur}s) is shorter than the VO ({vo_dur}s).")
        elif final_dur > vo_dur + 3:
            _check(checks, "audio_duration", "warn", f"Final video ({final_dur}s) is much longer than the VO ({vo_dur}s).")
        else:
            _check(checks, "audio_duration", "pass", f"Final {final_dur}s matches VO {vo_dur}s.")
        if not final.get("has_audio"):
            _check(checks, "audio_stream", "fail", "Final video has no audio stream.")
        else:
            _check(checks, "audio_stream", "pass", "Final video has an audio stream.")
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
                   f"Final is {width}×{height}; expected {expected[0]}×{expected[1]} for {fmt}.")
        else:
            _check(checks, "video_dimensions", "pass", f"Final is {width}×{height}.")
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
                       f"Cover is {int(width)}×{int(height)} ({ratio:.2f}); expected {fmt} ({expected_ratio:.2f}).")
            else:
                _check(checks, "cover_aspect", "pass", f"Cover aspect matches {fmt}.")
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
               "; ".join(issues[:6]) if issues else "Broll references look valid.")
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
               "; ".join(issues[:6]) if issues else "HyperFrame references look valid.")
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
               "; ".join(issues[:6]) if issues else "Motion overlay references look valid.")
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
            _check(checks, "publish_urls", "fail", "Status is published but no platform URL is saved.")
        else:
            _check(checks, "publish_urls", "pass", "At least one platform URL is saved.")
    if meta.get("scheduled_at"):
        try:
            datetime.fromisoformat(str(meta["scheduled_at"]))
            _check(checks, "schedule", "pass", "scheduled_at parses.")
        except Exception:
            _check(checks, "schedule", "fail", f"scheduled_at is not valid ISO-8601: {meta['scheduled_at']}")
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
    result = {
        "reel_id": slug,
        "verdict": verdict,
        "ok": verdict == "ok",
        "score": score,
        "summary": summary,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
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
    latest = 0.0
    for path in (os.path.join(rdir, "metadata.json"), plan_path):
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
