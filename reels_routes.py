"""
Reels & Shorts Manager (/reels) for Unified VRAM Gateway.
Manages per-reel folders under /media/data/uploads/reels/{reel_id}/:
  - metadata.json (title, category, description, hashtags, status, youtube_url, facebook_url)
  - script.txt
  - thumb_prompt.txt
  - vo.<ext> (e.g. vo.wav)
  - thumb.<ext> (e.g. thumb.jpg / thumb.png)
  - final.mp4
"""

import asyncio
import base64
import binascii
import copy
import difflib
import json
import mimetypes
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

import auto_plan
import chrome_overlay_renderer
import flow_media
import gpu_preprocess
import job_queue
import overlay_renderer
import overlay_templates
import plate_prompt
import publish_all
import rate_limit
import reel_review
import reels_session
import snippet_catalog

UPLOADS_BASE = os.path.abspath(
    os.environ.get("REELS_UPLOADS_BASE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
)
REELS_BASE = os.path.abspath(os.environ.get("REELS_DATA_DIR", os.path.join(UPLOADS_BASE, "reels")))
DOCS_DIR = os.path.join(UPLOADS_BASE, "documents")
VOICE_DIR = os.path.join(UPLOADS_BASE, "voice")
VIDEOS_DIR = os.path.join(UPLOADS_BASE, "videos")
TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
UI_DIR = os.path.join(TEMPLATE_DIR, "ui")

VIEDIT_PROJECTS_DIR = os.path.abspath(
    os.environ.get("VIEDIT_PROJECTS_DIR", os.path.join(UPLOADS_BASE, "viedit_projects"))
)
VIEDIT_CLI = os.environ.get("VIEDIT_CLI", "viedit")
YOUTUBE_SCRIPT_DIR = os.environ.get("YOUTUBE_SCRIPT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "credentials"))
YOUTUBE_PYTHON = os.environ.get("YOUTUBE_PYTHON", os.sys.executable if hasattr(os, "sys") else "python3")

VOICE_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_IMAGE_UPLOAD_MB = max(1, int(os.environ.get("REELS_MAX_IMAGE_UPLOAD_MB", "10") or "10"))
MAX_IMAGE_UPLOAD_BYTES = MAX_IMAGE_UPLOAD_MB * 1024 * 1024

MAX_UPLOAD_MB = int(os.environ.get("REELS_MAX_UPLOAD_MB", "500"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024


class UploadTooLarge(ValueError):
    """Raised when a single uploaded asset exceeds REELS_MAX_UPLOAD_MB."""

os.makedirs(REELS_BASE, exist_ok=True)

router = APIRouter()


def _sanitize_reel_id(raw: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "").strip()).strip("-_").lower()
    return slug or f"reel-{int(time.time())}"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _reel_dir(reel_id: str) -> str:
    return os.path.join(REELS_BASE, _sanitize_reel_id(reel_id))


def _meta_path(reel_id: str) -> str:
    return os.path.join(_reel_dir(reel_id), "metadata.json")


def _read_text_safe(path: str) -> str:
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            pass
    return ""


def _render_page(filename: str) -> HTMLResponse:
    """Serve an HTML template with the shared studio shell injected."""
    page = _read_text_safe(os.path.join(TEMPLATE_DIR, filename))
    if not page:
        return HTMLResponse("<h1>Template not found</h1>", status_code=404)
    shell = _read_text_safe(os.path.join(UI_DIR, "shell.html"))
    return HTMLResponse(
        page.replace("<!-- @shell -->", shell),
        headers={"Cache-Control": "no-cache"},
    )


def _parse_script_header(text: str, fallback_title: str) -> Dict[str, str]:
    title = fallback_title
    category = ""
    for line in text.splitlines()[:12]:
        s = line.strip()
        if s.startswith("الحلقة:"):
            title = s.split(":", 1)[1].strip() or title
        elif s.startswith("المجال:"):
            category = s.split(":", 1)[1].strip()
        elif s.lower().startswith("title:"):
            title = s.split(":", 1)[1].strip() or title
    return {"title": title, "category": category}


def _find_asset(rdir: str, prefix: str, exts: set) -> Optional[str]:
    if not os.path.isdir(rdir):
        return None
    for fname in sorted(os.listdir(rdir)):
        stem, ext = os.path.splitext(fname)
        if stem == prefix and ext.lower() in exts:
            return fname
    return None


def _compute_assets(reel_id: str) -> Dict[str, Any]:
    rdir = _reel_dir(reel_id)
    vo_file = _find_asset(rdir, "vo", VOICE_EXTS)
    cover_file = (
        _find_asset(rdir, "cover", IMAGE_EXTS)
        or _find_asset(rdir, "thumb", IMAGE_EXTS)
        or _find_asset(rdir, "post", IMAGE_EXTS)
    )
    reel_bg_file = _find_asset(rdir, "reel_bg", IMAGE_EXTS)
    video_file = _find_asset(rdir, "final", VIDEO_EXTS)
    has_script = os.path.isfile(os.path.join(rdir, "script.txt"))
    cover_prompt_fname = (
        "cover_prompt.txt"
        if os.path.isfile(os.path.join(rdir, "cover_prompt.txt"))
        else ("thumb_prompt.txt" if os.path.isfile(os.path.join(rdir, "thumb_prompt.txt")) else None)
    )

    def _file_info(fname: Optional[str]) -> Optional[Dict[str, Any]]:
        if not fname:
            return None
        fpath = os.path.join(rdir, fname)
        if not os.path.isfile(fpath):
            return None
        st = os.stat(fpath)
        return {
            "name": fname,
            "size_bytes": st.st_size,
            "url": f"/reels/files/{reel_id}/{fname}?v={int(st.st_mtime_ns // 1_000_000)}",
        }

    cover_info = _file_info(cover_file)
    cover_prompt_info = _file_info(cover_prompt_fname)
    return {
        "vo": _file_info(vo_file),
        "cover": cover_info,
        "thumb": cover_info,
        "reel_bg": _file_info(reel_bg_file),
        "video": _file_info(video_file),
        "script": _file_info("script.txt") if has_script else None,
        "cover_prompt": cover_prompt_info,
        "thumb_prompt": cover_prompt_info,
    }


def _normalize_format(val: Any) -> str:
    return "long" if str(val or "").strip().lower() == "long" else "reel"


def _normalize_background_source(val: Any) -> str:
    return "flow" if str(val or "").strip().lower() == "flow" else "default"


VALID_PROFILE_TEMPLATE_IDS = ("flow-images", "flow-videos", "snippet-only")


def _normalize_template_id(val: Any) -> str:
    """Fall back to the default strict profile when metadata is missing/stale."""
    v = str(val or "").strip()
    return v if v in VALID_PROFILE_TEMPLATE_IDS else "flow-images"


def _normalize_caption_style(val: Any) -> str:
    """Keep only presets that exist in CAPTION_FONT_VARIANTS ('none' = no captions)."""
    v = str(val or "").strip()
    if not v:
        return "lalezar_pop"
    if v == "none":
        return "none"
    return v if any(t.get("id") == v for t in CAPTION_FONT_VARIANTS) else "lalezar_pop"


def _derived_aspect(fmt: str) -> str:
    return "16:9" if fmt == "long" else "9:16"


def _align_prompt_aspect(prompt: str, aspect: str) -> Tuple[str, bool]:
    """Rewrite orientation words so a Flow prompt matches the format aspect.

    Users/agents often paste a landscape post prompt into a reel (or vice
    versa). The format is the single source of truth, so the prompt text is
    aligned before it reaches Google Flow.
    """
    text = str(prompt or "")
    if aspect == "9:16":
        aligned = re.sub(r"(?i)\blandscape\b", "vertical", text)
        aligned = re.sub(r"(?i)\bhorizontal\b", "vertical", aligned)
        aligned = re.sub(r"(?i)\b16\s*[:x]\s*9\b", "9:16", aligned)
    else:
        aligned = re.sub(r"(?i)\bvertical\b", "landscape", text)
        aligned = re.sub(r"(?i)\bportrait\b", "landscape", aligned)
        aligned = re.sub(r"(?i)\b9\s*[:x]\s*16\b", "16:9", aligned)
    return aligned, aligned != text


def _plan_aspect_target(plan_obj: Dict[str, Any], fmt: str) -> str:
    pw = int(plan_obj.get("width") or 0) if isinstance(plan_obj, dict) else 0
    ph = int(plan_obj.get("height") or 0) if isinstance(plan_obj, dict) else 0
    if pw and ph:
        return "vertical" if ph > pw else "wide"
    return "wide" if _normalize_format(fmt) == "long" else "vertical"


def _plan_unsupported_snippets_error(plan_obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return a structured rejection when snippets[] cannot be drawn by the engine.

    The catalog is the search index; the engine's SNIPPET_REGISTRY is the
    contract. A snippet id that the catalog advertises but the engine lacks
    must be rejected at upload, not silently rendered as something else.
    """
    if not isinstance(plan_obj, dict):
        return None
    unsupported = snippet_catalog.find_unsupported_snippets(plan_obj.get("snippets") or [])
    if not unsupported:
        return None
    return {
        "error": (
            f"edit_plan.json uses {len(unsupported)} snippet(s) the skia engine cannot draw. "
            "Fix snippets[] before saving."
        ),
        "reason_code": "UNSUPPORTED_SNIPPET",
        "unsupported": unsupported,
        "supported_snippets": sorted(snippet_catalog.supported_snippet_ids()),
        "guidance": snippet_catalog.engine_guidance(),
        "catalog_search": "GET /reels/api/catalog/search?q=<concept>&aspect=9:16",
    }


def _snippet_has_text_rect_card(snippet: Dict[str, Any]) -> bool:
    """Return True if a snippet draws a text-rect card (e.g. skia-canvas-draw rect + text)."""
    if not isinstance(snippet, dict):
        return False
    props = snippet.get("props") if isinstance(snippet.get("props"), dict) else {}
    if snippet.get("explicitCard") is True or snippet.get("allowCardOverAsset") is True or props.get("explicitCard") is True:
        return False
    commands = props.get("commands")
    if isinstance(commands, list) and commands:
        has_rect = False
        has_text = False
        for cmd in commands:
            if not isinstance(cmd, dict):
                continue
            kind = str(cmd.get("type") or cmd.get("op") or cmd.get("kind") or "").strip().lower()
            if kind == "rect":
                has_rect = True
            elif kind == "text":
                has_text = True
        if has_rect and has_text:
            return True
    return False


def _plan_card_over_asset_error(plan_obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Reject plans where any scene with a visual asset also carries a text-rect card snippet."""
    if not isinstance(plan_obj, dict):
        return None
    asset_intervals: List[Tuple[float, float, str]] = []
    for b in plan_obj.get("brolls") or []:
        if isinstance(b, dict) and str(b.get("asset") or "").strip():
            asset_intervals.append((float(b.get("startSec") or 0), float(b.get("endSec") or 0), str(b.get("asset"))))
    if not asset_intervals:
        return None

    violations: List[Dict[str, Any]] = []
    for idx, s in enumerate(plan_obj.get("snippets") or []):
        if not _snippet_has_text_rect_card(s):
            continue
        s_start = float(s.get("startSec") or 0)
        s_end = float(s.get("endSec") or 0)
        overlapping = [
            asset for a_start, a_end, asset in asset_intervals
            if s_start < a_end and s_end > a_start
        ]
        if overlapping:
            violations.append({
                "snippet_index": idx,
                "snippetId": s.get("snippetId"),
                "startSec": s_start,
                "endSec": s_end,
                "overlapping_assets": overlapping[:4],
            })
    if not violations:
        return None
    return {
        "error": (
            f"edit_plan.json emits {len(violations)} text-rect card snippet(s) over scenes that already have visual assets. "
            "Remove card snippets from scenes with assets (unless explicitCard=true is set explicitly)."
        ),
        "reason_code": "CARD_OVER_VISUAL_ASSET",
        "violations": violations,
    }


def _plan_scene_overlay_error(plan_obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Reject plans where any scene in scenes[] lacks a valid overlay or has duration mismatch."""
    if not isinstance(plan_obj, dict):
        return None
    scenes = plan_obj.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return None

    try:
        fps = float(plan_obj.get("fps") or 30.0)
    except Exception:
        fps = 30.0
    if fps <= 0:
        fps = 30.0
    one_frame_tol = (1.0 / fps) + 1e-4

    for idx, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            return {
                "error": f"Scene {idx} must be a JSON object with background and overlay.",
                "reason_code": "OVERLAY_MISSING",
                "scene_index": idx,
            }
        sid = str(sc.get("id") or f"scene_{idx + 1}")
        try:
            start_sec = float(sc["start_sec"])
            end_sec = float(sc["end_sec"])
        except Exception:
            return {
                "error": f"Scene '{sid}' is missing numeric start_sec / end_sec.",
                "reason_code": "OVERLAY_DURATION_MISMATCH",
                "scene_id": sid,
            }
        shot_dur = end_sec - start_sec
        if shot_dur <= 0:
            return {
                "error": f"Scene '{sid}' has non-positive shot duration ({shot_dur:.3f}s).",
                "reason_code": "OVERLAY_DURATION_MISMATCH",
                "scene_id": sid,
            }

        ov = sc.get("overlay")
        if not isinstance(ov, dict) or not ov:
            return {
                "error": f"Scene '{sid}' has no overlay. Every scene requires an EffectCraft overlay.",
                "reason_code": "OVERLAY_MISSING",
                "scene_id": sid,
            }

        tpl = str(ov.get("template") or "").strip().lower()
        is_custom = bool(
            ov.get("jsx")
            or ov.get("commands")
            or tpl == "custom"
            or (str(ov.get("renderer") or "").strip().lower() in ("effectcraft", "chrome-lane") and str(ov.get("asset") or "").strip())
        )
        valid_templates = set(overlay_templates.OVERLAY_TEMPLATES) | set(chrome_overlay_renderer.CHROME_TEMPLATES)
        if not is_custom and tpl not in valid_templates:
            return {
                "error": (
                    f"Scene '{sid}' has unknown overlay template '{tpl}'. "
                    f"Provide custom 'jsx'/'commands' (or template='custom' with rendered asset) "
                    f"or one of: {', '.join(sorted(valid_templates))}."
                ),
                "reason_code": "OVERLAY_TEMPLATE_INVALID",
                "scene_id": sid,
            }

        try:
            ov_dur = float(ov["duration_sec"])
        except Exception:
            return {
                "error": f"Scene '{sid}' overlay is missing numeric duration_sec.",
                "reason_code": "OVERLAY_DURATION_MISMATCH",
                "scene_id": sid,
            }
        if abs(ov_dur - shot_dur) > one_frame_tol:
            return {
                "error": (
                    f"Scene '{sid}' overlay.duration_sec ({ov_dur:.3f}s) does not match shot duration "
                    f"({shot_dur:.3f}s) within 1 frame ({one_frame_tol:.4f}s)."
                ),
                "reason_code": "OVERLAY_DURATION_MISMATCH",
                "scene_id": sid,
                "overlay_duration_sec": ov_dur,
                "shot_duration_sec": round(shot_dur, 4),
            }
    return None


def _plan_aspect_error(plan_obj: Dict[str, Any], fmt: str) -> Optional[Dict[str, Any]]:
    """Return a structured rejection when snippets[] don't match the format."""
    if not isinstance(plan_obj, dict):
        return None
    target = _plan_aspect_target(plan_obj, fmt)
    mismatches = snippet_catalog.find_aspect_mismatches(plan_obj.get("snippets") or [], target)
    if not mismatches:
        return None
    return {
        "error": (
            f"edit_plan.json uses {len(mismatches)} snippet(s) authored for the opposite "
            f"aspect. This reel is {_derived_aspect(fmt)}; fix snippets[] before saving."
        ),
        "reason_code": "WIDE_SNIPPET_IN_VERTICAL" if target == "vertical" else "VERTICAL_SNIPPET_IN_WIDE",
        "target_aspect": _derived_aspect(fmt),
        "mismatches": mismatches,
        "guidance": snippet_catalog.aspect_guidance(target),
        "catalog_search": (
            "GET /reels/api/catalog/search?q=<concept>&aspect="
            + ("9:16" if target == "vertical" else "16:9")
        ),
    }


def _overlay_live_job(stored_job: Any) -> Dict[str, Any]:
    base = dict(stored_job) if isinstance(stored_job, dict) else {"status": "idle", "message": ""}
    st = base.get("status") or "idle"
    jid = base.get("job_id")
    if st in ("queued", "running") and jid:
        qjob = job_queue.queue.get_job(str(jid))
        if qjob:
            qst = qjob.get("status") or st
            if qst == "cancelled":
                qst = "idle"
            merged = {
                **base,
                "status": qst,
                "message": qjob.get("message") or base.get("message") or "",
                "position": qjob.get("position", 0),
                "started_ts": qjob.get("started_ts") or base.get("started_ts") or 0.0,
            }
            for key in ("progress", "stage", "rendered_frames", "total_frames", "eta_sec"):
                if qjob.get(key) is not None:
                    merged[key] = qjob[key]
            if qjob.get("extra"):
                merged["extra"] = qjob["extra"]
            return merged
        return {"status": "idle", "message": ""}
    return base


def _load_meta(reel_id: str) -> Dict[str, Any]:
    rdir = _reel_dir(reel_id)
    mpath = _meta_path(reel_id)
    meta: Dict[str, Any] = {}
    if os.path.isfile(mpath):
        try:
            with open(mpath, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}

    script_text = _read_text_safe(os.path.join(rdir, "script.txt"))
    parsed = _parse_script_header(script_text, reel_id.replace("-", " ").replace("_", " ").title())
    assets = _compute_assets(reel_id)

    status = meta.get("status") or ""
    if not status:
        if meta.get("youtube_url") or meta.get("facebook_url") or meta.get("instagram_url") or meta.get("tiktok_url"):
            status = "published"
        elif assets["video"]:
            status = "rendered"
        elif assets["vo"] and assets["script"]:
            status = "ready"
        else:
            status = "draft"
    elif status == "scheduled" and meta.get("scheduled_at"):
        try:
            dt = datetime.fromisoformat(meta["scheduled_at"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt <= datetime.now(timezone.utc):
                status = "published"
        except Exception:
            pass

    fmt_norm = _normalize_format(meta.get("format"))
    default_pub_platforms = "youtube,facebook" if fmt_norm == "long" else "youtube,facebook,instagram,tiktok"

    return {
        "reel_id": reel_id,
        "title": meta.get("title") or parsed["title"],
        "category": meta.get("category") or parsed["category"],
        "description": meta.get("description", ""),
        "hashtags": meta.get("hashtags", "#shorts #reels"),
        "status": status,
        "youtube_url": meta.get("youtube_url", ""),
        "facebook_url": meta.get("facebook_url", ""),
        "instagram_url": meta.get("instagram_url", ""),
        "tiktok_url": meta.get("tiktok_url", ""),
        "scheduled_at": meta.get("scheduled_at", ""),
        "views": meta.get("views", 0),
        "youtube_views": meta.get("youtube_views", 0),
        "template_id": _normalize_template_id(meta.get("template_id")),
        "bgm_track": meta.get("bgm_track", ""),
        "bgm_offset_sec": meta.get("bgm_offset_sec", "0"),
        "cover_mode": meta.get("cover_mode", "keep"),
        "hook_line1": meta.get("hook_line1", ""),
        "hook_line2": meta.get("hook_line2", ""),
        "publish_mode": meta.get("publish_mode", "render_only"),
        "publish_platforms": meta.get("publish_platforms") or default_pub_platforms,
        "post_prompt": meta.get("post_prompt", ""),
        "background_source": _normalize_background_source(meta.get("background_source")),
        "bg_prompt": meta.get("bg_prompt", ""),
        "art_style": meta.get("art_style", ""),
        "caption_style": _normalize_caption_style(meta.get("caption_style")),
        "audience_tone": meta.get("audience_tone", "curious-documentary"),
        "format": fmt_norm,
        "aspect_ratio": _derived_aspect(fmt_norm),
        "created_at": meta.get("created_at") or _now_iso(),
        "updated_at": meta.get("updated_at") or _now_iso(),
        "render_job": _overlay_live_job(meta.get("render_job")),
        "publish_job": _overlay_live_job(meta.get("publish_job")),
        "prompt_version": int(meta.get("prompt_version") or 1),
        "prompt_dirty": bool(meta.get("prompt_dirty", False)),
        "scenes": list(meta.get("scenes") or []) if isinstance(meta.get("scenes"), list) else [],
        "assets": assets,
    }


def _save_meta(reel_id: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    rdir = _reel_dir(reel_id)
    os.makedirs(rdir, exist_ok=True)
    clean = {k: v for k, v in meta.items() if k != "assets"}
    clean["reel_id"] = reel_id
    clean["updated_at"] = _now_iso()
    with open(_meta_path(reel_id), "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    return _load_meta(reel_id)


def migrate_existing_uploads() -> List[str]:
    """Idempotently migrate flat uploads (documents/*-script.txt, voice/*-VO.*, octopus/) into /reels/{reel_id}/."""
    migrated: List[str] = []

    # 1. Scan documents/*-script.txt and *-thumb.txt
    if os.path.isdir(DOCS_DIR):
        for fname in sorted(os.listdir(DOCS_DIR)):
            fpath = os.path.join(DOCS_DIR, fname)
            if not os.path.isfile(fpath):
                continue
            if fname.endswith("-script.txt"):
                slug = _sanitize_reel_id(fname[:-len("-script.txt")])
                rdir = _reel_dir(slug)
                os.makedirs(rdir, exist_ok=True)
                dest = os.path.join(rdir, "script.txt")
                if not os.path.exists(dest):
                    shutil.move(fpath, dest)
                    migrated.append(slug)
            elif fname.endswith("-thumb.txt"):
                slug = _sanitize_reel_id(fname[:-len("-thumb.txt")])
                rdir = _reel_dir(slug)
                os.makedirs(rdir, exist_ok=True)
                dest = os.path.join(rdir, "thumb_prompt.txt")
                if not os.path.exists(dest):
                    shutil.move(fpath, dest)
                    migrated.append(slug)

    # 2. Scan voice/*-VO.<ext>
    if os.path.isdir(VOICE_DIR):
        for fname in sorted(os.listdir(VOICE_DIR)):
            fpath = os.path.join(VOICE_DIR, fname)
            if not os.path.isfile(fpath):
                continue
            stem, ext = os.path.splitext(fname)
            if stem.lower().endswith("-vo") and ext.lower() in VOICE_EXTS:
                slug = _sanitize_reel_id(stem[:-3])
                rdir = _reel_dir(slug)
                os.makedirs(rdir, exist_ok=True)
                dest = os.path.join(rdir, f"vo{ext.lower()}")
                if not os.path.exists(dest):
                    shutil.move(fpath, dest)
                    migrated.append(slug)

    # 3. Special case: /media/data/uploads/octopus/
    octo_dir = os.path.join(UPLOADS_BASE, "octopus")
    if os.path.isdir(octo_dir):
        rdir = _reel_dir("octopus")
        os.makedirs(rdir, exist_ok=True)
        for src_name, dst_name in [
            ("script.txt", "script.txt"),
            ("vo.wav", "vo.wav"),
            (os.path.join("output", "final.mp4"), "final.mp4"),
        ]:
            src = os.path.join(octo_dir, src_name)
            dst = os.path.join(rdir, dst_name)
            if os.path.isfile(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)
                migrated.append("octopus")

    # 4. Special case: great_emu_war_1932
    emu_vid = os.path.join(VIDEOS_DIR, "great_emu_war_1932.mp4")
    emu_meta = os.path.join(DOCS_DIR, "great_emu_war_1932_meta.txt")
    if os.path.isfile(emu_vid) and not os.path.exists(_reel_dir("great-emu-war-1932")):
        rdir = _reel_dir("great-emu-war-1932")
        os.makedirs(rdir, exist_ok=True)
        shutil.copy2(emu_vid, os.path.join(rdir, "final.mp4"))
        if os.path.isfile(emu_meta):
            shutil.copy2(emu_meta, os.path.join(rdir, "script.txt"))
        _save_meta(
            "great-emu-war-1932",
            {
                "title": "The Great Emu War of 1932: When Australia Lost to Birds",
                "category": "History",
                "description": (
                    "In 1932, 20,000 wild emus invaded Western Australian farms—so the government "
                    "sent soldiers with Lewis machine guns and 10,000 rounds of ammo. Six days later, "
                    "the military retreated in defeat."
                ),
                "hashtags": "#GreatEmuWar #HistoryShorts #WeirdHistory #Australia #FunnyHistory #Shorts #Reels",
                "status": "published",
                "youtube_url": "https://youtube.com/watch?v=rIgzLQI2acI",
                "facebook_url": "https://www.facebook.com/HW2021/reels/",
            },
        )
        migrated.append("great-emu-war-1932")

    # Ensure metadata.json exists for every reel folder
    for slug in sorted(set(migrated)):
        if not os.path.isfile(_meta_path(slug)):
            _save_meta(slug, _load_meta(slug))

    return sorted(set(migrated))


# Run migration once on module import
migrate_existing_uploads()


async def _save_upload_file(up: UploadFile, dest_path: str) -> int:
    total = 0
    os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
    try:
        with open(dest_path, "wb") as f:
            while True:
                chunk = await up.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise UploadTooLarge(f"Upload exceeds the {MAX_UPLOAD_MB} MB limit.")
                f.write(chunk)
    except UploadTooLarge:
        try:
            os.remove(dest_path)
        except OSError:
            pass
        raise
    return total


def _remove_existing_prefix(rdir: str, prefix: str, exts: set):
    for fname in os.listdir(rdir):
        stem, ext = os.path.splitext(fname)
        if stem == prefix and ext.lower() in exts:
            os.remove(os.path.join(rdir, fname))


# ==================== HTML PAGES ====================

@router.get("/reels", response_class=HTMLResponse)
@router.get("/reels/", response_class=HTMLResponse)
@router.get("/videos", response_class=HTMLResponse)
@router.get("/videos/", response_class=HTMLResponse)
async def reels_dashboard_page():
    return _render_page("reels.html")


@router.get("/reels/docs", response_class=HTMLResponse)
async def reels_docs_page():
    return _render_page("docs.html")


# Filtering buttons removed from catalog page
@router.get("/reels/catalog", response_class=HTMLResponse)
async def reels_catalog_page():
    return _render_page("catalog.html")


@router.get("/reels/settings", response_class=HTMLResponse)
async def reels_settings_page():
    return _render_page("settings.html")


@router.get("/reels/copy-motion")
async def reels_copy_motion_removed():
    return Response(content='{"error":"Copy Motion has been removed"}', status_code=404, media_type="application/json")


@router.get("/reels/ui/{file_name}")
async def api_serve_ui_asset(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(UI_DIR, safe_name)
    if os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(
            target,
            media_type=mime_type or "application/octet-stream",
            headers={"Cache-Control": "public, max-age=300"},
        )
    return Response(content='{"error":"UI asset not found"}', status_code=404, media_type="application/json")


@router.get("/reels/mcp")
async def mcp_server_info(request: Request):
    # Must be registered before /reels/{reel_id}, otherwise the dynamic page
    # route shadows this endpoint and MCP clients receive dashboard HTML.
    return _mcp_server_info_payload(request)


@router.get("/reels/{reel_id}", response_class=HTMLResponse)
async def reel_detail_page(reel_id: str):
    return _render_page("reel_detail.html")


# ==================== API ENDPOINTS (API KEY PROTECTED) ====================

@router.get("/reels/api/list")
async def api_list_reels(format: Optional[str] = None, status: Optional[str] = None):
    filter_fmt = _normalize_format(format) if format and format.strip() else None
    filter_status = status.strip().lower() if status and status.strip() else None
    reels = []
    counts = {"draft": 0, "ready": 0, "rendered": 0, "scheduled": 0, "published": 0}
    if os.path.isdir(REELS_BASE):
        for entry in os.listdir(REELS_BASE):
            rdir = os.path.join(REELS_BASE, entry)
            if not os.path.isdir(rdir):
                continue
            meta = _load_meta(entry)
            if filter_fmt and meta.get("format", "reel") != filter_fmt:
                continue
            st = meta["status"]
            counts[st] = counts.get(st, 0) + 1
            if filter_status and st != filter_status:
                continue
            reels.append(meta)

    reels.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return {
        "reels": reels,
        "stats": {
            "total": len(reels),
            "counts": counts,
            "base_dir": REELS_BASE,
        },
    }


@router.post("/reels/api/migrate")
async def api_migrate_reels():
    migrated = migrate_existing_uploads()
    return {"status": "ok", "migrated": migrated}


@router.post("/reels/api/create")
async def api_create_reel(
    reel_id: str = Form(...),
    title: str = Form(""),
    category: str = Form(""),
    description: str = Form(""),
    hashtags: str = Form("#shorts #reels"),
    script_text: str = Form(""),
    thumb_prompt: str = Form(""),
    post_prompt: str = Form(""),
    background_source: str = Form(""),
    bg_prompt: str = Form(""),
    art_style: str = Form(""),
    caption_style: str = Form("lalezar_pop"),
    audience_tone: str = Form("curious-documentary"),
    format: str = Form("reel"),
    template_id: str = Form(""),
    bgm_track: str = Form(""),
    bgm_offset_sec: str = Form("0"),
    cover_mode: str = Form("keep"),
    hook_line1: str = Form(""),
    hook_line2: str = Form(""),
    publish_mode: str = Form("render_only"),
    publish_platforms: str = Form(""),
    scheduled_at: str = Form(""),
    force: bool = Form(False),
    vo_file: Optional[UploadFile] = File(None),
    script_file: Optional[UploadFile] = File(None),
    thumb_prompt_file: Optional[UploadFile] = File(None),
    thumb_file: Optional[UploadFile] = File(None),
    video_file: Optional[UploadFile] = File(None),
):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if os.path.isdir(rdir) and not force:
        cur_st = _load_meta(slug).get("status", "")
        has_media_or_script = bool(
            (script_file and script_file.filename)
            or script_text.strip()
            or (vo_file and vo_file.filename)
            or (video_file and video_file.filename)
        )
        if cur_st in ("published", "scheduled") and has_media_or_script:
            return Response(
                content=json.dumps({"error": f"Reel '{slug}' is already {cur_st}; pass force=true to overwrite media/script."}),
                status_code=409,
                media_type="application/json",
            )
    os.makedirs(rdir, exist_ok=True)

    if script_file and script_file.filename:
        await _save_upload_file(script_file, os.path.join(rdir, "script.txt"))
    elif script_text.strip():
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write(script_text)

    if thumb_prompt_file and thumb_prompt_file.filename:
        await _save_upload_file(thumb_prompt_file, os.path.join(rdir, "thumb_prompt.txt"))
    elif thumb_prompt.strip():
        with open(os.path.join(rdir, "thumb_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(thumb_prompt)

    if vo_file and vo_file.filename:
        ext = os.path.splitext(vo_file.filename)[1].lower()
        if ext not in VOICE_EXTS:
            ext = ".wav"
        _remove_existing_prefix(rdir, "vo", VOICE_EXTS)
        await _save_upload_file(vo_file, os.path.join(rdir, f"vo{ext}"))

    if thumb_file and thumb_file.filename:
        ext = os.path.splitext(thumb_file.filename)[1].lower()
        if ext not in IMAGE_EXTS:
            ext = ".jpg"
        _remove_existing_prefix(rdir, "thumb", IMAGE_EXTS)
        await _save_upload_file(thumb_file, os.path.join(rdir, f"thumb{ext}"))

    if video_file and video_file.filename:
        ext = os.path.splitext(video_file.filename)[1].lower()
        if ext not in VIDEO_EXTS:
            ext = ".mp4"
        _remove_existing_prefix(rdir, "final", VIDEO_EXTS)
        await _save_upload_file(video_file, os.path.join(rdir, f"final{ext}"))

    existing = _load_meta(slug)
    if title.strip():
        existing["title"] = title.strip()
    if category.strip():
        existing["category"] = category.strip()
    if description.strip():
        existing["description"] = description.strip()
    if hashtags.strip():
        existing["hashtags"] = hashtags.strip()
    for pkey, pval in (
        ("template_id", template_id),
        ("bgm_track", bgm_track),
        ("bgm_offset_sec", bgm_offset_sec),
        ("cover_mode", cover_mode),
        ("hook_line1", hook_line1),
        ("hook_line2", hook_line2),
        ("publish_mode", publish_mode),
        ("publish_platforms", publish_platforms),
        ("scheduled_at", scheduled_at),
        ("post_prompt", post_prompt),
        ("bg_prompt", bg_prompt),
        ("art_style", art_style),
        ("caption_style", caption_style),
        ("audience_tone", audience_tone),
    ):
        if pval is not None and str(pval).strip() != "":
            existing[pkey] = str(pval).strip()
    existing["format"] = _normalize_format(format if format.strip() else existing.get("format"))
    if background_source.strip():
        existing["background_source"] = _normalize_background_source(background_source)
    if existing.get("status") not in ("published", "scheduled"):
        existing["status"] = ""  # recompute from assets
    saved = _save_meta(slug, existing)

    return {
        "status": "ok",
        "reel_id": slug,
        "page_url": f"/reels/{slug}",
        "reel": saved,
    }


BGM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "bgm")


@router.get("/reels/api/bgm")
async def api_list_bgm():
    os.makedirs(BGM_DIR, exist_ok=True)
    tracks = []
    for fname in sorted(os.listdir(BGM_DIR)):
        if fname.lower().endswith((".mp3", ".wav", ".m4a", ".ogg")):
            fpath = os.path.join(BGM_DIR, fname)
            tracks.append({
                "filename": fname,
                "name": os.path.splitext(fname)[0].replace("-", " ").title(),
                "size_kb": round(os.path.getsize(fpath) / 1024, 1),
                "url": f"/reels/bgm/{fname}",
            })
    return {"tracks": tracks}


@router.post("/reels/api/bgm/upload")
async def api_upload_bgm(file: UploadFile = File(...)):
    os.makedirs(BGM_DIR, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", os.path.basename(file.filename or "track.mp3")).strip("-")
    stem, ext = os.path.splitext(safe_name)
    if not stem or stem == ".":
        safe_name = f"track-{int(datetime.now().timestamp())}{ext or '.mp3'}"
    if not safe_name.lower().endswith((".mp3", ".wav", ".m4a", ".ogg")):
        return Response(content='{"error":"Only mp3/wav/m4a/ogg allowed"}', status_code=400, media_type="application/json")
    dest = os.path.join(BGM_DIR, safe_name)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"uploaded": safe_name, "url": f"/reels/bgm/{safe_name}"}


@router.get("/reels/bgm/{file_name}")
async def api_serve_bgm(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(BGM_DIR, safe_name)
    if os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(target, media_type=mime_type or "audio/mpeg")
    return Response(content='{"error":"BGM not found"}', status_code=404, media_type="application/json")


@router.delete("/reels/api/bgm/{file_name}")
async def api_delete_bgm(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(BGM_DIR, safe_name)
    if os.path.isfile(target):
        os.remove(target)
        return {"deleted": safe_name}
    return Response(content='{"error":"BGM not found"}', status_code=404, media_type="application/json")


FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "viedit", "assets", "fonts")
BUILTIN_FONT_MAP = {
    "cairo-arabic.woff2": "cairo",
    "Amiri-Bold.ttf": "amiri",
    "Tajawal-Bold.ttf": "tajawal",
    "IBMPlexSansArabic-Bold.ttf": "ibm-plex",
    "Changa-Variable.ttf": "changa",
    "Lalezar-Regular.ttf": "lalezar",
    "PlaypenSansArabic[wght].ttf": "playpen",
    "MarkaziText[wght].ttf": "markazi",
}


def _list_fonts_catalog():
    os.makedirs(FONTS_DIR, exist_ok=True)
    items = []
    for fname in sorted(os.listdir(FONTS_DIR)):
        if not fname.lower().endswith((".ttf", ".otf", ".woff2", ".woff")):
            continue
        fpath = os.path.join(FONTS_DIR, fname)
        stem = os.path.splitext(fname)[0]
        font_id = BUILTIN_FONT_MAP.get(fname, stem)
        items.append({
            "id": font_id,
            "filename": fname,
            "builtin": fname in BUILTIN_FONT_MAP,
            "size_kb": round(os.path.getsize(fpath) / 1024, 1),
            "url": f"/reels/fonts/{fname}",
        })
    return items


@router.get("/reels/api/fonts")
async def api_list_fonts():
    return {"fonts": _list_fonts_catalog()}


@router.post("/reels/api/fonts/upload")
async def api_upload_font(file: UploadFile = File(...)):
    os.makedirs(FONTS_DIR, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", os.path.basename(file.filename or "CustomFont.ttf")).strip("-")
    stem, ext = os.path.splitext(safe_name)
    if not stem or stem == ".":
        safe_name = f"CustomFont-{int(datetime.now().timestamp())}{ext or '.ttf'}"
        stem = os.path.splitext(safe_name)[0]
    if not safe_name.lower().endswith((".ttf", ".otf", ".woff2", ".woff")):
        return Response(content='{"error":"Only .ttf/.otf/.woff2/.woff font files allowed"}', status_code=400, media_type="application/json")
    dest = os.path.join(FONTS_DIR, safe_name)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"uploaded": safe_name, "id": stem, "url": f"/reels/fonts/{safe_name}"}


@router.get("/reels/fonts/{file_name}")
async def api_serve_font(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(FONTS_DIR, safe_name)
    if os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(target, media_type=mime_type or "font/ttf")
    return Response(content='{"error":"Font not found"}', status_code=404, media_type="application/json")


@router.delete("/reels/api/fonts/{file_name}")
async def api_delete_font(file_name: str):
    safe_name = os.path.basename(file_name)
    if safe_name in BUILTIN_FONT_MAP:
        return Response(content='{"error":"Cannot delete built-in font"}', status_code=400, media_type="application/json")
    target = os.path.join(FONTS_DIR, safe_name)
    if os.path.isfile(target):
        os.remove(target)
        return {"deleted": safe_name}
    return Response(content='{"error":"Font not found"}', status_code=404, media_type="application/json")


TEMPLATES_CATALOG = [
    {
        "id": "flow-images",
        "name": "Flow-Images (Generated Images + Transparent Skia + Pop Captions)",
        "desc": "Strict Profile 1: Generate any # of scene images via Google Flow with prompts tailored to leave clean negative space in the exact Skia placement zone, layer transparent Skia snippets on top in that exact placement, and burn Pop Captions (lalezar ONLY) highlighting spoken words.",
        "tools": "Google Flow Images (CDP 9223) + ffmpeg Ken Burns + Transparent Skia Snippets + Pop Captions (lalezar)",
        "visual_source": "google_flow_images_and_transparent_skia",
        "ken_burns": True,
        "allowed_fonts": ["lalezar"],
        "allowed_caption_styles": ["lalezar_pop", "none"],
        "skia_transparent_required": True,
        "visual_identity": flow_media.UNIFIED_VISUAL_IDENTITY,
        "placement_zones": {
            "9:16": {
                "top": "Upper third (y: 150..720) — prompt must keep upper sky/space clean & uncluttered for transparent Skia",
                "center": "Middle band (y: 560..1360) — prompt must frame subject at edges/background with clean center",
                "bottom": "Lower-mid band (y: 1020..1540, above captions) — prompt must keep lower-mid clean",
                "fullscreen": "Full frame with dark atmospheric scrim/negative space; keep y > 1620 clean for Pop Captions",
            },
            "16:9": {
                "top": "Upper band (y: 80..420)",
                "center": "Center band (y: 260..800)",
                "bottom": "Lower-mid band (y: 520..880, above captions)",
                "fullscreen": "Full frame with clean negative space",
            },
        },
        "overlays": [
            "brolls[] (any # of Flow-generated scene images animated via Ken Burns, covering speech)",
            "snippets[] (transparent: true mandatory, exact placement matching image prompt negative space)",
            "captions[] (Pop Captions using lalezar ONLY, highlighting spoken words)",
        ],
        "caption_style": "lalezar_pop",
        "cover_family": "dramatic-period-poster",
        "font_spec": "STRICT: lalezar ONLY (Pop Captions highlighting spoken words)",
        "caption_spec": "Pop Captions (word-pill + pop · spoken-word highlight · lalezar ONLY)",
        "motion_spec": "Ken Burns on Flow scene images + transparent Skia snippets in exact placement",
        "best_for": "Explainers, Science, History & Storytelling with bespoke AI art + precise transparent Skia overlays",
        "agent_recipe": (
            "1) Inspect GET /reels/api/{reel_id}/audio-timing for spoken phrases -> "
            "2) Design N scenes with explicit Skia placement (top/center/bottom/fullscreen) -> "
            "3) Generate N scenes via POST /reels/api/{reel_id}/generate-scenes (per-scene media_type resolved automatically; do NOT emit skia-canvas-draw text-rect cards over scenes with visual assets unless explicitCard=true) -> "
            "4) Layer optional transparent: true Skia data/diagram snippets[] (no text cards) -> "
            "5) Use Pop Captions (lalezar_pop ONLY) -> review -> render."
        ),
        "preview_url": "/reels/templates-assets/flow-images-ken-burns.png",
    },
    {
        "id": "flow-videos",
        "name": "Flow-Videos (3s-4s Generated Videos + Optional Transparent Skia + Pop Captions)",
        "desc": "Strict Profile 2: Generate any # of 3s-4s scene videos via Google Flow based on the topic and agent scenes, burn Pop Captions (lalezar ONLY) highlighting spoken words, and layer transparent Skia snippets on top if needed.",
        "tools": "Google Flow Videos 3s-4s (CDP 9223) + Optional Transparent Skia Snippets + Pop Captions (lalezar)",
        "visual_source": "google_flow_videos_3_4s_and_optional_skia",
        "ken_burns": False,
        "clip_duration_range": [3.0, 4.0],
        "allowed_fonts": ["lalezar"],
        "allowed_caption_styles": ["lalezar_pop", "none"],
        "skia_transparent_required": True,
        "visual_identity": flow_media.UNIFIED_VISUAL_IDENTITY,
        "overlays": [
            "brolls[] (any # of 3s-4s Flow-generated videos covering speech)",
            "snippets[] (optional, transparent: true when layered on top of videos)",
            "captions[] (Pop Captions using lalezar ONLY, highlighting spoken words)",
        ],
        "caption_style": "lalezar_pop",
        "cover_family": "dramatic-period-poster",
        "font_spec": "STRICT: lalezar ONLY (Pop Captions highlighting spoken words)",
        "caption_spec": "Pop Captions (word-pill + pop · spoken-word highlight · lalezar ONLY)",
        "motion_spec": "3s-4s Flow AI video clips + optional transparent Skia snippets",
        "best_for": "Cinematic Storytelling, Dramatic History, Dynamic Motion Reels",
        "agent_recipe": (
            "1) Inspect GET /reels/api/{reel_id}/audio-timing for spoken phrases -> "
            "2) Design N scenes (each 3s-4s) -> "
            "3) Generate N 3s-4s videos via POST /reels/api/{reel_id}/generate-scenes (per-scene media_type='video' or auto-resolved from motion/lens/liquid framing; do NOT emit skia-canvas-draw text-rect cards over scenes) -> "
            "4) Optionally layer transparent: true Skia data/diagram snippets[] on top if needed (no text cards) -> "
            "5) Use Pop Captions (lalezar_pop ONLY) -> review -> render."
        ),
        "preview_url": "/reels/templates-assets/cinematic-flow.png",
    },
    {
        "id": "snippet-only",
        "name": "Snippet-Only (Canvas / Parchment + Skia/Chrome Snippets + Pop Captions)",
        "desc": "Profile 3: Render directly from Skia/Chrome snippets, motion overlays, and an optional background plate/color (reel_bg or backgroundColor) without requiring Flow b-rolls in work/brolls/. Optional custom b-rolls uploaded via kind=broll or upload_reel_broll are still supported.",
        "tools": "Skia Snippets + Chrome Overlays + Optional Uploaded B-rolls/Background + Pop Captions (lalezar)",
        "visual_source": "snippets_and_optional_brolls",
        "ken_burns": False,
        "allowed_fonts": ["lalezar"],
        "allowed_caption_styles": ["lalezar_pop", "none"],
        "skia_transparent_required": False,
        "overlays": [
            "snippets[] (opaque cards or transparent overlays with optional fontScale/fontSize/boxScale/boxWidth/boxHeight)",
            "brolls[] (optional — not required for render)",
            "captions[] (Pop Captions using lalezar ONLY, highlighting spoken words)",
        ],
        "caption_style": "lalezar_pop",
        "cover_family": "editorial-paper",
        "font_spec": "STRICT: lalezar ONLY for captions; snippets support fontScale / fontSize / titleFontSize / bodyFontSize",
        "caption_spec": "Pop Captions (word-pill + pop · spoken-word highlight · lalezar ONLY)",
        "motion_spec": "Skia vector motion graphics, charts, callouts, and optional custom b-rolls",
        "best_for": "Explainers, Infographics, Parchment Editorial Cards, No-Flow Reels",
        "agent_recipe": (
            "1) Inspect GET /reels/api/{reel_id}/audio-timing -> "
            "2) Optionally upload a background (kind=bg) or custom b-rolls (kind=broll / MCP upload_reel_broll) -> "
            "3) Author edit_plan.json with snippets[] (customize fontScale/fontSize/boxScale/boxWidth/boxHeight as needed) + Pop Captions -> "
            "4) validate_reel_plan -> review -> render."
        ),
        "preview_url": "/reels/templates-assets/editorial-paper.png",
    },
]

STUDIO_VERSION = "4.1"

SERVER_CAPABILITIES = {
    "service": "reels-studio + viedit",
    "version": STUDIO_VERSION,
    "changes": [
        {
            "version": "4.1",
            "date": "2026-12-14",
            "items": [
                "Fixed NameError in MCP build_flow_json_prompt & validate_flow_json_prompt.",
                "Chrome render_overlay now runs asynchronously on the render job queue by default (returns job_id immediately; poll get_queue; pass wait=true to block) and uses fast canvas.toDataURL capture.",
                "rve-end-card and skia-qr-cta now honor explicit handle='' (suppresses default @taaraf.eg so it never duplicates brandBadge).",
                "Fixed drawWrappedBlock & skia-arabic-calligraphy vertical line spacing when fontScale > 1.",
                "snippet_catalog search now tokenizes hyphens/punctuation ('before after' matches skia-before-after-wipe).",
                "VO upload (kind=vo) automatically queues background Whisper transcription (apply_captions=false) so work/asr.json exists by default.",
                "Added non-blocking caption advisories (CAPTION_READING_SPEED_FAST > 20 ch/s, CAPTION_LEAD_IN_EARLY < 0.12s), Chrome-in-motionOverlays redirect hint, between-bg-and-fg in VALID_LAYERS, snippet sizing in brief checklist, and /health deployment self-report.",
            ],
        },
        {
            "version": "4.0",
            "date": "2026-12-14",
            "items": [
                "Fixed RGBA alpha video decoding for mode='overlay' ProRes 4444 / WebM streams.",
                "Added 12 native Skia dual-broll transitions (ink-wash, paper-tear, light-leak-flash, whip-pan-*, zoom-through, iris-focus, crossfade, fade) and 9 per-broll Ken Burns modes with focusX/focusY.",
                "Added cameraMotion, cameraImpacts[], backgroundFocusBlur, canvas blendMode, enterAnim/exitAnim choreography, and 2.5D behind-subject layering (fgCutoutAsset + layer='between-bg-and-fg').",
                "Expanded Chrome WebGL lane to 12 templates (+pixi-ember-burst, pixi-water-caustics, ogl-heat-shimmer, ogl-ink-wipe, three-compass-rose) and Skia catalog to 65 snippets (+skia-live-magnifier, skia-before-after-wipe, skia-chapter-ribbon, skia-manuscript-quote).",
                "Added 12 atmospheric/audio-reactive visualEffects (cached filmGrain, warmHalation, atmosphericHaze, waterCaustics, VO-RMS audioPulse), 15 colorPresets, RTL progressBar with chapterTicks, brandBadge, autoSfx, and 5 finishing_presets.",
            ],
        },
    ],
    "flow_json_prompts": {
        "supported": True,
        "schemas": ["A: typography_and_layout", "B: coordinate_system + elements[]"],
        "coordinate_system": {"origin": "top_left", "range": "0.0_to_1.0",
                              "box_format": "center_x, center_y, width, height"},
        "guide": "/reels/api/flow-json/guide (MCP: get_flow_json_prompt_guide)",
        "skill": "skills/flow-json-prompts/SKILL.md",
        "validate": "/reels/api/flow-json/validate (MCP: validate_flow_json_prompt)",
        "build": "/reels/api/flow-json/build (MCP: build_flow_json_prompt)",
    },
    "smart_template": "flow-images",
    "brand_themes": ["flow-images", "flow-videos", "snippet-only"],
    "broll_upload": {
        "rest_upload": "POST /reels/api/{reel_id}/upload with kind=broll (and optional form field name)",
        "rest_list": "GET /reels/api/{reel_id}/brolls",
        "rest_delete": "DELETE /reels/api/{reel_id}/brolls/{filename}",
        "mcp_tools": ["upload_reel_broll", "list_reel_brolls", "delete_reel_broll"],
        "mcp_sources": ["data_base64 (image or video)", "file_path (requires api_key)", "url (requires api_key)"],
    },
    "snippet_sizing": {
        "supported_props": [
            "fontScale (number, e.g. 0.5..2.5)",
            "fontSize (number px)",
            "titleFontSize (number px)",
            "bodyFontSize (number px)",
            "boxScale (number, e.g. 0.5..2.0)",
            "boxWidth (number px or 0..1 ratio)",
            "boxHeight (number px or 0..1 ratio)",
            "boxPadding (number px)",
        ],
        "scope": "Accepted on top-level snippet/motionOverlay or inside props{} for all Skia and Chrome templates; validator emits non-blocking warnings if sizes risk safe-zone overlap.",
    },
    "effectcraft_overlay": {
        "endpoint": "POST /reels/api/{reel_id}/overlays/render",
        "mcp_tool": "render_overlay",
        "engines": ["effectcraft", "chrome"],
        "modes": ["jsx", "commands", "template", "chrome-template"],
        "reusable_templates": list(overlay_templates.OVERLAY_TEMPLATES),
        "chrome_templates": list(chrome_overlay_renderer.CHROME_TEMPLATES),
        "chrome_template_props": {
            "pixi-god-rays": {"color": "#F59E0B", "gain": "0.15..1.0 (default 0.42)", "angle": "degrees (default 18)", "use": "Volumetric golden sunbeams + dust motes over upper art band"},
            "pixi-ink-bleed": {"color": "#C2410C", "anchorX": "0..1 (default 0.5)", "anchorY": "0..1 (default 0.48)", "use": "Expanding shockwave ink-ripple accent rings on focal anchor"},
            "pixi-old-film": {"color": "#5C4D3A", "seed": "int (default 1337)", "use": "Archival parchment dust specks & vertical film scratches"},
            "pixi-ember-burst": {"color": "#F97316", "sparkColor": "#FDE047", "count": "24..180 (default 80)", "seed": "int", "use": "Warm rising fire embers & breathing torchlight glow"},
            "pixi-water-caustics": {"color": "#BAE6FD", "accentColor": "#38BDF8", "speed": "number (default 1.0)", "use": "Shimmering translucent water caustic ripples (Nile / ancient sea)"},
            "three-artifact-spin": {"modelUrl": "optional glTF URL (procedural gilded pyramid fallback)", "color": "#D97706", "rotations": "number (default 1.0)", "use": "Rotating 3D artifact with transparent RGBA alpha"},
            "three-compass-rose": {"color": "#D97706", "rotations": "number (default 1.0)", "use": "Rotating 3D gilded brass cartography compass / astrolabe"},
            "ogl-paper-fold": {"speed": "number (default 1.0)", "use": "WebGL GLSL generative ink-wash & parchment-fold wave"},
            "ogl-heat-shimmer": {"speed": "number (default 1.0)", "use": "WebGL GLSL desert solar shimmer & warm heat haze"},
            "ogl-ink-wipe": {"speed": "number (default 1.0)", "use": "WebGL GLSL procedural watercolor ink-bleed transition matte"},
            "lottie-accent": {"lottieUrl": "optional Lottie JSON URL", "animationData": "optional inline Lottie JSON (golden compass ring fallback)", "use": "Deterministic frame-seeked SVG Lottie overlay"},
            "particles-sand": {"count": "20..260 (default 110)", "seed": "int", "color": "#D97706", "color2": "#FDE68A", "wind": "number (default 1.0)", "use": "Seeded desert sandstorm / golden dust motes"},
        },
        "output_format": "ProRes 4444 (.mov) with verified RGBA alpha (decoded with full RGBA alpha when placed in brolls[] with mode='overlay')",
        "async_queue": "Chrome WebGL templates default to wait=false (queued on 'render' lane -> returns job_id immediately; poll get_queue / GET /reels/api/queue until status=='done'). Fast EffectCraft templates default to wait=true. Pass wait=true/false explicitly to override.",
        "note": "Agents can write custom EffectCraft JSX or CLI commands, reuse EffectCraft templates, or render isolated Headless-Chrome WebGL/PixiJS/Three.js/Lottie/GLSL/particle overlays (auto-routed by template or engine='chrome'). Do NOT place Chrome template names in motionOverlays[] — render them via render_overlay and reference the .mov in brolls[] with mode='overlay', blendMode ('screen'|'multiply'|'overlay'|'soft-light'), and layer ('background'|'between-bg-and-fg'|'below-captions'|'above-captions').",
    },
    "gpu_preprocessing": {
        "lane": "gpu (serialized VRAM lock coordinated with CUDA Whisper)",
        "endpoints": {
            "parallax": "POST /reels/api/{reel_id}/preprocess/parallax (MCP: preprocess_reel_parallax — Depth Anything V2 + BiRefNet + LaMa -> 2.5D NVENC parallax clip)",
            "cutout": "POST /reels/api/{reel_id}/preprocess/cutout (MCP: preprocess_reel_cutout — BiRefNet RGBA cutout + LaMa background inpainting)",
            "interpolate": "POST /reels/api/{reel_id}/preprocess/interpolate (MCP: interpolate_reel_video — RIFE/MCI 30/60fps clip smoothing)",
        },
        "post_grade": {
            "edit_plan_field": "postGrade",
            "engine": "FFmpeg libplacebo (Vulkan) with automatic CPU fallback + built-in xfade transitions",
            "options": ["lutPath", "shaderPath", "paperGrain", "chromaticAberration", "contrast", "saturation", "brightness"],
        },
        "runtime": gpu_preprocess.get_gpu_capabilities(),
    },
    "unified_visual_identity": flow_media.UNIFIED_VISUAL_IDENTITY,
    "visual_aspect_policy": {
        "default_format": "reel",
        "catalog_default_aspect": "9:16",
        "reel": {
            "format": "reel",
            "aspect": "9:16",
            "width": 1080,
            "height": 1920,
            "allowed_snippet_aspects": ["vertical", "responsive"],
            "rejected_snippet_reason_code": "WIDE_SNIPPET_IN_VERTICAL",
            "stage_mode": "fullscreen",
        },
        "long": {
            "format": "long",
            "aspect": "16:9",
            "width": 1920,
            "height": 1080,
            "allowed_snippet_aspects": ["wide", "responsive"],
            "rejected_snippet_reason_code": "VERTICAL_SNIPPET_IN_WIDE",
            "stage_mode": "fullscreen",
        },
        "enforcement": [
            "POST /reels/api/{reel_id}/edit-plan and MCP upload_edit_plan reject opposite-aspect snippets (409).",
            "POST /reels/api/{reel_id}/render runs review first; snippet_aspect fails with WIDE_SNIPPET_IN_VERTICAL or VERTICAL_SNIPPET_IN_WIDE.",
            "viedit render hard-fails opposite-aspect snippets even with review:'skip' or force:true.",
            "Catalog search/recipes default to aspect='9:16'; pass aspect='16:9' for long videos.",
        ],
    },
    "mcp_image_upload": {
        "tools": ["upload_reel_cover"],
        "input": "image_base64 (raw base64 or data:image/...;base64,...)",
        "formats": ["image/jpeg", "image/png", "image/webp"],
        "max_mb": MAX_IMAGE_UPLOAD_MB,
        "max_mb_env": "REELS_MAX_IMAGE_UPLOAD_MB",
        "rest_equivalent": "POST /reels/api/{reel_id}/upload with kind=cover",
    },
    "snippet_catalog_endpoints": {
        "total_snippets": snippet_catalog.get_categories_summary().get("total_snippets", 52),
        "libraries": snippet_catalog.get_categories_summary().get("libraries", {}),
        "drawing_guidance": snippet_catalog.DRAWING_GUIDANCE,
        "browse_categories": "GET /reels/api/catalog/categories (MCP: browse_snippet_catalog)",
        "semantic_search": "GET /reels/api/catalog/search?q=<arabic_or_english>&narrative_role=<role>&aspect=9:16|16:9&library=&category= (MCP: search_snippets; defaults to aspect=9:16 for reels)",
        "get_recipe": "GET /reels/api/catalog/snippets/{snippet_ids}?theme=flow-images|flow-videos&aspect=9:16|16:9 (MCP: get_snippet_recipe; defaults to aspect=9:16)",
        "list_custom": "GET /reels/api/catalog/custom (MCP: list_custom_snippets — list all custom agent-registered presets)",
        "register_custom": "POST /reels/api/catalog/custom (MCP: register_custom_snippet — save reusable skia-canvas-draw presets + auto PNG preview)",
        "delete_custom": "DELETE /reels/api/catalog/custom/{snippet_id} (MCP: delete_custom_snippet)",
        "aspect_rule": "Reels are 9:16 and accept only 1080x1920-native or responsive snippets; long videos are 16:9 and accept only 1920x1080-native or responsive snippets. Policies are enforced at edit-plan upload, review, and viedit render (WIDE_SNIPPET_IN_VERTICAL / VERTICAL_SNIPPET_IN_WIDE).",
        "inspect_audio_timing": "GET /reels/api/{reel_id}/audio-timing (MCP: inspect_reel_audio)",
        "transcribe_audio": "POST /reels/api/{reel_id}/transcribe (MCP: transcribe_reel_audio — local CUDA whisper-large-v3-turbo)",
        "ui_catalog": "/reels/catalog",
    },
    "flow_json_prompts": {
        "supported": True,
        "schemas": ["A: typography_and_layout", "B: coordinate_system + elements[]"],
        "coordinate_system": {"origin": "top_left", "range": "0.0_to_1.0",
                              "box_format": "center_x, center_y, width, height"},
        "guide": "/reels/api/flow-json/guide (MCP: get_flow_json_prompt_guide)",
        "validate": "/reels/api/flow-json/validate (MCP: validate_flow_json_prompt)",
        "build": "/reels/api/flow-json/build (MCP: build_flow_json_prompt)",
        "skill": "skills/flow-json-prompts/SKILL.md",
        "bands_fraction": {"title": [0.0, 0.135417], "art": [0.135417, 0.755208],
                           "caption": [0.755208, 0.9375], "margin": [0.9375, 1.0]},
        "rule": "baked text must sit inside title, caption or margin; caption-band text is flagged because the renderer draws VO captions there",
    },
    "recommended_workflow": [
        "1. Inspect GET /reels/api/capabilities and GET /reels/api/{reel_id}.",
        "2. Inspect actual speech timing of vo.wav / vo_bgm.wav (silencedetect or ASR) so captions and scenes match spoken words.",
        "3. Design the plan: GET /reels/api/{reel_id}/brief (MCP get_reel_brief) returns script, VO speech phrases, recommended scene windows, bands/limits and per-code hints. Author edit_plan.json, then POST /reels/api/{reel_id}/plan/validate (MCP validate_reel_plan) until ok=true, then save with POST /reels/api/{reel_id}/edit-plan (MCP upload_edit_plan). POST /reels/api/{reel_id}/auto-plan (MCP build_reel_plan) is only a timings scaffold. Use aspect=9:16 for reels or aspect=16:9 for long videos in catalog/recipe calls.",
        "4. Optional: refine the plan and upload it via POST /reels/api/{reel_id}/edit-plan (JSON body or multipart file).",
        "5. Run POST /reels/api/{reel_id}/review (or MCP review_reel) and apply the modification plan.",
        "6. Trigger render via POST /reels/api/{reel_id}/render (review runs first; 409 + review if needs_changes) and poll GET /reels/api/{reel_id}. auto_plan is false by default: if no plan exists the API returns 400 with design guidance; pass {\"auto_plan\": true} only to accept the heuristic scaffold.",
    ],
    "aspect_presets": {
        "9:16": {"width": 1080, "height": 1920, "use": "Reels / Shorts / TikTok"},
        "16:9": {"width": 1920, "height": 1080, "use": "YouTube Long Videos"},
        "4:5": {"width": 1080, "height": 1350, "use": "Instagram Feed"},
        "1:1": {"width": 1080, "height": 1080, "use": "Square Social"},
    },
    "fonts": [
        {"id": "lalezar", "family": "Lalezar", "best_for": "All captions, titles, snippet labels (bundled face, no fallbacks)"},
    ],
    "caption_presets": ["word-pill"],
    "caption_animations": ["pop"],
    "motion_snippets": [
        {"template": "editorial-cover", "category": "Editorial", "fields": ["kicker", "metric", "title", "subtitle"], "description": "Newspaper/magazine masthead cover with animated rules."},
        {"template": "chapter-title", "category": "Editorial", "fields": ["kicker", "title", "subtitle"], "description": "Section divider with kicker badge and expanding rule."},
        {"template": "quote-highlight", "category": "Editorial", "fields": ["title", "highlightText", "subtitle"], "description": "Quote card with animated marker sweep over highlightText."},
        {"template": "lower-third", "category": "Editorial", "fields": ["title", "subtitle"], "description": "Accent-bordered speaker/source lower-third bar."},
        {"template": "subscribe-cta", "category": "CTA", "fields": ["title", "subtitle"], "description": "Spring-animated pulsing call-to-action pill."},
        {"template": "stat-counter", "category": "Data Viz", "fields": ["kicker", "title", "subtitle", "values[0]", "metric"], "description": "easeOutExpo numeric counter with circular SVG ring."},
        {"template": "donut-chart", "category": "Data Viz", "fields": ["kicker", "title", "values[0]", "metric"], "description": "Animated SVG ring percentage chart."},
        {"template": "bar-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[]", "values[]", "metric"], "description": "Staggered vertical bar chart with live labels."},
        {"template": "comparison-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[2]", "values[2]", "metric"], "description": "Side-by-side 2-card comparison with progress bars."},
        {"template": "funnel-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[]", "values[]", "metric"], "description": "Stepped conversion/drop-off funnel bars."},
        {"template": "bullet-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[]", "values[]", "metric"], "description": "Metric bars measured against a vertical target marker."},
        {"template": "progress-steps", "category": "Sequence", "fields": ["kicker", "title", "items[]"], "description": "Numbered sequential action cards sliding in with stagger."},
        {"template": "timeline-era", "category": "Sequence", "fields": ["kicker", "title", "items[] ('Year | Event')"], "description": "Vertical milestone timeline with growing track."},
        {"template": "explainer-flow", "category": "Sequence", "fields": ["kicker", "title", "items[] (max 4)"], "description": "Cause-and-effect node flow diagram with directional arrows."},
        {"template": "grid-bg", "category": "Backdrop", "fields": ["title", "theme"], "description": "Animated parchment/dark parallax grid backdrop."},
        {"template": "bokeh-bg", "category": "Backdrop", "fields": ["theme"], "description": "Deterministic seeded-random floating bokeh backdrop."},
    ],
    "motion_overlay_common_options": {
        "layer": ["background", "between-bg-and-fg", "below-captions", "above-captions"],
        "placement": ["top", "center", "bottom", "fullscreen"],
        "blendMode": ["source-over", "screen", "multiply", "overlay", "soft-light", "lighter", "color-burn"],
        "enterAnim": ["fade", "pop-spring", "slide-up", "slide-down", "slide-rtl", "slide-ltr", "wipe-rtl", "stamp-slam", "blur-in", "none"],
        "exitAnim": ["fade", "pop-spring", "slide-up", "slide-down", "slide-rtl", "slide-ltr", "wipe-rtl", "stamp-slam", "blur-in", "none"],
        "enterSec": "0.05..2.0 (override entrance duration)",
        "exitSec": "0.05..2.0 (override exit duration)",
        "opacity": "0..1 (honored on snippets[] and brolls[])",
        "theme": ["editorial", "dark", "custom"],
        "transparent": "boolean (true to overlay over brolls/video, false for full parchment/dark card)",
        "rtl": "boolean (default true)",
        "font": "lalezar ONLY (bundled face, no fallbacks)",
        "custom_colors": ["bgColor", "accentColor", "inkColor"],
    },
    "ken_burns": {
        "field": "brolls[].kenBurns",
        "modes": ["none", "zoom-in", "zoom-out", "pan-left", "pan-right", "pan-up", "pan-down", "zoom-pan-diag", "dramatic-push"],
        "extra_fields": {
            "kenBurnsIntensity": "0..2 (default 1.0)",
            "focusX": "0..1 normalized horizontal focal anchor (default 0.5)",
            "focusY": "0..1 normalized vertical focal anchor (default 0.45)",
        },
        "tip": "Alternate across consecutive still scenes (e.g. zoom-in -> pan-right -> zoom-out -> pan-left -> zoom-pan-diag) so every shot has distinct motion.",
    },
    "broll_transitions": {
        "plan_default_field": "brollTransition: { type, durationSec }",
        "per_broll_field": "brolls[].transition: { type, durationSec }",
        "duration_range_sec": [0.08, 2.0],
        "types": [
            "none", "fade", "crossfade", "ink-wash",
            "whip-pan-left", "whip-pan-right", "whip-pan-up", "whip-pan-down",
            "zoom-through", "light-leak-flash", "paper-tear", "iris-focus",
        ],
        "recommended_documentary": ["ink-wash", "paper-tear", "light-leak-flash", "crossfade", "iris-focus"],
    },
    "camera_and_depth": {
        "cameraMotion": ["none", "slow-zoom-in", "slow-zoom-out", "punch-in", "ken-burns", "handheld", "impact-shake"],
        "cameraMotion_scope": "Top-level plan.cameraMotion or per-shot brolls[].cameraMotion",
        "cameraImpacts": "Array of { atSec, type: 'punch'|'shake'|'flash'|'zoom-pulse', intensity: 0.05..2.0, durationSec: 0.08..2.0 } for dramatic reveals & thumps",
        "backgroundFocusBlur": "boolean | { enabled: true, maxBlurPx: 0..24 (default 6) } — gently blurs background plate while foreground snippets are active",
        "depth_sandwiching_2_5d": {
            "how": "1) Run preprocess_reel_cutout (BiRefNet + LaMa) -> produces fg cutout PNG. 2) Set brolls[].fgCutoutAsset + optional fgParallaxScale (default 1.04). 3) Place Arabic titles, stats, or Chrome overlays on layer: 'between-bg-and-fg' so they render BEHIND the hero subject.",
        },
    },
    "color_and_video_effects": {
        "colorPresets": [
            "none", "clean", "warm", "cinematic", "crisp", "bw", "vibrant", "moody",
            "teal-orange", "vintage", "parchment-warm", "cinematic-sepia", "ancient-gold",
            "indigo-mystery", "film-print",
        ],
        "videoEffects": [
            "none", "chromatic-aberration", "zoom-blur", "lens-blur", "fisheye",
            "duotone", "thermal-vision", "pixelate", "crt-glitch",
        ],
        "postGrade": {
            "fields": ["enabled", "lutPath", "shaderPath", "paperGrain (0..1)", "chromaticAberration (0..10)", "contrast (0.5..2.0)", "saturation (0..2.5)", "brightness (-0.5..0.5)"],
            "note": "Combines cleanly with colorPreset and videoEffect in the FFmpeg output filter chain.",
        },
    },
    "retention_finishing": {
        "progressBar": "{ enabled: true, position: 'top'|'bottom', color: '#D97706', trackColor: 'rgba(255,255,255,0.16)', heightPx: 2..24, rtl: true, chapterTicks: [0.25, 0.5, 0.75], glow: true }",
        "brandBadge": "{ text: '@taaraf.eg', subtext?: 'تعرف', position: 'top-left'|'top-right'|'bottom-left'|'bottom-right', accentColor: '#F59E0B' }",
        "caption_word_pill": "Set captionStyle.preset='word-pill' and optional captionStyle.pillColor (e.g. 'rgba(217, 119, 6, 0.34)') for a subtle brushstroke pill behind the currently spoken word.",
        "autoSfx": "{ hookIn?: 'whoosh-in', brollIn?: 'paper-turn', transition?: 'paper-turn', snippetIn?: 'pop', hookOut?: 'shimmer', volume: 0.35 }",
    },
    "sfx_bundled": ["paper-turn", "paper-rustle", "whoosh-in", "whoosh-out", "pop", "shimmer", "tick", "thump", "ding", "swoosh-soft"],
    "visual_effects": {
        "vignette": {"enabled": "boolean", "amount": "0..1 (alias: strength)", "radius": "0..1 (default 0.62)", "color": "hex (auto sepia #2A1A0E on parchment)"},
        "filmGrain": {"enabled": "boolean", "amount": "0..1 (cached seamless organic grain tile)"},
        "lightLeak": {"enabled": "boolean", "seed": "number", "hueShift": "0..360", "opacity": "0..1", "atSec": "number", "durationSec": "number"},
        "scanlines": {"enabled": "boolean", "opacity": "0..1"},
        "paperTexture": {"enabled": "boolean", "opacity": "0..1 (default 0.14)"},
        "lensStreak": {"enabled": "boolean", "opacity": "0..1", "color": "hex (default #FDE68A)", "atSec": "optional number", "durationSec": "number"},
        "vignettePulse": {"enabled": "boolean", "bpm": "30..220", "amount": "0..1", "color": "hex"},
        "atmosphericHaze": {"enabled": "boolean", "opacity": "0..1 (default 0.24)", "color": "hex (default #F5E6CC)", "speed": "0.1..3"},
        "waterCaustics": {"enabled": "boolean", "opacity": "0..1 (default 0.20)", "color": "hex (default #BAE6FD)", "speed": "0.1..3"},
        "warmHalation": {"enabled": "boolean", "opacity": "0..1 (default 0.22)", "color": "hex (default #EA580C)"},
        "audioPulse": {"enabled": "boolean", "amount": "0..1 (default 0.24)", "color": "hex (default #F59E0B)", "mode": "vignette | glow | border (driven by real VO RMS envelope)"},
        "particles": ["none", "snow", "rain", "starburst", "dust", "embers"],
    },
    "finishing_presets": {
        "parchment-documentary": {
            "description": "Signature Taaraf aged-parchment documentary look with ink-wash transitions, warm sepia vignette, floating dust, RTL golden progress thread, and auto paper-turn SFX.",
            "colorPreset": "parchment-warm",
            "brollTransition": {"type": "ink-wash", "durationSec": 0.45},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.24, "color": "#2A1A0E"},
                "filmGrain": {"enabled": True, "amount": 0.06},
                "warmHalation": {"enabled": True, "opacity": 0.16, "color": "#EA580C"},
                "particles": "dust",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#D97706", "trackColor": "rgba(42,26,14,0.18)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "whoosh-in", "transition": "paper-turn", "snippetIn": "pop", "volume": 0.34},
            "suggested_chrome_overlays": ["pixi-god-rays", "three-compass-rose", "pixi-old-film"],
        },
        "mystery-dramatic": {
            "description": "High-tension historical mystery with embers, indigo grading, light-leak cuts, audio-reactive glow, and dramatic thump impacts.",
            "colorPreset": "indigo-mystery",
            "brollTransition": {"type": "light-leak-flash", "durationSec": 0.4},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.36, "color": "#120B08"},
                "filmGrain": {"enabled": True, "amount": 0.08},
                "audioPulse": {"enabled": True, "amount": 0.22, "color": "#F59E0B", "mode": "vignette"},
                "particles": "embers",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#F97316", "trackColor": "rgba(255,255,255,0.16)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "thump", "transition": "whoosh-in", "snippetIn": "shimmer", "volume": 0.36},
            "suggested_chrome_overlays": ["pixi-ember-burst", "ogl-ink-wipe", "pixi-ink-bleed"],
        },
        "ancient-sea": {
            "description": "Aquatic / Nile / fossil-ocean stories with shimmering water caustics, atmospheric haze, and smooth crossfade dissolves.",
            "colorPreset": "cinematic",
            "brollTransition": {"type": "crossfade", "durationSec": 0.5},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.26, "color": "#0C1E2E"},
                "waterCaustics": {"enabled": True, "opacity": 0.2, "color": "#BAE6FD", "speed": 0.9},
                "atmosphericHaze": {"enabled": True, "opacity": 0.18, "color": "#E0F2FE", "speed": 0.6},
                "particles": "dust",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#38BDF8", "trackColor": "rgba(255,255,255,0.16)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "swoosh-soft", "transition": "swoosh-soft", "snippetIn": "shimmer", "volume": 0.32},
            "suggested_chrome_overlays": ["pixi-water-caustics", "pixi-god-rays"],
        },
        "desert-epic": {
            "description": "Sun-drenched Egyptian desert & temples with ancient-gold grading, warm halation, paper-tear wipes, and sand particles.",
            "colorPreset": "ancient-gold",
            "brollTransition": {"type": "paper-tear", "durationSec": 0.45},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.24, "color": "#2A1A0E"},
                "warmHalation": {"enabled": True, "opacity": 0.24, "color": "#EA580C"},
                "filmGrain": {"enabled": True, "amount": 0.06},
                "particles": "dust",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#F59E0B", "trackColor": "rgba(42,26,14,0.18)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "whoosh-in", "transition": "paper-turn", "snippetIn": "ding", "volume": 0.34},
            "suggested_chrome_overlays": ["ogl-heat-shimmer", "particles-sand", "pixi-god-rays", "three-artifact-spin"],
        },
        "clean-minimal": {
            "description": "Crisp modern explainer with subtle film print grade, iris-focus transitions, and minimal distraction.",
            "colorPreset": "film-print",
            "brollTransition": {"type": "iris-focus", "durationSec": 0.4},
            "cameraMotion": "none",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.16, "color": "#1E140A"},
                "filmGrain": {"enabled": True, "amount": 0.03},
                "particles": "none",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#FACC15", "trackColor": "rgba(255,255,255,0.16)", "heightPx": 5, "rtl": True, "glow": False},
            "autoSfx": {"hookIn": "pop", "transition": "swoosh-soft", "volume": 0.3},
            "suggested_chrome_overlays": ["lottie-accent"],
        },
    },
    "edit_plan_endpoints": {
        "get_plan": "GET /reels/api/{reel_id}/edit-plan",
        "brief": "GET /reels/api/{reel_id}/brief (MCP: get_reel_brief — script, VO beats, windows, constraints, plan/review state, reason-code hints in one call)",
        "validate_plan": "POST /reels/api/{reel_id}/plan/validate (MCP: validate_reel_plan — validates a candidate plan with zero side effects; returns failures[] with hint plus non-blocking pending_assets[])",
        "upload_or_update_plan": "POST /reels/api/{reel_id}/edit-plan (accepts JSON body or multipart file)",
        "plan_versions": "work/plans/plan_vN.json (previous plan archived on every save)",
        "auto_plan_scaffold": "POST /reels/api/{reel_id}/auto-plan (MCP: build_reel_plan — timings scaffold only, NOT the creative path)",
        "trigger_render": "POST /reels/api/{reel_id}/render (body: {review: require|skip, force: bool, auto_plan: bool}). auto_plan defaults to false: a missing plan returns 400 with design guidance instead of silently scaffolding.",
    },
    "pre_render_review": {
        "rest": "POST/GET /reels/api/{reel_id}/review",
        "mcp_tool": "review_reel",
        "mode": "deterministic (0 tokens; external agent handles qualitative review)",
        "render_gate": "POST /reels/api/{reel_id}/render defaults to review=require; needs_changes -> 409 + review; force=true overrides",
        "artifacts": "data/reels/{reel_id}/review.json (0600)",
        "checks": ["metadata", "assets", "edit_plan", "captions", "audio", "video", "cover", "publishing"],
    },
    "flow_media": {
        "generate_cover": "POST /reels/api/{reel_id}/generate-cover (Google Flow over CDP 9223 -> unified cover.jpg for both thumb & post; requires Flow JSON with large Arabic title + smaller Arabic description)",
    },
}


# Same word-pill/pop style with spoken-word highlighting; lalezar only (bundled font).
POP_CAPTION_STYLE = {
    "preset": "word-pill",
    "animation": "pop",
    "position": "bottom",
    "fontSize": 52,
    "textColor": "#FFFFFF",
    "highlightColor": "#FACC15",
    "strokeColor": "rgba(0, 0, 0, 0.85)",
    "strokeWidth": 1,
    "backgroundColor": "rgba(10, 12, 18, 0.78)",
}

CAPTION_FONT_VARIANTS = [
    {
        "id": "lalezar_pop",
        "name": "Lalezar · Pop (Spoken Highlight)",
        "desc": "Pop Captions with Lalezar font highlighting spoken words in real time.",
        "best_for": "Hooks, high-impact facts, social (flow-images & flow-videos)",
        "captionStyle": {**POP_CAPTION_STYLE, "font": "lalezar"},
    },
]

CAPTION_TEMPLATES = list(CAPTION_FONT_VARIANTS)

COVER_PROMPT_TEMPLATES = [
    {
        "id": "vintage-parchment",
        "name": "Vintage Illustration on Parchment (9:16 · flow-images)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "رسمة توضيحية كاملة الكادر بالألوان والحبر على ورق البردي الدافئ (#EADBC0) بدون إطار خارجي أو كارت، مع ظلال 2.5D.",
        "prompt_template": (
            "Full-bleed vertical 9:16 editorial illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0), "
            "edge-to-edge composition with no outer border, no decorative frame, and no tarot-card styling, with subtle layered paper-cut 2.5D drop shadows. "
            "In the center, a symbolic, vivid colored editorial illustration representing: {title}. "
            "Clean upper Arabic title \"{hook_line1}\" in bold dark ink Arabic letters (#1F1812) with subtle terracotta and gold outline (optional subtle callout box around text only if needed for legibility), "
            "and a clean second line \"{hook_line2}\". Hand-drawn archival engraving texture, crisp focus, high contrast, no outer border, no card frame, no watermark."
        ),
    },
    {
        "id": "editorial-post-9x16",
        "name": "Editorial Parchment Post (9:16 · Reel Teaser)",
        "kind": "post",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "بوست تشويقي رأسي 9:16 كامل الكادر بدون إطار خارجي على ورق البردي (#EADBC0) للريلز والشورتس.",
        "prompt_template": (
            "Full-bleed vertical 9:16 editorial illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0), "
            "edge-to-edge composition with no outer border, no card frame, and soft 2.5D paper-cut drop shadows depicting: {title}. "
            "Bold Arabic headline in the upper third: \"{hook_line1}\" in crisp dark ink with warm gold glow, and a smaller second line: \"{hook_line2}\". "
            "Render both Arabic lines in the exact same style without tashkeel (both lines without diacritics/vocalisation); "
            "no outer borders, no tarot-card styling, no empty decorative banners, ribbons, or blank plaques. High contrast, archival paper grain, no watermark, no clutter."
        ),
    },
    {
        "id": "editorial-post-16x9",
        "name": "Editorial Parchment Post (16:9 · Teaser)",
        "kind": "post",
        "aspect_ratio": "16:9",
        "recommended_template": "flow-images",
        "desc": "بوست تشويقي أفقي 16:9 كامل الكادر بدون إطار خارجي على ورق البردي (#EADBC0).",
        "prompt_template": (
            "Full-bleed landscape 16:9 editorial diptych illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0), "
            "edge-to-edge composition with no outer border, no card frame, and soft 2.5D paper-cut drop shadows depicting: {title}. "
            "Bold Arabic headline on the left: \"{hook_line1}\" in crisp dark ink with warm gold glow, and a smaller second line: \"{hook_line2}\". "
            "Render both Arabic lines in the exact same style without tashkeel (both lines without diacritics/vocalisation); "
            "no outer borders, no tarot-card styling, no empty decorative banners, ribbons, or blank plaques. High contrast, archival paper grain, no watermark, no clutter."
        ),
    },
    {
        "id": "macro-crystal-parchment",
        "name": "Macro Realistic Full-Bleed (9:16)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "لقطة ماكرو واقعية عالية التباين كاملة الكادر بدون إطار خارجي مع نص عربي عريض في الثلث العلوي.",
        "prompt_template": (
            "Full-bleed vertical 9:16 documentary thumbnail with no outer border and no card frame. "
            "Dramatic macro photograph representing {title}, moody natural lighting, crisp specular highlights and depth. "
            "Large bold Arabic text in the upper third: \"{hook_line1}\" in thick white letters with a dark outline, and a smaller second line below: \"{hook_line2}\". "
            "High contrast, no outer border, no watermark, no clutter."
        ),
    },
    {
        "id": "dramatic-period-poster",
        "name": "Dramatic Period Illustration (9:16)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-videos",
        "desc": "رسم تاريخي/وثائقي درامي بإضاءة جانبية قوية وتدرج ذهبي.",
        "prompt_template": (
            "Vertical 9:16 hyper-realistic period documentary illustration depicting {title}, desaturated sepia-and-teal cinematic grade, dramatic rim light, atmospheric depth. "
            "Large bold Arabic hook text at the top: \"{hook_line1}\" in thick golden-white letters with dark shadow, and second line: \"{hook_line2}\". "
            "No watermark."
        ),
    },
    {
        "id": "minimal-editorial-diagram",
        "name": "Colored Ink Diagram on Paper (9:16 / 16:9)",
        "kind": "both",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "رسم توضيحي علمي ملون بالحبر وألوان مائية على ورق البردي مع ظلال خفيفة.",
        "prompt_template": (
            "Editorial colored ink and watercolor scientific illustration on warm textured parchment paper (#EADBC0) with soft 2.5D paper-cut shadows explaining {title}. "
            "Clean terracotta (#8B3A2B) and ocean blue (#2A5775) accents, bold Arabic title \"{hook_line1}\" and subtitle \"{hook_line2}\" at the top. "
            "Crisp, uncluttered, no watermark."
        ),
    },
]


ART_STYLES = {
    "dramatic-period": "hyper-realistic period illustration, desaturated sepia-and-brown cinematic grade, strong rim light, high contrast, atmospheric depth",
    "cinematic-realistic": "photorealistic 35mm documentary photography, natural textures, dramatic volumetric lighting, shallow depth of field",
    "ink-sketch": "hand-drawn ink and charcoal editorial sketch on warm textured paper, fine cross-hatching, classic illustration",
    "vintage-painting": "classic museum oil painting style, rich visible brushstrokes, dramatic chiaroscuro lighting",
    "stylized-3d": "stylized 3D cinematic render, soft studio rim light, rich textures, atmospheric lighting",
    "minimal-editorial": "clean flat 2D editorial vector illustration, muted earthy tones, crisp dark ink outlines",
}


@router.get("/reels/api/catalog/categories")
async def api_catalog_categories(library: Optional[str] = None):
    return snippet_catalog.get_categories_summary(library=library)


@router.get("/reels/api/catalog/search")
async def api_catalog_search(
    q: str = "",
    category: str = "",
    library: str = "",
    tags: str = "",
    limit: int = 24,
    aspect: str = "9:16",
    include_incompatible: bool = False,
    narrative_role: str = "",
):
    """Search snippets. Defaults to aspect=9:16 (reels); pass 16:9 only for long videos."""
    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    return snippet_catalog.search_snippets(
        q=q, category=category, library=library, tags=tag_list, limit=limit,
        aspect=aspect, include_incompatible=include_incompatible,
        narrative_role=narrative_role,
    )


@router.get("/reels/api/catalog/snippets/{snippet_ids}")
async def api_catalog_snippet_recipes(snippet_ids: str, theme: str = "flow-images", aspect: str = "9:16"):
    """Fetch theme-ready recipes. Aspect defaults to 9:16; mismatches are flagged and staged explicitly."""
    ids = [s.strip() for s in snippet_ids.split(",") if s.strip()]
    res = snippet_catalog.get_snippet_recipes(ids, brand_theme=theme, aspect=aspect)
    if res["count"] == 0 and res["not_found"]:
        return Response(
            content=json.dumps({"error": "Snippet(s) not found", "not_found": res["not_found"]}),
            status_code=404,
            media_type="application/json",
        )
    return res


@router.get("/reels/api/catalog/custom")
async def api_list_custom_snippets():
    """List all custom agent-registered snippets from data/custom_snippets.json."""
    return await asyncio.to_thread(snippet_catalog.list_custom_snippets)


@router.post("/reels/api/catalog/custom")
async def api_register_custom_snippet(request: Request):
    """Register or update a custom reusable skia-canvas-draw preset in the catalog and render its PNG preview."""
    try:
        payload = await request.json()
    except Exception:
        return Response(
            content=json.dumps({"error": "Invalid JSON body"}),
            status_code=400,
            media_type="application/json",
        )
    if not isinstance(payload, dict):
        return Response(
            content=json.dumps({"error": "Request body must be a JSON object"}),
            status_code=400,
            media_type="application/json",
        )
    try:
        res = await asyncio.to_thread(snippet_catalog.register_custom_snippet, payload, True)
        return {"ok": True, **res}
    except ValueError as exc:
        return Response(
            content=json.dumps({"error": str(exc)}),
            status_code=400,
            media_type="application/json",
        )


@router.delete("/reels/api/catalog/custom/{snippet_id}")
async def api_delete_custom_snippet(snippet_id: str):
    """Delete a custom agent-registered snippet from the catalog."""
    try:
        deleted = await asyncio.to_thread(snippet_catalog.delete_custom_snippet, snippet_id)
    except ValueError as exc:
        return Response(
            content=json.dumps({"error": str(exc)}),
            status_code=400,
            media_type="application/json",
        )
    if not deleted:
        return Response(
            content=json.dumps({"error": f"Custom snippet '{snippet_id}' not found"}),
            status_code=404,
            media_type="application/json",
        )
    return {"ok": True, "deleted": snippet_id}


DEFAULT_THUMB_PROMPT_PREFIX = (
    "Vertical 9:16 vintage card illustration drawn in rich colored ink and watercolor on the exact same warm aged parchment paper (#EADBC0), "
    "ornate double-line border frame with subtle geometric corner ornaments and layered paper-cut 2.5D drop shadows. "
    "In the center, a symbolic, vivid colored editorial illustration representing:"
)
DEFAULT_POST_PROMPT_PREFIX = (
    "Vertical 9:16 editorial card illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0) "
    "with a classic double-line border frame and soft 2.5D paper-cut drop shadows. "
    "Both Arabic lines must be rendered in the exact same style without tashkeel (both lines without diacritics/vocalisation), "
    "with no empty decorative banners or ribbons. Depicting:"
)


def _prompt_settings_path() -> str:
    return os.path.join(os.path.dirname(REELS_BASE), "prompt_settings.json")


def _load_prompt_settings() -> Dict[str, str]:
    defaults = {
        "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX,
        "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX,
    }
    path = _prompt_settings_path()
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            if isinstance(data, dict):
                return {
                    "thumb_prompt_prefix": str(data.get("thumb_prompt_prefix", defaults["thumb_prompt_prefix"])),
                    "post_prompt_prefix": str(data.get("post_prompt_prefix", defaults["post_prompt_prefix"])),
                }
        except Exception:
            pass
    return defaults


def _save_prompt_settings(data: Dict[str, Any]) -> Dict[str, str]:
    cur = _load_prompt_settings()
    if "thumb_prompt_prefix" in data and data["thumb_prompt_prefix"] is not None:
        cur["thumb_prompt_prefix"] = str(data["thumb_prompt_prefix"]).strip()
    if "post_prompt_prefix" in data and data["post_prompt_prefix"] is not None:
        cur["post_prompt_prefix"] = str(data["post_prompt_prefix"]).strip()
    path = _prompt_settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    return cur


def _prompt_already_styled(text: str, prefix: str, threshold: float = 0.8) -> bool:
    """True when *text* already carries *prefix*, or a near-identical variant of it.

    Agents write prompts that restate the house card style with small wording
    changes ("vintage tarot card" instead of "vintage card"); comparing only the
    first 40 chars misses those and duplicates 300+ chars of style into Flow.
    """
    norm = lambda s: " ".join(str(s or "").lower().split())
    t, p = norm(text), norm(prefix)
    if not p:
        return True
    if p in t:
        return True
    head_len = min(200, len(p), len(t))
    if head_len >= 60 and difflib.SequenceMatcher(None, t[:head_len], p[:head_len]).ratio() >= threshold:
        return True
    tail = p[-45:]
    return bool(tail) and tail in t


_FRAME_STYLE_HINTS = (
    "tarot card",
    "card illustration",
    "thumbnail plate",
    "decorative frame",
    "border frame",
    "inner frame",
    "ornate frame",
    "engraving",
    "hand-inked",
    "line art",
    "lithograph",
    "woodcut",
    "etching",
    "risograph",
)


def _prompt_self_described(text: str) -> bool:
    """True when the saved prompt already specifies its own medium and framing.

    Those prompts are hand-authored in the house style; prepending the style
    prefix (or the ink suffix) adds a second, conflicting art direction.
    """
    if str(text or "").lstrip().startswith("{"):
        try:
            import flow_json_prompt as _fj
            if _fj.is_flow_json(text):
                # A Flow JSON prompt declares its own medium, palette and
                # placement; prepending a style prefix corrupts the schema.
                return True
        except Exception:
            pass
    lower = " ".join(str(text or "").lower().split())
    if flow_media._declares_own_style(lower):
        return True
    return any(hint in lower for hint in _FRAME_STYLE_HINTS)


def _apply_prompt_prefix(prompt: str, prefix: str, aspect: str) -> Tuple[str, bool]:
    """Prepend the configured style prefix to prompt for Flow generation without mutating saved prompt."""
    clean = str(prompt or "").strip()
    pref = str(prefix or "").strip()
    if pref and clean:
        if not _prompt_self_described(clean) and not _prompt_already_styled(clean, pref):
            clean = f"{pref} {clean}"
    elif pref and not clean:
        clean = pref
    return _align_prompt_aspect(clean, aspect)


def _flow_prompt_payload(rdir: str, meta: Dict[str, Any], prompt_cfg: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The exact prompt text Flow receives: the prompt file verbatim, nothing added."""
    aspect = _derived_aspect(meta.get("format") or "reel")
    payload: Dict[str, Any] = {}

    def _entry(saved: str) -> Dict[str, Any]:
        return {
            "saved_prompt": saved,
            "flow_prompt": saved,
            "final_prompt": saved,
            "prefix_applied": False,
            "aspect_aligned": False,
            "aspect": aspect,
            "saved_chars": len(saved),
            "flow_chars": len(saved),
            "final_chars": len(saved),
        }

    cover_prompt = (
        _read_text_safe(os.path.join(rdir, "cover_prompt.txt")).strip()
        or str(meta.get("cover_prompt") or "").strip()
        or _read_text_safe(os.path.join(rdir, "thumb_prompt.txt")).strip()
        or str(meta.get("post_prompt") or "").strip()
    )
    if cover_prompt:
        payload["cover"] = _entry(cover_prompt)
    return payload


_REASON_CODE_HINTS: Dict[str, str] = {
    "VISUAL_BEAT_BACK_TO_BACK_REPEAT": "Two consecutive foreground snippets use the same snippetId. Swap one for a different visual element matching the story beat (search by narrative_role in /reels/api/catalog/search).",
    "VISUAL_BEAT_TIGHT_SPACING": "Foreground visual elements are spaced closer than 2.0s. Leave >= 2.0s breathing room between overlays so viewers can read captions and absorb the plate.",
    "FLOW_JSON_INVALID_TASK": "task must be exactly 'image_generation' or 'image_edit_and_restoration'. Use generation when the composition is wrong; use edit when the art is approved and something is missing or wrong ON it. Edit additionally requires a source image field, which the generation surface does not expose yet.",
    "FLOW_JSON_INVALID_BOX": "A Flow JSON element has a malformed box. box = {x, y, width, height} with x,y as the CENTRE in 0..1 and width/height > 0. From a pixel rect: cx=(x0+x1)/2/1080, cy=(y0+y1)/2/1920, w=(x1-x0)/1080, h=(y1-y0)/1920. See MCP get_flow_json_prompt_guide.",
    "FLOW_JSON_TEXT_OUT_OF_BAND": "Baked text must lie ENTIRELY inside the title band (0.000-0.135) or the caption band (0.755-0.938). Never place text in the art band (0.135-0.755).",
    "FLOW_JSON_TYPOGRAPHY_EMPTY": "A text element carries an empty string - exactly how a blank scroll banner is produced. Put the real Arabic string (verbatim from script.txt / metadata) or remove the element.",
    "FLOW_JSON_MISSING_COORDINATE_SYSTEM": "Schema B requires coordinate_system with origin top_left, range 0.0_to_1.0 and box_format stating x,y is the box CENTRE. Add it or switch to schema A.",
    "PLATE_TEXT_IN_CAPTION_BAND": "The plate bakes text inside 1450-1800 where the renderer draws VO captions, so the two collide. Drop that shot's caption, move the text to the title band, or remove the typography.",
    "PLATE_TYPOGRAPHY_OK": "Pass: typography is declared with non-empty text and every text box sits in a text band. If the plate bakes the headline, set titleMode='plate' in edit_plan.json (build_flow_json_prompt returns it as plan_hints.titleMode) so the renderer does not draw the plan title over it.",
    "TEXT_OVERFLOW": "Caption needs more than 2 lines even at the minimum font size: shorten the text or split it into two captions.",
    "TEXT_OUT_OF_BAND": "Caption text falls outside the caption band (y 1450-1800): reduce fontSize or shorten the line.",
    "TEXT_WIDTH_OK": "Caption width is within the 940px safe margin.",
    "PLATE_PROMPT_LACKS_NO_TEXT": "Scene/plate prompt must include the no-text clause so Flow never draws letters: append DEFAULT_NO_TEXT_CLAUSE.",
    "PLATE_PROMPT_INVALID_BANDS": "Scene prompt does not declare the canonical bands (title 0-260, art 260-1450, caption 1450-1800, bottom margin 1800-1920).",
    "INVALID_CAPTION_FONT": "Only the bundled lalezar face is allowed for captions.",
    "INVALID_CAPTION_PRESET": "Use preset 'word-pill' (or 'none' to disable captions).",
    "UNKNOWN_CAPTION_STYLE": "Use caption_style lalezar_pop or none.",
    "INVALID_TEMPLATE_PROFILE": "template_id must be flow-images, flow-videos, or snippet-only.",
    "UNKNOWN_SNIPPET_ID": "Snippet id is not in the engine registry: search the catalog first and copy the id exactly.",
    "WIDE_SNIPPET_IN_VERTICAL": "This snippet is 16:9-native and cannot render in a 9:16 reel: pick a 1080x1920-native or responsive snippet.",
    "NON_TRANSPARENT_SNIPPET": "Overlay snippets must have a transparent background.",
    "BROKEN_BROLL_REF": "brolls[].asset does not exist: generate or upload the asset, or fix the path.",
    "MISSING_BROLLS": "The plan has no brolls: the timeline would be empty.",
    "EMPTY_EDIT_PLAN": "The plan contains no visual elements.",
    "VISUAL_GAP_TOO_LONG": "No visual change for too long: add a cut, overlay or plate change.",
    "STILL_DURATION_TOO_LONG": "A single still image holds too long: add motion (camera move, overlay) or cut earlier.",
    "CAPTION_TIMING_INVALID": "caption endSec must be greater than startSec and inside the VO duration.",
    "PLAN_LONGER_THAN_VO": "Plan runs past the voiceover: trim the last scene.",
    "PLAN_SHORTER_THAN_VO": "Plan ends before the voiceover: extend the final scene or the audio track.",
    "INVALID_MOTION_OVERLAY": "motionOverlays[] has an unknown template or invalid timing/layer. For Chrome WebGL templates (pixi-*, three-*, ogl-*, lottie-*, particles-*), render via render_overlay (POST /reels/api/{reel_id}/overlays/render) and reference the resulting .mov in brolls[] with mode='overlay'.",
    "CAPTION_READING_SPEED_FAST": "Non-blocking advisory: one or more captions exceed 20 chars/sec. Consider splitting long lines or adjusting timings slightly.",
    "CAPTION_LEAD_IN_EARLY": "Non-blocking advisory: first caption starts before 0.12s while VO has 0.15s lead-in silence.",
    "AUDIO_LEAD_IN": "VO starts abruptly: keep the first caption after the speech start, or add a short BGM lead-in.",
    "OVERLAY_MISSING": "A plate shot has no overlay: add scenes[].overlay or a motionOverlay.",
    "OVERLAY_DURATION_MISMATCH": "overlay.duration_sec does not match the shot duration.",
}

# Codes that describe assets not produced yet (expected while the agent is still designing).
_ASSET_PHASE_CODES = {
    "MISSING_THUMBNAIL", "MISSING_POST_IMAGE", "MISSING_FINAL_VIDEO", "MISSING_VO",
    "MISSING_VO_DRAFT", "NO_FINAL_VIDEO_YET", "EMPTY_RENDERED_VIDEO", "NEAR_EMPTY_RENDERED_VIDEO",
    "MISSING_PUBLISH_URLS", "BGM_FILE_MISSING", "MISSING_METADATA",
}


def _plan_versions_dir(slug: str) -> str:
    return os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "plans")


def _archive_plan_version(slug: str) -> str:
    """Copy the current edit_plan.json to work/plans/plan_vN.json before it is replaced."""
    work = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work")
    plan_path = os.path.join(work, "edit_plan.json")
    if not os.path.isfile(plan_path):
        return ""
    versions = _plan_versions_dir(slug)
    os.makedirs(versions, exist_ok=True)
    nums = []
    for name in os.listdir(versions):
        m = re.match(r"^plan_v(\d+)\.json$", name)
        if m:
            nums.append(int(m.group(1)))
    dest = os.path.join(versions, f"plan_v{(max(nums) if nums else 0) + 1}.json")
    shutil.copy2(plan_path, dest)
    return dest


def _read_saved_plan(slug: str) -> Optional[Dict[str, Any]]:
    path = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "edit_plan.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _brief_payload(slug: str) -> Dict[str, Any]:
    """One call with everything an agent needs to design the reel."""
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    meta = _load_meta(slug)
    script = _read_text_safe(os.path.join(rdir, "script.txt")).strip()
    try:
        timing = _inspect_audio_timing_sync(slug)
    except Exception as exc:
        timing = {"error": str(exc), "speech_phrases": [], "recommended_scene_windows": [], "duration_sec": 0}
    fmt = meta.get("format") or "reel"
    plan = _read_saved_plan(slug)
    review = reel_review.latest_review(slug) or {}
    versions = _plan_versions_dir(slug)
    version_count = len([n for n in os.listdir(versions)]) if os.path.isdir(versions) else 0
    assets = meta.get("assets") or {}
    constraints = {
        "aspect": _derived_aspect(fmt),
        "width": 1920 if fmt == "long" else 1080,
        "height": 1080 if fmt == "long" else 1920,
        "fps": 30,
        "bands": {
            "title": list(reel_review.TITLE_BAND_Y),
            "art": list(reel_review.ART_BAND_Y),
            "caption": list(reel_review.CAPTION_BAND_Y),
            "bottom_margin": list(reel_review.BOTTOM_MARGIN_Y),
        },
        "caption_max_line_px": reel_review.MAX_LINE_WIDTH_PX,
        "caption_max_lines": 2,
        "caption_min_font_px": reel_review.CAPTION_MIN_FONT_PX,
        "title_min_font_px": reel_review.TITLE_MIN_FONT_PX,
        "fonts": sorted(reel_review.VALID_FONTS),
        "caption_styles": sorted(reel_review.VALID_CAPTION_STYLES),
        "plate_no_text_clause": plate_prompt.DEFAULT_NO_TEXT_CLAUSE,
        "review_version": reel_review.REVIEW_VERSION,
    }
    return {
        "reel_id": slug,
        "reel": {
            "title": meta.get("title") or "",
            "format": fmt,
            "template_id": _normalize_template_id(meta.get("template_id")),
            "caption_style": _normalize_caption_style(meta.get("caption_style")),
            "status": meta.get("status") or "",
            "assets": sorted(assets.keys()),
        },
        "script": {"text": script, "chars": len(script)},
        "vo": {
            "duration_sec": timing.get("duration_sec", 0),
            "speech_start_sec": timing.get("speech_start_sec", 0),
            "speech_end_sec": timing.get("speech_end_sec", 0),
            "pause_count": timing.get("pause_count", 0),
            "speech_phrases": timing.get("speech_phrases") or [],
            "recommended_scene_windows": timing.get("recommended_scene_windows") or [],
            "error": timing.get("error"),
        },
        "constraints": constraints,
        "plan_state": {
            "has_plan": plan is not None,
            "plan_versions_saved": version_count,
            "last_review": ({
                "verdict": review.get("verdict"),
                "score": review.get("score"),
                "reason_codes": review.get("reason_codes") or [],
                "review_version": review.get("review_version"),
            } if review else None),
        },
        "reason_code_hints": _REASON_CODE_HINTS,
        "finishing_presets": SERVER_CAPABILITIES.get("finishing_presets"),
        "visual_enrichment_checklist": [
            "Alternate brolls[].kenBurns across consecutive still plates (zoom-in, pan-right, zoom-out, pan-left, zoom-pan-diag, dramatic-push).",
            "Set plan.brollTransition (ink-wash, paper-tear, light-leak-flash, crossfade, whip-pan-left, zoom-through, iris-focus) or per-broll transition so multi-scene reels avoid hard cuts.",
            "Layer 1-2 transparent ProRes 4444 Chrome WebGL/PixiJS/Three.js overlays via render_overlay (defaults to async job_id; poll get_queue, then add to brolls[] with mode='overlay' and blendMode='screen'|'multiply') or GPU 2.5D parallax/cutout (fgCutoutAsset + layer='between-bg-and-fg').",
            "Add enterAnim/exitAnim choreography (pop-spring, stamp-slam, slide-rtl, wipe-rtl) on foreground snippets, use universal snippet sizing (fontScale, fontSize, titleFontSize, bodyFontSize, boxScale, boxWidth, boxHeight, boxPadding), and pass handle='' on rve-end-card/skia-qr-cta when brandBadge already shows the handle.",
            "Add timed cameraImpacts[] on major reveals and apply a curated finishing_preset (colorPreset, visualEffects, RTL progressBar with chapterTicks, brandBadge, autoSfx).",
        ],
        "workflow": [
            "1. Read vo.speech_phrases + recommended_scene_windows and design the story arc yourself.",
            "2. Search the catalog with /reels/mcp search_snippets and read get_snippet_recipe before using a snippet id.",
            "3. Author the full edit_plan.json (scenes, brolls with kenBurns & brollTransition, captions, snippets with enterAnim/blendMode, cameraImpacts, sfx/autoSfx, visualEffects, colorPreset/postGrade, progressBar).",
            "4. POST /reels/api/{reel_id}/plan/validate and fix every blocking reason code.",
            "5. POST /reels/api/{reel_id}/edit-plan to save, then /render.",
        ],
        "tools": {
            "catalog": ["search_snippets", "get_snippet_recipe", "browse_snippet_catalog"],
            "media": ["generate_reel_scenes", "render_overlay", "preprocess_reel_parallax", "preprocess_reel_cutout", "generate_reel_cover"],
            "plan": ["validate_reel_plan", "upload_edit_plan", "get_edit_plan", "review_reel", "render_reel"],
        },
    }


def _validate_plan_payload(slug: str, plan_obj: Any) -> Dict[str, Any]:
    """Validate a candidate plan without saving or rendering it."""
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    if not isinstance(plan_obj, dict):
        raise ValueError("plan must be a JSON object")
    fmt = _load_meta(slug).get("format") or "reel"
    precheck = (
        _plan_aspect_error(plan_obj, fmt)
        or _plan_unsupported_snippets_error(plan_obj)
        or _plan_card_over_asset_error(plan_obj)
    )
    review = reel_review.deterministic_review(slug, plan_override=plan_obj, persist=False)

    def _entry(check: Dict[str, Any]) -> Dict[str, Any]:
        code = check.get("reason_code") or str(check.get("id") or "").upper()
        return {
            "check": check.get("id"),
            "code": code,
            "detail": check.get("detail"),
            "phase": "asset" if code in _ASSET_PHASE_CODES else "plan",
            "hint": _REASON_CODE_HINTS.get(code) or f"No documented hint for {code}: read the check detail, fix the offending field, and validate again.",
        }

    plan_failures = [_entry(c) for c in review["checks"] if c["status"] == "fail" and (_entry(c)["phase"] == "plan")]
    asset_pending = [_entry(c) for c in review["checks"] if c["status"] == "fail" and _entry(c)["phase"] == "asset"]
    warnings = [_entry(c) for c in review["checks"] if c["status"] == "warn"]
    blocking = bool(precheck) or bool(plan_failures)
    return {
        "reel_id": slug,
        "ok": not blocking,
        "blocking": blocking,
        "verdict": "needs_changes" if blocking else "ok",
        "score": review.get("score"),
        "review_version": review.get("review_version"),
        "schema_precheck": precheck,
        "failures": plan_failures,
        "pending_assets": asset_pending,
        "warnings": warnings,
        "reason_codes": sorted({f["code"] for f in plan_failures}),
        "next": (
            "Fix the failures[].code entries and validate again."
            if blocking else
            "Plan passes the gate. Save it with POST /reels/api/{reel_id}/edit-plan, then render."
        ),
    }


@router.get("/reels/api/settings/prompts")
async def api_get_prompt_settings():
    return {
        **_load_prompt_settings(),
        "defaults": {
            "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX,
            "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX,
        },
    }


@router.post("/reels/api/settings/prompts")
async def api_save_prompt_settings(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"JSON object required"}', status_code=400, media_type="application/json")
    if body.get("reset"):
        saved = _save_prompt_settings({
            "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX,
            "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX,
        })
    else:
        saved = _save_prompt_settings(body)
    return {
        "status": "ok",
        **saved,
        "defaults": {
            "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX,
            "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX,
        },
    }


@router.get("/reels/api/templates")
async def api_list_templates():
    return {
        "templates": TEMPLATES_CATALOG,
        "caption_templates": CAPTION_TEMPLATES,
        "caption_font_variants": CAPTION_FONT_VARIANTS,
        "cover_prompt_templates": COVER_PROMPT_TEMPLATES,
    }


@router.get("/reels/api/capabilities")
async def api_server_capabilities():
    os.makedirs(BGM_DIR, exist_ok=True)
    bgm = sorted([f for f in os.listdir(BGM_DIR) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))])
    return {
        **SERVER_CAPABILITIES,
        "art_styles": ART_STYLES,
        "bgm_tracks": bgm,
        "installed_fonts": _list_fonts_catalog(),
        "caption_templates": CAPTION_TEMPLATES,
        "caption_font_variants": CAPTION_FONT_VARIANTS,
        "cover_prompt_templates": COVER_PROMPT_TEMPLATES,
        "templates_and_snippets": TEMPLATES_CATALOG,
    }


@router.get("/reels/api/system")
async def api_system_manifest():
    os.makedirs(BGM_DIR, exist_ok=True)
    bgm = sorted([f for f in os.listdir(BGM_DIR) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))])
    return {
        "service": "reels-studio",
        "version": STUDIO_VERSION,
        "docs_ui": "/reels/docs",
        "visual_aspect_policy": SERVER_CAPABILITIES.get("visual_aspect_policy"),
        "mcp_image_upload": SERVER_CAPABILITIES.get("mcp_image_upload"),
        "endpoints": {
            "list_reels": "GET /reels/api/list",
            "create_reel": "POST /reels/api/create",
            "get_reel": "GET /reels/api/{reel_id}",
            "update_reel": "PUT /reels/api/{reel_id}",
            "upload_asset": "POST /reels/api/{reel_id}/upload",
            "upload_scene_image": "POST /reels/api/{reel_id}/scenes/{scene_id}/image (multipart file -> scenes/{scene_id} + work/brolls/{scene_id}, records source dimensions)",
            "get_file": "GET /reels/files/{reel_id}/{file_name}",
            "list_reel_files": "GET /reels/api/{reel_id}/files (lists reel_files and viedit work_files with broll_asset paths and sizes)",
            "get_edit_plan": "GET /reels/api/{reel_id}/edit-plan",
            "upload_edit_plan": "POST /reels/api/{reel_id}/edit-plan (rejects opposite-aspect snippets)",
            "brief": "GET /reels/api/{reel_id}/brief (MCP: get_reel_brief — design context in one call)",
            "validate_plan": "POST /reels/api/{reel_id}/plan/validate (MCP: validate_reel_plan — no side effects)",
            "plan_versions": "work/plans/plan_vN.json (archived on every edit-plan save)",
            "auto_plan": "POST /reels/api/{reel_id}/auto-plan (MCP: build_reel_plan — timings scaffold, NOT the creative path)",
            "reset_reel": "POST /reels/api/{reel_id}/reset (dry-run without confirm=true; resets to script + VO, archives removed files)",
            "restore_reel": "POST /reels/api/{reel_id}/restore/{reset_id} (restores archived snapshot)",
            "list_resets": "GET /reels/api/{reel_id}/resets (lists available restore snapshots)",
            "delete_reel": "DELETE /reels/api/{reel_id}",
            "render_reel": "POST /reels/api/{reel_id}/render (body: review, force; aspect mismatch returns 409)",
            "review_reel": "POST /reels/api/{reel_id}/review",
            "get_reel_review": "GET /reels/api/{reel_id}/review",
            "generate_cover": "POST /reels/api/{reel_id}/generate-cover (unified cover.jpg for both thumb & post)",
            "generate_bg": "POST /reels/api/{reel_id}/generate-bg",
            "generate_scenes": "POST /reels/api/{reel_id}/generate-scenes (media_type=image|video, scenes[])",
            "publish_all": "POST /reels/api/{reel_id}/publish/all",
            "publish_platform": "POST /reels/api/{reel_id}/publish/{youtube|facebook|instagram|tiktok}",
            "list_templates": "GET /reels/api/templates",
            "catalog_categories": "GET /reels/api/catalog/categories",
            "catalog_search": "GET /reels/api/catalog/search?q=&category=&library=&aspect=9:16|16:9 (default 9:16)",
            "catalog_recipes": "GET /reels/api/catalog/snippets/{snippet_ids}?theme=flow-images|flow-videos&aspect=9:16|16:9",
            "list_custom_snippets": "GET /reels/api/catalog/custom",
            "register_custom_snippet": "POST /reels/api/catalog/custom",
            "delete_custom_snippet": "DELETE /reels/api/catalog/custom/{snippet_id}",
            "audio_timing": "GET /reels/api/{reel_id}/audio-timing",
            "capabilities": "GET /reels/api/capabilities",
            "list_bgm": "GET /reels/api/bgm",
            "upload_bgm": "POST /reels/api/bgm/upload",
            "delete_bgm": "DELETE /reels/api/bgm/{file_name}",
            "list_fonts": "GET /reels/api/fonts",
            "upload_font": "POST /reels/api/fonts/upload",
            "delete_font": "DELETE /reels/api/fonts/{file_name}",
            "create_session": "POST /reels/api/session",
            "delete_session": "DELETE /reels/api/session",
            "get_queue": "GET /reels/api/queue",
            "cancel_job": "POST /reels/api/queue/{job_id}/cancel",
            "delete_queue_job": "DELETE /reels/api/queue/{job_id}",
            "clear_queue": "POST /reels/api/queue/clear",
            "system_manifest": "GET /reels/api/system",
        },
        "preset_fields": [
            "format", "template_id", "art_style", "caption_style", "audience_tone",
            "bgm_track", "bgm_offset_sec", "cover_mode", "hook_line1", "hook_line2",
            "publish_mode", "publish_platforms", "scheduled_at", "post_prompt",
        ],
        "art_styles": ART_STYLES,
        "finishing_presets": SERVER_CAPABILITIES.get("finishing_presets"),
        "broll_transitions": SERVER_CAPABILITIES.get("broll_transitions"),
        "ken_burns": SERVER_CAPABILITIES.get("ken_burns"),
        "format_rules": {
            "default": "reel",
            "reel": {"aspect_ratio": "9:16", "dimensions": "1080x1920", "cover_aspect": "9:16", "post_image_aspect": "9:16"},
            "long": {"aspect_ratio": "16:9", "dimensions": "1920x1080", "cover_aspect": "16:9", "post_image_aspect": "16:9"},
        },
        "templates": TEMPLATES_CATALOG,
        "bgm_tracks": bgm,
        "chrome_cdp": "http://127.0.0.1:9223",
        "platforms": {
            "youtube": "@taaraf_eg",
            "facebook": "https://www.facebook.com/taaraf.eg/",
            "instagram": "https://www.instagram.com/taaraf.eg/",
            "tiktok": "https://www.tiktok.com/@taaraf.eg",
        },
        "audio_protocol": {
            "sample_rate": 48000,
            "channels": 2,
            "lead_silence_sec": 0.15,
            "bgm_volume": 0.25,
            "bgm_generator": "https://www.flowmusic.app/ (CDP 9223)",
            "bgm_style_rule": "Daf (frame drum) ONLY, ZERO musical instruments; wordless human vocals/humming allowed with NO lyrics.",
        },
        "rate_limits": {
            "window_sec": 600,
            "auto_plan": 60,
            "review": 120,
            "render": 60,
            "flow_media": 60,
            "publish": 60,
            "mcp_tool": 120,
        },
        "cover_protocol": {
            "source": "google_flow_from_thumb_prompt_txt",
            "renderer": "make_reel_thumb.py",
            "fallback": "keep existing thumb.jpg when cover_mode=keep",
        },
    }


# ---------- Media session ----------

@router.get("/reels/api/session")
async def api_get_session_not_allowed():
    return Response(
        content='{"error":"Method Not Allowed"}',
        status_code=405,
        headers={"Allow": "POST, DELETE"},
        media_type="application/json",
    )


@router.post("/reels/api/session")
async def api_create_session(request: Request):
    api_key = (os.environ.get("REELS_API_KEY") or "").strip()
    if not api_key:
        return Response(content='{"error":"REELS_API_KEY is not configured"}', status_code=500, media_type="application/json")
    response = JSONResponse({"status": "ok", "expires_in": reels_session.TTL})
    reels_session.set_cookie(response, request, api_key)
    return response


@router.delete("/reels/api/session")
async def api_delete_session():
    response = JSONResponse({"status": "ok"})
    reels_session.clear_cookie(response)
    return response


# ---------- Job Queue (Render + Flow Image) ----------

@router.get("/reels/api/queue")
async def api_get_queue():
    return job_queue.queue.snapshot()


@router.post("/reels/api/queue/{job_id}/cancel")
@router.delete("/reels/api/queue/{job_id}")
async def api_cancel_queue_job(job_id: str):
    cancelled = job_queue.queue.cancel(job_id)
    if not cancelled:
        return Response(content='{"error":"Queue job not found"}', status_code=404, media_type="application/json")
    return {"status": "ok", "job": cancelled, "queue": job_queue.queue.snapshot()}


@router.post("/reels/api/queue/clear")
async def api_clear_queue_history():
    cleared = job_queue.queue.clear_history()
    return {"status": "ok", "cleared": cleared, "queue": job_queue.queue.snapshot()}


def _rate_limited(request: Request, bucket: str, limit: int, window: int = 600):
    if rate_limit.allow(bucket, rate_limit.client_ip(request), limit, window):
        return None
    return Response(
        content=json.dumps({"error": "Too many requests. Try again later."}),
        status_code=429,
        media_type="application/json",
        headers={"Retry-After": str(window)},
    )


def _scan_available_scene_assets(slug: str) -> Dict[str, List[str]]:
    """List existing generated scene images and videos available for reuse."""
    rdir = _reel_dir(slug)
    work_brolls = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "brolls")
    videos: List[str] = []
    images: List[str] = []
    seen: set[str] = set()

    for base_dir, prefix, exts, bucket in (
        (work_brolls, "brolls", (".mp4", ".mov", ".webm", ".mkv"), videos),
        (os.path.join(rdir, "brolls"), "brolls", (".mp4", ".mov", ".webm", ".mkv"), videos),
        (os.path.join(rdir, "scenes"), "scenes", (".jpg", ".jpeg", ".png", ".webp"), images),
    ):
        if not os.path.isdir(base_dir):
            continue
        for fname in sorted(os.listdir(base_dir)):
            stem, ext = os.path.splitext(fname)
            if ext.lower() not in exts or stem in ("vo", "vo_bgm"):
                continue
            rel = f"{prefix}/{fname}"
            if rel not in seen:
                seen.add(rel)
                bucket.append(rel)
    return {"videos": videos, "images": images}


def _upsert_reel_scenes(slug: str, new_scenes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Persist per-scene generation records (prompt, media_type, duration_sec, model, seed, job_id, asset) in metadata.json."""
    meta = _load_meta(slug)
    existing = list(meta.get("scenes") or []) if isinstance(meta.get("scenes"), list) else []
    by_id: Dict[str, int] = {}
    for idx, sc in enumerate(existing):
        if isinstance(sc, dict) and sc.get("scene_id"):
            by_id[str(sc["scene_id"])] = idx

    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    for item in new_scenes:
        if not isinstance(item, dict) or not item.get("scene_id"):
            continue
        sid = str(item["scene_id"])
        rec = {
            "scene_id": sid,
            "prompt": item.get("prompt", ""),
            "media_type": item.get("media_type", "image"),
            "duration_sec": item.get("duration_sec"),
            "model": item.get("model", ""),
            "seed": item.get("seed"),
            "job_id": item.get("job_id", ""),
            "asset": item.get("reel_path") or item.get("asset") or "",
            "broll_asset": item.get("asset", ""),
            "placement": item.get("placement", "center"),
            "size_bytes": item.get("size_bytes", 0),
            "updated_at": now_str,
        }
        if sid in by_id:
            existing[by_id[sid]] = rec
        else:
            by_id[sid] = len(existing)
            existing.append(rec)

    meta["scenes"] = existing
    _save_meta(slug, meta)
    return existing


@router.get("/reels/api/{reel_id}")
async def api_get_reel(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    meta = _load_meta(slug)
    meta["script_text"] = _read_text_safe(os.path.join(rdir, "script.txt"))
    cover_prompt_txt = (
        _read_text_safe(os.path.join(rdir, "cover_prompt.txt"))
        or str(meta.get("cover_prompt") or "")
        or _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
        or str(meta.get("post_prompt") or "")
    )
    meta["cover_prompt_text"] = cover_prompt_txt
    meta["thumb_prompt_text"] = cover_prompt_txt
    if not isinstance(meta.get("scenes"), list):
        meta["scenes"] = []
    meta["prompt_version"] = int(meta.get("prompt_version") or 1)
    meta["prompt_dirty"] = bool(meta.get("prompt_dirty", False))
    meta["available_scene_assets"] = _scan_available_scene_assets(slug)
    review = reel_review.latest_review(slug)
    if review:
        meta["review"] = {
            key: review.get(key)
            for key in ("verdict", "ok", "score", "summary", "blocking", "model", "generated_at")
        }
    return meta


class PromptVersionConflictError(Exception):
    """Raised when prompt_dirty is True or prompt_version does not match the reel record."""

    def __init__(self, payload: Dict[str, Any]):
        self.payload = payload
        super().__init__(str(payload.get("error") or "Prompt version conflict"))


class FlowPromptValidationError(Exception):
    """Raised when a Flow prompt is not valid Flow JSON or lacks required Arabic text."""

    def __init__(self, check: Dict[str, Any]):
        self.payload = {
            "error": check.get("detail") or "Invalid Flow prompt",
            "code": check.get("code") or "FLOW_JSON_INVALID",
            "role": check.get("role") or "scene",
            "detail": check.get("detail") or "",
            "hint": check.get("hint") or "",
            "guide_url": check.get("guide_url") or "/reels/api/flow-json/guide",
            "validation": check.get("validation"),
        }
        super().__init__(self.payload["error"])


def _validate_prompt_version(meta: Dict[str, Any], prompt_version: Any) -> int:
    current_ver = int(meta.get("prompt_version") or 1)
    if meta.get("prompt_dirty"):
        raise PromptVersionConflictError({
            "error": "Reel prompts are marked dirty after a failed PUT. Run a successful PUT before generating.",
            "reason_code": "PROMPT_DIRTY",
            "prompt_dirty": True,
            "expected_prompt_version": current_ver,
        })
    if prompt_version is None or prompt_version == "":
        raise PromptVersionConflictError({
            "error": "prompt_version is required. Read or PUT the reel first to obtain the current prompt_version.",
            "reason_code": "PROMPT_VERSION_REQUIRED",
            "expected_prompt_version": current_ver,
        })
    try:
        parsed = int(prompt_version)
    except Exception:
        raise PromptVersionConflictError({
            "error": f"Invalid prompt_version '{prompt_version}'; expected integer {current_ver}.",
            "reason_code": "PROMPT_VERSION_CONFLICT",
            "expected_prompt_version": current_ver,
            "received_prompt_version": prompt_version,
        })
    if parsed != current_ver:
        raise PromptVersionConflictError({
            "error": f"Stale prompt_version {parsed}; current record is at version {current_ver}.",
            "reason_code": "PROMPT_VERSION_CONFLICT",
            "expected_prompt_version": current_ver,
            "received_prompt_version": parsed,
        })
    return current_ver


ALLOWED_PUT_FIELDS = {
    "title", "category", "description", "hashtags", "status",
    "scheduled_at", "youtube_url", "facebook_url", "instagram_url", "tiktok_url",
    "template_id", "bgm_track", "bgm_offset_sec", "cover_mode",
    "hook_line1", "hook_line2", "publish_mode", "publish_platforms",
    "cover_prompt", "cover_prompt_text", "post_prompt",
    "art_style", "caption_style", "audience_tone", "bg_prompt",
    "format", "background_source", "script_text", "thumb_prompt_text", "prompt_version",
}


@router.put("/reels/api/{reel_id}")
async def api_update_reel(reel_id: str, request: Request):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")

    meta = _load_meta(slug)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object")

        unknown = sorted(set(body.keys()) - ALLOWED_PUT_FIELDS)
        if unknown:
            return Response(
                content=json.dumps({
                    "error": f"Unknown field(s): {', '.join(unknown)}",
                    "unknown_fields": unknown,
                    "allowed_fields": sorted(ALLOWED_PUT_FIELDS),
                    "prompt_version": int(meta.get("prompt_version") or 1),
                }),
                status_code=400,
                media_type="application/json",
            )

        for key in (
            "title", "category", "description", "hashtags", "status",
            "scheduled_at", "youtube_url", "facebook_url", "instagram_url", "tiktok_url",
            "template_id", "bgm_track", "bgm_offset_sec", "cover_mode",
            "hook_line1", "hook_line2", "publish_mode", "publish_platforms",
            "cover_prompt", "post_prompt",
            "art_style", "caption_style", "audience_tone", "bg_prompt",
        ):
            if key in body and body[key] is not None:
                meta[key] = str(body[key])

        if "format" in body and body["format"] is not None:
            meta["format"] = _normalize_format(body["format"])
        if "background_source" in body and body["background_source"] is not None:
            meta["background_source"] = _normalize_background_source(body["background_source"])

        if "script_text" in body and body["script_text"] is not None:
            with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
                f.write(str(body["script_text"]))

        raw_cover_prompt = None
        for pkey in ("cover_prompt_text", "cover_prompt", "thumb_prompt_text", "post_prompt"):
            if pkey in body and body[pkey] is not None:
                raw_cover_prompt = str(body[pkey])
                break
        if raw_cover_prompt is not None:
            with open(os.path.join(rdir, "cover_prompt.txt"), "w", encoding="utf-8") as f:
                f.write(raw_cover_prompt)
            meta["cover_prompt"] = raw_cover_prompt

        meta["prompt_version"] = int(meta.get("prompt_version") or 1) + 1
        meta["prompt_dirty"] = False
        saved = _save_meta(slug, meta)
        if ("bgm_track" in body or "bgm_offset_sec" in body) and _find_asset(rdir, "vo", VOICE_EXTS):
            sync_info = await asyncio.to_thread(_sync_vo_to_viedit, slug)
            saved["audio_sync"] = sync_info
        saved["script_text"] = _read_text_safe(os.path.join(rdir, "script.txt"))
        cp_txt = _read_text_safe(os.path.join(rdir, "cover_prompt.txt")) or _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
        saved["cover_prompt_text"] = cp_txt
        saved["thumb_prompt_text"] = cp_txt
        return saved
    except Exception as exc:
        meta["prompt_dirty"] = True
        try:
            _save_meta(slug, meta)
        except Exception:
            pass
        return Response(
            content=json.dumps({
                "error": str(exc),
                "prompt_dirty": True,
                "prompt_version": int(meta.get("prompt_version") or 1),
            }),
            status_code=400 if isinstance(exc, ValueError) else 500,
            media_type="application/json",
        )


def _set_plan_audio_track(proj_dir: str, asset_rel: str) -> bool:
    """Atomically set audioTrack.asset in work/edit_plan.json if it exists."""
    work_dir = os.path.join(proj_dir, "work")
    plan_path = os.path.join(work_dir, "edit_plan.json")
    if not os.path.isfile(plan_path):
        return False
    try:
        with open(plan_path, "r", encoding="utf-8") as f:
            plan = json.load(f)
        if not isinstance(plan, dict):
            return False
    except Exception:
        return False

    audio_track = plan.get("audioTrack")
    if not isinstance(audio_track, dict):
        audio_track = {}
        plan["audioTrack"] = audio_track
    if audio_track.get("asset") == asset_rel:
        return False
    audio_track["asset"] = asset_rel

    fd, tmp_path = tempfile.mkstemp(prefix=".edit_plan_", suffix=".json", dir=work_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, plan_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return True


def _sync_vo_to_viedit(slug: str) -> Dict[str, Any]:
    """Normalize & pad data/reels/{slug}/vo.* into work/brolls/vo.wav, mix vo_bgm.wav if bgm_track is set, and sync edit_plan audioTrack."""
    rdir = _reel_dir(slug)
    vo_src_name = _find_asset(rdir, "vo", VOICE_EXTS)
    if not vo_src_name:
        return {"synced": False, "reason": "no_vo"}
    vo_src = os.path.join(rdir, vo_src_name)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = _ensure_brolls_symlink(proj_dir)
    vo_dst = os.path.join(brolls_dir, "vo.wav")
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    ffprobe = shutil.which("ffprobe") or "ffprobe"

    proc = subprocess.run(
        [
            ffmpeg, "-y", "-i", vo_src,
            "-af", "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB,adelay=150:all=1",
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", vo_dst,
        ],
        capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0 or not os.path.isfile(vo_dst):
        raise RuntimeError(f"Failed to normalize VO into work/brolls/vo.wav: {(proc.stderr or '')[-300:]}")

    out: Dict[str, Any] = {"synced": True, "vo_wav": vo_dst}
    meta = _load_meta(slug)
    bgm_name = str(meta.get("bgm_track") or "").strip()
    bgm_path = os.path.join(BGM_DIR, os.path.basename(bgm_name)) if bgm_name else ""
    vo_bgm_dst = os.path.join(brolls_dir, "vo_bgm.wav")
    if bgm_name and os.path.isfile(bgm_path):
        try:
            offset = max(0.0, float(meta.get("bgm_offset_sec") or 0))
        except Exception:
            offset = 0.0
        mix = subprocess.run(
            [
                ffmpeg, "-y",
                "-i", vo_dst,
                "-ss", str(offset), "-stream_loop", "-1", "-i", bgm_path,
                "-filter_complex", "[1:a]volume=0.22[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[out]",
                "-map", "[out]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", vo_bgm_dst,
            ],
            capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
        )
        if mix.returncode != 0 or not os.path.isfile(vo_bgm_dst):
            raise RuntimeError(f"Failed to mix BGM into work/brolls/vo_bgm.wav: {(mix.stderr or '')[-300:]}")
        updated = _set_plan_audio_track(proj_dir, "brolls/vo_bgm.wav")
        out["vo_bgm_wav"] = vo_bgm_dst
        out["audio_track_asset"] = "brolls/vo_bgm.wav"
        out["edit_plan_updated"] = updated
    elif not bgm_name:
        if os.path.isfile(vo_bgm_dst):
            try:
                os.remove(vo_bgm_dst)
            except OSError:
                pass
        updated = _set_plan_audio_track(proj_dir, "brolls/vo.wav")
        out["audio_track_asset"] = "brolls/vo.wav"
        out["edit_plan_updated"] = updated

    try:
        pr = subprocess.run(
            [ffprobe, "-v", "quiet", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", vo_dst],
            capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
        )
        if pr.returncode == 0:
            out["duration_sec"] = round(float((pr.stdout or "0").strip() or 0), 2)
    except Exception:
        pass
    return out


def _resolve_caption_style(meta: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    preset_id = str(meta.get("caption_style") or "lalezar_pop").strip()
    if preset_id == "none":
        return None
    for tpl in CAPTION_TEMPLATES:
        if str(tpl.get("id") or "") == preset_id:
            style = tpl.get("captionStyle")
            return copy.deepcopy(style) if isinstance(style, dict) else None
    for tpl in CAPTION_TEMPLATES:
        if str(tpl.get("id") or "") == "lalezar_pop":
            style = tpl.get("captionStyle")
            return copy.deepcopy(style) if isinstance(style, dict) else None
    return None


def _auto_build_plan_sync(
    slug: str,
    scene_count: Optional[int] = None,
    force: bool = False,
    background_source: Optional[str] = None,
    bg_image_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a complete edit plan from script + VO + presets using procedural scenes."""
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    script_text = _read_text_safe(os.path.join(rdir, "script.txt")).strip()
    if not script_text:
        raise ValueError("script.txt is empty; add the narration script first.")
    if not _find_asset(rdir, "vo", VOICE_EXTS):
        raise ValueError("No voiceover found; upload vo.wav before building the plan.")

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    plan_path = os.path.join(proj_dir, "work", "edit_plan.json")
    if os.path.isfile(plan_path) and not force:
        raise FileExistsError(
            "edit_plan.json already exists; pass force=true to rebuild it from script/VO."
        )

    sync = _sync_vo_to_viedit(slug)
    timing = _inspect_audio_timing_sync(slug)
    meta = _load_meta(slug)
    fmt = meta.get("format") or "reel"
    width, height = (1920, 1080) if fmt == "long" else (1080, 1920)
    caption_style = _resolve_caption_style(meta)
    audio_asset = str(sync.get("audio_track_asset") or "brolls/vo.wav")

    bg_src = _normalize_background_source(background_source or meta.get("background_source"))
    resolved_bg = bg_image_path
    if bg_src == "flow" and not resolved_bg:
        bg_fname = _find_asset(rdir, "reel_bg", IMAGE_EXTS)
        if bg_fname:
            resolved_bg = os.path.join(rdir, bg_fname)

    built = auto_plan.build_plan(
        slug=slug,
        script_text=script_text,
        meta=meta,
        audio_timing=timing,
        caption_style=caption_style,
        audio_asset=audio_asset,
        width=width,
        height=height,
        scene_count=scene_count,
        background_source=bg_src,
        bg_image_path=resolved_bg,
    )
    _save_edit_plan_obj(slug, built["plan"])
    return {
        "status": "ok",
        "reel_id": slug,
        "path": plan_path,
        "plan": built["plan"],
        "summary": built["summary"],
    }


async def _ensure_flow_bg_for_auto_plan(
    slug: str,
    background_source: Optional[str] = None,
    bg_prompt: Optional[str] = None,
) -> Optional[str]:
    """Generate reel_bg.jpg via Google Flow if background_source=='flow' and missing."""
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return None
    meta = _load_meta(slug)
    bg_src = _normalize_background_source(background_source or meta.get("background_source"))
    if bg_src != "flow":
        return None
    existing = _find_asset(rdir, "reel_bg", IMAGE_EXTS)
    if existing:
        return os.path.join(rdir, existing)
    await _enqueue_bg_generation(slug=slug, prompt=bg_prompt, wait=True)
    generated = _find_asset(rdir, "reel_bg", IMAGE_EXTS)
    return os.path.join(rdir, generated) if generated else None


@router.post("/reels/api/{reel_id}/upload")
async def api_upload_reel_asset(
    reel_id: str,
    kind: str = Form(...),  # vo | script | thumb_prompt | thumb | post | cover | bg | video | broll
    file: UploadFile = File(...),
    force: bool = Form(False),
    name: Optional[str] = Form(None),
):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if os.path.isdir(rdir) and not force and kind in ("vo", "script", "video"):
        cur_st = _load_meta(slug).get("status", "")
        if cur_st in ("published", "scheduled"):
            return Response(
                content=json.dumps({"error": f"Reel '{slug}' is already {cur_st}; pass force=true to overwrite {kind}."}),
                status_code=409,
                media_type="application/json",
            )
    if not os.path.isdir(rdir):
        os.makedirs(rdir, exist_ok=True)

    ext = os.path.splitext(file.filename or "")[1].lower()
    if kind == "broll":
        if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
            return Response(
                content=json.dumps({"error": f"Invalid b-roll file type '{ext}'. Allowed images: {sorted(IMAGE_EXTS)}, videos: {sorted(VIDEO_EXTS)}"}),
                status_code=400,
                media_type="application/json",
            )
        raw_stem = (name or "").strip() or os.path.splitext(os.path.basename(file.filename or ""))[0]
        safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_stem).strip("_")
        if not safe_stem or safe_stem.lower() in ("vo", "vo_bgm"):
            safe_stem = f"broll_{int(time.time())}"
        proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
        brolls_dir = _ensure_brolls_symlink(proj_dir)
        dest_name = f"{safe_stem}{ext}"
        dest = os.path.join(brolls_dir, dest_name)
        await _save_upload_file(file, dest)
        media_info = await asyncio.to_thread(_probe_broll_meta, dest)
        return {
            "status": "ok",
            "kind": "broll",
            "filename": dest_name,
            "asset": f"brolls/{dest_name}",
            "path": f"viedit/work/brolls/{dest_name}",
            "url": f"/reels/files/{slug}/work/brolls/{dest_name}",
            "media_type": "video" if ext in VIDEO_EXTS else "image",
            "size_bytes": os.path.getsize(dest),
            **media_info,
        }
    elif kind == "vo":
        ext = ext if ext in VOICE_EXTS else ".wav"
        _remove_existing_prefix(rdir, "vo", VOICE_EXTS)
        dest = os.path.join(rdir, f"vo{ext}")
    elif kind == "script":
        dest = os.path.join(rdir, "script.txt")
    elif kind in ("cover_prompt", "thumb_prompt"):
        dest = os.path.join(rdir, "cover_prompt.txt")
    elif kind in ("cover", "thumb", "post"):
        ext = ext if ext in IMAGE_EXTS else ".jpg"
        _remove_existing_prefix(rdir, "cover", IMAGE_EXTS)
        dest = os.path.join(rdir, f"cover{ext}")
    elif kind in ("bg", "reel_bg"):
        ext = ext if ext in IMAGE_EXTS else ".jpg"
        _remove_existing_prefix(rdir, "reel_bg", IMAGE_EXTS)
        dest = os.path.join(rdir, f"reel_bg{ext}")
    elif kind == "video":
        ext = ext if ext in VIDEO_EXTS else ".mp4"
        _remove_existing_prefix(rdir, "final", VIDEO_EXTS)
        dest = os.path.join(rdir, f"final{ext}")
    else:
        return Response(content='{"error":"Invalid asset kind"}', status_code=400, media_type="application/json")

    await _save_upload_file(file, dest)
    sync_info: Dict[str, Any] = {}
    asr_job: Optional[Dict[str, Any]] = None
    if kind == "vo":
        try:
            sync_info = await asyncio.to_thread(_sync_vo_to_viedit, slug)
        except Exception as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")
        # Auto-enqueue non-destructive background Whisper transcription (apply_captions=False)
        # so work/asr.json exists by default without altering edit_plan.json silently.
        try:
            async def _auto_asr_runner(job: Dict[str, Any]) -> Optional[str]:
                job_queue.queue.update_progress(job["id"], 20, "Running background CUDA Whisper ASR…", stage="transcribing")
                async with job_queue.acquire_gpu_vram_lock():
                    res = await asyncio.to_thread(
                        _transcribe_reel_audio_sync,
                        slug,
                        language="ar",
                        force=True,
                        apply_captions=False,
                    )
                return f"ASR cached: {len(res.get('segments') or [])} segments (apply_captions=false)"

            enq_asr = job_queue.queue.enqueue(
                lane="gpu",
                job_type=f"asr:{slug}",
                reel_id=slug,
                title=f"{slug} auto-ASR",
                runner=_auto_asr_runner,
            )
            asr_job = enq_asr.get("job") if isinstance(enq_asr, dict) else None
        except Exception:
            asr_job = None
    meta = _load_meta(slug)
    if kind == "video" and meta["status"] in ("draft", "ready"):
        meta["status"] = "rendered"
    saved = _save_meta(slug, meta)
    out_resp: Dict[str, Any] = {"status": "ok", "kind": kind, "sync": sync_info, "reel": saved}
    if asr_job:
        out_resp["asr_job_id"] = asr_job["id"]
    return out_resp


def _probe_broll_meta(path: str) -> Dict[str, Any]:
    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    out: Dict[str, Any] = {"width": None, "height": None, "duration": None, "codec": None}
    try:
        pr = subprocess.run(
            [ffprobe_bin, "-v", "quiet", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,codec_name:format=duration", "-of", "json", path],
            capture_output=True, text=True, timeout=15,
        )
        if pr.returncode == 0:
            data = json.loads(pr.stdout or "{}")
            streams = data.get("streams") or []
            if streams:
                st = streams[0]
                out["width"] = st.get("width")
                out["height"] = st.get("height")
                out["codec"] = st.get("codec_name")
            fmt = data.get("format") or {}
            if fmt.get("duration") not in (None, "", "N/A"):
                try:
                    out["duration"] = round(float(fmt["duration"]), 2)
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _list_reel_brolls(slug: str) -> List[Dict[str, Any]]:
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = os.path.join(proj_dir, "work", "brolls")
    if not os.path.isdir(brolls_dir):
        return []
    items: List[Dict[str, Any]] = []
    allowed_exts = set(IMAGE_EXTS) | set(VIDEO_EXTS)
    for fname in sorted(os.listdir(brolls_dir)):
        if fname.startswith("."):
            continue
        ext = os.path.splitext(fname)[1].lower()
        if ext not in allowed_exts:
            continue
        fpath = os.path.join(brolls_dir, fname)
        if not os.path.isfile(fpath):
            continue
        st = os.stat(fpath)
        meta_b = _probe_broll_meta(fpath)
        items.append({
            "filename": fname,
            "asset": f"brolls/{fname}",
            "path": f"viedit/work/brolls/{fname}",
            "url": f"/reels/files/{slug}/work/brolls/{fname}?v={int(st.st_mtime_ns // 1_000_000)}",
            "media_type": "video" if ext in VIDEO_EXTS else "image",
            "size_bytes": st.st_size,
            **meta_b,
        })
    return items


def _delete_reel_broll(slug: str, filename: str) -> Dict[str, Any]:
    clean_name = os.path.basename(str(filename or "").strip())
    if not clean_name or clean_name != str(filename or "").strip() or clean_name.startswith("."):
        raise ValueError("Invalid b-roll filename")
    if clean_name.lower() in ("vo.wav", "vo_bgm.wav"):
        raise ValueError("Cannot delete protected voiceover audio file")
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = os.path.join(proj_dir, "work", "brolls")
    target = os.path.join(brolls_dir, clean_name)
    if not os.path.isfile(target):
        raise FileNotFoundError(f"B-roll not found: {clean_name}")
    os.remove(target)
    return {"status": "ok", "deleted": clean_name, "asset": f"brolls/{clean_name}"}


@router.get("/reels/api/{reel_id}/brolls")
async def api_list_reel_brolls(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    if not os.path.isdir(_reel_dir(slug)):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    items = await asyncio.to_thread(_list_reel_brolls, slug)
    return {"status": "ok", "reel_id": slug, "count": len(items), "brolls": items}


@router.delete("/reels/api/{reel_id}/brolls/{filename}")
async def api_delete_reel_broll(reel_id: str, filename: str):
    slug = _sanitize_reel_id(reel_id)
    if not os.path.isdir(_reel_dir(slug)):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        return await asyncio.to_thread(_delete_reel_broll, slug, filename)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


def _probe_image_meta(path: str) -> Dict[str, Any]:
    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    out: Dict[str, Any] = {"source_width": None, "source_height": None, "source_codec": None}
    try:
        pr = subprocess.run(
            [ffprobe_bin, "-v", "quiet", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,codec_name", "-of", "json", path],
            capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
        )
        info = json.loads(pr.stdout or "{}")
        streams = info.get("streams") or []
        if streams:
            out["source_width"] = streams[0].get("width")
            out["source_height"] = streams[0].get("height")
            out["source_codec"] = streams[0].get("codec_name")
    except Exception:
        pass
    return out


@router.post("/reels/api/{reel_id}/scenes/{scene_id}/image")
async def api_upload_scene_image(
    reel_id: str,
    scene_id: str,
    file: UploadFile = File(...),
):
    """Install a supplied image into scenes/{scene_id} and work/brolls/{scene_id} without silent upscaling."""
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")

    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "")).strip("_")
    if not safe_scene:
        return Response(content='{"error":"Invalid scene_id"}', status_code=400, media_type="application/json")

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in IMAGE_EXTS:
        return Response(content='{"error":"Invalid image type (expected jpg, jpeg, png, webp)"}', status_code=400, media_type="application/json")

    scenes_dir = os.path.join(rdir, "scenes")
    os.makedirs(scenes_dir, exist_ok=True)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = _ensure_brolls_symlink(proj_dir)

    scene_dest = os.path.join(scenes_dir, f"{safe_scene}{ext}")
    broll_dest = os.path.join(brolls_dir, f"{safe_scene}{ext}")
    await _save_upload_file(file, scene_dest)
    shutil.copy2(scene_dest, broll_dest)

    img_meta = await asyncio.to_thread(_probe_image_meta, scene_dest)
    size_bytes = os.path.getsize(scene_dest)

    manifest_path = os.path.join(rdir, "scenes_manifest.json")
    manifest: Dict[str, Any] = {}
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as mf:
                manifest = json.load(mf)
        except Exception:
            manifest = {}
    assets_map = manifest.get("available_scene_assets") if isinstance(manifest.get("available_scene_assets"), dict) else {}
    assets_map[safe_scene] = {
        "scene_id": safe_scene,
        "asset": f"brolls/{safe_scene}{ext}",
        "path": f"viedit/work/brolls/{safe_scene}{ext}",
        "reel_path": f"scenes/{safe_scene}{ext}",
        "size_bytes": size_bytes,
        **img_meta,
        "uploaded_at": _now_iso(),
    }
    manifest["available_scene_assets"] = assets_map
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, ensure_ascii=False, indent=2)

    return {
        "status": "ok",
        "reel_id": slug,
        **assets_map[safe_scene],
    }


@router.delete("/reels/api/{reel_id}")
async def api_delete_reel(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    shutil.rmtree(rdir)
    return {"status": "deleted", "reel_id": slug}


ALLOWED_RESET_KEEP = {"script", "vo", "cover_prompt", "thumb_prompt"}
RESET_PACKAGING_KEYS = (
    "id", "reel_id", "title", "description", "hashtags", "format", "created_at",
    "publish_platforms", "publish_mode", "scheduled_at",
    "youtube_url", "facebook_url", "instagram_url", "tiktok_url",
)


def _normalize_reset_keep(keep: Any) -> List[str]:
    if keep is None:
        return ["script", "vo"]
    if not isinstance(keep, list):
        raise ValueError("keep must be a list of strings (allowed: script, vo, thumb_prompt)")
    out: List[str] = []
    for item in keep:
        k = str(item or "").strip().lower()
        if not k:
            continue
        if k not in ALLOWED_RESET_KEEP:
            raise ValueError(f"Invalid keep item '{k}'. Allowed values: script, vo, thumb_prompt")
        if k not in out:
            out.append(k)
    return out


def _collect_reset_plan(slug: str, keep_list: List[str]) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    keep_set = set(keep_list)

    vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
    kept_files: List[str] = ["metadata.json"]
    if "script" in keep_set and os.path.isfile(os.path.join(rdir, "script.txt")):
        kept_files.append("script.txt")
    if "vo" in keep_set and vo_name:
        kept_files.append(vo_name)
    if ("cover_prompt" in keep_set or "thumb_prompt" in keep_set):
        for cp_name in ("cover_prompt.txt", "thumb_prompt.txt"):
            if os.path.isfile(os.path.join(rdir, cp_name)):
                kept_files.append(cp_name)

    kept_set_files = set(kept_files)
    removed_reel_entries: List[str] = []
    for entry in sorted(os.listdir(rdir)):
        if entry == ".trash" or entry in kept_set_files:
            continue
        removed_reel_entries.append(entry)

    removed_viedit_entries: List[str] = []
    if os.path.isdir(proj_dir):
        for sub in ("work", "output"):
            sub_path = os.path.join(proj_dir, sub)
            if os.path.isdir(sub_path):
                for root_p, _, files in os.walk(sub_path):
                    for fn in sorted(files):
                        rel = os.path.relpath(os.path.join(root_p, fn), proj_dir)
                        removed_viedit_entries.append(rel)

    active_jobs = job_queue.queue.active_jobs_for_reel(slug)
    meta = _load_meta(slug)
    removed_meta_fields = [
        k for k in ("template_id", "bgm_track", "bgm_offset_sec", "art_style", "caption_style", "bg_prompt", "render_job", "review_summary")
        if meta.get(k) not in (None, "", 0, {})
    ]

    return {
        "reel_id": slug,
        "keep_allowlist": keep_list,
        "kept_files": kept_files,
        "removed_reel_entries": removed_reel_entries,
        "removed_viedit_entries": removed_viedit_entries,
        "removed_meta_fields": removed_meta_fields,
        "active_jobs_to_cancel": [
            {"id": j["id"], "type": j.get("type"), "lane": j.get("lane"), "status": j.get("status")}
            for j in active_jobs
        ],
        "counts": {
            "kept_files": len(kept_files),
            "removed_reel_entries": len(removed_reel_entries),
            "removed_viedit_entries": len(removed_viedit_entries),
            "active_jobs_to_cancel": len(active_jobs),
        },
    }


def _execute_reel_reset_sync(slug: str, keep_list: List[str], archive: bool = True) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    plan_info = _collect_reset_plan(slug, keep_list)

    # 1. Cancel any queued or running jobs for this reel first
    cancelled_jobs = job_queue.queue.cancel_for_reel(slug)

    # 2. Archive removed assets & metadata snapshot if archive=True
    reset_id = f"reset_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    archive_dir = os.path.join(rdir, ".trash", reset_id)
    archived_items: List[str] = []

    if archive:
        reel_arch = os.path.join(archive_dir, "reel")
        viedit_arch = os.path.join(archive_dir, "viedit")
        os.makedirs(reel_arch, exist_ok=True)
        os.makedirs(viedit_arch, exist_ok=True)

        mpath = _meta_path(slug)
        if os.path.isfile(mpath):
            shutil.copy2(mpath, os.path.join(reel_arch, "metadata.json"))
            archived_items.append("reel/metadata.json")

        for entry in plan_info["removed_reel_entries"]:
            src = os.path.join(rdir, entry)
            dst = os.path.join(reel_arch, entry)
            if os.path.isdir(src):
                shutil.move(src, dst)
            elif os.path.isfile(src):
                shutil.move(src, dst)
            archived_items.append(f"reel/{entry}")

        if os.path.isdir(proj_dir):
            for sub in ("work", "output"):
                src_sub = os.path.join(proj_dir, sub)
                if os.path.isdir(src_sub):
                    shutil.move(src_sub, os.path.join(viedit_arch, sub))
                    archived_items.append(f"viedit/{sub}")
    else:
        for entry in plan_info["removed_reel_entries"]:
            target = os.path.join(rdir, entry)
            if os.path.isdir(target):
                shutil.rmtree(target)
            elif os.path.isfile(target):
                os.remove(target)
        if os.path.isdir(proj_dir):
            for sub in ("work", "output"):
                sub_path = os.path.join(proj_dir, sub)
                if os.path.isdir(sub_path):
                    shutil.rmtree(sub_path)

    # 3. Reset metadata.json preserving only packaging fields
    old_meta = _load_meta(slug)
    new_meta: Dict[str, Any] = {}
    for k in RESET_PACKAGING_KEYS:
        if k in old_meta and old_meta[k] is not None:
            new_meta[k] = old_meta[k]
    new_meta["id"] = slug
    new_meta["reel_id"] = slug
    new_meta["status"] = "draft"
    new_meta["template_id"] = "flow-images"
    new_meta["caption_style"] = "lalezar_pop"
    new_meta["bgm_track"] = ""
    new_meta["bgm_offset_sec"] = 0
    new_meta["art_style"] = ""
    new_meta["bg_prompt"] = ""
    new_meta["updated_at"] = _now_iso()
    if archive:
        new_meta["last_reset_id"] = reset_id

    with open(_meta_path(slug), "w", encoding="utf-8") as f:
        json.dump(new_meta, f, ensure_ascii=False, indent=2)

    # 4. Recreate clean viedit work/brolls and re-normalise VO to 0.15s lead silence + recompute timing
    _ensure_brolls_symlink(proj_dir)
    vo_sync: Dict[str, Any] = {"synced": False}
    audio_timing: Optional[Dict[str, Any]] = None
    vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
    if vo_name:
        vo_sync = _sync_vo_to_viedit(slug)
        try:
            audio_timing = _inspect_audio_timing_sync(slug)
        except Exception as exc:
            audio_timing = {"error": str(exc)}

    manifest = {
        "status": "reset",
        "reel_id": slug,
        "reset_id": reset_id if archive else None,
        "archived": archive,
        "archived_count": len(archived_items),
        "archived_items": archived_items,
        "cancelled_jobs": cancelled_jobs,
        "removed": {
            "reel_entries": plan_info["removed_reel_entries"],
            "viedit_entries": plan_info["removed_viedit_entries"],
            "meta_fields": plan_info["removed_meta_fields"],
            "cleared_prompts": (["thumb_prompt.txt"] if "thumb_prompt" not in keep_list else []) + ["post_prompt"],
        },
        "kept": {
            "files": plan_info["kept_files"],
            "packaging_fields": [k for k in RESET_PACKAGING_KEYS if k in new_meta],
        },
        "vo_sync": vo_sync,
        "audio_timing": audio_timing,
        "counts": {
            "cancelled_jobs": len(cancelled_jobs),
            "removed_reel_entries": len(plan_info["removed_reel_entries"]),
            "removed_viedit_entries": len(plan_info["removed_viedit_entries"]),
            "kept_files": len(plan_info["kept_files"]),
            "archived_items": len(archived_items),
        },
    }

    if archive:
        with open(os.path.join(archive_dir, "reset_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

    return {**manifest, "reel": _load_meta(slug)}


def _dir_size_bytes(path: str) -> int:
    total = 0
    if os.path.isfile(path) or os.path.islink(path):
        try:
            return os.path.getsize(path) if not os.path.islink(path) else 0
        except OSError:
            return 0
    if os.path.isdir(path):
        for root_p, _, files in os.walk(path):
            for fn in files:
                fp = os.path.join(root_p, fn)
                if not os.path.islink(fp):
                    try:
                        total += os.path.getsize(fp)
                    except OSError:
                        pass
    return total


def _cleanup_published_reel_disk_sync(slug: str) -> Dict[str, Any]:
    """After a reel is published, delete all intermediate/work data from disk while keeping
    only metadata.json, final.mp4 (video), vo.wav (voiceover), and script.txt."""
    rdir = _reel_dir(slug)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    kept_files: List[str] = ["metadata.json"]
    if os.path.isdir(rdir):
        vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
        final_name = _find_asset(rdir, "final", VIDEO_EXTS)
        if final_name:
            kept_files.append(final_name)
        if vo_name:
            kept_files.append(vo_name)
        if os.path.isfile(os.path.join(rdir, "script.txt")):
            kept_files.append("script.txt")

    kept_set = set(kept_files)
    removed_reel_entries: List[str] = []
    freed_bytes = 0

    if os.path.isdir(rdir):
        for entry in sorted(os.listdir(rdir)):
            if entry in kept_set:
                continue
            target = os.path.join(rdir, entry)
            freed_bytes += _dir_size_bytes(target)
            try:
                if os.path.islink(target) or os.path.isfile(target):
                    os.unlink(target)
                elif os.path.isdir(target):
                    shutil.rmtree(target)
                removed_reel_entries.append(entry)
            except OSError:
                pass

    removed_viedit_dir = False
    if os.path.isdir(proj_dir):
        freed_bytes += _dir_size_bytes(proj_dir)
        try:
            shutil.rmtree(proj_dir)
            removed_viedit_dir = True
        except OSError:
            pass

    return {
        "reel_id": slug,
        "kept_files": kept_files,
        "removed_reel_entries": removed_reel_entries,
        "removed_viedit_dir": removed_viedit_dir,
        "freed_bytes": freed_bytes,
    }


def _collect_work_reset_vo_only_plan(slug: str) -> Dict[str, Any]:
    """Dry-run manifest for work_vo_only reset: removes the entire viedit work/ and output/
    folders (plus stale final.mp4/review cache) and keeps only vo.wav inside a fresh work/brolls/."""
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    vo_name = _find_asset(rdir, "vo", VOICE_EXTS)

    removed_viedit_entries: List[str] = []
    if os.path.isdir(proj_dir):
        for sub in ("work", "output"):
            sub_path = os.path.join(proj_dir, sub)
            if os.path.isdir(sub_path):
                for root_p, _, files in os.walk(sub_path):
                    for fn in sorted(files):
                        rel = os.path.relpath(os.path.join(root_p, fn), proj_dir)
                        removed_viedit_entries.append(rel)

    removed_reel_entries: List[str] = []
    for stale in ("final.mp4", "review.json"):
        if os.path.isfile(os.path.join(rdir, stale)):
            removed_reel_entries.append(stale)

    kept_files: List[str] = ["metadata.json"]
    if vo_name:
        kept_files.append(vo_name)
    if os.path.isfile(os.path.join(rdir, "script.txt")):
        kept_files.append("script.txt")

    active_jobs = job_queue.queue.active_jobs_for_reel(slug)
    return {
        "reel_id": slug,
        "mode": "work_vo_only",
        "kept_files": kept_files,
        "kept_work_files": [f"work/brolls/{vo_name}"] if vo_name else [],
        "removed_reel_entries": removed_reel_entries,
        "removed_viedit_entries": removed_viedit_entries,
        "active_jobs_to_cancel": [
            {"id": j["id"], "type": j.get("type"), "lane": j.get("lane"), "status": j.get("status")}
            for j in active_jobs
        ],
        "counts": {
            "kept_files": len(kept_files),
            "removed_reel_entries": len(removed_reel_entries),
            "removed_viedit_entries": len(removed_viedit_entries),
            "active_jobs_to_cancel": len(active_jobs),
        },
    }


def _execute_work_reset_vo_only_sync(slug: str) -> Dict[str, Any]:
    """Delete the entire viedit work/ and output/ folders (plus stale final.mp4/review.json),
    then recreate a clean work/brolls/ containing only vo.wav ready to re-edit edit_plan.json
    and re-render."""
    rdir = _reel_dir(slug)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    plan_info = _collect_work_reset_vo_only_plan(slug)

    cancelled_jobs = job_queue.queue.cancel_for_reel(slug)

    freed_bytes = 0
    if os.path.isdir(proj_dir):
        for sub in ("work", "output"):
            sub_path = os.path.join(proj_dir, sub)
            if os.path.isdir(sub_path):
                freed_bytes += _dir_size_bytes(sub_path)
                shutil.rmtree(sub_path)

    for stale in plan_info["removed_reel_entries"]:
        target = os.path.join(rdir, stale)
        if os.path.isfile(target):
            freed_bytes += _dir_size_bytes(target)
            try:
                os.remove(target)
            except OSError:
                pass

    # Recreate clean work/brolls/ and place ONLY vo.wav in it
    _ensure_brolls_symlink(proj_dir)
    vo_sync: Dict[str, Any] = {"synced": False}
    vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
    if vo_name:
        src_vo = os.path.join(rdir, vo_name)
        dst_vo = os.path.join(proj_dir, "work", "brolls", vo_name)
        try:
            shutil.copy2(src_vo, dst_vo)
            vo_sync = {"synced": True, "asset": f"brolls/{vo_name}"}
        except OSError as exc:
            vo_sync = {"synced": False, "error": str(exc)}

    cur = _load_meta(slug)
    cur["render_job"] = {"status": "idle", "message": ""}
    if cur.get("status") not in ("published", "scheduled"):
        cur["status"] = "ready" if vo_name else "draft"
    cur["updated_at"] = _now_iso()
    _save_meta(slug, cur)

    return {
        "status": "reset",
        "mode": "work_vo_only",
        "reel_id": slug,
        "reset_id": None,
        "archived": False,
        "freed_bytes": freed_bytes,
        "cancelled_jobs": cancelled_jobs,
        "removed": {
            "reel_entries": plan_info["removed_reel_entries"],
            "viedit_entries": plan_info["removed_viedit_entries"],
        },
        "kept": {
            "files": plan_info["kept_files"],
            "work_files": plan_info["kept_work_files"],
        },
        "vo_sync": vo_sync,
        "counts": plan_info["counts"],
        "reel": _load_meta(slug),
    }


def _list_resets_sync(slug: str) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    trash_dir = os.path.join(rdir, ".trash")
    resets: List[Dict[str, Any]] = []
    if os.path.isdir(trash_dir):
        for rid in sorted(os.listdir(trash_dir), reverse=True):
            adir = os.path.join(trash_dir, rid)
            if not os.path.isdir(adir):
                continue
            mfile = os.path.join(adir, "reset_manifest.json")
            info: Dict[str, Any] = {"reset_id": rid}
            if os.path.isfile(mfile):
                try:
                    with open(mfile, "r", encoding="utf-8") as f:
                        mdata = json.load(f)
                    info["counts"] = mdata.get("counts", {})
                    info["archived_items"] = mdata.get("archived_items", [])
                except Exception:
                    pass
            resets.append(info)
    return {"reel_id": slug, "resets": resets, "count": len(resets)}


def _resolve_reset_archive_dir(slug: str, reset_id: str) -> str:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_rid = re.sub(r"[^a-zA-Z0-9_-]", "", str(reset_id or ""))
    if not safe_rid or safe_rid != reset_id:
        raise ValueError("Invalid reset_id")
    archive_dir = os.path.join(rdir, ".trash", safe_rid)
    if not os.path.isdir(archive_dir):
        raise FileNotFoundError(f"Reset archive '{safe_rid}' not found for reel '{slug}'")
    return archive_dir


def _list_reset_files_sync(slug: str, reset_id: str) -> Dict[str, Any]:
    archive_dir = _resolve_reset_archive_dir(slug, reset_id)
    files: List[Dict[str, Any]] = []
    for root_p, _, fnames in os.walk(archive_dir):
        for fn in sorted(fnames):
            full = os.path.join(root_p, fn)
            rel = os.path.relpath(full, archive_dir).replace("\\", "/")
            st = os.stat(full)
            area = rel.split("/", 1)[0] if "/" in rel else "manifest"
            files.append({
                "path": rel,
                "area": area,
                "size_bytes": st.st_size,
                "mtime": st.st_mtime,
            })
    files.sort(key=lambda x: x["path"])
    return {
        "reel_id": slug,
        "reset_id": reset_id,
        "files": files,
        "count": len(files),
    }


def _read_reset_file_sync(slug: str, reset_id: str, rel_path: str) -> Dict[str, Any]:
    archive_dir = _resolve_reset_archive_dir(slug, reset_id)
    cleaned = str(rel_path or "").strip().lstrip("/")
    if not cleaned:
        raise ValueError("path is required")
    real_arch = os.path.realpath(archive_dir)
    target = os.path.realpath(os.path.join(archive_dir, cleaned))
    if not (target == real_arch or target.startswith(real_arch + os.sep)):
        raise ValueError("Invalid file path")
    if not os.path.isfile(target) and "/" not in cleaned:
        alt = os.path.realpath(os.path.join(archive_dir, "reel", cleaned))
        if alt.startswith(real_arch + os.sep) and os.path.isfile(alt):
            target = alt
            cleaned = f"reel/{cleaned}"
    if not os.path.isfile(target):
        raise FileNotFoundError(f"Archived file '{rel_path}' not found in '{reset_id}'")
    size_bytes = os.path.getsize(target)
    if size_bytes > 512 * 1024:
        return {
            "reel_id": slug,
            "reset_id": reset_id,
            "path": os.path.relpath(target, real_arch).replace("\\", "/"),
            "size_bytes": size_bytes,
            "is_text": False,
            "truncated": True,
            "message": "File exceeds 512KB inline read limit.",
        }
    with open(target, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8")
        return {
            "reel_id": slug,
            "reset_id": reset_id,
            "path": os.path.relpath(target, real_arch).replace("\\", "/"),
            "size_bytes": size_bytes,
            "is_text": True,
            "content": text,
        }
    except UnicodeDecodeError:
        import base64
        return {
            "reel_id": slug,
            "reset_id": reset_id,
            "path": os.path.relpath(target, real_arch).replace("\\", "/"),
            "size_bytes": size_bytes,
            "is_text": False,
            "content_base64": base64.b64encode(raw).decode("ascii"),
        }


def _restore_reel_sync(slug: str, reset_id: str, files: Optional[List[str]] = None) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    archive_dir = _resolve_reset_archive_dir(slug, reset_id)
    safe_rid = os.path.basename(archive_dir)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)

    if files:
        real_arch = os.path.realpath(archive_dir)
        restored_files: List[str] = []
        for req_path in files:
            cleaned = str(req_path or "").strip().lstrip("/")
            if not cleaned:
                continue
            src = os.path.realpath(os.path.join(archive_dir, cleaned))
            if not src.startswith(real_arch + os.sep):
                raise ValueError(f"Invalid file path: {req_path}")
            if not os.path.isfile(src) and "/" not in cleaned:
                alt = os.path.realpath(os.path.join(archive_dir, "reel", cleaned))
                if alt.startswith(real_arch + os.sep) and os.path.isfile(alt):
                    src = alt
            if not os.path.isfile(src):
                raise FileNotFoundError(f"Archived file '{req_path}' not found in '{safe_rid}'")
            rel_in_arch = os.path.relpath(src, real_arch).replace("\\", "/")
            if rel_in_arch.startswith("reel/"):
                sub_rel = rel_in_arch[len("reel/"):]
                dst = os.path.join(rdir, sub_rel)
            elif rel_in_arch.startswith("viedit/"):
                sub_rel = rel_in_arch[len("viedit/"):]
                dst = os.path.join(proj_dir, sub_rel)
            else:
                raise ValueError(f"Cannot selectively restore '{rel_in_arch}' (only reel/* and viedit/* files)")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            restored_files.append(rel_in_arch)
        return {
            "status": "restored_files",
            "reel_id": slug,
            "reset_id": safe_rid,
            "restored_items": restored_files,
            "restored_count": len(restored_files),
            "archive_preserved": True,
            "reel": _load_meta(slug),
        }

    # Cancel any active jobs before full restore
    cancelled_jobs = job_queue.queue.cancel_for_reel(slug)

    restored: List[str] = []
    reel_arch = os.path.join(archive_dir, "reel")
    viedit_arch = os.path.join(archive_dir, "viedit")

    if os.path.isdir(reel_arch):
        for entry in sorted(os.listdir(reel_arch)):
            src = os.path.join(reel_arch, entry)
            dst = os.path.join(rdir, entry)
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            elif os.path.isfile(dst):
                os.remove(dst)
            shutil.move(src, dst)
            restored.append(f"reel/{entry}")

    if os.path.isdir(viedit_arch):
        os.makedirs(proj_dir, exist_ok=True)
        for sub in sorted(os.listdir(viedit_arch)):
            src = os.path.join(viedit_arch, sub)
            dst = os.path.join(proj_dir, sub)
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            elif os.path.isfile(dst):
                os.remove(dst)
            shutil.move(src, dst)
            restored.append(f"viedit/{sub}")

    shutil.rmtree(archive_dir, ignore_errors=True)
    return {
        "status": "restored",
        "reel_id": slug,
        "reset_id": safe_rid,
        "cancelled_jobs": cancelled_jobs,
        "restored_items": restored,
        "restored_count": len(restored),
        "reel": _load_meta(slug),
    }


@router.post("/reels/api/{reel_id}/reset")
async def api_reset_reel(reel_id: str, request: Request):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    mode = str(body.get("mode") or "full").strip().lower()
    if mode not in ("full", "work_vo_only"):
        return Response(
            content=json.dumps({"error": f"Invalid reset mode '{mode}'. Allowed: full, work_vo_only"}),
            status_code=400,
            media_type="application/json",
        )

    archive = bool(body.get("archive", True))
    confirm = body.get("confirm") is True

    if mode == "work_vo_only":
        if not confirm:
            manifest = await asyncio.to_thread(_collect_work_reset_vo_only_plan, slug)
            return Response(
                content=json.dumps({
                    "dry_run": True,
                    "confirm_required": True,
                    "mode": "work_vo_only",
                    "archive": False,
                    "error": "Confirmation required: resend with confirm=true to execute work reset.",
                    "manifest": manifest,
                }),
                status_code=400,
                media_type="application/json",
            )
        try:
            return await asyncio.to_thread(_execute_work_reset_vo_only_sync, slug)
        except FileNotFoundError as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
        except Exception as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")

    try:
        keep_list = _normalize_reset_keep(body.get("keep"))
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")

    if not confirm:
        manifest = await asyncio.to_thread(_collect_reset_plan, slug, keep_list)
        return Response(
            content=json.dumps({
                "dry_run": True,
                "confirm_required": True,
                "mode": "full",
                "archive": archive,
                "error": "Confirmation required: resend with confirm=true to execute reset.",
                "manifest": manifest,
            }),
            status_code=400,
            media_type="application/json",
        )

    try:
        return await asyncio.to_thread(_execute_reel_reset_sync, slug, keep_list, archive)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/api/{reel_id}/resets")
async def api_list_reel_resets(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    try:
        return await asyncio.to_thread(_list_resets_sync, slug)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")


@router.get("/reels/api/{reel_id}/resets/{reset_id}/files")
async def api_list_reset_files(reel_id: str, reset_id: str):
    slug = _sanitize_reel_id(reel_id)
    try:
        return await asyncio.to_thread(_list_reset_files_sync, slug, reset_id)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")


@router.get("/reels/api/{reel_id}/resets/{reset_id}/file")
async def api_read_reset_file(reel_id: str, reset_id: str, path: str):
    slug = _sanitize_reel_id(reel_id)
    try:
        return await asyncio.to_thread(_read_reset_file_sync, slug, reset_id, path)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")


@router.post("/reels/api/{reel_id}/restore/{reset_id}")
async def api_restore_reel(reel_id: str, reset_id: str, request: Request):
    slug = _sanitize_reel_id(reel_id)
    files: Optional[List[str]] = None
    try:
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("files"), list):
            files = [str(x) for x in body["files"] if str(x or "").strip()]
    except Exception:
        pass
    try:
        return await asyncio.to_thread(_restore_reel_sync, slug, reset_id, files)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/templates-assets/{file_name}")
async def api_serve_template_asset(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "templates", safe_name)
    if os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(target, media_type=mime_type or "image/png")
    return Response(content='{"error":"Template asset not found"}', status_code=404, media_type="application/json")





@router.api_route("/reels/public-tmp/{fname}", methods=["GET", "HEAD"])
async def api_serve_public_tmp(fname: str):
    """Serve temporary unguessable MP4 files for Instagram Graph API ingestion."""
    clean = os.path.basename(str(fname or "").strip())
    if not re.fullmatch(r"ig_[0-9a-f]{8,32}\.mp4", clean):
        return Response(content='{"error":"Not found"}', status_code=404, media_type="application/json")
    tmp_dir = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "public_tmp"))
    target = os.path.realpath(os.path.join(tmp_dir, clean))
    if not target.startswith(tmp_dir + os.sep) or not os.path.isfile(target):
        return Response(content='{"error":"Not found"}', status_code=404, media_type="application/json")
    return FileResponse(target, media_type="video/mp4")


@router.get("/reels/files/{reel_id}/{file_name:path}")
async def api_serve_reel_file(reel_id: str, file_name: str):
    slug = _sanitize_reel_id(reel_id)
    rel = str(file_name or "").strip().lstrip("/").replace("\\", "/")
    if not rel or ".." in rel.split("/"):
        return Response(content='{"error":"Invalid file path"}', status_code=400, media_type="application/json")

    rdir = os.path.realpath(_reel_dir(slug))
    proj_dir = os.path.realpath(os.path.join(VIEDIT_PROJECTS_DIR, slug))
    candidates: List[Tuple[str, str]] = [
        (rdir, os.path.realpath(os.path.join(rdir, rel))),
    ]
    if rel.startswith(("work/", "output/")):
        candidates.append((proj_dir, os.path.realpath(os.path.join(proj_dir, rel))))
    elif rel.startswith(("overlays/", "brolls/")):
        candidates.append((proj_dir, os.path.realpath(os.path.join(proj_dir, "work", rel))))
    elif "/" not in rel:
        # Backwards compatibility for flat filename requests
        candidates.append((rdir, os.path.realpath(os.path.join(rdir, os.path.basename(rel)))))

    target: Optional[str] = None
    for root_dir, cand in candidates:
        if cand.startswith(root_dir + os.sep) and os.path.isfile(cand):
            if root_dir == rdir and os.path.relpath(cand, rdir).replace("\\", "/").startswith(".trash/"):
                continue
            target = cand
            break

    if target:
        mime_type, _ = mimetypes.guess_type(target)
        dl_name = os.path.basename(target)
        return FileResponse(
            target,
            media_type=mime_type or "application/octet-stream",
            headers={"Content-Disposition": f'inline; filename="{dl_name}"'},
        )
    return Response(content='{"error":"File not found"}', status_code=404, media_type="application/json")


# Individual & unified publishing are served by /reels/api/{reel_id}/publish/all
# and /reels/api/{reel_id}/publish/{platform} below.


@router.get("/reels/api/{reel_id}/files")
async def api_list_reel_files(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")

    reel_files: List[Dict[str, Any]] = []
    for root_p, dirs, files in os.walk(rdir):
        dirs[:] = [d for d in sorted(dirs) if d != ".trash"]
        for fn in sorted(files):
            full = os.path.join(root_p, fn)
            rel = os.path.relpath(full, rdir).replace("\\", "/")
            reel_files.append({
                "path": rel,
                "url": f"/reels/files/{slug}/{rel}",
                "size_bytes": os.path.getsize(full),
            })

    work_files: List[Dict[str, Any]] = []
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    if os.path.isdir(proj_dir):
        for sub in ("work", "output"):
            sub_dir = os.path.join(proj_dir, sub)
            if not os.path.isdir(sub_dir):
                continue
            for root_p, dirs, files in os.walk(sub_dir):
                dirs.sort()
                for fn in sorted(files):
                    full = os.path.join(root_p, fn)
                    rel = os.path.relpath(full, proj_dir).replace("\\", "/")
                    entry: Dict[str, Any] = {
                        "path": f"viedit/{rel}",
                        "relative_path": rel,
                        "url": f"/reels/files/{slug}/{rel}",
                        "size_bytes": os.path.getsize(full),
                    }
                    if rel.startswith("work/brolls/"):
                        entry["broll_asset"] = rel[len("work/"):]
                    work_files.append(entry)

    return {
        "reel_id": slug,
        "reel_files": reel_files,
        "work_files": work_files,
        "counts": {"reel_files": len(reel_files), "work_files": len(work_files)},
    }


@router.get("/reels/api/{reel_id}/edit-plan")
async def api_get_edit_plan(reel_id: str):
    """Fetch work/edit_plan.json for a reel's Viedit project."""
    slug = _sanitize_reel_id(reel_id)
    plan_path = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "edit_plan.json")
    if not os.path.isfile(plan_path):
        return Response(
            content=json.dumps({"error": f"No edit_plan.json found for '{slug}'"}),
            status_code=404,
            media_type="application/json",
        )
    with open(plan_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_preview_times(duration: float, frames: Optional[List[str]] = None,
                           at: Optional[List[Any]] = None) -> List[float]:
    """Pick preview timestamps: explicit `at` wins, else hook/mid/cta landmarks."""
    dur = max(0.0, float(duration or 0.0))
    if at:
        out = []
        for raw in at:
            try:
                val = float(raw)
            except (TypeError, ValueError):
                continue
            out.append(round(min(max(0.0, val), max(0.0, dur - 0.05)), 3))
        return sorted({v for v in out})
    wanted = [str(f).strip().lower() for f in (frames or ["hook", "mid", "cta"]) if str(f).strip()]
    marks = {
        "hook": min(1.0, dur * 0.1),
        "mid": dur / 2.0,
        "cta": max(dur - 1.0, 0.0),
    }
    picked = [marks.get(name, dur / 2.0) for name in wanted]
    return sorted({round(min(v, max(0.0, dur - 0.05)), 3) for v in picked})


def _plan_duration_sec(plan_obj: Optional[Dict[str, Any]]) -> float:
    ends: List[float] = []
    if isinstance(plan_obj, dict):
        for key in ("brolls", "motionOverlays", "captions", "snippets", "scenes"):
            for item in plan_obj.get(key) or []:
                if isinstance(item, dict):
                    try:
                        ends.append(float(item.get("endSec") or item.get("end_sec") or 0))
                    except (TypeError, ValueError):
                        continue
    return max(ends) if ends else 0.0


async def _preview_payload(slug: str, plan_obj: Optional[Dict[str, Any]] = None,
                           at: Optional[List[Any]] = None,
                           frames: Optional[List[str]] = None,
                           scale: float = 0.5) -> Dict[str, Any]:
    """Render preview stills from the saved plan or a candidate plan (no side effects)."""
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    saved_plan = _read_saved_plan(slug)
    candidate = plan_obj if isinstance(plan_obj, dict) else None
    if not candidate and not saved_plan:
        raise ValueError("No plan to preview: pass a plan body or save work/edit_plan.json first.")

    validation = None
    if candidate is not None:
        validation = _validate_plan_payload(slug, candidate)

    duration = _plan_duration_sec(candidate or saved_plan)
    times = _resolve_preview_times(duration, frames=frames, at=at)
    if not times:
        raise ValueError("No valid preview timestamps resolved.")
    scale = max(0.1, min(1.0, float(scale or 0.5)))

    env = dict(os.environ)
    temp_plan = os.path.join(proj_dir, "work", ".preview_plan.json")
    cli_parts = shlex.split(VIEDIT_CLI)
    cmd = [*cli_parts, "still", proj_dir, "--at", ",".join(str(t) for t in times),
           "--out", "work/preview", "--scale", str(scale)]
    try:
        if candidate is not None:
            os.makedirs(os.path.dirname(temp_plan), exist_ok=True)
            with open(temp_plan, "w", encoding="utf-8") as f:
                json.dump(candidate, f, ensure_ascii=False)
            cmd.extend(["--plan", "work/.preview_plan.json"])
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=180,
            cwd=proj_dir, env=env, stdin=subprocess.DEVNULL,
        )
    finally:
        if os.path.isfile(temp_plan):
            try:
                os.remove(temp_plan)
            except OSError:
                pass

    if proc.returncode != 0:
        raise RuntimeError(f"Preview render failed: {(proc.stderr or proc.stdout or '')[-700:]}")
    stdout = proc.stdout or ""
    start, end = stdout.find("{"), stdout.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"Preview render produced no JSON output: {stdout[-400:]}")
    payload = json.loads(stdout[start:end + 1])

    out_frames: List[Dict[str, Any]] = []
    for frame in payload.get("frames") or []:
        path = frame.get("path") or ""
        data_uri = ""
        if path and os.path.isfile(path):
            with open(path, "rb") as fh:
                data_uri = "data:image/png;base64," + base64.b64encode(fh.read()).decode("ascii")
        out_frames.append({
            "atSec": frame.get("atSec"),
            "path": path,
            "width": frame.get("width"),
            "height": frame.get("height"),
            "data_uri": data_uri,
        })
    return {
        "reel_id": slug,
        "ok": validation.get("ok") if validation else None,
        "validation": validation,
        "duration_sec": payload.get("durationSec", duration),
        "plan_source": payload.get("planSource"),
        "times": times,
        "scale": scale,
        "frames": out_frames,
    }


@router.post("/reels/api/{reel_id}/preview")
async def api_preview_reel(reel_id: str, request: Request):
    """Render preview stills (hook/mid/cta or explicit timestamps) without saving or rendering."""
    limited = _rate_limited(request, "preview", 30)
    if limited:
        return limited
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    plan_obj = body.get("plan") if isinstance(body.get("plan"), dict) else None
    raw_at = body.get("at")
    at = raw_at if isinstance(raw_at, list) else None
    raw_frames = body.get("frames")
    frames = raw_frames if isinstance(raw_frames, list) else (str(raw_frames).split(",") if raw_frames else None)
    try:
        scale = float(body.get("scale") or 0.5)
    except (TypeError, ValueError):
        scale = 0.5
    try:
        return await _preview_payload(_sanitize_reel_id(reel_id), plan_obj, at, frames, scale)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/api/{reel_id}/brief")
async def api_reel_brief(reel_id: str, request: Request):
    """One-call design context: script, VO beats, constraints, plan/review state."""
    limited = _rate_limited(request, "brief", 120)
    if limited:
        return limited
    try:
        return _brief_payload(_sanitize_reel_id(reel_id))
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/plan/validate")
async def api_validate_reel_plan(reel_id: str, request: Request):
    """Validate a candidate edit_plan.json without saving or rendering it."""
    limited = _rate_limited(request, "plan-validate", 120)
    if limited:
        return limited
    try:
        body = await request.json()
    except Exception:
        body = None
    plan_obj = body.get("plan") if isinstance(body, dict) and "plan" in body else body
    try:
        return _validate_plan_payload(_sanitize_reel_id(reel_id), plan_obj)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


def _ensure_brolls_symlink(proj_dir: str) -> str:
    work_dir = os.path.join(proj_dir, "work")
    brolls_dir = os.path.join(work_dir, "brolls")
    os.makedirs(brolls_dir, exist_ok=True)
    top_brolls = os.path.join(proj_dir, "brolls")
    if os.path.islink(top_brolls) and not os.path.exists(top_brolls):
        try:
            os.unlink(top_brolls)
        except OSError:
            pass
    if not os.path.lexists(top_brolls):
        try:
            os.symlink("work/brolls", top_brolls)
        except OSError:
            pass
    return brolls_dir


@router.post("/reels/api/{reel_id}/edit-plan")
async def api_upload_edit_plan(reel_id: str, request: Request):
    """Upload or replace work/edit_plan.json for a reel (accepts raw JSON body or multipart file).

    Rejects (409) snippets whose native aspect does not match the reel format:
    9:16 reels accept 1080x1920-native or responsive snippets; 16:9 long videos
    accept 1920x1080-native or responsive snippets.
    """
    slug = _sanitize_reel_id(reel_id)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    work_dir = os.path.join(proj_dir, "work")
    _ensure_brolls_symlink(proj_dir)

    content_type = (request.headers.get("content-type") or "").lower()
    raw_bytes: bytes = b""
    if "multipart/form-data" in content_type:
        form = await request.form()
        up = form.get("file") or form.get("edit_plan")
        if up is None or not hasattr(up, "read"):
            return Response(
                content=json.dumps({"error": "Missing multipart 'file' or 'edit_plan' field"}),
                status_code=400,
                media_type="application/json",
            )
        raw_bytes = await up.read()
    else:
        raw_bytes = await request.body()

    try:
        plan_obj = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(plan_obj, dict):
            raise ValueError("edit_plan.json root must be a JSON object")
    except Exception as exc:
        return Response(
            content=json.dumps({"error": f"Invalid edit_plan.json: {exc}"}),
            status_code=400,
            media_type="application/json",
        )

    try:
        fmt = _load_meta(slug).get("format") or "reel"
    except Exception:
        fmt = "reel"
    aspect_error = _plan_aspect_error(plan_obj, fmt)
    if aspect_error:
        return Response(
            content=json.dumps(aspect_error, ensure_ascii=False),
            status_code=409,
            media_type="application/json",
        )
    unsupported_error = _plan_unsupported_snippets_error(plan_obj)
    if unsupported_error:
        return Response(
            content=json.dumps(unsupported_error, ensure_ascii=False),
            status_code=409,
            media_type="application/json",
        )
    card_error = _plan_card_over_asset_error(plan_obj)
    if card_error:
        return Response(
            content=json.dumps(card_error, ensure_ascii=False),
            status_code=409,
            media_type="application/json",
        )
    overlay_error = _plan_scene_overlay_error(plan_obj)
    if overlay_error:
        return Response(
            content=json.dumps(overlay_error, ensure_ascii=False),
            status_code=409,
            media_type="application/json",
        )

    vo_bgm_file = os.path.join(work_dir, "brolls", "vo_bgm.wav")
    if os.path.isfile(vo_bgm_file) and os.path.getsize(vo_bgm_file) > 0:
        if not isinstance(plan_obj.get("audioTrack"), dict):
            plan_obj["audioTrack"] = {}
        plan_obj["audioTrack"]["asset"] = "brolls/vo_bgm.wav"

    plan_path = os.path.join(work_dir, "edit_plan.json")
    if os.path.isfile(plan_path):
        shutil.copy2(plan_path, os.path.join(work_dir, "edit_plan.prev.json"))
        _archive_plan_version(slug)
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(plan_obj, f, ensure_ascii=False, indent=2)

    return {
        "status": "saved",
        "reel_id": slug,
        "path": plan_path,
        "render_endpoint": f"/reels/api/{slug}/render",
    }


async def _render_reel_impl(slug: str, review_mode: str = "require", force: bool = False,
                            auto_plan: bool = False):
    slug = _sanitize_reel_id(slug)
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    edit_plan = os.path.join(proj_dir, "work", "edit_plan.json")
    if not os.path.isfile(edit_plan) and auto_plan:
        try:
            bg_img_path = await _ensure_flow_bg_for_auto_plan(slug)
            await asyncio.to_thread(_auto_build_plan_sync, slug, None, False, None, bg_img_path)
        except FileExistsError:
            pass
        except FileNotFoundError as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
        except ValueError as exc:
            return Response(
                content=json.dumps({"error": f"Auto-plan failed: {exc}"}),
                status_code=400,
                media_type="application/json",
            )
        except Exception as exc:
            return Response(
                content=json.dumps({"error": f"Auto-plan failed: {exc}"}),
                status_code=500,
                media_type="application/json",
            )
    if not os.path.isfile(edit_plan):
        return Response(
            content=json.dumps({
                "error": f"No Viedit edit_plan.json found at {edit_plan}. Design one: "
                         "GET /reels/api/{reel_id}/brief -> author the plan -> POST /plan/validate "
                         "-> POST /edit-plan. Or pass {\"auto_plan\": true} to use the heuristic scaffold.",
                "hint": "GET /reels/api/{reel_id}/brief returns script, VO beats, windows and constraints.",
            }),
            status_code=400,
            media_type="application/json",
        )
    _ensure_brolls_symlink(proj_dir)

    if not force:
        try:
            with open(edit_plan, "r", encoding="utf-8") as f:
                plan_check_obj = json.load(f)
            card_err = _plan_card_over_asset_error(plan_check_obj)
            if card_err:
                return Response(
                    content=json.dumps(card_err, ensure_ascii=False),
                    status_code=409,
                    media_type="application/json",
                )
            ov_err = _plan_scene_overlay_error(plan_check_obj)
            if ov_err:
                return Response(
                    content=json.dumps(ov_err, ensure_ascii=False),
                    status_code=409,
                    media_type="application/json",
                )
        except Exception:
            pass

    review = None
    if review_mode != "skip":
        try:
            allowed, review = await asyncio.to_thread(reel_review.gate, slug, review_mode, force)
        except Exception as exc:
            if not force:
                return Response(
                    content=json.dumps({"error": f"Pre-render review failed: {exc}"}),
                    status_code=502,
                    media_type="application/json",
                )
            review = {"verdict": "error", "summary": str(exc), "blocking": False}
        if not allowed:
            return Response(
                content=json.dumps({
                    "error": "Reel review requires changes",
                    "reason_codes": review.get("reason_codes") or [],
                    "review": review,
                }, ensure_ascii=False),
                status_code=409,
                media_type="application/json",
            )

    if _find_asset(rdir, "vo", VOICE_EXTS) and os.path.isfile(edit_plan):
        try:
            with open(edit_plan, "r", encoding="utf-8") as epf:
                ep_check = json.load(epf)
            if not (ep_check.get("audioTrack") or ep_check.get("voiceover")):
                return Response(
                    content=json.dumps({
                        "error": "Render blocked: voiceover file exists in reel, but edit_plan.json has neither voiceover nor audioTrack."
                    }),
                    status_code=400,
                    media_type="application/json",
                )
        except Exception:
            pass

    async def _run_render_job(job: dict) -> str:
        jid = job["id"]
        cur = _load_meta(slug)
        cur["render_job"] = {
            "status": "running",
            "job_id": jid,
            "progress": 0,
            "stage": "preparing",
            "started_ts": time.time(),
            "message": f"Starting render at {_now_iso()}",
            **(
                {
                    "review_verdict": review.get("verdict"),
                    "review_generated_at": review.get("generated_at"),
                    "review_override": bool(force and review.get("verdict") not in (None, "ok")),
                    **(
                        {"style_override": review.get("style_override")}
                        if review.get("style_override")
                        else {}
                    ),
                }
                if review
                else {}
            ),
        }
        _save_meta(slug, cur)

        env = {
            k: v for k, v in os.environ.items()
            if k not in ("NODE_CHANNEL_FD", "NODE_CHANNEL_SERIALIZATION_MODE")
        }
        # The renderer streams an 8 MB RGBA frame per frame; without an explicit
        # gc() those readback buffers pile up as RSS until the kernel OOM-kills
        # the process. --expose-gc makes the renderer's periodic gc() real.
        node_opts = env.get("NODE_OPTIONS", "")
        if "--expose-gc" not in node_opts:
            env["NODE_OPTIONS"] = (node_opts + " --expose-gc").strip()
        proc = await asyncio.create_subprocess_exec(
            *shlex.split(VIEDIT_CLI), "render", proj_dir, "--json-progress",
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=1024 * 1024,
        )
        job_queue.queue.attach_process(jid, proc)
        stderr_task = asyncio.create_task(proc.stderr.read())
        captured_stdout: List[str] = []
        last_saved_stage = ""
        last_saved_pct = -10
        last_saved_ts = 0.0

        try:
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                text = raw_line.decode("utf-8", errors="replace").strip()
                if text.startswith("VIEDIT_PROGRESS:"):
                    payload_str = text[len("VIEDIT_PROGRESS:"):].strip()
                    try:
                        detail = json.loads(payload_str)
                        pct = max(0, min(100, int(detail.get("percent", 0))))
                        stage = str(detail.get("stage") or "rendering")
                        label = str(detail.get("label") or f"Rendering {pct}%…")
                        rf = detail.get("renderedFrames")
                        tf = detail.get("totalFrames")
                        eta_ms = detail.get("etaMs")
                        eta_sec = (
                            round(eta_ms / 1000)
                            if isinstance(eta_ms, (int, float)) and eta_ms >= 0
                            else None
                        )
                        job_queue.queue.update_progress(
                            jid,
                            pct,
                            message=label,
                            stage=stage,
                            rendered_frames=rf,
                            total_frames=tf,
                            eta_sec=eta_sec,
                        )
                        now_t = time.time()
                        if (
                            stage != last_saved_stage
                            or pct == 100
                            or (pct - last_saved_pct >= 5 and now_t - last_saved_ts >= 2.0)
                        ):
                            last_saved_stage = stage
                            last_saved_pct = pct
                            last_saved_ts = now_t
                            cur = _load_meta(slug)
                            rj = dict(cur.get("render_job") or {})
                            rj.update({
                                "status": "running",
                                "job_id": jid,
                                "progress": pct,
                                "stage": stage,
                                "message": label,
                                "rendered_frames": rf,
                                "total_frames": tf,
                                "eta_sec": eta_sec,
                            })
                            cur["render_job"] = rj
                            _save_meta(slug, cur)
                    except Exception:
                        pass
                elif text:
                    captured_stdout.append(text)

            await proc.wait()
            stderr = await stderr_task
        except asyncio.CancelledError:
            try:
                proc.terminate()
            except Exception:
                pass
            stderr_task.cancel()
            cur = _load_meta(slug)
            cur["render_job"] = {"status": "idle", "job_id": jid, "message": "Cancelled by user"}
            _save_meta(slug, cur)
            raise
        finally:
            job_queue.queue.detach_process(jid)

        cur = _load_meta(slug)
        out_mp4 = os.path.join(proj_dir, "output", "final.mp4")
        if proc.returncode == 0 and os.path.isfile(out_mp4):
            # Never silently emit a video without an audio stream when VO or audioTrack is expected
            plan_expects_audio = bool(_find_asset(rdir, "vo", VOICE_EXTS))
            if not plan_expects_audio and os.path.isfile(edit_plan):
                try:
                    with open(edit_plan, "r", encoding="utf-8") as epf:
                        ep_obj = json.load(epf)
                    plan_expects_audio = bool(ep_obj.get("audioTrack") or ep_obj.get("voiceover"))
                except Exception:
                    pass
            if plan_expects_audio:
                ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
                aprobe = subprocess.run(
                    [ffprobe_bin, "-v", "quiet", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "default=nw=1:nk=1", out_mp4],
                    capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                )
                if "audio" not in (aprobe.stdout or "").lower():
                    err_msg = "Render produced a silent video (no audio stream in output/final.mp4 despite VO/audioTrack)."
                    cur["render_job"] = {"status": "error", "job_id": jid, "message": err_msg}
                    _save_meta(slug, cur)
                    raise RuntimeError(err_msg)
                ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
                vdet = subprocess.run(
                    [ffmpeg_bin, "-v", "info", "-i", out_mp4, "-af", "volumedetect", "-f", "null", "-"],
                    capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                )
                m_vol = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", vdet.stderr or "")
                if m_vol:
                    try:
                        mean_db = float(m_vol.group(1))
                        if mean_db < -50.0:
                            err_msg = f"Render produced effectively silent audio (mean_volume={mean_db} dB < -50 dB despite VO/audioTrack)."
                            cur["render_job"] = {"status": "error", "job_id": jid, "message": err_msg}
                            _save_meta(slug, cur)
                            raise RuntimeError(err_msg)
                    except ValueError:
                        pass

            shutil.copy2(out_mp4, os.path.join(rdir, "final.mp4"))
            cur["status"] = "rendered"
            msg = f"Rendered at {_now_iso()}"
            cur["render_job"] = {
                "status": "done",
                "job_id": jid,
                "progress": 100,
                "stage": "done",
                "message": msg,
            }
            _save_meta(slug, cur)
            return msg

        stderr_txt = (stderr or b"").decode("utf-8", errors="replace").strip()
        stdout_txt = "\n".join(
            line for line in captured_stdout[-30:] if line and not line.startswith("Rendering:")
        ).strip()
        print(
            f"[render:{slug}] failed exit={proc.returncode} stderr={stderr_txt[-500:]!r} stdout={stdout_txt[-300:]!r}",
            file=sys.stderr,
            flush=True,
        )
        err_detail = stderr_txt[-450:] or stdout_txt[-450:] or "Render failed"
        err_msg = f"exit={proc.returncode}: {err_detail}"
        cur["render_job"] = {"status": "error", "job_id": jid, "message": err_msg}
        _save_meta(slug, cur)
        raise RuntimeError(err_msg)

    def _on_cancel_render(job: dict) -> None:
        cur = _load_meta(slug)
        if cur.get("render_job", {}).get("status") in ("queued", "running"):
            cur["render_job"] = {"status": "idle", "message": "Cancelled from queue"}
            _save_meta(slug, cur)

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type="render",
        reel_id=slug,
        title=meta.get("title") or slug,
        runner=_run_render_job,
        on_cancel=_on_cancel_render,
    )
    qjob = enq["job"]
    if not enq["deduplicated"]:
        meta["render_job"] = {
            "status": qjob["status"],
            "job_id": qjob["id"],
            "progress": 0,
            "stage": "queued" if qjob["position"] else "preparing",
            "message": f"Queued (#{qjob['position']}) at {_now_iso()}" if qjob["position"] else f"Starting render at {_now_iso()}",
            **(
                {
                    "review_verdict": review.get("verdict"),
                    "review_generated_at": review.get("generated_at"),
                    "review_override": bool(force and review.get("verdict") not in (None, "ok")),
                }
                if review
                else {}
            ),
        }
        _save_meta(slug, meta)
    return {
        "status": "started" if qjob["status"] == "running" else "queued",
        "deduplicated": enq["deduplicated"],
        "job": qjob,
        "review": review,
        "reel": _load_meta(slug),
    }


async def _enqueue_auto_plan(
    slug: str,
    scene_count: Optional[int] = None,
    force: bool = False,
    bg_src: Optional[str] = None,
    bg_prompt: Optional[str] = None,
    wait: bool = False,
) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    meta = _load_meta(slug)
    if bg_src is not None:
        meta["background_source"] = _normalize_background_source(bg_src)
    if bg_prompt:
        meta["bg_prompt"] = str(bg_prompt)
    if bg_src is not None or bg_prompt:
        _save_meta(slug, meta)

    async def _run_auto_plan_job(job: dict) -> str:
        bg_img_path = await _ensure_flow_bg_for_auto_plan(
            slug,
            background_source=bg_src,
            bg_prompt=bg_prompt,
        )
        res = await asyncio.to_thread(
            _auto_build_plan_sync, slug, scene_count, force, bg_src, bg_img_path
        )
        summary = res.get("summary") or {}
        msg = f"Auto-planned {summary.get('scene_count', 0)} scene(s)"
        job_queue.queue.update_progress(
            job["id"], 100, message=msg, stage="done", extra={"plan_result": res}
        )
        return msg

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type="auto_plan",
        reel_id=slug,
        title=meta.get("title") or slug,
        runner=_run_auto_plan_job,
    )
    qjob = enq["job"]
    if not wait:
        return {
            "status": "queued",
            "deduplicated": enq["deduplicated"],
            "job_id": qjob["id"],
            "warning": "Heuristic scaffold (keyword-matched scenes/plates). Prefer an agent-authored plan: GET /reels/api/{reel_id}/brief -> validate -> edit-plan.",
            "job": qjob,
            "reel": _load_meta(slug),
        }
    done_job = await job_queue.queue.wait_for(qjob["id"], timeout=600.0)
    if done_job and done_job.get("status") == "error":
        raise RuntimeError(done_job.get("message") or "Auto-plan failed")
    plan_res = ((done_job or {}).get("extra") or {}).get("plan_result") or {}
    return {
        "status": "ok",
        "job_id": (done_job or {}).get("id") or qjob["id"],
        "job": done_job,
        **plan_res,
    }


@router.post("/reels/api/{reel_id}/auto-plan")
async def api_auto_plan(reel_id: str, request: Request):
    """Build a complete edit plan from script + VO + presets using procedural scenes.

    Returns immediately with a job_id by default (poll GET /reels/api/queue for
    job.extra.plan_result), or pass wait=true to block until complete.
    """
    limited = _rate_limited(request, "auto-plan", 60)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    raw_count = body.get("scene_count")
    try:
        scene_count = int(raw_count) if raw_count not in (None, "") else None
    except Exception:
        scene_count = None
    force = bool(body.get("force", False))
    bg_src = body.get("background_source")
    wait = bool(body.get("wait", False))
    try:
        return await _enqueue_auto_plan(
            slug, scene_count=scene_count, force=force,
            bg_src=bg_src, bg_prompt=body.get("bg_prompt"), wait=wait,
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except FileExistsError as exc:
        return Response(
            content=json.dumps({"error": str(exc), "hint": "POST again with {\"force\": true}"}),
            status_code=409,
            media_type="application/json",
        )
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/render")
async def api_render_reel(reel_id: str, request: Request):
    """Run the pre-render review (default) and then start a background Viedit render.

    The review gate rejects snippet aspect mismatches with 409; the
    viedit renderer independently hard-fails them even with review='skip'.
    """
    limited = _rate_limited(request, "render", 60)
    if limited:
        return limited
    review_mode = "require"
    force = False
    auto_plan = False
    dry_run = request.query_params.get("dry_run", "").strip().lower() in ("1", "true", "yes")
    try:
        body = await request.json()
        if isinstance(body, dict):
            requested = str(body.get("review") or "require").strip().lower()
            if requested in ("require", "skip"):
                review_mode = requested
            force = bool(body.get("force", False))
            auto_plan = bool(body.get("auto_plan", False))
            dry_run = dry_run or bool(body.get("dry_run", False))
    except Exception:
        pass
    if dry_run:
        slug = _sanitize_reel_id(reel_id)
        if not os.path.isdir(_reel_dir(slug)):
            return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
        return {
            "reel_id": slug,
            "dry_run": True,
            "prompts": _flow_prompt_payload(_reel_dir(slug), _load_meta(slug), _load_prompt_settings()),
        }
    return await _render_reel_impl(reel_id, review_mode, force, auto_plan=auto_plan)


@router.post("/reels/api/{reel_id}/render-all")
async def api_render_all(reel_id: str, request: Request):
    """Queue Viedit render + Google Flow Cover + Post image generation together."""
    limited = _rate_limited(request, "render-all", 60)
    if limited:
        return limited
    review_mode = "require"
    force = False
    try:
        body = await request.json()
    except Exception:
        body = {}
    if isinstance(body, dict):
        requested = str(body.get("review") or "require").strip().lower()
        if requested in ("require", "skip"):
            review_mode = requested
        force = bool(body.get("force", False))

    render_res = await _render_reel_impl(reel_id, review_mode, force)
    if isinstance(render_res, Response):
        return render_res

    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)
    queued_media: Dict[str, Any] = {}

    prompt_cfg = _load_prompt_settings()
    payload = _flow_prompt_payload(rdir, meta)
    cover_entry = payload.get("cover") or {}
    if cover_entry:
        aspect = _derived_aspect(meta.get("format") or "reel")
        cover_prompt = str(cover_entry["flow_prompt"])

        async def _run_cov(job: dict) -> str:
            res = await flow_media.generate_reel_cover(rdir=rdir, prompt=cover_prompt, aspect_ratio=aspect)
            return f"Cover saved ({res.get('size_bytes', 0)} bytes)"

        queued_media["cover"] = job_queue.queue.enqueue(
            lane="flow", job_type="cover", reel_id=slug,
            title=meta.get("title") or slug, runner=_run_cov,
        )["job"]

    return {
        **render_res,
        "cover_job": queued_media.get("cover"),
    }


@router.post("/reels/api/{reel_id}/review")
async def api_review_reel(reel_id: str, request: Request):
    limited = _rate_limited(request, "review", 120)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    if not os.path.isdir(_reel_dir(slug)):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    strict = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            strict = bool(body.get("strict", False))
    except Exception:
        pass
    try:
        return await asyncio.to_thread(reel_review.run_review, slug, strict)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/api/{reel_id}/review")
async def api_get_review(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    review = reel_review.latest_review(slug)
    if not review:
        return Response(content='{"error":"No review yet"}', status_code=404, media_type="application/json")
    return review


async def _enqueue_cover_generation(
    slug: str, prompt: Optional[str] = None, aspect_ratio: Optional[str] = None,
    apply_hooks: bool = True, hook_line1: Optional[str] = None, hook_line2: Optional[str] = None,
    wait: bool = False, prompt_version: Any = None,
) -> dict:
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)
    _validate_prompt_version(meta, prompt_version)
    final_prompt = str(
        prompt
        or _read_text_safe(os.path.join(rdir, "cover_prompt.txt"))
        or meta.get("cover_prompt")
        or _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
        or meta.get("post_prompt")
        or ""
    ).strip()
    if not final_prompt:
        raise ValueError("cover_prompt.txt is empty. Write a Cover Flow JSON prompt (large Arabic title + smaller Arabic description) first.")
    aspect = _derived_aspect(meta.get("format") or "reel")
    raw_prompt = str(final_prompt).strip()
    import flow_json_prompt as _fj
    check = _fj.validate_strict_flow_json(raw_prompt, require_arabic_text=True, role="cover")
    if not check["ok"]:
        raise FlowPromptValidationError(check)
    if prompt and str(prompt).strip():
        with open(os.path.join(rdir, "cover_prompt.txt"), "w", encoding="utf-8") as tf:
            tf.write(raw_prompt)
        meta["cover_prompt"] = raw_prompt
        _save_meta(slug, meta)

    async def _run_cover_job(job: dict) -> str:
        res = await flow_media.generate_reel_cover(rdir=rdir, prompt=raw_prompt, aspect_ratio=aspect)
        return f"Cover saved ({res.get('size_bytes', 0)} bytes)"

    enq = job_queue.queue.enqueue(
        lane="flow", job_type="cover", reel_id=slug,
        title=meta.get("title") or slug, runner=_run_cover_job,
    )
    qjob = enq["job"]
    if not wait:
        return {
            "status": "queued", "deduplicated": enq["deduplicated"], "job": qjob,
            "reel": _load_meta(slug), "aspect": aspect, "prompt_aligned": False,
        }
    done_job = await job_queue.queue.wait_for(qjob["id"], timeout=180.0)
    if done_job and done_job.get("status") == "error":
        raise RuntimeError(done_job.get("message") or "Cover generation failed")
    return {
        "status": "ok", "job": done_job, "reel": _load_meta(slug),
        "aspect": aspect, "prompt_aligned": False,
    }


async def _enqueue_post_generation(
    slug: str, prompt: Optional[str] = None, aspect_ratio: Optional[str] = None, wait: bool = False,
    prompt_version: Any = None,
) -> dict:
    """Deprecated alias: post and thumb are unified into cover.jpg."""
    return await _enqueue_cover_generation(
        slug=slug, prompt=prompt, aspect_ratio=aspect_ratio, wait=wait, prompt_version=prompt_version,
    )


async def _enqueue_bg_generation(
    slug: str, prompt: Optional[str] = None, aspect_ratio: Optional[str] = None, wait: bool = False,
) -> dict:
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)
    raw_prompt = str(
        prompt
        or meta.get("bg_prompt")
        or _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
        or ""
    ).strip()
    if not raw_prompt:
        title_hint = str(meta.get("title") or slug).strip()
        raw_prompt = (
            f"Vertical 9:16 atmospheric background illustration for {title_hint}, "
            "clean uncluttered composition, no text, no words, no numbers"
        )
    aspect = _derived_aspect(meta.get("format") or "reel")
    final_prompt, prompt_rewritten = _align_prompt_aspect(raw_prompt, aspect)
    if prompt and str(prompt).strip():
        meta["bg_prompt"] = str(prompt).strip()
        _save_meta(slug, meta)

    async def _run_bg_job(job: dict) -> str:
        res = await flow_media.generate_reel_bg(rdir=rdir, prompt=final_prompt, aspect_ratio=aspect)
        note = f" (prompt aligned to {aspect})" if prompt_rewritten else ""
        return f"Reel background saved ({res.get('size_bytes', 0)} bytes){note}"

    enq = job_queue.queue.enqueue(
        lane="flow", job_type="reel_bg", reel_id=slug,
        title=meta.get("title") or slug, runner=_run_bg_job,
    )
    qjob = enq["job"]
    if not wait:
        return {
            "status": "queued", "deduplicated": enq["deduplicated"], "job": qjob,
            "reel": _load_meta(slug), "aspect": aspect, "prompt_aligned": prompt_rewritten,
        }
    done_job = await job_queue.queue.wait_for(qjob["id"], timeout=180.0)
    if done_job and done_job.get("status") == "error":
        raise RuntimeError(done_job.get("message") or "Reel background generation failed")
    return {
        "status": "ok", "job": done_job, "reel": _load_meta(slug),
        "aspect": aspect, "prompt_aligned": prompt_rewritten,
    }


async def _enqueue_scenes_generation(
    slug: str,
    scenes: list[dict],
    media_type: Optional[str] = None,
    wait: bool = False,
) -> dict:
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)
    aspect = _derived_aspect(meta.get("format") or "reel")
    fallback_type = str(media_type or "").strip().lower() or None
    aligned_scenes = []
    for s in scenes:
        sc = dict(s)
        raw_p = sc.get("prompt")
        if isinstance(raw_p, dict):
            sc["prompt"] = raw_p
        else:
            p_str = str(raw_p or "").strip()
            if p_str.startswith("{"):
                try:
                    parsed = json.loads(p_str)
                    sc["prompt"] = parsed if isinstance(parsed, dict) else p_str
                except Exception:
                    p, _ = _align_prompt_aspect(p_str, aspect)
                    sc["prompt"] = p
            else:
                p, _ = _align_prompt_aspect(p_str, aspect)
                sc["prompt"] = p
        resolved_type, resolved_dur = flow_media.resolve_scene_media_type(sc, default_media_type=fallback_type)
        sc["media_type"] = resolved_type
        if resolved_type == "image":
            import flow_json_prompt as _fj
            check = _fj.validate_strict_flow_json(
                sc.get("prompt"), require_arabic_text=False, role=f"scene[{len(aligned_scenes) + 1}]"
            )
            if not check["ok"]:
                raise FlowPromptValidationError(check)
        if resolved_dur is not None:
            sc["duration_sec"] = resolved_dur
        aligned_scenes.append(sc)

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = _ensure_brolls_symlink(proj_dir)

    async def _run_scenes_job(job: dict) -> str:
        res = await flow_media.generate_flow_scenes(
            rdir=rdir, scenes=aligned_scenes, media_type=fallback_type, aspect_ratio=aspect
        )
        scenes_out: List[Dict[str, Any]] = []
        for idx, item in enumerate(res, start=1):
            rel_asset = str(item.get("asset") or "")
            src_file = os.path.join(rdir, rel_asset)
            fname = os.path.basename(rel_asset)
            dst_file = os.path.join(brolls_dir, fname)
            if os.path.isfile(src_file) and os.path.abspath(src_file) != os.path.abspath(dst_file):
                shutil.copy2(src_file, dst_file)
            entry: Dict[str, Any] = {
                "index": idx,
                "scene_id": item.get("scene_id"),
                "prompt": item.get("prompt", ""),
                "media_type": item.get("media_type", "image"),
                "duration_sec": item.get("duration_sec"),
                "model": item.get("model", ""),
                "seed": item.get("seed"),
                "job_id": job["id"],
                "asset": f"brolls/{fname}",
                "path": f"viedit/work/brolls/{fname}",
                "reel_path": rel_asset,
                "placement": item.get("placement", "center"),
                "size_bytes": item.get("size_bytes", 0),
            }
            scenes_out.append(entry)

        _upsert_reel_scenes(slug, scenes_out)
        types_summary = ", ".join(sorted({str(s.get("media_type") or "image") for s in scenes_out}))
        msg = f"Generated {len(scenes_out)} Flow scene(s) ({types_summary})"
        job_queue.queue.update_progress(
            job["id"], 100, message=msg, stage="done", extra={"scenes": scenes_out}
        )
        return msg

    enq = job_queue.queue.enqueue(
        lane="flow", job_type="flow_scenes", reel_id=slug,
        title=meta.get("title") or slug, runner=_run_scenes_job,
    )
    qjob = enq["job"]
    if not wait:
        return {
            "status": "queued", "deduplicated": enq["deduplicated"],
            "job_id": qjob["id"], "job": qjob,
            "reel": _load_meta(slug), "aspect": aspect, "media_type": fallback_type or "auto",
            "resolved_scenes": [
                {"scene_id": s.get("scene_id"), "media_type": s.get("media_type"), "duration_sec": s.get("duration_sec")}
                for s in aligned_scenes
            ],
        }
    done_job = await job_queue.queue.wait_for(qjob["id"], timeout=600.0)
    if done_job and done_job.get("status") == "error":
        raise RuntimeError(done_job.get("message") or "Flow scenes generation failed")
    scenes_res = ((done_job or {}).get("extra") or {}).get("scenes") or []
    return {
        "status": "ok",
        "job_id": (done_job or {}).get("id") or qjob["id"],
        "job": done_job,
        "scenes": scenes_res,
        "reel": _load_meta(slug), "aspect": aspect, "media_type": fallback_type or "auto",
    }


def _inspect_audio_timing_sync(slug: str) -> dict:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    brolls_vo = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "brolls", "vo.wav")
    vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
    audio_path = brolls_vo if os.path.isfile(brolls_vo) else (os.path.join(rdir, vo_name) if vo_name else "")
    if not audio_path or not os.path.isfile(audio_path):
        raise FileNotFoundError(f"No voiceover found for reel '{slug}'.")

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    pr = subprocess.run(
        [ffprobe, "-v", "quiet", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", audio_path],
        capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
    )
    duration = round(float((pr.stdout or "0").strip() or 0), 2)
    sil = subprocess.run(
        [ffmpeg, "-i", audio_path, "-af", "silencedetect=noise=-35dB:d=0.28", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )
    stderr = sil.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", stderr)]

    # Build spoken phrases (non-silent intervals)
    phrases = []
    cursor = 0.0
    for idx, s_start in enumerate(starts):
        if s_start > cursor + 0.15:
            phrases.append({"startSec": round(cursor, 2), "endSec": round(s_start, 2)})
        if idx < len(ends):
            cursor = max(cursor, ends[idx])
        else:
            cursor = duration
            break
    if cursor < duration - 0.15:
        phrases.append({"startSec": round(cursor, 2), "endSec": round(duration, 2)})

    # Build contiguous recommended scene windows (4.0s .. 6.2s) snapped to silence pauses when possible
    pauses = sorted({round((s + e) / 2.0, 2) for s, e in zip(starts, ends) if e > s})
    windows = []
    win_start = 0.0
    beat_idx = 1
    while win_start < duration - 0.8:
        ideal_end = win_start + 5.2
        if duration - win_start <= 6.5:
            win_end = round(duration, 2)
        else:
            cands = [p for p in pauses if win_start + 3.8 <= p <= min(duration - 0.8, win_start + 6.4)]
            win_end = min(cands, key=lambda p: abs(p - ideal_end)) if cands else round(min(duration, ideal_end), 2)
        if win_end <= win_start:
            win_end = round(duration, 2)
        windows.append({
            "beat": beat_idx,
            "startSec": round(win_start, 2),
            "endSec": round(win_end, 2),
            "durationSec": round(win_end - win_start, 2),
        })
        win_start = win_end
        beat_idx += 1

    speech_start = phrases[0]["startSec"] if phrases else 0.0
    speech_end = phrases[-1]["endSec"] if phrases else duration
    return {
        "reel_id": slug,
        "audio_file": os.path.relpath(audio_path, os.path.dirname(os.path.abspath(__file__))),
        "audio_file_note": "Synced audio track under work/brolls/ used by viedit audioTrack resolution (audio only; never treated as a visual b-roll asset).",
        "duration_sec": duration,
        "speech_start_sec": speech_start,
        "speech_end_sec": speech_end,
        "pause_count": len(pauses),
        "speech_phrases": phrases,
        "recommended_scene_windows": windows,
    }


@router.get("/reels/api/{reel_id}/audio-timing")
async def api_reel_audio_timing(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    try:
        return await asyncio.to_thread(_inspect_audio_timing_sync, slug)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


def _transcribe_reel_audio_sync(
    slug: str,
    *,
    language: str = "ar",
    force: bool = False,
    apply_captions: bool = False,
) -> dict:
    import caption_asr

    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
    vo_path = os.path.join(rdir, vo_name) if vo_name else None
    if not vo_path or not os.path.isfile(vo_path):
        raise FileNotFoundError(f"Voiceover (vo.*) not found for reel: {slug}")

    work_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work")
    os.makedirs(work_dir, exist_ok=True)
    asr_path = os.path.join(work_dir, "asr.json")

    script_text = ""
    script_path = os.path.join(rdir, "script.txt")
    if os.path.isfile(script_path):
        try:
            script_text = open(script_path, encoding="utf-8").read().strip()
        except Exception:
            script_text = ""

    aligned = caption_asr.align_script_with_asr(
        vo_path,
        script_text,
        asr_json_path=asr_path,
        language=language or "ar",
        force_transcribe=bool(force),
    )
    asr = aligned["asr"]
    captions = aligned["captions"]

    applied_to_plan = False
    plan_path = os.path.join(work_dir, "edit_plan.json")
    if apply_captions and captions and os.path.isfile(plan_path):
        try:
            plan = json.load(open(plan_path, encoding="utf-8"))
            plan["captions"] = captions
            tmp_plan = f"{plan_path}.tmp"
            with open(tmp_plan, "w", encoding="utf-8") as fh:
                json.dump(plan, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_plan, plan_path)
            applied_to_plan = True
        except Exception as exc:
            logger.warning("Failed to apply ASR captions to %s: %s", plan_path, exc)

    return {
        "ok": True,
        "reel_id": slug,
        "engine": asr.get("engine", "transcribe_cpp"),
        "model": asr.get("model", ""),
        "backend": asr.get("backend", "cuda"),
        "language": asr.get("language") or language or "ar",
        "duration_sec": asr.get("duration_sec", 0.0),
        "text": asr.get("text", ""),
        "segments": asr.get("segments", []),
        "asr_path": asr_path,
        "asr_words_count": aligned["asr_words_count"],
        "script_words_count": aligned["script_words_count"],
        "aligned_captions": captions,
        "applied_to_plan": applied_to_plan,
    }


@router.post("/reels/api/{reel_id}/transcribe")
async def api_reel_transcribe(reel_id: str, request: Request):
    """Transcribe a reel's voiceover locally using CUDA whisper-large-v3-turbo (transcribe_cpp)
    and optionally align/write script captions to edit_plan.json."""
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    language = str(body.get("language") or "ar").strip()
    force = bool(body.get("force", False))
    apply_captions = bool(body.get("apply_captions", False))
    try:
        result = await asyncio.to_thread(
            _transcribe_reel_audio_sync,
            slug,
            language=language,
            force=force,
            apply_captions=apply_captions,
        )
        return JSONResponse(result)
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


async def _render_overlay_impl(
    slug: str,
    scene_id: str,
    duration_sec: float,
    template: Optional[str] = None,
    values: Optional[Dict[str, Any]] = None,
    jsx: Optional[str] = None,
    commands: Optional[list] = None,
    comp: str = "Overlay",
    fps: int = 30,
    engine: Optional[str] = None,
    on_progress: Optional[Any] = None,
) -> dict:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_")
    if not safe_scene:
        raise ValueError("scene_id is required")
    dur = float(duration_sec)
    if dur <= 0:
        raise ValueError("duration_sec must be > 0")
    if not (jsx and str(jsx).strip()) and not (isinstance(commands, list) and commands) and not (template and str(template).strip()):
        raise ValueError("Provide custom 'jsx', 'commands', or a reusable 'template'.")

    meta = _load_meta(slug)
    fmt = meta.get("format") or "reel"
    width, height = (1920, 1080) if fmt == "long" else (1080, 1920)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    overlays_dir = os.path.join(proj_dir, "work", "overlays")
    os.makedirs(overlays_dir, exist_ok=True)
    out_abs = os.path.join(overlays_dir, f"{safe_scene}.mov")

    use_chrome = (
        str(engine or "").strip().lower() in ("chrome", "chrome-lane", "webgl")
        or chrome_overlay_renderer.is_chrome_template(template)
    )
    if use_chrome:
        res = await asyncio.to_thread(
            chrome_overlay_renderer.render_chrome_overlay,
            str(template or ""),
            values,
            out_abs,
            duration_sec=dur,
            width=width,
            height=height,
            fps=int(fps or 30),
            on_progress=on_progress,
        )
    else:
        res = await asyncio.to_thread(
            overlay_renderer.render_overlay,
            template,
            values,
            out_abs,
            duration_sec=dur,
            width=width,
            height=height,
            fps=int(fps or 30),
            jsx=jsx,
            commands=commands,
            comp=comp or "Overlay",
        )

    # Copy into data/reels/{slug}/overlays/{safe_scene}.mov so it is listed in reel_files and served at /reels/files/
    reel_overlays_dir = os.path.join(rdir, "overlays")
    os.makedirs(reel_overlays_dir, exist_ok=True)
    reel_ov_abs = os.path.join(reel_overlays_dir, f"{safe_scene}.mov")
    if os.path.abspath(out_abs) != os.path.abspath(reel_ov_abs):
        shutil.copy2(out_abs, reel_ov_abs)

    # Register overlay in metadata.json scenes[]
    ov_record = {
        "template": res["template"],
        "mode": res["mode"],
        "renderer": res.get("renderer", "chrome-lane" if use_chrome else "effectcraft"),
        "asset": f"overlays/{safe_scene}.mov",
        "duration_sec": res["duration_sec"],
        "pix_fmt": res["pix_fmt"],
        "alpha_verified": res["alpha_verified"],
        "alpha_stats": res["alpha_stats"],
    }
    if isinstance(values, dict) and values:
        ov_record["values"] = values
    cur_meta = _load_meta(slug)
    scenes_list = list(cur_meta.get("scenes") or []) if isinstance(cur_meta.get("scenes"), list) else []
    found_idx = next(
        (i for i, sc in enumerate(scenes_list) if isinstance(sc, dict) and str(sc.get("scene_id") or sc.get("id") or "") == safe_scene),
        None,
    )
    if found_idx is not None:
        scenes_list[found_idx]["overlay"] = ov_record
    else:
        scenes_list.append({
            "scene_id": safe_scene,
            "overlay": ov_record,
        })
    cur_meta["scenes"] = scenes_list
    _save_meta(slug, cur_meta)

    return {
        "status": "ok",
        "reel_id": slug,
        "scene_id": safe_scene,
        "asset": f"overlays/{safe_scene}.mov",
        "url": f"/reels/files/{slug}/overlays/{safe_scene}.mov",
        "work_url": f"/reels/files/{slug}/work/overlays/{safe_scene}.mov",
        "renderer": res.get("renderer", "chrome-lane" if use_chrome else "effectcraft"),
        "mode": res["mode"],
        "template": res["template"],
        "comp": res["comp"],
        "duration_sec": res["duration_sec"],
        "pix_fmt": res["pix_fmt"],
        "alpha_verified": res["alpha_verified"],
        "alpha_stats": res["alpha_stats"],
        "size_bytes": res["size_bytes"],
    }


async def _enqueue_overlay_render(
    slug: str,
    scene_id: str,
    duration_sec: float,
    *,
    template: Optional[str] = None,
    values: Optional[Dict[str, Any]] = None,
    jsx: Optional[str] = None,
    commands: Optional[list] = None,
    comp: str = "Overlay",
    fps: int = 30,
    engine: Optional[str] = None,
    wait: Optional[bool] = None,
) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_")
    if not safe_scene:
        raise ValueError("scene_id is required")
    dur = float(duration_sec)
    if dur <= 0:
        raise ValueError("duration_sec must be > 0")
    if not (jsx and str(jsx).strip()) and not (isinstance(commands, list) and commands) and not (template and str(template).strip()):
        raise ValueError("Provide custom 'jsx', 'commands', or a reusable 'template'.")

    use_chrome = (
        str(engine or "").strip().lower() in ("chrome", "chrome-lane", "webgl")
        or chrome_overlay_renderer.is_chrome_template(template)
    )
    # Chrome WebGL renders default to async queued jobs (wait=False) so MCP requests never time out.
    should_wait = (not use_chrome) if wait is None else bool(wait)
    if should_wait and not use_chrome:
        return await _render_overlay_impl(
            slug=slug,
            scene_id=safe_scene,
            duration_sec=dur,
            template=template,
            values=values,
            jsx=jsx,
            commands=commands,
            comp=comp,
            fps=fps,
            engine=engine,
        )

    result_holder: Dict[str, Any] = {}

    async def _runner(job: Dict[str, Any]) -> Optional[str]:
        job_id = job["id"]
        job_queue.queue.update_progress(job_id, 5, f"Starting overlay {template or safe_scene}…", stage="starting")
        res = await _render_overlay_impl(
            slug=slug,
            scene_id=safe_scene,
            duration_sec=dur,
            template=template,
            values=values,
            jsx=jsx,
            commands=commands,
            comp=comp,
            fps=fps,
            engine=engine,
            on_progress=lambda pct, st, msg: job_queue.queue.update_progress(job_id, pct, msg, stage=st),
        )
        result_holder["result"] = res
        return f"Overlay ready: {res['asset']} ({res['pix_fmt']}, alpha_verified={res['alpha_verified']})"

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type=f"overlay:{safe_scene}",
        reel_id=slug,
        title=f"{slug} overlay ({template or safe_scene})",
        runner=_runner,
    )
    qjob = enq["job"]
    if should_wait:
        final_job = await job_queue.queue.wait_for(qjob["id"], timeout=300.0)
        if not final_job or final_job.get("status") != "done":
            raise RuntimeError((final_job or {}).get("message") or f"Overlay render failed ({(final_job or {}).get('status')})")
        return {"job_id": qjob["id"], "job": final_job, **result_holder.get("result", {})}

    return {
        "status": "queued",
        "deduplicated": bool(enq.get("deduplicated")),
        "job_id": qjob["id"],
        "job": qjob,
        "reel_id": slug,
        "scene_id": safe_scene,
        "template": template or "",
        "renderer": "chrome-lane" if use_chrome else "effectcraft",
        "asset": f"overlays/{safe_scene}.mov",
        "poll": "Call get_queue (or GET /reels/api/queue) until job.status == 'done', then reference asset in brolls[] with mode='overlay'.",
    }


def _resolve_reel_media_file(slug: str, asset_or_scene: str) -> str:
    """Resolve an absolute path to a scene image/video in data/reels/<slug> or viedit work/brolls."""
    raw = str(asset_or_scene or "").strip()
    if not raw:
        raise ValueError("asset or scene_id is required")
    if os.path.isabs(raw) and os.path.isfile(raw):
        return raw
    rdir = _reel_dir(slug)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    candidates = [
        os.path.join(rdir, raw),
        os.path.join(rdir, "scenes", raw),
        os.path.join(proj_dir, "brolls", raw),
        os.path.join(proj_dir, "work", "brolls", raw),
    ]
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov"):
        candidates.extend([
            os.path.join(rdir, f"{raw}{ext}"),
            os.path.join(rdir, "scenes", f"{raw}{ext}"),
            os.path.join(proj_dir, "brolls", f"{raw}{ext}"),
            os.path.join(proj_dir, "work", "brolls", f"{raw}{ext}"),
        ])
    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise FileNotFoundError(f"Media asset '{raw}' not found for reel '{slug}'")


async def _enqueue_gpu_parallax(
    slug: str,
    scene_id: str,
    *,
    asset: str = "",
    depth_model: str = "small",
    use_cutout_lama: bool = True,
    duration_sec: float = 4.0,
    fps: int = 30,
    motion: str = "dolly-pan",
    strength: float = 1.0,
    wait: bool = False,
) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_") or "scene"
    src_path = _resolve_reel_media_file(slug, asset or safe_scene)
    meta = _load_meta(slug)
    fmt = meta.get("format") or "reel"
    width, height = (1920, 1080) if fmt == "long" else (1080, 1920)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    work_dir = os.path.join(proj_dir, "work", "gpu")
    out_mp4 = os.path.join(proj_dir, "work", "brolls", f"{safe_scene}_parallax.mp4")

    result_box: Dict[str, Any] = {}

    async def _runner(job: Dict[str, Any]) -> str:
        jid = job["id"]
        res = await gpu_preprocess.run_parallax_pipeline(
            src_path,
            work_dir,
            out_mp4,
            stem=safe_scene,
            depth_model=depth_model,
            use_cutout_lama=use_cutout_lama,
            duration_sec=duration_sec,
            fps=fps,
            width=width,
            height=height,
            motion=motion,
            strength=strength,
            job_id=jid,
            on_progress=lambda p, st, msg: job_queue.queue.update_progress(jid, p, msg, stage=st),
        )
        result_box["result"] = res
        return f"Parallax clip ready: {os.path.basename(out_mp4)}"

    enq = job_queue.queue.enqueue(
        lane="gpu",
        job_type=f"gpu_parallax:{safe_scene}",
        reel_id=slug,
        title=f"{slug} parallax ({safe_scene})",
        runner=_runner,
    )
    if wait:
        final_job = await job_queue.queue.wait_for(enq["job"]["id"], timeout=360.0)
        return {"ok": final_job.get("status") == "done", "job": final_job, "result": result_box.get("result")}
    return {"ok": True, "queued": True, **enq, "output_mp4": out_mp4}


async def _enqueue_gpu_cutout(
    slug: str,
    scene_id: str,
    *,
    asset: str = "",
    inpaint_bg: bool = True,
    dilate_px: int = 14,
    wait: bool = False,
) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_") or "scene"
    src_path = _resolve_reel_media_file(slug, asset or safe_scene)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    out_dir = os.path.join(proj_dir, "work", "gpu")

    result_box: Dict[str, Any] = {}

    async def _runner(job: Dict[str, Any]) -> str:
        jid = job["id"]
        res = await gpu_preprocess.run_cutout_pipeline(
            src_path,
            out_dir,
            stem=safe_scene,
            inpaint_bg=inpaint_bg,
            dilate_px=dilate_px,
            job_id=jid,
            on_progress=lambda p, st, msg: job_queue.queue.update_progress(jid, p, msg, stage=st),
        )
        result_box["result"] = res
        return f"Cutout ready: {safe_scene}_fg.png"

    enq = job_queue.queue.enqueue(
        lane="gpu",
        job_type=f"gpu_cutout:{safe_scene}",
        reel_id=slug,
        title=f"{slug} cutout ({safe_scene})",
        runner=_runner,
    )
    if wait:
        final_job = await job_queue.queue.wait_for(enq["job"]["id"], timeout=300.0)
        return {"ok": final_job.get("status") == "done", "job": final_job, "result": result_box.get("result")}
    return {"ok": True, "queued": True, **enq}


async def _enqueue_gpu_interpolate(
    slug: str,
    scene_id: str,
    *,
    asset: str = "",
    target_fps: int = 60,
    wait: bool = False,
) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_") or "scene"
    src_path = _resolve_reel_media_file(slug, asset or safe_scene)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    out_mp4 = os.path.join(proj_dir, "work", "brolls", f"{safe_scene}_{int(target_fps)}fps.mp4")

    result_box: Dict[str, Any] = {}

    async def _runner(job: Dict[str, Any]) -> str:
        jid = job["id"]
        res = await gpu_preprocess.run_interpolate_pipeline(
            src_path,
            out_mp4,
            target_fps=target_fps,
            job_id=jid,
            on_progress=lambda p, st, msg: job_queue.queue.update_progress(jid, p, msg, stage=st),
        )
        result_box["result"] = res
        return f"Interpolated clip ready: {os.path.basename(out_mp4)}"

    enq = job_queue.queue.enqueue(
        lane="gpu",
        job_type=f"gpu_interp:{safe_scene}",
        reel_id=slug,
        title=f"{slug} interpolate ({safe_scene} -> {target_fps}fps)",
        runner=_runner,
    )
    if wait:
        final_job = await job_queue.queue.wait_for(enq["job"]["id"], timeout=360.0)
        return {"ok": final_job.get("status") == "done", "job": final_job, "result": result_box.get("result")}
    return {"ok": True, "queued": True, **enq, "output_mp4": out_mp4}


@router.post("/reels/api/{reel_id}/preprocess/parallax")
async def api_preprocess_parallax(reel_id: str, request: Request):
    """Run Depth Anything V2 + BiRefNet/LaMa -> 2.5D parallax clip on the serialized GPU lane."""
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        return await _enqueue_gpu_parallax(
            slug=slug,
            scene_id=str(body.get("scene_id") or "scene_01"),
            asset=str(body.get("asset") or ""),
            depth_model=str(body.get("depth_model") or "small"),
            use_cutout_lama=bool(body.get("use_cutout_lama", True)),
            duration_sec=float(body.get("duration_sec") or 4.0),
            fps=int(body.get("fps") or 30),
            motion=str(body.get("motion") or "dolly-pan"),
            strength=float(body.get("strength") or 1.0),
            wait=bool(body.get("wait", False)),
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/preprocess/cutout")
async def api_preprocess_cutout(reel_id: str, request: Request):
    """Run BiRefNet subject cutout + optional LaMa background inpainting on the GPU lane."""
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        return await _enqueue_gpu_cutout(
            slug=slug,
            scene_id=str(body.get("scene_id") or "scene_01"),
            asset=str(body.get("asset") or ""),
            inpaint_bg=bool(body.get("inpaint_bg", True)),
            dilate_px=int(body.get("dilate_px") or 14),
            wait=bool(body.get("wait", False)),
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/preprocess/interpolate")
async def api_preprocess_interpolate(reel_id: str, request: Request):
    """Smooth a 3-4s flow-videos clip to 30 or 60 fps via RIFE/MCI on the GPU lane."""
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        return await _enqueue_gpu_interpolate(
            slug=slug,
            scene_id=str(body.get("scene_id") or "scene_01"),
            asset=str(body.get("asset") or ""),
            target_fps=int(body.get("target_fps") or 60),
            wait=bool(body.get("wait", False)),
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/overlays/render")
async def api_render_overlay(reel_id: str, request: Request):
    """Render a transparent EffectCraft motion overlay (ProRes 4444 with verified alpha).

    Supports custom agent-authored EffectCraft JSX (`jsx`), CLI `commands[]`, or a reusable `template`.
    """
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        raw_dur = body.get("duration_sec")
        if raw_dur is None and body.get("end_sec") is not None and body.get("start_sec") is not None:
            raw_dur = float(body["end_sec"]) - float(body["start_sec"])
        return await _enqueue_overlay_render(
            slug=slug,
            scene_id=str(body.get("scene_id") or ""),
            duration_sec=float(raw_dur or 0),
            template=body.get("template"),
            values=body.get("values") if isinstance(body.get("values"), dict) else None,
            jsx=body.get("jsx"),
            commands=body.get("commands") if isinstance(body.get("commands"), list) else None,
            comp=str(body.get("comp") or "Overlay"),
            fps=int(body.get("fps") or 30),
            engine=body.get("engine"),
            wait=body.get("wait") if "wait" in body else None,
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/generate-cover")
async def api_generate_cover(reel_id: str, request: Request):
    limited = _rate_limited(request, "flow-cover", 60)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    try:
        return await _enqueue_cover_generation(
            slug=slug,
            prompt=body.get("prompt"),
            aspect_ratio=body.get("aspect_ratio"),
            apply_hooks=bool(body.get("apply_hooks", True)),
            hook_line1=body.get("hook_line1"),
            hook_line2=body.get("hook_line2"),
            wait=bool(body.get("wait", False)),
            prompt_version=body.get("prompt_version"),
        )
    except PromptVersionConflictError as exc:
        return Response(content=json.dumps(exc.payload), status_code=409, media_type="application/json")
    except FlowPromptValidationError as exc:
        return Response(content=json.dumps(exc.payload, ensure_ascii=False), status_code=422, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        msg = str(exc)
        code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
        return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")


@router.post("/reels/api/{reel_id}/generate-post")
async def api_generate_post(reel_id: str, request: Request):
    limited = _rate_limited(request, "flow-post", 60)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    try:
        return await _enqueue_post_generation(
            slug=slug,
            prompt=body.get("prompt"),
            aspect_ratio=body.get("aspect_ratio"),
            wait=bool(body.get("wait", False)),
            prompt_version=body.get("prompt_version"),
        )
    except PromptVersionConflictError as exc:
        return Response(content=json.dumps(exc.payload), status_code=409, media_type="application/json")
    except FlowPromptValidationError as exc:
        return Response(content=json.dumps(exc.payload, ensure_ascii=False), status_code=422, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        msg = str(exc)
        code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
        return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")


@router.post("/reels/api/{reel_id}/generate-scenes")
async def api_generate_scenes(reel_id: str, request: Request):
    limited = _rate_limited(request, "flow-scenes", 60)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    scenes = body.get("scenes") or []
    raw_media_type = body.get("media_type")
    media_type = str(raw_media_type).strip().lower() if raw_media_type else None
    try:
        return await _enqueue_scenes_generation(
            slug=slug, scenes=scenes, media_type=media_type, wait=bool(body.get("wait", False))
        )
    except FlowPromptValidationError as exc:
        return Response(content=json.dumps(exc.payload, ensure_ascii=False), status_code=422, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        msg = str(exc)
        code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
        return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")


@router.post("/reels/api/{reel_id}/regenerate-scene")
async def api_regenerate_scene(reel_id: str, request: Request):
    """Regenerate a single scene from its stored per-scene record alone."""
    limited = _rate_limited(request, "flow-scenes", 60)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    scene_id = str(body.get("scene_id") or "").strip()
    if not scene_id:
        return Response(content='{"error":"scene_id is required"}', status_code=400, media_type="application/json")

    meta = _load_meta(slug)
    stored_scenes = meta.get("scenes") if isinstance(meta.get("scenes"), list) else []
    target = next((s for s in stored_scenes if isinstance(s, dict) and str(s.get("scene_id") or "") == scene_id), None)
    if not target:
        return Response(
            content=json.dumps({"error": f"Scene '{scene_id}' not found on reel '{slug}'."}),
            status_code=404,
            media_type="application/json",
        )
    scene_payload = dict(target)
    for opt_key in ("prompt", "media_type", "duration_sec", "placement", "seed", "model"):
        if opt_key in body and body[opt_key] is not None:
            scene_payload[opt_key] = body[opt_key]
    try:
        return await _enqueue_scenes_generation(
            slug=slug,
            scenes=[scene_payload],
            media_type=scene_payload.get("media_type"),
            wait=bool(body.get("wait", False)),
        )
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        msg = str(exc)
        code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
        return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")


@router.post("/reels/api/{reel_id}/generate-bg")
async def api_generate_bg(reel_id: str, request: Request):
    limited = _rate_limited(request, "flow-bg", 60)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    try:
        return await _enqueue_bg_generation(
            slug=slug,
            prompt=body.get("prompt"),
            aspect_ratio=body.get("aspect_ratio"),
            wait=bool(body.get("wait", False)),
        )
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        msg = str(exc)
        code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
        return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")


async def _publish_reel_impl(
    reel_id: str,
    platforms_arg: Optional[List[str]],
    force: bool = False,
    privacy: str = "public",
    async_mode: bool = False,
):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    if not os.path.isfile(os.path.join(rdir, "final.mp4")):
        return Response(
            content=json.dumps({"error": "No final.mp4 found. Render the video first."}),
            status_code=400,
            media_type="application/json",
        )
    if not force:
        if not (
            _find_asset(rdir, "cover", IMAGE_EXTS)
            or _find_asset(rdir, "thumb", IMAGE_EXTS)
            or _find_asset(rdir, "post", IMAGE_EXTS)
        ):
            return Response(
                content=json.dumps({"error": "No cover image (cover.jpg) found. Generate or upload a unified cover before publishing (or pass force=true)."}),
                status_code=400,
                media_type="application/json",
            )
    meta = _load_meta(slug)
    try:
        target_platforms = publish_all.normalize_platforms(platforms_arg, meta.get("format", "reel"))
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")

    async def _run_publish_job(job: dict) -> str:
        jid = job["id"]
        job_queue.queue.update_progress(
            jid,
            0,
            message=f"Publishing to {', '.join(target_platforms)}…",
            stage=target_platforms[0],
            extra={"platforms": target_platforms, "current_platform": target_platforms[0], "results": {}},
        )

        def _on_pub_progress(info: Dict[str, Any]) -> None:
            job_queue.queue.update_progress(
                jid,
                int(info.get("percent", 0)),
                message=str(info.get("message") or ""),
                stage=str(info.get("current_platform") or ""),
                extra={
                    "platforms": info.get("platforms") or target_platforms,
                    "current_platform": str(info.get("current_platform") or ""),
                    "results": info.get("results") or {},
                },
            )

        results = await asyncio.to_thread(
            publish_all.publish_unified,
            slug,
            target_platforms,
            privacy,
            force,
            _on_pub_progress,
        )
        ok_count = sum(1 for v in results.values() if isinstance(v, dict) and v.get("url") and not v.get("skipped"))
        skip_count = sum(1 for v in results.values() if isinstance(v, dict) and v.get("skipped"))
        err_count = sum(1 for v in results.values() if isinstance(v, dict) and v.get("error"))
        parts = []
        if ok_count:
            parts.append(f"{ok_count} published")
        if skip_count:
            parts.append(f"{skip_count} skipped")
        if err_count:
            parts.append(f"{err_count} failed")
        summary_msg = ", ".join(parts) or "Publish complete"
        all_failed = bool(err_count and ok_count == 0 and skip_count == 0)

        disk_cleanup: Optional[Dict[str, Any]] = None
        if not all_failed and ok_count > 0:
            try:
                disk_cleanup = await asyncio.to_thread(_cleanup_published_reel_disk_sync, slug)
            except Exception as exc:
                disk_cleanup = {"error": str(exc)}

        cur = _load_meta(slug)
        cur["publish_job"] = {
            "status": "error" if all_failed else "done",
            "job_id": jid,
            "progress": 100,
            "platforms": target_platforms,
            "results": results,
            "message": summary_msg,
            **({"disk_cleanup": disk_cleanup} if disk_cleanup is not None else {}),
        }
        _save_meta(slug, cur)
        if all_failed:
            first_err = next(
                (str(v.get("error")) for v in results.values() if isinstance(v, dict) and v.get("error")),
                summary_msg,
            )
            raise RuntimeError(first_err)
        return summary_msg

    def _on_cancel_publish(job: dict) -> None:
        cur = _load_meta(slug)
        if cur.get("publish_job", {}).get("status") in ("queued", "running"):
            cur["publish_job"] = {"status": "idle", "message": "Publish cancelled"}
            _save_meta(slug, cur)

    enq = job_queue.queue.enqueue(
        lane="publish",
        job_type=f"publish:{','.join(target_platforms)}",
        reel_id=slug,
        title=meta.get("title") or slug,
        runner=_run_publish_job,
        on_cancel=_on_cancel_publish,
    )
    qjob = enq["job"]
    if not enq["deduplicated"]:
        meta["publish_job"] = {
            "status": qjob["status"],
            "job_id": qjob["id"],
            "progress": 0,
            "platforms": target_platforms,
            "message": (
                f"Queued (#{qjob['position']}) for {', '.join(target_platforms)}"
                if qjob["position"]
                else f"Publishing to {', '.join(target_platforms)}…"
            ),
        }
        _save_meta(slug, meta)

    if async_mode:
        return {
            "status": "started" if qjob["status"] == "running" else "queued",
            "deduplicated": enq["deduplicated"],
            "job": qjob,
            "platforms": target_platforms,
            "reel": _load_meta(slug),
        }

    done_job = await job_queue.queue.wait_for(qjob["id"], timeout=600.0)
    updated_meta = _load_meta(slug)
    results = (updated_meta.get("publish_job") or {}).get("results") or {}
    if not results and isinstance(done_job, dict):
        results = (done_job.get("extra") or {}).get("results") or {}

    has_errors = any(isinstance(v, dict) and v.get("error") for v in results.values())
    any_ok = any(isinstance(v, dict) and (v.get("url") or v.get("skipped")) for v in results.values())
    resp_payload = {
        "status": "ok" if not has_errors else ("partial" if any_ok else "error"),
        "platforms": target_platforms,
        "results": results,
        "youtube_url": updated_meta.get("youtube_url", ""),
        "facebook_url": updated_meta.get("facebook_url", ""),
        "instagram_url": updated_meta.get("instagram_url", ""),
        "tiktok_url": updated_meta.get("tiktok_url", ""),
        "reel": updated_meta,
    }
    if has_errors and not any_ok:
        err_text = (
            next((str(v.get("error")) for v in results.values() if isinstance(v, dict) and v.get("error")), "")
            or (done_job.get("message") if isinstance(done_job, dict) else "")
            or "Publish failed"
        )
        return Response(
            content=json.dumps({**resp_payload, "error": err_text}, ensure_ascii=False),
            status_code=502,
            media_type="application/json",
        )
    return resp_payload


@router.post("/reels/api/{reel_id}/publish/all")
async def api_publish_all(reel_id: str, request: Request):
    """Unified multi-platform publish (YouTube + Facebook + Instagram + TikTok) via publish_all.py."""
    limited = _rate_limited(request, "publish", 60)
    if limited:
        return limited
    platforms = None
    force = False
    privacy = "public"
    async_mode = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            if isinstance(body.get("platforms"), list) and body["platforms"]:
                platforms = [str(x).strip().lower() for x in body["platforms"] if str(x).strip()]
            elif isinstance(body.get("platforms"), str) and body["platforms"].strip():
                platforms = [x.strip().lower() for x in body["platforms"].split(",") if x.strip()]
            force = bool(body.get("force", False))
            privacy = str(body.get("privacy") or "public").strip() or "public"
            async_mode = bool(body.get("async", False))
    except Exception:
        pass
    return await _publish_reel_impl(reel_id, platforms, force=force, privacy=privacy, async_mode=async_mode)


@router.post("/reels/api/{reel_id}/publish/{platform}")
async def api_publish_platform(reel_id: str, platform: str, request: Request):
    """Publish a reel to a single platform: youtube, facebook, instagram, or tiktok."""
    limited = _rate_limited(request, "publish", 60)
    if limited:
        return limited
    plat = str(platform or "").strip().lower()
    if plat not in ("youtube", "facebook", "instagram", "tiktok", "yt", "fb", "ig", "tt"):
        return Response(
            content=json.dumps({"error": "Unsupported platform. Use all, youtube, facebook, instagram, or tiktok."}),
            status_code=400,
            media_type="application/json",
        )
    force = False
    privacy = "public"
    async_mode = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            force = bool(body.get("force", False))
            privacy = str(body.get("privacy") or "public").strip() or "public"
            async_mode = bool(body.get("async", False))
    except Exception:
        pass
    return await _publish_reel_impl(reel_id, [plat], force=force, privacy=privacy, async_mode=async_mode)


# ---------- Remote Streamable HTTP MCP Endpoint (Auth via REELS_API_KEY) ----------

MCP_TOOLS_SPEC = [
    {
        "name": "get_flow_json_prompt_guide",
        "description": "Canonical guide for writing Flow JSON plate prompts (schema A 'typography_and_layout' and schema B 'coordinate_system'+'elements[]'). Returns the guide text, the coordinate system, the reserved bands in fractions, and ready templates. Read this before hand-authoring a plate prompt with baked Arabic typography or explicit placement.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "build_flow_json_prompt",
        "description": "Build a valid Flow JSON plate prompt from a subject/title/CTA. schema='B' (default) emits coordinate-controlled elements; schema='A' emits the sectioned shape. Placement is chosen to satisfy the band contract automatically.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "schema": {"type": "string", "enum": ["A", "B"]},
                "title": {"type": "string"},
                "cta": {"type": "string"},
                "subject": {"type": "string"},
                "ground": {"type": "string"},
                "sky": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "validate_flow_json_prompt",
        "description": "Validate a Flow JSON prompt against the placement contract before spending a generation. Returns valid/errors plus reason codes FLOW_JSON_INVALID_BOX, FLOW_JSON_TEXT_OUT_OF_BAND, FLOW_JSON_TYPOGRAPHY_EMPTY, FLOW_JSON_MISSING_COORDINATE_SYSTEM.",
        "inputSchema": {
            "type": "object",
            "properties": {"prompt": {"type": ["object", "string"]}},
            "required": ["prompt"],
        },
    },
    {
        "name": "get_capabilities",
        "description": (
            "Get full server capabilities: strict visual profiles (flow-images, flow-videos, snippet-only), "
            "Pop Caption presets (lalezar + optional word-pill), 12 native Skia b-roll transitions (ink-wash, paper-tear, "
            "whip-pan, zoom-through, light-leak-flash, iris-focus), 9 Ken Burns modes, cameraMotion & cameraImpacts, "
            "blendModes, layer choreography (enterAnim/exitAnim), 2.5D behind-subject fgCutoutAsset layering, "
            "12 atmospheric/audio-reactive visualEffects, 15 colorPresets + postGrade, 12 Chrome WebGL/PixiJS/Three.js/OGL/Lottie "
            "overlays with exact parameter schemas, GPU preprocessing lane (Depth Anything V2, BiRefNet, LaMa, 2.5D parallax, RIFE), "
            "5 curated finishing_presets, RTL progressBar/brandBadge/autoSfx, and the 65 Skia Snippet Catalog."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "browse_snippet_catalog",
        "description": "Browse all 65 Skia-rendered snippet libraries (core, rve, skia, dataviz, stories), categories, PNG previews, culori parchment palettes, Iconify icons, and skia-canvas-draw drawing guidance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "library": {"type": "string", "description": "Optional library filter: core, rve, skia, dataviz, stories"}
            },
        },
    },
    {
        "name": "search_snippets",
        "description": "Search across the 65 Skia-rendered modular visual snippets (including skia-live-magnifier, skia-before-after-wipe, skia-chapter-ribbon, skia-manuscript-quote, Arabic calligraphy, Egypt/Nile geo maps, path trace/morph, D3 topo/Voronoi/Sankey/force, Matter.js physics, Editorial/Documentary overlays, Multi-Visual PiP/Split-Frame, Diegetic UI & hooks, and skia-canvas-draw) by concept, narrative_role, category, library, or id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional Arabic or English concept query (e.g. 'timeline history', 'map pin', 'before after', 'fact check')"},
                "narrative_role": {"type": "string", "enum": ["hook", "time-jump", "location", "proof", "compare", "reveal", "data", "atmosphere", "cta"], "description": "Filter by storytelling beat role"},
                "category": {"type": "string", "description": "Optional category slug filter (e.g. editorial, compositing, ui, charts, diagrams)"},
                "library": {"type": "string", "description": "Optional library filter"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "aspect": {"type": "string", "description": "Target aspect. Defaults to 9:16 (reels); pass 16:9/long only for long videos."},
                "limit": {"type": "integer", "description": "Max results (default 20, max 100)"},
            },
        },
    },
    {
        "name": "get_snippet_recipe",
        "description": "Get modifiable_props, real example props, agent guidance, native aspect, and transparent placement-ready edit_plan.json snippets for one or more snippet_ids. Defaults to aspect='9:16' for reels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snippet_ids": {"type": "array", "items": {"type": "string"}, "description": "List of snippet IDs from search_snippets"},
                "theme": {"type": "string", "enum": ["flow-images", "flow-videos", "snippet-only"], "description": "Visual profile (default flow-images)"},
                "aspect": {"type": "string", "description": "Target aspect. Defaults to 9:16 (reels); pass 16:9/long only for long videos."},
            },
            "required": ["snippet_ids"],
        },
    },
    {
        "name": "list_custom_snippets",
        "description": "List all custom agent-registered skia-canvas-draw presets saved in data/custom_snippets.json.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "register_custom_snippet",
        "description": "Save a reusable custom skia-canvas-draw preset into the catalog (persisted to data/custom_snippets.json) and auto-render its PNG preview so any edit_plan can reference it by id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Unique slug (^[a-z0-9][a-z0-9-]{1,63}$), e.g. 'dna-helix-diagram'"},
                "title": {"type": "string", "description": "Human-readable title"},
                "category": {"type": "string", "description": "Category (diagrams, charts, stats, quotes, backgrounds, outros)"},
                "description": {"type": "string", "description": "Short description of what it visualizes"},
                "palette": {"type": "string", "description": "Optional default palette: parchment, dark, editorial, cyber, emerald, sunset, minimal"},
                "commands": {"type": "array", "items": {"type": "object"}, "description": "Array of DrawCommand objects for skia-canvas-draw"},
                "defaultProps": {"type": "object", "description": "Optional extra default props (title, kicker, coordSpace, accent, bgColor, etc.)"},
            },
            "required": ["id", "title", "commands"],
        },
    },
    {
        "name": "delete_custom_snippet",
        "description": "Remove a custom agent-registered snippet from the catalog (built-in snippets cannot be deleted).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snippet_id": {"type": "string", "description": "Custom snippet ID to delete"},
            },
            "required": ["snippet_id"],
        },
    },
    {
        "name": "inspect_reel_audio",
        "description": "Analyze actual vo.wav duration, silence pauses, spoken phrases, and recommended 4-6s scene windows for a reel so captions and snippets sync with speech.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "transcribe_reel_audio",
        "description": (
            "Transcribe a reel's vo.wav locally on GPU using whisper-large-v3-turbo (transcribe_cpp CUDA), "
            "cache work/asr.json for deterministic CAPTION_ASR_DRIFT review governance, return timestamped "
            "segments + script-aligned captions, and optionally write aligned captions directly into edit_plan.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "language": {"type": "string", "default": "ar", "description": "Spoken language code (default 'ar')."},
                "force": {"type": "boolean", "default": False, "description": "Re-run Whisper even if cached work/asr.json is newer than vo.wav."},
                "apply_captions": {"type": "boolean", "default": False, "description": "When true, write aligned captions directly to edit_plan.json."},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "preprocess_reel_parallax",
        "description": (
            "Generate a 2.5D depth-sliced parallax MP4 clip from a Flow still using Depth Anything V2 (small/base) "
            "+ BiRefNet foreground cutout + LaMa background inpainting on the serialized GPU lane."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "asset": {"type": "string", "description": "Optional source image filename/path if different from scene_id."},
                "depth_model": {"type": "string", "enum": ["small", "base"], "default": "small"},
                "use_cutout_lama": {"type": "boolean", "default": True},
                "duration_sec": {"type": "number", "default": 4.0},
                "fps": {"type": "integer", "default": 30},
                "motion": {"type": "string", "enum": ["dolly-pan", "orbit", "zoom-in", "vertical-drift"], "default": "dolly-pan"},
                "strength": {"type": "number", "default": 1.0},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "preprocess_reel_cutout",
        "description": "Extract a BiRefNet foreground RGBA cutout (*_fg.png) and LaMa-inpainted background from a scene still on the GPU lane. Reference the cutout in edit_plan.json via brolls[].fgCutoutAsset + place snippets/overlays on layer='between-bg-and-fg' for 2.5D behind-subject typography and effects.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "asset": {"type": "string"},
                "inpaint_bg": {"type": "boolean", "default": True},
                "dilate_px": {"type": "integer", "default": 14},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "interpolate_reel_video",
        "description": "Smooth a 3-4s flow-videos clip to 30 or 60 fps via RIFE/MCI on the serialized GPU lane.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "asset": {"type": "string"},
                "target_fps": {"type": "integer", "default": 60},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "render_overlay",
        "description": (
            "Render a transparent local EffectCraft motion overlay (ProRes 4444 .mov with verified RGBA alpha) "
            "into work/overlays/{scene_id}.mov. Supports custom agent-authored EffectCraft JSX ('jsx'), "
            "EffectCraft CLI command arrays ('commands'), or a reusable template ('template' + 'values')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "duration_sec": {"type": "number", "description": "Shot duration in seconds (must match end_sec - start_sec)."},
                "jsx": {"type": "string", "description": "Custom EffectCraft After Effects-style JSX drawing & animation script."},
                "commands": {"type": "array", "items": {"type": "object"}, "description": "Array of EffectCraft CLI {command, params} objects."},
                "template": {"type": "string", "description": "Optional reusable template id (EffectCraft: lens, water, strata, map, timeline, number; Chrome WebGL lane: pixi-god-rays, pixi-ink-bleed, pixi-old-film, pixi-ember-burst, pixi-water-caustics, three-artifact-spin, three-compass-rose, ogl-paper-fold, ogl-heat-shimmer, ogl-ink-wipe, lottie-accent, particles-sand)."},
                "engine": {"type": "string", "enum": ["effectcraft", "chrome"], "description": "Optional renderer engine (auto-routed to 'chrome' for pixi-*/three-*/ogl-*/lottie-*/particles-* templates)."},
                "values": {"type": "object", "description": "Template parameter values."},
                "comp": {"type": "string", "description": "Composition name to render (default Overlay; auto-detected if different)."},
                "fps": {"type": "integer", "default": 30},
                "wait": {"type": "boolean", "description": "Wait synchronously for completion. Defaults to false for Chrome WebGL templates (returns job_id immediately; poll get_queue) and true for fast EffectCraft templates."},
            },
            "required": ["reel_id", "scene_id", "duration_sec"],
        },
    },
    {
        "name": "generate_reel_cover",
        "description": "Generate unified cover.jpg (used for both thumbnail and social post) via Google Flow (Chrome CDP 9223) using cover_prompt.txt or custom Flow JSON prompt. Must include a large Arabic title AND a smaller Arabic description.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "prompt": {"type": "string"},
                "prompt_version": {"type": "integer", "description": "Required prompt_version from GET/PUT reel."},
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id", "prompt_version"],
        },
    },
    {
        "name": "generate_reel_scenes",
        "description": "Generate any # of Flow scene images or 3s-4s Flow scene videos via Chrome CDP 9223. Resolves media_type and duration_sec per scene after each scene is written (video when under a lens, inside a liquid, in motion, or a process happening; otherwise still). Accepts prose OR Flow JSON prompts; for JSON call MCP get_flow_json_prompt_guide (or GET /reels/api/flow-json/guide) and validate_flow_json_prompt first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "media_type": {"type": "string", "enum": ["image", "video"], "description": "Optional batch fallback when a scene does not specify media_type or motion framing."},
                "scenes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene_id": {"type": "string"},
                            "prompt": {"type": "string"},
                            "media_type": {"type": "string", "enum": ["image", "video"]},
                            "framing": {"type": "string"},
                            "placement": {"type": "string", "enum": ["top", "center", "bottom", "fullscreen"]},
                            "duration_sec": {"type": "number", "minimum": 3.0, "maximum": 4.0},
                            "seed": {"type": "integer"},
                        },
                        "required": ["prompt"],
                    },
                },
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id", "scenes"],
        },
    },
    {
        "name": "regenerate_reel_scene",
        "description": "Regenerate a single scene by scene_id from its stored per-scene record on the reel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "generate_reel_bg",
        "description": "Generate a separate reel_bg.jpg via Google Flow (Chrome CDP 9223) for use as the full-timeline Ken Burns video background when background_source='flow'. Aspect is derived from the reel format (9:16 reels, 16:9 long videos).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "prompt": {"type": "string", "description": "Background image prompt (saved to bg_prompt)"},
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "list_templates",
        "description": "List strict visual profiles (flow-images, flow-videos), strict Pop Caption templates (lalezar_pop), and cover_prompt_templates.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_fonts",
        "description": "List all built-in and uploaded Arabic/Latin fonts available for captions and motionOverlays.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_bgm",
        "description": "List all background music tracks available on the server.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_reels",
        "description": "List reels or 16:9 videos on the server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["reel", "long", "all"], "description": "Filter by format"},
                "status": {"type": "string", "description": "Optional status filter (draft, rendered, published, etc.)"},
            },
        },
    },
    {
        "name": "create_reel",
        "description": (
            "Create (or update) a reel folder with metadata + production presets and optional "
            "script_text / cover_prompt text. Binary media (vo, cover, video) must be uploaded via "
            "POST /reels/api/{reel_id}/upload (or upload_reel_cover for cover)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel id / slug (required)"},
                "title": {"type": "string"},
                "category": {"type": "string"},
                "description": {"type": "string"},
                "hashtags": {"type": "string"},
                "script_text": {"type": "string", "description": "Narration script (written to script.txt)"},
                "cover_prompt": {"type": "string", "description": "Unified cover Flow JSON prompt (written to cover_prompt.txt; must declare a large Arabic title + smaller Arabic description)"},
                "thumb_prompt": {"type": "string", "description": "Deprecated alias of cover_prompt"},
                "background_source": {"type": "string", "enum": ["default", "flow"], "description": "Use 'flow' to animate reel_bg.jpg via Ken Burns in brolls[] with transparent snippet overlays"},
                "bg_prompt": {"type": "string", "description": "Prompt for generating reel_bg.jpg via Google Flow"},
                "art_style": {"type": "string"},
                "caption_style": {"type": "string"},
                "audience_tone": {"type": "string"},
                "format": {"type": "string", "enum": ["reel", "long"]},
                "template_id": {"type": "string"},
                "bgm_track": {"type": "string"},
                "bgm_offset_sec": {"type": "string"},
                "cover_mode": {"type": "string"},
                "hook_line1": {"type": "string"},
                "hook_line2": {"type": "string"},
                "publish_mode": {"type": "string"},
                "publish_platforms": {"type": "string"},
                "scheduled_at": {"type": "string"},
                "force": {"type": "boolean", "description": "Overwrite script/thumb prompt on published/scheduled reels"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "get_reel",
        "description": "Get metadata, script_text, and cover_prompt_text for a specific reel_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "get_reel_brief",
        "description": (
            "One call with everything needed to DESIGN a reel: script, VO speech phrases and "
            "recommended scene windows, format/aspect, caption bands and limits, allowed fonts/styles, "
            "the plate no-text clause, current plan/review state, per-reason-code fix hints, and the "
            "workflow. Use this instead of assembling context from several tools."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "preview_reel_plan",
        "description": (
            "Render preview PNG stills of a plan (hook/mid/cta by default) using the exact encoder "
            "drawing path, so you can SEE the design before rendering. Pass plan to preview a candidate "
            "without saving it; validation results are returned alongside. Frames come back as data_uri."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "plan": {"type": "object", "description": "Optional candidate plan; omitted = preview the saved plan."},
                "at": {"type": "array", "items": {"type": "number"}, "description": "Explicit timestamps in seconds (wins over frames)."},
                "frames": {"type": "array", "items": {"type": "string"}, "enum": ["hook", "mid", "cta"]},
                "scale": {"type": "number", "description": "0.1-1, default 0.5"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "validate_reel_plan",
        "description": (
            "Validate a candidate edit_plan.json WITHOUT saving or rendering. Returns blocking "
            "failures (schema precheck + review reason codes) with per-code fix hints, plan-independent "
            "pending asset checks, and warnings. Iterate here until ok=true, then upload_edit_plan."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "plan": {"type": "object", "description": "The full edit_plan.json object to validate."},
            },
            "required": ["reel_id", "plan"],
        },
    },
    {
        "name": "get_edit_plan",
        "description": "Fetch work/edit_plan.json for a reel_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "upload_edit_plan",
        "description": "Save or replace work/edit_plan.json for a reel_id. Rejects (409-style) any snippets[] whose native aspect does not match the reel's format: 9:16 reels may only use 1080x1920-native or responsive snippets; 16:9 long videos may only use 1920x1080-native or responsive snippets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "plan": {"type": "object", "description": "Complete EditPlan JSON object"},
            },
            "required": ["reel_id", "plan"],
        },
    },
    {
        "name": "upload_reel_cover",
        "description": f"Upload an existing unified cover image (used for both thumb & post) as cover.<ext> (JPEG/PNG/WebP, max {MAX_IMAGE_UPLOAD_MB} MB). Accepts raw base64 or a data:image/...;base64,... URI. Use this for OAuth-only MCP clients; REST clients can use POST /reels/api/{{reel_id}}/upload with kind=cover.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "image_base64": {"type": "string", "description": "Base64-encoded JPEG/PNG/WebP bytes, optionally a data URI"},
                "mime_type": {"type": "string", "description": "Optional MIME hint (image/jpeg, image/png, image/webp); magic bytes are authoritative"},
            },
            "required": ["reel_id", "image_base64"],
        },
    },
    {
        "name": "upload_reel_broll",
        "description": (
            "Upload a custom b-roll image (jpg/png/webp) or video (mp4/mov/webm/mkv) directly into work/brolls/ so it can be referenced as brolls/<filename> in edit_plan.json. "
            "Supports 3 sources (provide exactly one): (1) data_base64 (raw base64 or data URI), "
            "(2) file_path (local path on server — REQUIRES api_key), or "
            "(3) url (http/https URL — REQUIRES api_key). "
            "REST equivalent: POST /reels/api/{reel_id}/upload with kind=broll."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "name": {"type": "string", "description": "Optional filename stem (e.g. 'scene_01' or 'parchment_bg')"},
                "ext": {"type": "string", "description": "Optional file extension hint (e.g. '.png', '.jpg', '.mp4') when using data_base64"},
                "data_base64": {"type": "string", "description": "Base64-encoded image or video bytes, or data:<mime>;base64,... URI"},
                "file_path": {"type": "string", "description": "Absolute local file path on server (requires api_key)"},
                "url": {"type": "string", "description": "Public HTTP/HTTPS URL to download (requires api_key)"},
                "api_key": {"type": "string", "description": "Server REELS_API_KEY (required when using file_path or url)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "list_reel_brolls",
        "description": "List all uploaded/generated b-roll images and videos in work/brolls/ for a reel, with dimensions, duration, size, and asset paths.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "delete_reel_broll",
        "description": "Delete a b-roll image or video from work/brolls/ by filename.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "filename": {"type": "string", "description": "Filename inside work/brolls/ (e.g. 'scene_01.png')"},
            },
            "required": ["reel_id", "filename"],
        },
    },
    {
        "name": "build_reel_plan",
        "description": "DEPRECATED alias of build_reel_scaffold. Heuristic timings scaffold only (keyword-matched scenes/plates): prefer get_reel_brief + authoring edit_plan.json + validate_reel_plan. Builds edit_plan.json from script + VO + presets with Pop Captions (lalezar ONLY) timed to the voiceover. Pass force=true to overwrite an existing plan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_count": {"type": "integer", "description": "Optional number of scenes (defaults to 2-6 based on VO duration)"},
                "background_source": {"type": "string", "enum": ["default", "flow"], "description": "Optional override: 'flow' generates/uses reel_bg.jpg as Ken Burns background with transparent snippet overlays"},
                "bg_prompt": {"type": "string", "description": "Optional Flow prompt if reel_bg.jpg needs to be generated"},
                "force": {"type": "boolean", "description": "Overwrite an existing edit_plan.json"},
                "wait": {"type": "boolean", "description": "Wait synchronously for completion (default false; returns job_id immediately)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "build_reel_scaffold",
        "description": "Heuristic timings scaffold: builds a renderable edit_plan.json from script + VO + presets (keyword-matched scenes/plates, VO-synced lalezar captions). NOT the creative path — prefer get_reel_brief + authoring edit_plan.json + validate_reel_plan. Pass force=true to overwrite an existing plan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_count": {"type": "integer", "description": "Optional number of scenes (defaults to 2-6 based on VO duration)"},
                "background_source": {"type": "string", "enum": ["default", "flow"], "description": "Optional override: 'flow' generates/uses reel_bg.jpg as Ken Burns background"},
                "bg_prompt": {"type": "string", "description": "Optional Flow prompt if reel_bg.jpg needs to be generated"},
                "force": {"type": "boolean", "description": "Overwrite an existing edit_plan.json"},
                "wait": {"type": "boolean", "description": "Wait synchronously for completion (default false)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "render_reel",
        "description": (
            "Run the pre-render review (default) and trigger a background Viedit render. "
            "If the review needs changes the call returns a 409-style error with the modification plan; "
            "pass force=true to render anyway."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "review": {"type": "string", "enum": ["require", "skip"], "description": "Review mode (default require)"},
                "force": {"type": "boolean", "description": "Render even when the review needs changes"},
                "auto_plan": {"type": "boolean", "description": "Build edit_plan.json automatically when missing (default true)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "publish_reel",
        "description": "Publish rendered final.mp4 to all platforms (YouTube, Facebook, Instagram, TikTok) or selected platforms.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "platforms": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["youtube", "facebook", "instagram", "tiktok"]},
                    "description": "Optional list of platforms (default: all 4 for reel, youtube+facebook for long)",
                },
                "force": {"type": "boolean", "description": "Re-publish even if a URL already exists"},
                "async": {"type": "boolean", "description": "Run asynchronously via queue (default true)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "reset_reel",
        "description": (
            "Reset a reel back to script + VO, keeping packaging fields, archiving removed assets, "
            "cancelling active jobs, re-normalizing VO to 0.15s lead silence, and returning to draft. "
            "Without confirm=true, returns a dry-run manifest without mutating anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "keep": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["script", "vo", "cover_prompt", "thumb_prompt"]},
                    "description": "Explicit allow-list of files to keep (default: ['script', 'vo'])",
                },
                "archive": {"type": "boolean", "description": "Archive removed assets under .trash/{reset_id} (default true)"},
                "confirm": {"type": "boolean", "description": "Must be true to execute; false/omitted returns a dry-run manifest"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "restore_reel",
        "description": "Restore a reel (or specific files via `files`) from an archived reset snapshot (.trash/{reset_id}).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "reset_id": {"type": "string"},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of archived relative paths (e.g. ['reel/thumb_prompt.txt']) to copy back without overwriting the rest of the reel or deleting the archive.",
                },
            },
            "required": ["reel_id", "reset_id"],
        },
    },
    {
        "name": "list_reset_files",
        "description": "List all files inside an archived reset snapshot (.trash/{reset_id}) without restoring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "reset_id": {"type": "string"},
            },
            "required": ["reel_id", "reset_id"],
        },
    },
    {
        "name": "read_reset_file",
        "description": "Read a single archived file from a reset snapshot (.trash/{reset_id}) without restoring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "reset_id": {"type": "string"},
                "path": {"type": "string", "description": "Relative path inside the snapshot (e.g. 'reel/thumb_prompt.txt')"},
            },
            "required": ["reel_id", "reset_id", "path"],
        },
    },
    {
        "name": "review_reel",
        "description": (
            "Run the deterministic pre-render review (0 tokens) on a reel. Returns a structured verdict "
            "(ok or needs_changes) and checks. Read-only; never modifies the reel."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "strict": {"type": "boolean"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "get_queue",
        "description": "Inspect the background render and Flow image queue (running, queued, and recent jobs).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "cancel_job",
        "description": "Cancel a queued or currently running job in the render or Flow image queue.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
]


def _save_edit_plan_obj(slug: str, plan_obj: dict) -> dict:
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    work_dir = os.path.join(proj_dir, "work")
    _ensure_brolls_symlink(proj_dir)
    vo_bgm_file = os.path.join(work_dir, "brolls", "vo_bgm.wav")
    if os.path.isfile(vo_bgm_file) and os.path.getsize(vo_bgm_file) > 0:
        if not isinstance(plan_obj.get("audioTrack"), dict):
            plan_obj["audioTrack"] = {}
        plan_obj["audioTrack"]["asset"] = "brolls/vo_bgm.wav"

    plan_path = os.path.join(work_dir, "edit_plan.json")
    if os.path.isfile(plan_path):
        shutil.copy2(plan_path, os.path.join(work_dir, "edit_plan.prev.json"))
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(plan_obj, f, ensure_ascii=False, indent=2)
    return {
        "status": "saved",
        "reel_id": slug,
        "path": plan_path,
        "render_endpoint": f"/reels/api/{slug}/render",
    }


def _mcp_create_reel(args: dict) -> dict:
    """MCP counterpart of POST /reels/api/create (text/metadata only, no binary uploads)."""
    reel_id = str(args.get("reel_id") or "").strip()
    if not reel_id:
        raise ValueError("reel_id is required")
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    force = bool(args.get("force", False))
    script_text = str(args.get("script_text") or "")
    cover_prompt = str(
        args.get("cover_prompt")
        or args.get("thumb_prompt")
        or args.get("post_prompt")
        or ""
    )

    if os.path.isdir(rdir) and not force:
        cur_st = _load_meta(slug).get("status", "")
        if cur_st in ("published", "scheduled") and (script_text.strip() or cover_prompt.strip()):
            return {"error": f"Reel '{slug}' is already {cur_st}; pass force=true to overwrite script/cover prompt."}
    os.makedirs(rdir, exist_ok=True)

    if script_text.strip():
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write(script_text)
    if cover_prompt.strip():
        with open(os.path.join(rdir, "cover_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(cover_prompt)

    existing = _load_meta(slug)
    for key in ("title", "category", "description", "hashtags"):
        val = str(args.get(key) or "").strip()
        if val:
            existing[key] = val
    for pkey in (
        "template_id", "bgm_track", "bgm_offset_sec", "cover_mode",
        "hook_line1", "hook_line2", "publish_mode", "publish_platforms", "scheduled_at",
        "cover_prompt", "post_prompt", "bg_prompt", "art_style", "caption_style", "audience_tone",
    ):
        pval = args.get(pkey)
        if pval is not None and str(pval).strip() != "":
            existing[pkey] = str(pval).strip()
    if args.get("format"):
        existing["format"] = _normalize_format(args.get("format"))
    if args.get("background_source") is not None:
        existing["background_source"] = _normalize_background_source(args.get("background_source"))
    if existing.get("status") not in ("published", "scheduled"):
        existing["status"] = ""  # recompute from assets

    saved = _save_meta(slug, existing)
    if ("bgm_track" in args or "bgm_offset_sec" in args) and _find_asset(rdir, "vo", VOICE_EXTS):
        _sync_vo_to_viedit(slug)
    return {"status": "ok", "reel_id": slug, "page_url": f"/reels/{slug}", "reel": saved}


def _sniff_image_ext(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def _decode_mcp_image(image_base64: str) -> Tuple[bytes, str]:
    text = str(image_base64 or "").strip()
    if text.startswith("data:"):
        try:
            header, text = text.split(",", 1)
        except ValueError:
            raise ValueError("Invalid data URI in image_base64")
        if ";base64" not in header.lower():
            raise ValueError("image_base64 data URI must be base64-encoded")
    text = "".join(text.split())
    if not text:
        raise ValueError("image_base64 is empty")
    estimated = (len(text) * 3) // 4
    if estimated > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError(f"Image exceeds the {MAX_IMAGE_UPLOAD_MB} MB limit")
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("image_base64 is not valid base64")
    if len(data) > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError(f"Image exceeds the {MAX_IMAGE_UPLOAD_MB} MB limit")
    ext = _sniff_image_ext(data)
    if not ext:
        raise ValueError("Unsupported image format; expected JPEG, PNG, or WebP")
    return data, ext


def _verify_mcp_api_key(provided_key: Optional[str]) -> None:
    expected = (os.environ.get("REELS_API_KEY") or "").strip()
    if not expected:
        raise PermissionError("Server REELS_API_KEY is not configured; privileged b-roll source is disabled.")
    candidate = str(provided_key or "").strip()
    if not candidate or not secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8")):
        raise PermissionError("Valid api_key is required for file_path or url b-roll uploads.")


def _detect_media_ext(data: bytes, hint_ext: str = "") -> str:
    h = hint_ext.lower().strip()
    if h and not h.startswith("."):
        h = "." + h
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand == b"qt  ":
            return ".mov"
        return ".mp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm" if h == ".webm" else ".mkv"
    if h in IMAGE_EXTS or h in VIDEO_EXTS:
        return h
    raise ValueError("Unsupported media format; expected jpg/png/webp image or mp4/mov/webm/mkv video.")


def _mcp_upload_broll(
    slug: str,
    name: Optional[str] = None,
    ext_hint: Optional[str] = None,
    data_base64: Optional[str] = None,
    file_path: Optional[str] = None,
    url: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise ValueError(f"Reel not found: {slug}")
    sources = [bool(data_base64), bool(file_path), bool(url)]
    if sum(sources) != 1:
        raise ValueError("Provide exactly one of: data_base64, file_path, or url.")

    max_bytes = int(os.environ.get("REELS_MAX_UPLOAD_MB", "500")) * 1024 * 1024
    raw_bytes: bytes = b""
    inferred_stem = ""
    inferred_ext = str(ext_hint or "").strip().lower()

    if data_base64:
        b64_str = str(data_base64).strip()
        if b64_str.startswith("data:") and ";base64," in b64_str:
            header, b64_str = b64_str.split(";base64,", 1)
            mime = header[5:].split(";")[0].strip().lower()
            mime_map = {
                "image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp",
                "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm", "video/x-matroska": ".mkv",
            }
            if not inferred_ext and mime in mime_map:
                inferred_ext = mime_map[mime]
        raw_bytes = base64.b64decode(b64_str, validate=False)
        if len(raw_bytes) > max_bytes:
            raise ValueError(f"Uploaded b-roll exceeds max size ({max_bytes} bytes).")
    elif file_path:
        _verify_mcp_api_key(api_key)
        abs_path = os.path.realpath(str(file_path).strip())
        blocked_prefixes = ("/etc/", "/proc/", "/sys/", "/dev/", "/root/.ssh/")
        if any(abs_path.startswith(p) for p in blocked_prefixes) or os.path.basename(abs_path) in (".env", "oauth_store.json"):
            raise PermissionError("Access to this server path is blocked.")
        if "/credentials/" in abs_path:
            raise PermissionError("Access to credentials directory is blocked.")
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(f"Local file not found: {abs_path}")
        if os.path.getsize(abs_path) > max_bytes:
            raise ValueError(f"Local file exceeds max size ({max_bytes} bytes).")
        inferred_stem = os.path.splitext(os.path.basename(abs_path))[0]
        if not inferred_ext:
            inferred_ext = os.path.splitext(abs_path)[1].lower()
        with open(abs_path, "rb") as fh:
            raw_bytes = fh.read()
    elif url:
        _verify_mcp_api_key(api_key)
        import ipaddress
        import socket
        import urllib.parse
        import urllib.request

        parsed = urllib.parse.urlparse(str(url).strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("url must be a valid http:// or https:// URL.")
        try:
            addrs = socket.getaddrinfo(parsed.hostname, None)
            for _, _, _, _, sockaddr in addrs:
                ip = ipaddress.ip_address(sockaddr[0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    raise PermissionError(f"Blocked non-public URL host: {parsed.hostname}")
        except PermissionError:
            raise
        except Exception as exc:
            raise ValueError(f"Could not resolve URL host: {exc}")
        inferred_stem = os.path.splitext(os.path.basename(parsed.path))[0]
        if not inferred_ext:
            inferred_ext = os.path.splitext(parsed.path)[1].lower()
        req = urllib.request.Request(str(url).strip(), headers={"User-Agent": "ReelsStudio/4.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            chunks = []
            total = 0
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Downloaded b-roll exceeds max size ({max_bytes} bytes).")
                chunks.append(chunk)
            raw_bytes = b"".join(chunks)

    final_ext = _detect_media_ext(raw_bytes, inferred_ext)
    raw_stem = str(name or "").strip() or inferred_stem
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_stem).strip("_")
    if not safe_stem or safe_stem.lower() in ("vo", "vo_bgm"):
        safe_stem = f"broll_{int(time.time())}"

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = _ensure_brolls_symlink(proj_dir)
    dest_name = f"{safe_stem}{final_ext}"
    dest = os.path.join(brolls_dir, dest_name)
    fd, tmp_path = tempfile.mkstemp(prefix=".broll-", dir=brolls_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
        os.replace(tmp_path, dest)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    media_info = _probe_broll_meta(dest)
    return {
        "status": "ok",
        "kind": "broll",
        "filename": dest_name,
        "asset": f"brolls/{dest_name}",
        "path": f"viedit/work/brolls/{dest_name}",
        "url": f"/reels/files/{slug}/work/brolls/{dest_name}",
        "media_type": "video" if final_ext in VIDEO_EXTS else "image",
        "size_bytes": len(raw_bytes),
        **media_info,
    }


def _mcp_upload_image(slug: str, kind: str, image_base64: str) -> Dict[str, Any]:
    if kind not in ("cover", "thumb", "post"):
        raise ValueError("kind must be 'cover'")
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise ValueError(f"Reel not found: {slug}")
    data, ext = _decode_mcp_image(image_base64)
    _remove_existing_prefix(rdir, "cover", IMAGE_EXTS)
    dest = os.path.join(rdir, f"cover{ext}")
    fd, tmp_path = tempfile.mkstemp(prefix=f".{kind}-", dir=rdir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, dest)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    saved = _save_meta(slug, _load_meta(slug))
    return {
        "status": "ok",
        "kind": kind,
        "asset": os.path.basename(dest),
        "size_bytes": len(data),
        "max_bytes": MAX_IMAGE_UPLOAD_BYTES,
        "reel": saved,
    }


def _mcp_require(args: dict, *keys: str) -> None:
    missing = [k for k in keys if args.get(k) in (None, "")]
    if missing:
        raise ValueError(f"Missing required argument(s): {', '.join(missing)}")


async def _dispatch_mcp_tool(name: str, args: dict):
    if name in ("render_reel", "review_reel", "build_reel_plan"):
        if not rate_limit.allow("mcp:" + name, "global", 120, 600):
            return {"error": "Too many requests. Try again later."}
    if name == "get_flow_json_prompt_guide":
        import flow_json_prompt as _fj
        return {"ok": True, **_fj.guide_payload()}

    if name == "build_flow_json_prompt":
        import flow_json_prompt as _fj
        plan = _fj.build_flow_json_prompt(
            str(args.get("schema") or "B"),
            title=str(args.get("title") or ""),
            cta=str(args.get("cta") or ""),
            subject=str(args.get("subject") or ""),
            ground=str(args.get("ground") or ""),
            sky=str(args.get("sky") or ""),
        )
        return {"ok": True, "prompt": plan, "validation": _fj.validate_flow_json_prompt(plan)}

    if name == "validate_flow_json_prompt":
        import flow_json_prompt as _fj
        res = _fj.validate_flow_json_prompt(args.get("prompt"))
        return {"ok": bool(res.get("valid")), **res}

    if name == "get_capabilities":
        return await api_server_capabilities()
    if name == "browse_snippet_catalog":
        return snippet_catalog.get_categories_summary(library=args.get("library"))
    if name == "search_snippets":
        return snippet_catalog.search_snippets(
            q=str(args.get("query") or ""),
            category=str(args.get("category") or ""),
            library=str(args.get("library") or ""),
            narrative_role=str(args.get("narrative_role") or ""),
            tags=args.get("tags") if isinstance(args.get("tags"), list) else None,
            aspect=str(args.get("aspect") or "9:16"),
            limit=int(args.get("limit") or 20),
        )
    if name == "get_snippet_recipe":
        sids = args.get("snippet_ids")
        if isinstance(sids, str):
            sids = [s.strip() for s in sids.split(",") if s.strip()]
        if not isinstance(sids, list) or not sids:
            raise ValueError("snippet_ids must be a non-empty list of snippet IDs")
        return snippet_catalog.get_snippet_recipes(
            [str(x) for x in sids],
            brand_theme=str(args.get("theme") or "flow-images"),
            aspect=str(args.get("aspect") or "9:16"),
        )
    if name == "list_custom_snippets":
        return await asyncio.to_thread(snippet_catalog.list_custom_snippets)
    if name == "register_custom_snippet":
        _mcp_require(args, "id", "title", "commands")
        return await asyncio.to_thread(snippet_catalog.register_custom_snippet, args, True)
    if name == "delete_custom_snippet":
        _mcp_require(args, "snippet_id")
        deleted = await asyncio.to_thread(snippet_catalog.delete_custom_snippet, str(args["snippet_id"]))
        return {"ok": deleted, "deleted": str(args["snippet_id"]) if deleted else None}
    if name == "inspect_reel_audio":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(_inspect_audio_timing_sync, _sanitize_reel_id(args["reel_id"]))
    if name == "transcribe_reel_audio":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(
            _transcribe_reel_audio_sync,
            _sanitize_reel_id(args["reel_id"]),
            language=str(args.get("language") or "ar").strip(),
            force=bool(args.get("force", False)),
            apply_captions=bool(args.get("apply_captions", False)),
        )
    if name == "preprocess_reel_parallax":
        _mcp_require(args, "reel_id", "scene_id")
        return await _enqueue_gpu_parallax(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args.get("asset") or ""),
            depth_model=str(args.get("depth_model") or "small"),
            use_cutout_lama=bool(args.get("use_cutout_lama", True)),
            duration_sec=float(args.get("duration_sec") or 4.0),
            fps=int(args.get("fps") or 30),
            motion=str(args.get("motion") or "dolly-pan"),
            strength=float(args.get("strength") or 1.0),
            wait=bool(args.get("wait", False)),
        )
    if name == "preprocess_reel_cutout":
        _mcp_require(args, "reel_id", "scene_id")
        return await _enqueue_gpu_cutout(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args.get("asset") or ""),
            inpaint_bg=bool(args.get("inpaint_bg", True)),
            dilate_px=int(args.get("dilate_px") or 14),
            wait=bool(args.get("wait", False)),
        )
    if name == "interpolate_reel_video":
        _mcp_require(args, "reel_id", "scene_id")
        return await _enqueue_gpu_interpolate(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args.get("asset") or ""),
            target_fps=int(args.get("target_fps") or 60),
            wait=bool(args.get("wait", False)),
        )
    if name == "render_overlay":
        _mcp_require(args, "reel_id", "scene_id", "duration_sec")
        return await _enqueue_overlay_render(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            duration_sec=float(args["duration_sec"]),
            template=args.get("template"),
            values=args.get("values") if isinstance(args.get("values"), dict) else None,
            jsx=args.get("jsx"),
            commands=args.get("commands") if isinstance(args.get("commands"), list) else None,
            comp=str(args.get("comp") or "Overlay"),
            fps=int(args.get("fps") or 30),
            engine=args.get("engine"),
            wait=bool(args["wait"]) if "wait" in args and args["wait"] is not None else None,
        )
    if name == "generate_reel_cover":
        _mcp_require(args, "reel_id")
        return await _enqueue_cover_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            prompt=args.get("prompt"),
            wait=bool(args.get("wait", False)),
            prompt_version=args.get("prompt_version"),
        )
    if name == "generate_reel_post":
        _mcp_require(args, "reel_id")
        return await _enqueue_post_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            prompt=args.get("prompt"),
            wait=bool(args.get("wait", False)),
            prompt_version=args.get("prompt_version"),
        )
    if name == "generate_reel_scenes":
        _mcp_require(args, "reel_id", "scenes")
        raw_mt = args.get("media_type")
        return await _enqueue_scenes_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            scenes=list(args.get("scenes") or []),
            media_type=str(raw_mt).strip().lower() if raw_mt else None,
            wait=bool(args.get("wait", False)),
        )
    if name == "regenerate_reel_scene":
        _mcp_require(args, "reel_id", "scene_id")
        slug = _sanitize_reel_id(args["reel_id"])
        scene_id = str(args["scene_id"]).strip()
        meta = _load_meta(slug)
        stored_scenes = meta.get("scenes") if isinstance(meta.get("scenes"), list) else []
        target = next((s for s in stored_scenes if isinstance(s, dict) and str(s.get("scene_id") or "") == scene_id), None)
        if not target:
            raise FileNotFoundError(f"Scene '{scene_id}' not found on reel '{slug}'.")
        return await _enqueue_scenes_generation(
            slug=slug,
            scenes=[dict(target)],
            media_type=target.get("media_type"),
            wait=bool(args.get("wait", False)),
        )
    if name == "generate_reel_bg":
        _mcp_require(args, "reel_id")
        return await _enqueue_bg_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            prompt=args.get("prompt"),
            wait=bool(args.get("wait", False)),
        )
    if name == "list_templates":
        return await api_list_templates()
    if name == "list_fonts":
        return await api_list_fonts()
    if name == "list_bgm":
        return await api_list_bgm()
    if name == "list_reels":
        fmt = args.get("format")
        if fmt == "all":
            fmt = None
        return await api_list_reels(format=fmt, status=args.get("status"))
    if name == "create_reel":
        return _mcp_create_reel(args)
    if name == "get_reel":
        _mcp_require(args, "reel_id")
        return await api_get_reel(args["reel_id"])
    if name == "get_reel_brief":
        _mcp_require(args, "reel_id")
        return _brief_payload(_sanitize_reel_id(args["reel_id"]))
    if name == "preview_reel_plan":
        _mcp_require(args, "reel_id")
        plan_obj = args.get("plan")
        return await _preview_payload(
            _sanitize_reel_id(args["reel_id"]),
            plan_obj if isinstance(plan_obj, dict) else None,
            args.get("at") if isinstance(args.get("at"), list) else None,
            args.get("frames") if isinstance(args.get("frames"), list) else None,
            float(args.get("scale") or 0.5),
        )
    if name == "validate_reel_plan":
        _mcp_require(args, "reel_id")
        plan = args.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("plan must be a JSON object")
        return _validate_plan_payload(_sanitize_reel_id(args["reel_id"]), plan)
    if name == "get_edit_plan":
        _mcp_require(args, "reel_id")
        return await api_get_edit_plan(args["reel_id"])
    if name == "upload_edit_plan":
        _mcp_require(args, "reel_id")
        plan = args.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("plan must be a JSON object")
        slug = _sanitize_reel_id(args["reel_id"])
        try:
            fmt = _load_meta(slug).get("format") or "reel"
        except Exception:
            fmt = "reel"
        aspect_error = _plan_aspect_error(plan, fmt)
        if aspect_error:
            return aspect_error
        card_error = _plan_card_over_asset_error(plan)
        if card_error:
            return card_error
        overlay_error = _plan_scene_overlay_error(plan)
        if overlay_error:
            return overlay_error
        return _save_edit_plan_obj(slug, plan)
    if name in ("upload_reel_cover", "upload_reel_thumb", "upload_reel_post"):
        _mcp_require(args, "reel_id", "image_base64")
        return await asyncio.to_thread(
            _mcp_upload_image,
            _sanitize_reel_id(args["reel_id"]),
            "cover",
            str(args["image_base64"]),
        )
    if name == "upload_reel_broll":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(
            _mcp_upload_broll,
            _sanitize_reel_id(args["reel_id"]),
            args.get("name"),
            args.get("ext"),
            args.get("data_base64"),
            args.get("file_path"),
            args.get("url"),
            args.get("api_key"),
        )
    if name == "list_reel_brolls":
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        items = await asyncio.to_thread(_list_reel_brolls, slug)
        return {"status": "ok", "reel_id": slug, "count": len(items), "brolls": items}
    if name == "delete_reel_broll":
        _mcp_require(args, "reel_id", "filename")
        slug = _sanitize_reel_id(args["reel_id"])
        return await asyncio.to_thread(_delete_reel_broll, slug, str(args["filename"]))
    if name in ("build_reel_plan", "build_reel_scaffold"):
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        raw_count = args.get("scene_count")
        try:
            scene_count = int(raw_count) if raw_count not in (None, "") else None
        except Exception:
            scene_count = None
        return await _enqueue_auto_plan(
            slug,
            scene_count=scene_count,
            force=bool(args.get("force", False)),
            bg_src=args.get("background_source"),
            bg_prompt=args.get("bg_prompt"),
            wait=bool(args.get("wait", False)),
        )
    if name == "render_reel":
        _mcp_require(args, "reel_id")
        review_mode = str(args.get("review") or "require").strip().lower()
        if review_mode not in ("require", "skip"):
            raise ValueError("review must be 'require' or 'skip'")
        return await _render_reel_impl(
            args["reel_id"], review_mode, bool(args.get("force", False)),
            auto_plan=bool(args.get("auto_plan", True)),
        )
    if name == "publish_reel":
        _mcp_require(args, "reel_id")
        raw_p = args.get("platforms")
        plist = None
        if isinstance(raw_p, list) and raw_p:
            plist = [str(x).strip().lower() for x in raw_p if str(x).strip()]
        elif isinstance(raw_p, str) and raw_p.strip() and raw_p.strip().lower() != "all":
            plist = [x.strip().lower() for x in raw_p.split(",") if x.strip()]
        return await _publish_reel_impl(
            args["reel_id"],
            plist,
            force=bool(args.get("force", False)),
            async_mode=bool(args.get("async", True)),
        )
    if name == "reset_reel":
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        keep_list = _normalize_reset_keep(args.get("keep"))
        archive = bool(args.get("archive", True))
        confirm = args.get("confirm") is True
        if not confirm:
            manifest = await asyncio.to_thread(_collect_reset_plan, slug, keep_list)
            return {
                "dry_run": True,
                "confirm_required": True,
                "archive": archive,
                "error": "Confirmation required: resend with confirm=true to execute reset.",
                "manifest": manifest,
            }
        return await asyncio.to_thread(_execute_reel_reset_sync, slug, keep_list, archive)
    if name == "restore_reel":
        _mcp_require(args, "reel_id", "reset_id")
        slug = _sanitize_reel_id(args["reel_id"])
        files = args.get("files") if isinstance(args.get("files"), list) else None
        return await asyncio.to_thread(_restore_reel_sync, slug, str(args["reset_id"]), files)
    if name == "list_reset_files":
        _mcp_require(args, "reel_id", "reset_id")
        slug = _sanitize_reel_id(args["reel_id"])
        return await asyncio.to_thread(_list_reset_files_sync, slug, str(args["reset_id"]))
    if name == "read_reset_file":
        _mcp_require(args, "reel_id", "reset_id", "path")
        slug = _sanitize_reel_id(args["reel_id"])
        return await asyncio.to_thread(_read_reset_file_sync, slug, str(args["reset_id"]), str(args["path"]))
    if name == "review_reel":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(
            reel_review.run_review,
            _sanitize_reel_id(args["reel_id"]),
            bool(args.get("strict", False)),
        )
    if name == "get_queue":
        return await api_get_queue()
    if name == "cancel_job":
        _mcp_require(args, "job_id")
        return await api_cancel_queue_job(str(args["job_id"]))
    raise KeyError(f"Unknown tool: {name}")


MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
    "2026-07-28",
)


def _mcp_origin_forbidden(request: Request) -> Optional[Response]:
    """Reject cross-origin browser requests (MCP DNS-rebinding protection)."""
    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        return None
    allowed = {
        value.strip().rstrip("/")
        for value in (os.environ.get("REELS_ALLOWED_ORIGINS") or "").split(",")
        if value.strip()
    }
    try:
        origin_host = (urlparse(origin).hostname or "").lower()
    except Exception:
        origin_host = ""
    host_header = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    request_host = host_header.split(",")[0].split(":")[0].strip().lower()
    if origin.rstrip("/") in allowed or (origin_host and origin_host == request_host):
        return None
    return Response(
        content=json.dumps({
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Forbidden origin"},
        }),
        status_code=403,
        media_type="application/json",
    )


def _mcp_version_error(request: Request) -> Optional[Response]:
    """Reject unsupported MCP-Protocol-Version values (Streamable HTTP spec)."""
    version = (request.headers.get("mcp-protocol-version") or "").strip()
    if version and version not in MCP_SUPPORTED_PROTOCOL_VERSIONS:
        return Response(
            content=json.dumps({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": f"Unsupported MCP-Protocol-Version: {version}"},
            }),
            status_code=400,
            media_type="application/json",
        )
    return None


def _mcp_rpc_error(req_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def _mcp_handle_message(message: Any) -> Optional[dict]:
    """Handle one JSON-RPC message. Returns None for notifications/client responses."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _mcp_rpc_error(None, -32600, "Invalid Request")

    method = message.get("method")
    req_id = message.get("id")

    # Client responses (e.g. sampling/elicitation results) need no reply.
    if method is None:
        return None
    # Notifications (notifications/initialized, notifications/cancelled, ...) get 202.
    # Tolerate a stray id from non-compliant clients.
    if isinstance(method, str) and method.startswith("notifications/"):
        return None
    if "id" not in message:
        return None
    if not isinstance(method, str):
        return _mcp_rpc_error(req_id, -32600, "Invalid Request")

    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _mcp_rpc_error(req_id, -32602, "Invalid params")

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "").strip()
        version = requested if requested in MCP_SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "reels-studio-mcp", "version": "2.1.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SPEC}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not tool_name:
            return _mcp_rpc_error(req_id, -32602, "Missing tool name")
        if not isinstance(tool_args, dict):
            return _mcp_rpc_error(req_id, -32602, "Tool arguments must be an object")

        try:
            out = await _dispatch_mcp_tool(tool_name, tool_args)
        except KeyError as exc:
            return _mcp_rpc_error(req_id, -32602, str(exc.args[0]))
        except ValueError as exc:
            return _mcp_rpc_error(req_id, -32602, str(exc))
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
            }

        if isinstance(out, Response):
            text = out.body.decode("utf-8", errors="replace")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": out.status_code >= 400},
            }
        is_error = isinstance(out, dict) and set(out.keys()) == {"error"}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                "isError": is_error,
            },
        }

    return _mcp_rpc_error(req_id, -32601, f"Method not found: {method}")


def _mcp_server_info_payload(request: Request):
    for guard in (_mcp_origin_forbidden(request), _mcp_version_error(request)):
        if guard is not None:
            return guard
    # MCP clients open the optional server->client SSE stream with this GET.
    # This server is POST-only, so the spec requires 405 (not a JSON body).
    # Also return 405 to JSON-accepting clients so they never try to parse the
    # human-readable info document as a JSON-RPC message.
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept or "application/json" in accept:
        return Response(status_code=405, headers={"Allow": "POST"})
    return {
        "name": "reels-studio-mcp",
        "version": "2.2.0",
        "transport": "streamable-http (POST-only)",
        "protocol_versions": list(MCP_SUPPORTED_PROTOCOL_VERSIONS),
        "endpoint": "/reels/mcp",
        "auth": "REELS_API_KEY via Authorization: Bearer <key> or X-Api-Key: <key>",
        "visual_aspect_policy": SERVER_CAPABILITIES.get("visual_aspect_policy"),
        "mcp_image_upload": SERVER_CAPABILITIES.get("mcp_image_upload"),
        "tools": [t["name"] for t in MCP_TOOLS_SPEC],
    }


@router.post("/reels/mcp")
async def mcp_jsonrpc_endpoint(request: Request):
    for guard in (_mcp_origin_forbidden(request), _mcp_version_error(request)):
        if guard is not None:
            return guard

    try:
        payload = await request.json()
    except Exception:
        return Response(
            content=json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}),
            status_code=400,
            media_type="application/json",
        )

    if isinstance(payload, list):
        if not payload:
            return Response(
                content=json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}),
                status_code=400,
                media_type="application/json",
            )
        responses = [out for out in [await _mcp_handle_message(m) for m in payload] if out is not None]
        if not responses:
            return Response(status_code=202)
        return Response(content=json.dumps(responses, ensure_ascii=False), media_type="application/json")

    out = await _mcp_handle_message(payload)
    if out is None:
        return Response(status_code=202)
    return Response(content=json.dumps(out, ensure_ascii=False), media_type="application/json")


# ---------------------------------------------------------------- Flow JSON
@router.get("/reels/api/flow-json/guide")
async def flow_json_guide():
    """Canonical Flow JSON prompt guide (same payload as the MCP tool)."""
    import flow_json_prompt as _fj
    return JSONResponse(_fj.guide_payload())


@router.post("/reels/api/flow-json/validate")
async def flow_json_validate(request: Request):
    """Validate a Flow JSON prompt before spending a generation."""
    import flow_json_prompt as _fj
    try:
        body = await request.json()
    except Exception:
        body = {}
    prompt = body.get("prompt") if isinstance(body, dict) else None
    res = _fj.validate_flow_json_prompt(prompt)
    return JSONResponse({"ok": bool(res.get("valid")), **res})


@router.post("/reels/api/flow-json/build")
async def flow_json_build(request: Request):
    """Build a band-compliant Flow JSON plate prompt."""
    import flow_json_prompt as _fj
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    prompt = _fj.build_flow_json_prompt(
        str(body.get("schema") or "B"),
        title=str(body.get("title") or ""),
        cta=str(body.get("cta") or ""),
        subject=str(body.get("subject") or ""),
        ground=str(body.get("ground") or ""),
        sky=str(body.get("sky") or ""),
    )
    return JSONResponse({"ok": True, "prompt": prompt,
                         "validation": _fj.validate_flow_json_prompt(prompt)})
