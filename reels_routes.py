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
import hashlib
import html as _html
import json
import mimetypes
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import uuid
import tempfile
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

import artcraft_renderer
import auto_plan
import bgm_catalog
import channels
channels.ensure_channels_initialized()
import motion_lane_renderer
import chrome_overlay_renderer
import flow_media
import gpu_preprocess
import job_queue
import web_push
job_queue.queue.add_listener(web_push.notify_job_event)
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
ARTCRAFT_DIR = os.path.join(UPLOADS_BASE, "artcraft")
HANDWRITING_DIR = os.path.join(UPLOADS_BASE, "handwriting")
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


_REEL_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}$")


RESERVED_REEL_IDS = frozenset({
    "channels",
    "dashboard",
    "list",
    "queue",
    "libraries",
    "catalog",
    "docs",
    "settings",
    "copy-motion",
    "ui",
    "mcp",
    "api",
    "files",
    "templates-assets",
    "bgm",
    "sfx",
    "fonts",
    "vectors",
})


def _validate_reel_id(raw: str) -> str:
    """Validate reel_id strictly (reject spaces/special chars and reserved route segments)."""
    text = str(raw or "").strip()
    if not text or not _REEL_ID_RE.fullmatch(text):
        raise ValueError(
            f"Invalid reel_id {raw!r}: must match ^[a-zA-Z0-9][a-zA-Z0-9_-]{{0,80}}$ "
            "(letters, digits, hyphens, underscores only; no spaces or special characters)."
        )
    slug = text.lower()
    if slug in RESERVED_REEL_IDS:
        raise ValueError(
            f"Reserved reel_id {slug!r}: cannot use a reserved studio route segment "
            f"({', '.join(sorted(RESERVED_REEL_IDS))})."
        )
    return slug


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


def _render_page(
    filename: str,
    status_code: int = 200,
    replacements: Optional[Dict[str, str]] = None,
) -> HTMLResponse:
    """Serve an HTML template with the shared studio shell injected."""
    page = _read_text_safe(os.path.join(TEMPLATE_DIR, filename))
    if not page:
        return HTMLResponse("<h1>Template not found</h1>", status_code=404)
    shell = _read_text_safe(os.path.join(UI_DIR, "shell.html"))
    html_body = page.replace("<!-- @shell -->", shell)
    if 'rel="manifest"' not in html_body and "</head>" in html_body:
        html_body = html_body.replace(
            "</head>",
            '  <link rel="manifest" href="/reels/manifest.webmanifest">\n</head>',
            1,
        )
    if replacements:
        for key, val in replacements.items():
            html_body = html_body.replace(key, val)
    return HTMLResponse(
        html_body,
        status_code=status_code,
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


def _normalize_editor(raw: Any) -> str:
    val = str(raw or "").strip()
    if any(ord(c) < 32 for c in val):
        raise ValueError("editor must not contain control characters")
    if len(val) > 64:
        raise ValueError("editor must be at most 64 characters")
    return val


def _extract_header_editor(request: Optional[Request]) -> str:
    if request is None:
        return ""
    return (request.headers.get("X-Reel-Editor") or request.headers.get("X-Editor") or "").strip()


def _extract_header_channel(request: Optional[Request]) -> str:
    if request is None:
        return ""
    return (request.headers.get("X-Reel-Channel") or request.headers.get("X-Channel-Id") or "").strip().lower()


def _resolve_request_scoped_channel(request: Optional[Request]) -> Optional[str]:
    if request is None:
        return None
    state = getattr(request, "state", None)
    if state is None:
        return None
    cid = getattr(state, "scoped_channel_id", None)
    return str(cid).strip().lower() if cid else None


def _channel_forbidden_response(message: str) -> Response:
    return Response(
        content=json.dumps({"error": message, "code": "CHANNEL_FORBIDDEN"}),
        status_code=403,
        media_type="application/json",
    )


def _channel_err_response(exc: Exception) -> Response:
    if isinstance(exc, channels.ChannelError):
        body = {"error": exc.message, "code": exc.code}
        if exc.extra:
            body.update(exc.extra)
        return Response(content=json.dumps(body, ensure_ascii=False), status_code=exc.status_code, media_type="application/json")
    return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


def _reel_channel_id_from_meta(meta: Dict[str, Any]) -> str:
    return str(meta.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID


def _channel_profile_safe(channel_id: Optional[str]) -> Dict[str, Any]:
    cid = str(channel_id or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    try:
        return channels.get_channel(cid)
    except Exception:
        return {
            "channel_id": cid,
            "display_name": cid.title(),
            "short_label": cid.upper()[:10],
            "accent_color": "#F59E0B",
            "language": "ar",
            "rtl": True,
            "topic_summary": "",
            "target_audience": "",
            "tone_guidelines": "",
            "bgm_style_rule": "",
            "brand_theme": "",
            "brand_handle": "",
            "brand_subtext": "",
            "website_url": "",
            "handles": {p: "" for p in channels.ALL_PLATFORMS},
            "enabled_platforms": dict(channels.DEFAULT_ENABLED_PLATFORMS),
            "youtube_defaults": {"category_id": "27", "privacy": "public", "default_tags": [], "made_for_kids": False, "default_language": "ar", "expected_youtube_channel_id": ""},
            "prompts": {"thumb_prompt_prefix": "", "post_prompt_prefix": ""},
        }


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


def _plan_archived_snippets_error(plan_obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return a structured rejection when a candidate edit_plan references an archived custom snippet."""
    if not isinstance(plan_obj, dict):
        return None
    archived = snippet_catalog.find_archived_snippets(plan_obj.get("snippets") or [])
    if not archived:
        return None
    ids = [a["id"] for a in archived]
    return {
        "error": (
            f"LIBRARY_ITEM_ARCHIVED: edit_plan.json uses {len(archived)} archived snippet(s): "
            f"{', '.join(ids)}. Restore them via restore_library_item or replace them before saving."
        ),
        "reason_code": "LIBRARY_ITEM_ARCHIVED",
        "archived": archived,
    }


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
    channel_id = _reel_channel_id_from_meta(meta)
    ch_profile = _channel_profile_safe(channel_id)
    enabled_map = dict(ch_profile.get("enabled_platforms") or channels.DEFAULT_ENABLED_PLATFORMS)
    allowed_for_fmt = publish_all.ALL_LONG_PLATFORMS if fmt_norm == "long" else publish_all.ALL_REEL_PLATFORMS
    enabled_for_fmt = [p for p in allowed_for_fmt if bool(enabled_map.get(p, False))]
    default_pub_platforms = ",".join(enabled_for_fmt)
    all_pub = bool(enabled_for_fmt) and all(bool(str(meta.get(f"{p}_url") or "").strip()) for p in enabled_for_fmt)
    any_pub = any(bool(str(meta.get(f"{p}_url") or "").strip()) for p in publish_all.ALL_REEL_PLATFORMS)
    partial_pub = bool((status == "published" or any_pub) and not all_pub)

    try:
        ref_mtime = os.path.getmtime(mpath if os.path.isfile(mpath) else rdir)
        fallback_ts = datetime.fromtimestamp(ref_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        fallback_ts = ""

    return {
        "reel_id": reel_id,
        "channel_id": channel_id,
        "channel_name": ch_profile.get("display_name", channel_id),
        "channel_language": ch_profile.get("language", "ar"),
        "channel_accent": ch_profile.get("accent_color", "#F59E0B"),
        "enabled_platforms": enabled_map,
        "editor": str(meta.get("editor") or "").strip(),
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
        "bgm_segments": meta.get("bgm_segments") or [],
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
        "created_at": meta.get("created_at") or fallback_ts,
        "updated_at": meta.get("updated_at") or fallback_ts,
        "render_job": _overlay_live_job(meta.get("render_job")),
        "publish_job": _overlay_live_job(meta.get("publish_job")),
        "prompt_version": int(meta.get("prompt_version") or 1),
        "prompt_dirty": bool(meta.get("prompt_dirty", False)),
        "locked": all_pub,
        "all_platforms_published": all_pub,
        "partially_published": partial_pub,
        "render_lane": str(meta.get("render_lane") or "").strip(),
        "motion_style": str(meta.get("motion_style") or "").strip(),
        "motion_qa": meta.get("motion_qa"),
        "scenes": list(meta.get("scenes") or []) if isinstance(meta.get("scenes"), list) else [],
        "assets": assets,
    }
    try:
        import tester_reviews as _tr
        rev_sum = _tr.get_review_summary(reel_id, reels_dir=REELS_BASE)
        out_meta["open_recommendations_count"] = rev_sum["open_recommendations_count"]
        out_meta["latest_verdict"] = rev_sum["latest_verdict"]
        out_meta["latest_score"] = rev_sum["latest_score"]
        out_meta["review_count"] = rev_sum["review_count"]
    except Exception:
        out_meta["open_recommendations_count"] = 0
        out_meta["latest_verdict"] = ""
        out_meta["latest_score"] = None
        out_meta["review_count"] = 0
    try:
        import agent_tasks as _at
        out_meta["open_tasks_count"] = _at.count_open_tasks_for_reel(reel_id)
    except Exception:
        out_meta["open_tasks_count"] = 0
    return out_meta


def _save_meta(reel_id: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    rdir = _reel_dir(reel_id)
    os.makedirs(rdir, exist_ok=True)
    clean = {k: v for k, v in meta.items() if k != "assets"}
    clean["reel_id"] = reel_id
    clean["updated_at"] = _now_iso()
    with open(_meta_path(reel_id), "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    return _load_meta(reel_id)


class ReelLockedError(PermissionError):
    """Raised when an operation attempts to modify a locked reel."""

    def __init__(self, reel_id: str, message: Optional[str] = None):
        self.reel_id = reel_id
        self.message = message or (
            f"Reel '{reel_id}' is locked because it is published on all platforms."
        )
        super().__init__(self.message)


def _is_all_platforms_published(meta: Dict[str, Any]) -> bool:
    fmt_norm = _normalize_format(meta.get("format"))
    channel_id = _reel_channel_id_from_meta(meta)
    ch_profile = _channel_profile_safe(channel_id)
    enabled_map = ch_profile.get("enabled_platforms") or channels.DEFAULT_ENABLED_PLATFORMS
    allowed = publish_all.ALL_LONG_PLATFORMS if fmt_norm == "long" else publish_all.ALL_REEL_PLATFORMS
    required_pub = [p for p in allowed if bool(enabled_map.get(p, False))]
    if not required_pub:
        return False
    return all(bool(str(meta.get(f"{p}_url") or "").strip()) for p in required_pub)


def _is_reel_locked(reel_id: str) -> bool:
    slug = _sanitize_reel_id(reel_id)
    if not os.path.isdir(_reel_dir(slug)):
        return False
    return _is_all_platforms_published(_load_meta(slug))


def _locked_response(reel_id: str, message: Optional[str] = None) -> Response:
    msg = message or (
        f"Reel '{reel_id}' is locked because it is published on all platforms."
    )
    return Response(
        content=json.dumps({
            "error": msg,
            "code": "REEL_LOCKED",
            "reel_id": reel_id,
            "locked": True,
        }),
        status_code=423,
        media_type="application/json",
    )


def _assert_reel_unlocked(reel_id: str) -> str:
    slug = _sanitize_reel_id(reel_id)
    if _is_reel_locked(slug):
        raise ReelLockedError(slug)
    return slug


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
async def reels_dashboard_page(view: Optional[str] = None):
    if view:
        v = view.strip().lower()
        if v == "bgm":
            return RedirectResponse("/reels/libraries#bgm", status_code=302)
        if v == "fonts":
            return RedirectResponse("/reels/libraries#fonts", status_code=302)
        if v == "templates":
            return RedirectResponse("/reels/libraries#motion", status_code=302)
    return _render_page("dashboard.html")


@router.get("/reels/dashboard", response_class=HTMLResponse)
async def reels_dashboard_overview_page():
    return _render_page("dashboard.html")


@router.get("/reels/list", response_class=HTMLResponse)
@router.get("/reels/list/", response_class=HTMLResponse)
async def reels_list_page():
    return _render_page("reels.html")


@router.get("/videos")
@router.get("/videos/")
async def videos_redirect_page():
    return RedirectResponse("/reels/list?format=long", status_code=302)


@router.get("/reels/queue", response_class=HTMLResponse)
async def reels_queue_page():
    return _render_page("queue.html")


@router.get("/reels/agents", response_class=HTMLResponse)
async def reels_agents_page():
    return _render_page("agents.html")


@router.get("/reels/libraries", response_class=HTMLResponse)
async def reels_libraries_page():
    return _render_page("libraries.html")


@router.get("/reels/docs", response_class=HTMLResponse)
async def reels_docs_page():
    return _render_page("docs.html")


@router.get("/reels/catalog")
async def reels_catalog_page():
    return RedirectResponse("/reels/libraries#snippets", status_code=302)


@router.get("/reels/settings", response_class=HTMLResponse)
async def reels_settings_page():
    return _render_page("settings.html")


@router.get("/reels/copy-motion")
async def reels_copy_motion_removed():
    return Response(content='{"error":"Copy Motion has been removed"}', status_code=404, media_type="application/json")


@router.get("/reels/sw.js")
async def api_serve_service_worker():
    target = os.path.join(UI_DIR, "sw.js")
    if os.path.isfile(target):
        return FileResponse(
            target,
            media_type="application/javascript",
            headers={
                "Cache-Control": "no-cache",
                "Service-Worker-Allowed": "/",
            },
        )
    return Response(content='{"error":"Service worker not found"}', status_code=404, media_type="application/json")


@router.get("/reels/manifest.webmanifest")
async def api_serve_webmanifest():
    manifest = {
        "name": "Taaraf Studio",
        "short_name": "Taaraf",
        "description": "Reels & Shorts Studio — AI production queue and review workspace",
        "start_url": "/reels",
        "scope": "/",
        "display": "standalone",
        "background_color": "#08101d",
        "theme_color": "#08101d",
        "icons": [
            {
                "src": "/reels/ui/favicon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            }
        ],
    }
    return JSONResponse(
        content=manifest,
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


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
    try:
        slug = _validate_reel_id(reel_id)
    except ValueError:
        slug = ""
    if not slug or not os.path.isdir(_reel_dir(slug)):
        return _render_page(
            "not_found.html",
            status_code=404,
            replacements={"<!-- @reel_id -->": _html.escape(reel_id)},
        )
    return _render_page("reel_detail.html")


# ==================== API ENDPOINTS (API KEY PROTECTED) ====================

@router.get("/reels/api/list")
async def api_list_reels(
    request: Request = None,
    format: Optional[str] = None,
    status: Optional[str] = None,
    editor: Optional[str] = None,
    channel_id: Optional[str] = None,
    sort: Optional[str] = None,
    dir: Optional[str] = None,
):
    scoped_cid = _resolve_request_scoped_channel(request)
    filter_fmt = _normalize_format(format) if format and format.strip() else None
    filter_status = status.strip().lower() if status and status.strip() else None
    filter_editor = editor.strip().lower() if editor and editor.strip() else None
    req_channel = channel_id.strip().lower() if channel_id and channel_id.strip() else None
    if req_channel in ("all", "*"):
        req_channel = None
    if scoped_cid:
        if req_channel and req_channel != scoped_cid:
            return _channel_forbidden_response(
                f"Scoped key for channel '{scoped_cid}' cannot list channel '{req_channel}'."
            )
        filter_channel = scoped_cid
    else:
        filter_channel = req_channel
    reels = []
    counts = {
        "draft": 0, "ready": 0, "rendered": 0, "scheduled": 0,
        "published": 0, "partially_published": 0, "all_published": 0,
    }
    editors_set = set()
    channel_counts: Dict[str, int] = {}
    if os.path.isdir(REELS_BASE):
        for entry in os.listdir(REELS_BASE):
            rdir = os.path.join(REELS_BASE, entry)
            if not os.path.isdir(rdir):
                continue
            meta = _load_meta(entry)
            mcid = _reel_channel_id_from_meta(meta)
            channel_counts[mcid] = channel_counts.get(mcid, 0) + 1
            if filter_channel and mcid != filter_channel:
                continue
            if filter_fmt and meta.get("format", "reel") != filter_fmt:
                continue
            ed = str(meta.get("editor") or "").strip()
            if ed:
                editors_set.add(ed)
            if filter_editor and ed.lower() != filter_editor:
                continue
            st = meta["status"]
            all_pub = bool(meta.get("all_platforms_published"))
            partial_pub = bool(meta.get("partially_published"))
            counts[st] = counts.get(st, 0) + 1
            if all_pub:
                counts["all_published"] += 1
            elif partial_pub:
                counts["partially_published"] += 1
            if filter_status == "all_published":
                if not all_pub:
                    continue
            elif filter_status == "partially_published":
                if not partial_pub:
                    continue
            elif filter_status and st != filter_status:
                continue
            reels.append(meta)

    sort_key = (sort or "updated").strip().lower()
    sort_dir = (dir or ("asc" if sort_key in ("title", "scheduled") else "desc")).strip().lower()
    reverse = sort_dir != "asc"
    _status_rank = {"draft": 0, "ready": 1, "rendered": 2, "scheduled": 3, "published": 4}

    if sort_key == "created":
        reels.sort(key=lambda x: (str(x.get("created_at") or ""), str(x.get("reel_id") or "")), reverse=reverse)
    elif sort_key == "views":
        reels.sort(key=lambda x: (int(x.get("youtube_views") or x.get("views") or 0), str(x.get("reel_id") or "")), reverse=reverse)
    elif sort_key == "title":
        reels.sort(key=lambda x: (str(x.get("title") or "").lower(), str(x.get("reel_id") or "")), reverse=reverse)
    elif sort_key == "scheduled":
        reels.sort(key=lambda x: (str(x.get("scheduled_at") or ("9999" if not reverse else "")), str(x.get("reel_id") or "")), reverse=reverse)
    elif sort_key == "status":
        reels.sort(key=lambda x: (_status_rank.get(str(x.get("status") or "draft"), 0), str(x.get("updated_at") or ""), str(x.get("reel_id") or "")), reverse=reverse)
    else:
        reels.sort(key=lambda x: (str(x.get("updated_at") or ""), str(x.get("created_at") or ""), str(x.get("reel_id") or "")), reverse=reverse)
    return {
        "reels": reels,
        "stats": {
            "total": len(reels),
            "counts": counts,
            "editors": sorted(editors_set),
            "channels": {scoped_cid: channel_counts.get(scoped_cid, 0)} if scoped_cid else channel_counts,
            "base_dir": REELS_BASE,
        },
    }


@router.post("/reels/api/migrate")
async def api_migrate_reels():
    migrated = migrate_existing_uploads()
    return {"status": "ok", "migrated": migrated}


@router.post("/reels/api/create")
async def api_create_reel(
    request: Request,
    reel_id: str = Form(...),
    editor: str = Form(""),
    channel_id: str = Form(""),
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
    try:
        slug = _validate_reel_id(reel_id)
    except ValueError as exc:
        code = "RESERVED_REEL_ID" if str(reel_id or "").strip().lower() in RESERVED_REEL_IDS else "INVALID_REEL_ID"
        return Response(content=json.dumps({"error": str(exc), "code": code}), status_code=400, media_type="application/json")
    rdir = _reel_dir(slug)
    if os.path.isdir(rdir) and _is_reel_locked(slug):
        return _locked_response(slug)
    raw_editor = editor.strip() or _extract_header_editor(request)
    try:
        resolved_editor = _normalize_editor(raw_editor)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    if not os.path.isdir(rdir) and not resolved_editor:
        return Response(
            content=json.dumps({
                "error": (
                    "editor is required when creating a new reel. Pass 'editor' form field or "
                    "'X-Reel-Editor' header with your agent/client name (e.g. 'claude-code', 'gemini', 'codex', 'hermes')."
                ),
                "code": "EDITOR_REQUIRED",
            }),
            status_code=400,
            media_type="application/json",
        )
    scoped_cid = _resolve_request_scoped_channel(request)
    raw_channel = (channel_id if isinstance(channel_id, str) else "").strip().lower() or _extract_header_channel(request)
    if scoped_cid and raw_channel and raw_channel != scoped_cid:
        return _channel_forbidden_response(
            f"Scoped key for channel '{scoped_cid}' cannot create or modify reels in channel '{raw_channel}'."
        )
    if os.path.isdir(rdir):
        existing_meta_check = _load_meta(slug)
        existing_cid = _reel_channel_id_from_meta(existing_meta_check)
        if scoped_cid and existing_cid != scoped_cid:
            return _channel_forbidden_response(
                f"Reel '{slug}' belongs to channel '{existing_cid}', not '{scoped_cid}'."
            )
        resolved_channel = existing_cid
    else:
        resolved_channel = raw_channel or (scoped_cid or "")
        if not resolved_channel:
            avail = [c["channel_id"] for c in channels.list_channels()]
            return Response(
                content=json.dumps({
                    "error": (
                        "channel_id is required when creating a new reel. Pass 'channel_id' form field "
                        "or 'X-Reel-Channel' header (or use a channel-scoped API key)."
                    ),
                    "code": "CHANNEL_REQUIRED",
                    "available_channels": avail,
                }),
                status_code=400,
                media_type="application/json",
            )
        try:
            resolved_channel = channels.sanitize_channel_id(resolved_channel)
            channels.get_channel(resolved_channel)
        except channels.ChannelError as exc:
            return _channel_err_response(exc)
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
    is_new_reel = not os.path.isdir(rdir)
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
    if is_new_reel or not existing.get("channel_id"):
        existing["channel_id"] = resolved_channel
    if resolved_editor:
        existing["editor"] = resolved_editor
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
        ("bgm_offset_sec", bgm_offset_sec),
        ("cover_mode", cover_mode),
        ("hook_line1", hook_line1),
        ("hook_line2", hook_line2),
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
    if publish_mode is not None and str(publish_mode).strip() != "":
        try:
            existing["publish_mode"] = publish_all.normalize_publish_mode(publish_mode)
        except ValueError as exc:
            return Response(content=json.dumps({"error": str(exc), "code": "INVALID_PUBLISH_MODE"}), status_code=400, media_type="application/json")
    if bgm_track is not None and bgm_track.strip() != "":
        try:
            existing["bgm_track"] = bgm_catalog.validate_bgm_track(bgm_track)
        except ValueError as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    existing["format"] = _normalize_format(format if format.strip() else existing.get("format"))
    if background_source.strip():
        existing["background_source"] = _normalize_background_source(background_source)
    if existing.get("status") not in ("published", "scheduled"):
        existing["status"] = ""  # recompute from assets
    saved = _save_meta(slug, existing)
    if is_new_reel:
        web_push.notify_reel_created(
            slug,
            title=saved.get("title", ""),
            editor=resolved_editor,
            fmt=saved.get("format", "reel"),
        )

    return {
        "status": "ok",
        "reel_id": slug,
        "page_url": f"/reels/{slug}",
        "reel": saved,
    }


BGM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "bgm")

from reels_media_routes import (
    BGM_DIR, FONTS_DIR, CUSTOM_FONTS_DIR, BUILTIN_FONT_MAP,
    _list_fonts_catalog, api_list_bgm, api_upload_bgm, api_patch_bgm,
    api_serve_bgm, api_delete_bgm, api_list_fonts, api_upload_font,
    api_serve_font, api_delete_font, api_catalog_categories,
    api_catalog_search, api_catalog_snippet_recipes,
    api_list_custom_snippets, api_register_custom_snippet,
    api_delete_custom_snippet,
    router as _media_router,
)
from reels_capabilities import (
    STUDIO_VERSION, TEMPLATES_CATALOG, SERVER_CAPABILITIES,
    CAPTION_FONT_VARIANTS, CAPTION_TEMPLATES, COVER_PROMPT_TEMPLATES, ART_STYLES,
    api_list_templates, api_server_capabilities, api_system_manifest,
    router as _capabilities_router,
)

# Register media & capability routes BEFORE /reels/api/{reel_id} wildcard routes
router.routes.extend(_capabilities_router.routes)
router.routes.extend(_media_router.routes)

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


def _load_prompt_settings(channel_id: Optional[str] = None) -> Dict[str, str]:
    cid = str(channel_id or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    try:
        ch = channels.get_channel(cid)
        prompts = ch.get("prompts") or {}
        return {
            "thumb_prompt_prefix": str(prompts.get("thumb_prompt_prefix") or ""),
            "post_prompt_prefix": str(prompts.get("post_prompt_prefix") or ""),
        }
    except Exception:
        pass
    defaults = {
        "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
        "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
    }
    if cid == channels.DEFAULT_CHANNEL_ID:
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


def _save_prompt_settings(data: Dict[str, Any], channel_id: Optional[str] = None) -> Dict[str, str]:
    cid = str(channel_id or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    cur = _load_prompt_settings(cid)
    if "thumb_prompt_prefix" in data and data["thumb_prompt_prefix"] is not None:
        cur["thumb_prompt_prefix"] = str(data["thumb_prompt_prefix"]).strip()
    if "post_prompt_prefix" in data and data["post_prompt_prefix"] is not None:
        cur["post_prompt_prefix"] = str(data["post_prompt_prefix"]).strip()
    try:
        channels.update_channel(cid, {"prompts": cur})
    except Exception:
        if cid == channels.DEFAULT_CHANNEL_ID:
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
    "LIBRARY_ITEM_ARCHIVED": "This custom_snippet, custom_motion_template, or motion_style is temporarily archived. Replace it with an active item or call restore_library_item before saving a new plan.",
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
    ch_id = _reel_channel_id_from_meta(meta)
    ch_profile = _channel_profile_safe(ch_id)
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
        "channel_id": ch_id,
        "channel": {
            "channel_id": ch_profile.get("channel_id", ch_id),
            "display_name": ch_profile.get("display_name", ch_id),
            "language": ch_profile.get("language", "ar"),
            "rtl": bool(ch_profile.get("rtl", True)),
            "topic_summary": ch_profile.get("topic_summary", ""),
            "target_audience": ch_profile.get("target_audience", ""),
            "tone_guidelines": ch_profile.get("tone_guidelines", ""),
            "bgm_style_rule": ch_profile.get("bgm_style_rule", ""),
            "brand_theme": ch_profile.get("brand_theme", ""),
            "brand_handle": ch_profile.get("brand_handle", ""),
            "brand_subtext": ch_profile.get("brand_subtext", ""),
            "website_url": ch_profile.get("website_url", ""),
            "enabled_platforms": ch_profile.get("enabled_platforms") or {},
            "youtube_defaults": ch_profile.get("youtube_defaults") or {},
            "prompts": ch_profile.get("prompts") or {},
        },
        "editor": meta.get("editor", ""),
        "reel": {
            "channel_id": ch_id,
            "editor": meta.get("editor", ""),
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
        or _plan_archived_snippets_error(plan_obj)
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
    all_reason_codes = {f["code"] for f in plan_failures}
    if isinstance(precheck, dict) and precheck.get("reason_code"):
        pcode = str(precheck["reason_code"])
        all_reason_codes.add(pcode)
        if not any(f.get("code") == pcode for f in plan_failures):
            plan_failures.insert(0, {
                "check": "schema_precheck",
                "code": pcode,
                "detail": precheck.get("error") or pcode,
                "phase": "plan",
                "hint": _REASON_CODE_HINTS.get(pcode) or f"No documented hint for {pcode}: read the check detail, fix the offending field, and validate again.",
            })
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
        "reason_codes": sorted(all_reason_codes),
        "next": (
            "Fix the failures[].code entries and validate again."
            if blocking else
            "Plan passes the gate. Save it with POST /reels/api/{reel_id}/edit-plan, then render."
        ),
    }


@router.get("/reels/api/channels")
async def api_list_channels(request: Request = None):
    import youtube_upload as _yt
    scoped_cid = _resolve_request_scoped_channel(request)
    rows = []
    for ch in channels.list_channels():
        cid = ch["channel_id"]
        if scoped_cid and cid != scoped_cid:
            continue
        item = dict(ch)
        item["youtube_auth"] = _yt.get_auth_status(cid)
        item["meta_configured"] = os.path.isfile(
            os.path.join(channels.channel_creds_dir(cid), "meta_token.json")
        ) or (cid == channels.DEFAULT_CHANNEL_ID and os.path.isfile(os.path.join(channels.CREDS_DIR, "meta_token.json")))
        rows.append(item)
    return {"channels": rows, "default_channel_id": channels.DEFAULT_CHANNEL_ID}


@router.post("/reels/api/channels")
async def api_create_channel(request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return _channel_forbidden_response("Scoped channel keys cannot create new channels.")
    try:
        body = await request.json()
        ch = channels.create_channel(body)
        import youtube_upload as _yt
        ch["youtube_auth"] = _yt.get_auth_status(ch["channel_id"])
        return JSONResponse({"status": "ok", "channel": ch}, status_code=201)
    except Exception as exc:
        return _channel_err_response(exc)


@router.get("/reels/api/channels/{channel_id}")
async def api_get_channel(channel_id: str, request: Request = None):
    scoped_cid = _resolve_request_scoped_channel(request)
    try:
        cid = channels.sanitize_channel_id(channel_id)
        if scoped_cid and cid != scoped_cid:
            return _channel_forbidden_response(f"Scoped key for '{scoped_cid}' cannot access channel '{cid}'.")
        ch = channels.get_channel(cid)
        import youtube_upload as _yt
        ch["youtube_auth"] = _yt.get_auth_status(cid)
        ch["meta_configured"] = os.path.isfile(
            os.path.join(channels.channel_creds_dir(cid), "meta_token.json")
        ) or (cid == channels.DEFAULT_CHANNEL_ID and os.path.isfile(os.path.join(channels.CREDS_DIR, "meta_token.json")))
        return ch
    except Exception as exc:
        return _channel_err_response(exc)


def _channel_identity_warnings(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    cid = _reel_channel_id_from_meta(meta)
    try:
        doc = channels.get_channel_identity(cid)
        channels.validate_channel_identity(doc, cid)
        return []
    except channels.ChannelError as exc:
        if exc.code == "IDENTITY_NOT_FOUND":
            return [{
                "code": "IDENTITY_MISSING",
                "channel_id": cid,
                "message": f"No identity document registered for channel '{cid}' (GET /reels/api/channels/{cid}/identity). Render proceeded.",
            }]
        return [{
            "code": "IDENTITY_INVALID",
            "channel_id": cid,
            "message": f"Identity document for channel '{cid}' is invalid ({exc.message}). Render proceeded.",
        }]
    except Exception as exc:
        return [{
            "code": "IDENTITY_INVALID",
            "channel_id": cid,
            "message": f"Identity document for channel '{cid}' could not be checked ({exc}). Render proceeded.",
        }]


def _channel_publishing_warnings(channel_id: str, is_schedule: bool) -> List[Dict[str, Any]]:
    if not is_schedule:
        return []
    try:
        doc = channels.get_channel_identity(channel_id)
    except Exception:
        return []
    if str(doc.get("publishing") or "").strip().lower() == "manual":
        return [{
            "code": "PUBLISHING_MANUAL_ADVISORY",
            "channel_id": channel_id,
            "message": f"Channel '{channel_id}' identity sets publishing='manual' — confirm explicit per-reel user approval before the scheduled publish time.",
        }]
    return []


def _identity_err_response(exc: Exception) -> Response:
    if isinstance(exc, channels.ChannelError):
        body = {"error": exc.message, "error_code": exc.code, **exc.extra}
        return Response(content=json.dumps(body, ensure_ascii=False), status_code=exc.status_code, media_type="application/json")
    return _channel_err_response(exc)


@router.get("/reels/api/channels/{channel_id}/identity")
@router.get("/channels/{channel_id}/identity")
async def api_get_channel_identity(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    try:
        cid = channels.sanitize_channel_id(channel_id)
        if scoped_cid and cid != scoped_cid:
            return _channel_forbidden_response(f"Scoped key for '{scoped_cid}' cannot access channel '{cid}' identity.")
        doc = channels.get_channel_identity(cid)
        raw = json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")
        etag = f'"{hashlib.sha256(raw).hexdigest()[:16]}"'
        headers = {"ETag": etag, "Cache-Control": "private, max-age=60"}
        inm = (request.headers.get("if-none-match") or "").strip()
        if inm and (inm == etag or inm.strip('"') == etag.strip('"')):
            return Response(status_code=304, headers=headers)
        return JSONResponse(doc, status_code=200, headers=headers)
    except Exception as exc:
        return _identity_err_response(exc)


@router.put("/reels/api/channels/{channel_id}/identity")
@router.put("/channels/{channel_id}/identity")
async def api_put_channel_identity(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    try:
        cid = channels.sanitize_channel_id(channel_id)
        if scoped_cid and cid != scoped_cid:
            return _channel_forbidden_response(f"Scoped key for '{scoped_cid}' cannot modify channel '{cid}' identity.")
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(
                {"error": "Invalid JSON body.", "error_code": "INVALID_IDENTITY", "field": "body"},
                status_code=422,
            )
        doc = channels.put_channel_identity(cid, body)
        return JSONResponse(doc, status_code=200)
    except Exception as exc:
        return _identity_err_response(exc)


@router.put("/reels/api/channels/{channel_id}")
async def api_update_channel(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return _channel_forbidden_response("Scoped channel keys cannot modify channel settings.")
    try:
        body = await request.json()
        allow_rebind = bool(isinstance(body, dict) and body.get("allow_rebind_youtube"))
        ch = channels.update_channel(channel_id, body, allow_rebind_youtube=allow_rebind)
        import youtube_upload as _yt
        ch["youtube_auth"] = _yt.get_auth_status(ch["channel_id"])
        return {"status": "ok", "channel": ch}
    except Exception as exc:
        return _channel_err_response(exc)


@router.delete("/reels/api/channels/{channel_id}")
async def api_delete_channel(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return _channel_forbidden_response("Scoped channel keys cannot delete channels.")
    try:
        return channels.delete_channel(channel_id, reels_dir=REELS_BASE)
    except Exception as exc:
        return _channel_err_response(exc)


@router.post("/reels/api/channels/{channel_id}/youtube/oauth/start")
async def api_channel_yt_oauth_start(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return _channel_forbidden_response("Scoped channel keys cannot start YouTube OAuth.")
    try:
        body = {}
        try:
            b = await request.json()
            if isinstance(b, dict):
                body = b
        except Exception:
            pass
        import youtube_upload as _yt
        res = _yt.start_oauth_flow(
            channel_id,
            redirect_uri=str(body.get("redirect_uri") or _yt.DEFAULT_REDIRECT_URI).strip() or _yt.DEFAULT_REDIRECT_URI,
            allow_rebind=bool(body.get("allow_rebind", False)),
        )
        return res
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc), "code": "CLIENT_SECRET_MISSING"}), status_code=400, media_type="application/json")
    except Exception as exc:
        return _channel_err_response(exc)


@router.post("/reels/api/channels/{channel_id}/youtube/oauth/complete")
async def api_channel_yt_oauth_complete(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return _channel_forbidden_response("Scoped channel keys cannot complete YouTube OAuth.")
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("JSON object required")
        import youtube_upload as _yt
        res = await asyncio.to_thread(
            _yt.complete_oauth_flow,
            channel_id,
            str(body.get("redirect_url_or_code") or body.get("code") or body.get("redirect_url") or "").strip(),
            state=(str(body.get("state") or "").strip() or None),
            allow_rebind=bool(body.get("allow_rebind", False)),
        )
        return res
    except channels.ChannelError as exc:
        return _channel_err_response(exc)
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.post("/reels/api/channels/{channel_id}/youtube/verify")
async def api_channel_yt_verify(channel_id: str, request: Request = None):
    scoped_cid = _resolve_request_scoped_channel(request)
    try:
        cid = channels.sanitize_channel_id(channel_id)
        if scoped_cid and cid != scoped_cid:
            return _channel_forbidden_response(f"Scoped key for '{scoped_cid}' cannot verify channel '{cid}'.")
        import youtube_upload as _yt
        return await asyncio.to_thread(_yt.verify_channel_token, cid, lock_if_empty=True)
    except channels.ChannelError as exc:
        return _channel_err_response(exc)
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.delete("/reels/api/channels/{channel_id}/youtube/token")
async def api_channel_yt_disconnect(channel_id: str, request: Request):
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return _channel_forbidden_response("Scoped channel keys cannot disconnect YouTube tokens.")
    try:
        import youtube_upload as _yt
        return _yt.disconnect_channel_token(channel_id)
    except Exception as exc:
        return _channel_err_response(exc)


@router.post("/reels/api/channels/{channel_id}/youtube/sync-stats")
async def api_channel_yt_sync_stats(channel_id: str, request: Request = None):
    scoped_cid = _resolve_request_scoped_channel(request)
    days = 28
    if request is not None:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("days"):
                days = int(body["days"])
        except Exception:
            pass
    try:
        cid = channels.sanitize_channel_id(channel_id)
        if scoped_cid and cid != scoped_cid:
            return _channel_forbidden_response(f"Scoped key for '{scoped_cid}' cannot sync stats for channel '{cid}'.")
        import youtube_upload as _yt
        return await asyncio.to_thread(_yt.sync_channel_youtube_stats, cid, reels_dir=REELS_BASE, days=days)
    except channels.ChannelError as exc:
        return _channel_err_response(exc)
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


def _require_owner_key(request: Request) -> Optional[Response]:
    """Ensure the request was authenticated with the master REELS_API_KEY."""
    ak_info = getattr(request.state, "api_key_info", None)
    if ak_info is not None and not ak_info.get("is_master"):
        return JSONResponse(
            {
                "error": "OWNER_KEY_REQUIRED: only the master REELS_API_KEY can manage API keys.",
                "error_code": "OWNER_KEY_REQUIRED",
            },
            status_code=403,
        )
    if getattr(request.state, "agent_role", "mohamed") != "mohamed":
        return JSONResponse(
            {
                "error": "OWNER_KEY_REQUIRED: only the master REELS_API_KEY can manage API keys.",
                "error_code": "OWNER_KEY_REQUIRED",
            },
            status_code=403,
        )
    return None


@router.get("/reels/api/keys")
async def api_list_keys(request: Request):
    guard = _require_owner_key(request)
    if guard is not None:
        return guard
    import api_keys as _ak
    return {
        "keys": await asyncio.to_thread(_ak.list_keys),
        "scopes_catalog": _ak.get_scopes_catalog(),
    }


@router.post("/reels/api/keys")
async def api_issue_key(request: Request):
    guard = _require_owner_key(request)
    if guard is not None:
        return guard
    import api_keys as _ak
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"error": "Request body must be a JSON object."}, status_code=400)
    try:
        rec = await asyncio.to_thread(
            _ak.issue_key,
            str(body.get("name") or body.get("label") or ""),
            body.get("channels"),
            body.get("scopes"),
            body.get("expires_at"),
        )
        return JSONResponse(rec, status_code=201)
    except _ak.ApiKeyError as exc:
        return JSONResponse({"error": str(exc), "error_code": "INVALID_KEY_REQUEST"}, status_code=400)


@router.delete("/reels/api/keys/{key_id}")
async def api_delete_key(key_id: str, request: Request, mode: str = "delete"):
    guard = _require_owner_key(request)
    if guard is not None:
        return guard
    import api_keys as _ak
    if str(mode or "").strip().lower() == "revoke":
        ok = await asyncio.to_thread(_ak.revoke_key, key_id)
        if not ok:
            return Response(content='{"error":"Key not found"}', status_code=404, media_type="application/json")
        return {"revoked": True, "key_id": key_id}
    ok = await asyncio.to_thread(_ak.delete_key, key_id)
    if not ok:
        return Response(content='{"error":"Key not found"}', status_code=404, media_type="application/json")
    return {"deleted": True, "key_id": key_id}


@router.get("/reels/api/settings/prompts")
async def api_get_prompt_settings(channel_id: Optional[str] = None):
    cid = str(channel_id or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    return {
        "channel_id": cid,
        **_load_prompt_settings(cid),
        "defaults": {
            "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
            "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
        },
    }


@router.post("/reels/api/settings/prompts")
async def api_save_prompt_settings(request: Request, channel_id: Optional[str] = None):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"JSON object required"}', status_code=400, media_type="application/json")
    cid = str(channel_id or body.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    if body.get("reset"):
        saved = _save_prompt_settings({
            "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
            "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
        }, channel_id=cid)
    else:
        saved = _save_prompt_settings(body, channel_id=cid)
    return {
        "status": "ok",
        "channel_id": cid,
        **saved,
        "defaults": {
            "thumb_prompt_prefix": DEFAULT_THUMB_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
            "post_prompt_prefix": DEFAULT_POST_PROMPT_PREFIX if cid == channels.DEFAULT_CHANNEL_ID else "",
        },
    }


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
    scoped_cid = getattr(request.state, "scoped_channel_id", None)
    if scoped_cid is not None:
        return JSONResponse(
            {
                "error": f"CHANNEL_FORBIDDEN: scoped '{scoped_cid}' key may not create a master session.",
                "error_code": "CHANNEL_FORBIDDEN",
            },
            status_code=403,
        )
    if getattr(request.state, "agent_role", None) != "mohamed":
        return JSONResponse(
            {
                "error": "ROLE_FORBIDDEN: only the master owner key may create a studio session.",
                "error_code": "ROLE_FORBIDDEN",
            },
            status_code=403,
        )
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


# ---------- Service Control (master key only) ----------

RESTART_DELAY_SECONDS = 0.5
_restart_lock = threading.Lock()
_restart_scheduled = False


def _get_boot_info() -> Dict[str, str]:
    srv = sys.modules.get("server")
    return {
        "boot_id": str(getattr(srv, "BOOT_ID", "") or ""),
        "started_at": str(getattr(srv, "STARTED_AT", "") or ""),
    }


def _schedule_self_sigterm(delay_seconds: float = RESTART_DELAY_SECONDS) -> None:
    def _terminate() -> None:
        time.sleep(delay_seconds)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=_terminate, name="service-restart-sigterm", daemon=True).start()


@router.post("/reels/api/service/restart")
async def api_restart_service(request: Request):
    global _restart_scheduled
    agent_role = getattr(request.state, "agent_role", None)
    scoped_channel_id = getattr(request.state, "scoped_channel_id", None)
    if agent_role != "mohamed" or scoped_channel_id is not None:
        return JSONResponse(
            {
                "error": "MASTER_KEY_REQUIRED: only the master API key may restart reels-studio.service.",
                "error_code": "MASTER_KEY_REQUIRED",
            },
            status_code=403,
        )

    force = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            force = bool(body.get("force", False))
    except Exception:
        force = False

    snap = job_queue.queue.snapshot()
    running = snap.get("running") or []
    queued = snap.get("queued") or []
    if running and not force:
        summary = [
            {
                "id": j.get("id"),
                "type": j.get("type"),
                "reel_id": j.get("reel_id"),
                "status": j.get("status"),
                "message": j.get("message"),
            }
            for j in running
        ]
        return JSONResponse(
            {
                "error": f"{len(summary)} background job(s) are currently running. Pass force=true to interrupt and restart.",
                "error_code": "ACTIVE_JOBS",
                "running_jobs": summary,
                "queued_count": len(queued),
            },
            status_code=409,
        )

    with _restart_lock:
        if _restart_scheduled:
            return JSONResponse(
                {
                    "error": "A restart of reels-studio.service is already in progress.",
                    "error_code": "RESTART_IN_PROGRESS",
                },
                status_code=409,
            )
        _restart_scheduled = True

    boot = _get_boot_info()
    _schedule_self_sigterm(RESTART_DELAY_SECONDS)
    return JSONResponse(
        {
            "status": "restarting",
            "boot_id": boot["boot_id"],
            "started_at": boot["started_at"],
            "delay_seconds": RESTART_DELAY_SECONDS,
        },
        status_code=202,
    )


# ---------- Web Push Notifications ----------

@router.get("/reels/api/push/status")
async def api_push_status():
    return web_push.push_manager.get_status()


@router.post("/reels/api/push/subscribe")
async def api_push_subscribe(request: Request):
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Invalid JSON body"}', status_code=400, media_type="application/json")
    sub = body.get("subscription") if isinstance(body, dict) and "subscription" in body else body
    try:
        result = web_push.push_manager.subscribe(
            sub,
            user_agent=request.headers.get("User-Agent", ""),
        )
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    return result


@router.post("/reels/api/push/unsubscribe")
async def api_push_unsubscribe(request: Request):
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Invalid JSON body"}', status_code=400, media_type="application/json")
    endpoint = str((body or {}).get("endpoint") or "").strip() if isinstance(body, dict) else ""
    if not endpoint:
        return Response(content='{"error":"endpoint is required"}', status_code=400, media_type="application/json")
    return web_push.push_manager.unsubscribe(endpoint)


@router.post("/reels/api/push/settings")
async def api_push_settings(request: Request):
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Invalid JSON body"}', status_code=400, media_type="application/json")
    events = body.get("events") if isinstance(body, dict) and isinstance(body.get("events"), dict) else body
    try:
        updated = web_push.push_manager.update_events(events)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    return {"status": "ok", "events": updated}


@router.post("/reels/api/push/test")
async def api_push_test(request: Request):
    endpoint = None
    try:
        raw = await request.body()
        if raw:
            body = json.loads(raw)
            if isinstance(body, dict) and body.get("endpoint"):
                endpoint = str(body["endpoint"]).strip()
    except Exception:
        pass
    summary = await asyncio.to_thread(web_push.push_manager.send_test, endpoint)
    return {"status": "ok", **summary}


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


# ---------- Agent Meeting Place (Muse / Voice / Gemini / Mohamed) ----------


def _agent_role(request: Request) -> str:
    return str(getattr(request.state, "agent_role", "") or "mohamed").strip().lower()


def _agent_idem(request: Request) -> Optional[str]:
    val = (request.headers.get("Idempotency-Key") or request.headers.get("idempotency-key") or "").strip()
    return val or None


def _agent_err_response(exc: Exception) -> Response:
    import agent_tasks as _at
    if isinstance(exc, _at.AgentTaskError):
        body = {"error": str(exc), "error_code": exc.code, **exc.extra}
        return Response(content=json.dumps(body, ensure_ascii=False), status_code=exc.status_code, media_type="application/json")
    return Response(content=json.dumps({"error": str(exc)}, ensure_ascii=False), status_code=500, media_type="application/json")


def _chat_err_response(exc: Exception) -> Response:
    import agent_chat as _ac
    if isinstance(exc, _ac.AgentChatError):
        body = {"error": str(exc), "error_code": exc.code, "code": exc.code, **exc.extra}
        return Response(content=json.dumps(body, ensure_ascii=False), status_code=exc.status_code, media_type="application/json")
    return Response(content=json.dumps({"error": str(exc)}, ensure_ascii=False), status_code=500, media_type="application/json")


@router.get("/reels/api/agent-chat")
async def api_list_agent_chat(
    request: Request,
    to: Optional[str] = None,
    unread: Optional[str] = None,
    channel_id: Optional[str] = None,
    task_id: Optional[str] = None,
    reel_id: Optional[str] = None,
    since: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 50,
    wait: float = 0.0,
):
    import agent_chat as _ac
    scoped_cid = _resolve_request_scoped_channel(request)
    is_unread = str(unread or "").strip().lower() in ("1", "true", "yes")
    try:
        data = await asyncio.to_thread(
            _ac.list_messages,
            reader_role=_agent_role(request),
            to=to,
            unread=is_unread,
            channel_id=channel_id,
            scoped_channel_id=scoped_cid,
            task_id=task_id,
            reel_id=reel_id,
            since=since,
            cursor=cursor,
            limit=limit,
            wait_sec=wait,
        )
        etag = _ac.compute_etag(data)
        inm = (request.headers.get("If-None-Match") or "").strip()
        if inm and inm == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(
            content=json.dumps(data, ensure_ascii=False),
            status_code=200,
            media_type="application/json",
            headers={"ETag": etag},
        )
    except Exception as exc:
        return _chat_err_response(exc)


@router.post("/reels/api/agent-chat")
async def api_send_agent_chat(request: Request):
    import agent_chat as _ac
    try:
        body = await request.json()
        payload = body if isinstance(body, dict) else {}
        scoped_cid = _resolve_request_scoped_channel(request)
        # Sender `from` is ALWAYS derived from the authenticated key, never from payload.
        msg = await asyncio.to_thread(
            _ac.send_message,
            sender_role=_agent_role(request),
            to=str(payload.get("to") or ""),
            body=str(payload.get("body") or ""),
            channel_id=payload.get("channel_id"),
            scoped_channel_id=scoped_cid,
            task_id=payload.get("task_id"),
            reel_id=payload.get("reel_id"),
            reply_to_id=payload.get("reply_to_id"),
        )
        return Response(content=json.dumps(msg, ensure_ascii=False), status_code=201, media_type="application/json")
    except Exception as exc:
        return _chat_err_response(exc)


@router.post("/reels/api/agent-chat/read")
async def api_mark_agent_chat_read(request: Request):
    import agent_chat as _ac
    try:
        body = await request.json()
        payload = body if isinstance(body, dict) else {}
        mids = payload.get("message_ids")
        if mids is None and payload.get("id"):
            mids = [payload.get("id")]
        scoped_cid = _resolve_request_scoped_channel(request)
        result = await asyncio.to_thread(
            _ac.mark_messages_read,
            list(mids) if isinstance(mids, list) else [],
            reader_role=_agent_role(request),
            scoped_channel_id=scoped_cid,
        )
        return Response(content=json.dumps(result, ensure_ascii=False), status_code=200, media_type="application/json")
    except Exception as exc:
        return _chat_err_response(exc)


@router.delete("/reels/api/agent-chat/{message_id}")
async def api_delete_agent_chat(message_id: str, request: Request):
    import agent_chat as _ac
    try:
        scoped_cid = _resolve_request_scoped_channel(request)
        result = await asyncio.to_thread(
            _ac.delete_message,
            message_id,
            actor_role=_agent_role(request),
            scoped_channel_id=scoped_cid,
        )
        return Response(content=json.dumps(result, ensure_ascii=False), status_code=200, media_type="application/json")
    except Exception as exc:
        return _chat_err_response(exc)


# ---------------------------------------------------------------------------
# Coder Inbox — durable endpoint for agents to report errors/features/notes
# ---------------------------------------------------------------------------

_CODER_INBOX_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "coder_inbox.json")
_CODER_INBOX_LOCK = threading.Lock()
_CODER_INBOX_TYPES = ("error", "feature", "other")
_CODER_INBOX_MAX_BODY = 16000


def _load_coder_inbox_unlocked() -> List[Dict[str, Any]]:
    if not os.path.isfile(_CODER_INBOX_PATH):
        return []
    try:
        with open(_CODER_INBOX_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_coder_inbox_unlocked(items: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(_CODER_INBOX_PATH), exist_ok=True)
    tmp = f"{_CODER_INBOX_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, _CODER_INBOX_PATH)


@router.post("/reels/api/coder-inbox")
async def api_post_coder_inbox(request: Request):
    import agent_chat as _ac
    try:
        raw = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body.", "error_code": "INVALID_JSON"}, status_code=400)
    payload = raw if isinstance(raw, dict) else {}

    sender = str(payload.get("from") if payload.get("from") is not None else (payload.get("From") or "")).strip()
    if not sender:
        sender = str(_agent_role(request) or "").strip()
    if not sender or len(sender) > 80:
        return JSONResponse(
            {"error": "Field 'From' (or 'from') is required and must be 1..80 chars.", "error_code": "INVALID_FROM"},
            status_code=400,
        )

    raw_type = payload.get("type") if payload.get("type") is not None else payload.get("Type")
    msg_type = str(raw_type or "other").strip().lower()
    if msg_type not in _CODER_INBOX_TYPES:
        return JSONResponse(
            {
                "error": f"Invalid 'Type' {raw_type!r}. Allowed: {', '.join(_CODER_INBOX_TYPES)}.",
                "error_code": "INVALID_TYPE",
            },
            status_code=400,
        )

    body = str(payload.get("body") if payload.get("body") is not None else (payload.get("Body") or "")).strip()
    if not body:
        return JSONResponse(
            {"error": "Field 'Body' (or 'body') is required and must be non-empty.", "error_code": "INVALID_BODY"},
            status_code=400,
        )
    if len(body) > _CODER_INBOX_MAX_BODY:
        return JSONResponse(
            {"error": f"Body exceeds {_CODER_INBOX_MAX_BODY} chars.", "error_code": "BODY_TOO_LONG"},
            status_code=400,
        )
    for pat in _ac._SECRET_PATTERNS:
        if pat.search(body):
            return JSONResponse(
                {"error": "SECRET_DETECTED: message body appears to contain a secret/token.", "error_code": "SECRET_DETECTED"},
                status_code=400,
            )

    msg: Dict[str, Any] = {
        "id": f"ci_{uuid.uuid4().hex[:12]}",
        "to": "Coder",
        "from": sender,
        "type": msg_type,
        "body": body,
        "auth_role": str(_agent_role(request) or ""),
        "channel_id": str(payload.get("channel_id") or "").strip().lower() or None,
        "reel_id": str(payload.get("reel_id") or "").strip() or None,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "read": False,
        "read_at": None,
    }

    def _append() -> None:
        with _CODER_INBOX_LOCK:
            items = _load_coder_inbox_unlocked()
            items.append(msg)
            _save_coder_inbox_unlocked(items)

    await asyncio.to_thread(_append)
    return JSONResponse(msg, status_code=201)


@router.get("/reels/api/coder-inbox")
async def api_list_coder_inbox(
    type: Optional[str] = None,
    unread: Optional[str] = None,
    sender: Optional[str] = None,
    limit: int = 50,
):
    tf = str(type or "").strip().lower()
    if tf and tf not in _CODER_INBOX_TYPES:
        return JSONResponse(
            {"error": f"Invalid type filter {type!r}. Allowed: {', '.join(_CODER_INBOX_TYPES)}.", "error_code": "INVALID_TYPE"},
            status_code=400,
        )
    only_unread = str(unread or "").strip().lower() in ("1", "true", "yes")
    sf = str(sender or "").strip().lower()
    lim = max(1, min(200, int(limit or 50)))

    def _read() -> List[Dict[str, Any]]:
        with _CODER_INBOX_LOCK:
            items = _load_coder_inbox_unlocked()
        out = []
        for item in reversed(items):
            if tf and str(item.get("type") or "").lower() != tf:
                continue
            if only_unread and bool(item.get("read")):
                continue
            if sf and str(item.get("from") or "").lower() != sf:
                continue
            out.append(item)
            if len(out) >= lim:
                break
        return out

    messages = await asyncio.to_thread(_read)
    return JSONResponse({"to": "Coder", "count": len(messages), "messages": messages}, status_code=200)


@router.post("/reels/api/coder-inbox/{message_id}/read")
async def api_mark_coder_inbox_read(message_id: str):
    mid = str(message_id or "").strip()

    def _mark() -> Optional[Dict[str, Any]]:
        with _CODER_INBOX_LOCK:
            items = _load_coder_inbox_unlocked()
            for item in items:
                if item.get("id") == mid:
                    item["read"] = True
                    item["read_at"] = datetime.now(timezone.utc).isoformat()
                    _save_coder_inbox_unlocked(items)
                    return item
        return None

    updated = await asyncio.to_thread(_mark)
    if updated is None:
        return JSONResponse({"error": f"Message {mid!r} not found.", "error_code": "NOT_FOUND"}, status_code=404)
    return JSONResponse(updated, status_code=200)


@router.post("/reels/api/coder-inbox/{message_id}/reply")
async def api_reply_coder_inbox(message_id: str, request: Request):
    import agent_chat as _ac
    mid = str(message_id or "").strip()
    try:
        raw = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body.", "error_code": "INVALID_JSON"}, status_code=400)
    payload = raw if isinstance(raw, dict) else {}
    body = str(payload.get("body") if payload.get("body") is not None else (payload.get("Body") or "")).strip()
    if not body:
        return JSONResponse(
            {"error": "Field 'body' (or 'Body') is required and must be non-empty.", "error_code": "INVALID_BODY"},
            status_code=400,
        )
    if len(body) > _CODER_INBOX_MAX_BODY:
        return JSONResponse(
            {"error": f"Body exceeds {_CODER_INBOX_MAX_BODY} chars.", "error_code": "BODY_TOO_LONG"},
            status_code=400,
        )
    for pat in _ac._SECRET_PATTERNS:
        if pat.search(body):
            return JSONResponse(
                {"error": "SECRET_DETECTED: reply body appears to contain a secret/token.", "error_code": "SECRET_DETECTED"},
                status_code=400,
            )
    auth_role = str(_agent_role(request) or "").strip()
    raw_sender = payload.get("from") if payload.get("from") is not None else payload.get("From")
    sender = str(raw_sender or "").strip() or auth_role
    if sender.lower() == "coder" and auth_role != "mohamed":
        return JSONResponse(
            {
                "error": "SENDER_FORBIDDEN: only the master key may reply as 'Coder'.",
                "error_code": "SENDER_FORBIDDEN",
            },
            status_code=403,
        )
    reply_obj: Dict[str, Any] = {
        "id": f"cir_{uuid.uuid4().hex[:12]}",
        "from": sender[:80],
        "auth_role": auth_role,
        "body": body,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    def _add_reply() -> Optional[Dict[str, Any]]:
        with _CODER_INBOX_LOCK:
            items = _load_coder_inbox_unlocked()
            for item in items:
                if item.get("id") == mid:
                    replies = item.setdefault("replies", [])
                    if not isinstance(replies, list):
                        replies = []
                        item["replies"] = replies
                    replies.append(reply_obj)
                    if not item.get("read"):
                        item["read"] = True
                        item["read_at"] = reply_obj["created_at"]
                    _save_coder_inbox_unlocked(items)
                    return item
        return None

    updated = await asyncio.to_thread(_add_reply)
    if updated is None:
        return JSONResponse({"error": f"Message {mid!r} not found.", "error_code": "NOT_FOUND"}, status_code=404)
    return JSONResponse({"message": updated, "reply": reply_obj}, status_code=201)


@router.get("/reels/api/agent-tasks")
async def api_list_agent_tasks(
    request: Request,
    assignee_role: Optional[str] = None,
    status: Optional[str] = None,
    reel_id: Optional[str] = None,
    channel_id: Optional[str] = None,
    since: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 50,
    wait: float = 0.0,
):
    import agent_tasks as _at
    scoped_cid = _resolve_request_scoped_channel(request)
    eff_cid = channel_id
    if scoped_cid:
        if channel_id and channel_id.strip().lower() not in ("all", scoped_cid):
            return _channel_forbidden_response(
                f"Scoped key for '{scoped_cid}' cannot list tasks for channel '{channel_id}'."
            )
        eff_cid = scoped_cid
    try:
        data = await asyncio.to_thread(
            _at.list_tasks,
            assignee_role=assignee_role,
            status=status,
            reel_id=reel_id,
            channel_id=eff_cid,
            since=since,
            cursor=cursor,
            limit=limit,
            wait_sec=wait,
        )
        etag = _at.compute_etag(data)
        inm = (request.headers.get("If-None-Match") or "").strip()
        if inm and inm == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(
            content=json.dumps(data, ensure_ascii=False),
            status_code=200,
            media_type="application/json",
            headers={"ETag": etag},
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks")
async def api_create_agent_task(request: Request):
    import agent_tasks as _at
    try:
        body = await request.json()
        payload = dict(body) if isinstance(body, dict) else {}
        scoped_cid = _resolve_request_scoped_channel(request)
        rid = str(payload.get("reel_id") or "").strip()
        if rid and os.path.isdir(_reel_dir(rid)):
            rmeta = _load_meta(rid)
            rcid = _reel_channel_id_from_meta(rmeta)
            if payload.get("channel_id") and str(payload["channel_id"]).strip().lower() != rcid:
                return _channel_forbidden_response(
                    f"Task reel '{rid}' belongs to channel '{rcid}', not '{payload['channel_id']}'."
                )
            payload["channel_id"] = rcid
        if scoped_cid:
            if payload.get("channel_id") and str(payload["channel_id"]).strip().lower() != scoped_cid:
                return _channel_forbidden_response(
                    f"Scoped key for '{scoped_cid}' cannot create tasks in channel '{payload['channel_id']}'."
                )
            payload["channel_id"] = scoped_cid
        task = await asyncio.to_thread(
            _at.create_task,
            payload,
            actor_role=_agent_role(request),
            idem_key=_agent_idem(request),
        )
        return Response(content=json.dumps(task, ensure_ascii=False), status_code=201, media_type="application/json")
    except Exception as exc:
        return _agent_err_response(exc)


@router.get("/reels/api/agent-tasks/{task_id}")
async def api_get_agent_task(task_id: str):
    import agent_tasks as _at
    try:
        task = await asyncio.to_thread(_at.get_task, task_id)
        etag = _at.compute_etag(task)
        return Response(
            content=json.dumps(task, ensure_ascii=False),
            status_code=200,
            media_type="application/json",
            headers={"ETag": etag},
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.patch("/reels/api/agent-tasks/{task_id}")
async def api_update_agent_task(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        body = await request.json()
        task = await asyncio.to_thread(
            _at.update_task,
            task_id,
            body if isinstance(body, dict) else {},
            actor_role=_agent_role(request),
            idem_key=_agent_idem(request),
        )
        return task
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks/{task_id}/claim")
async def api_claim_agent_task(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        lease_sec = _at.DEFAULT_LEASE_SECONDS
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("lease_seconds") is not None:
                lease_sec = int(body["lease_seconds"])
        except Exception:
            pass
        return await asyncio.to_thread(
            _at.claim_task,
            task_id,
            actor_role=_agent_role(request),
            lease_seconds=lease_sec,
            idem_key=_agent_idem(request),
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks/{task_id}/deliver")
async def api_deliver_agent_task(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        ct = (request.headers.get("content-type") or "").lower()
        script_text = None
        deliverables = None
        binary_content = None
        binary_ext = ".wav"
        binary_type = "vo_audio"
        duration_sec = None
        note = ""
        if "multipart/form-data" in ct:
            form = await request.form()
            if form.get("script_text") is not None:
                script_text = str(form.get("script_text"))
            if form.get("note"):
                note = str(form.get("note"))
            if form.get("binary_type"):
                binary_type = str(form.get("binary_type"))
            if form.get("duration_sec"):
                duration_sec = float(form.get("duration_sec"))
            upload = form.get("file")
            if upload is not None and hasattr(upload, "read"):
                binary_content = await upload.read()
                fname = getattr(upload, "filename", "") or ""
                binary_ext = os.path.splitext(fname)[1] or ".wav"
        else:
            body = await request.json()
            if isinstance(body, dict):
                script_text = body.get("script_text")
                deliverables = body.get("deliverables")
                note = str(body.get("note") or "")
                duration_sec = body.get("duration_sec")
                if body.get("binary_base64"):
                    import base64
                    binary_content = base64.b64decode(body["binary_base64"])
                    binary_ext = str(body.get("binary_ext") or ".wav")
                    binary_type = str(body.get("binary_type") or "vo_audio")
        return await asyncio.to_thread(
            _at.deliver_task,
            task_id,
            actor_role=_agent_role(request),
            script_text=script_text,
            deliverables=deliverables,
            binary_content=binary_content,
            binary_ext=binary_ext,
            binary_type=binary_type,
            duration_sec=duration_sec,
            note=note,
            idem_key=_agent_idem(request),
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks/{task_id}/sign")
async def api_sign_agent_task(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        body = await request.json()
        return await asyncio.to_thread(
            _at.sign_task,
            task_id,
            actor_role=_agent_role(request),
            verdict=str(body.get("verdict") or ""),
            version_signed=body.get("version_signed"),
            note=str(body.get("note") or ""),
            idem_key=_agent_idem(request),
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks/{task_id}/return")
async def api_return_agent_task(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        body = await request.json()
        return await asyncio.to_thread(
            _at.return_task,
            task_id,
            actor_role=_agent_role(request),
            note=str(body.get("note") or ""),
            release_claim=bool(body.get("release_claim", False)),
            idem_key=_agent_idem(request),
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks/{task_id}/thread")
async def api_append_agent_task_thread(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        body = await request.json()
        return await asyncio.to_thread(
            _at.append_thread,
            task_id,
            actor_role=_agent_role(request),
            text=str(body.get("text") or ""),
            kind=str(body.get("kind") or "note"),
            idem_key=_agent_idem(request),
            attach_to_tester_reviews=bool(body.get("attach_to_tester_reviews", False)),
            reels_dir=REELS_BASE,
        )
    except Exception as exc:
        return _agent_err_response(exc)


@router.post("/reels/api/agent-tasks/{task_id}/cancel")
async def api_cancel_agent_task(task_id: str, request: Request):
    import agent_tasks as _at
    try:
        reason = ""
        try:
            body = await request.json()
            if isinstance(body, dict):
                reason = str(body.get("reason") or "")
        except Exception:
            pass
        return await asyncio.to_thread(
            _at.cancel_task,
            task_id,
            actor_role=_agent_role(request),
            reason=reason,
            idem_key=_agent_idem(request),
        )
    except Exception as exc:
        return _agent_err_response(exc)


# ---------- 3D Creations Lane (Sculta -> Three.js fast path & Blender hero path) ----------
# Placed before /reels/api/{reel_id}/* so static /3d/* routes are never shadowed.


async def _render_3d_scene_impl(body: Dict[str, Any]) -> Dict[str, Any]:
    """Queue (default async with job_id) or execute a 3D render on chrome_lane (three) or gpu lane (blender)."""
    import blender_3d_renderer as _b3d
    import chrome_overlay_renderer as _cor
    from job_queue import acquire_gpu_vram_lock

    validation = _b3d.validate_3d_spec(body)
    if not validation.get("ok"):
        first = validation["errors"][0]
        raise _b3d.Blender3DError(first["code"], first["message"])

    res = validation["resolved"]
    engine = res["engine"]
    style = res["style"]
    camera_preset = res["camera_preset"]
    output_mode = res["output_mode"]
    fps = int(body.get("fps") or _b3d.DEFAULT_FPS)
    duration_sec = float(body.get("duration_sec") or 3.0)
    fmt = str(body.get("format") or "reel").strip().lower()
    width = int(body.get("width") or (1920 if fmt == "long" else 1080))
    height = int(body.get("height") or (1080 if fmt == "long" else 1920))
    model_ref = str(body.get("model") or body.get("modelUrl") or "").strip()
    sculta_code = str(body.get("sculta_code") or "").strip()
    objects_raw = body.get("objects") if isinstance(body.get("objects"), list) else []
    camera_keyframes = body.get("camera_keyframes") if isinstance(body.get("camera_keyframes"), list) else None
    object_anim = body.get("object_anim") if isinstance(body.get("object_anim"), list) else []
    blender_script = str(body.get("blender_script") or "")

    if sculta_code and not model_ref and not objects_raw:
        build_slug = re.sub(r"[^a-z0-9_-]+", "_", str(body.get("sculta_slug") or f"sculta_{int(time.time())}").lower())[:48]
        built = await asyncio.to_thread(
            _b3d.build_sculta_model,
            sculta_code,
            build_slug,
            name=body.get("name"),
            tags=body.get("tags") or ["sculta", "inline"],
            register=bool(body.get("register_sculta", True)),
        )
        model_ref = built["slug"]

    bg_cfg = res["background"]
    ground_cfg = res["ground"]
    materials_cfg = res["materials"]
    lighting_cfg = res["lighting"]
    ink_edges_cfg = res["ink_edges"]
    camera_cfg = res["camera"]

    reel_id = str(body.get("reel_id") or "").strip()
    use_alpha_container = (output_mode == "overlay") or (bg_cfg["mode"] == "transparent")
    ext = ".mov" if use_alpha_container else ".mp4"
    slug = _sanitize_reel_id(reel_id) if reel_id else "shared"
    out_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "3d") if reel_id else os.path.join(UPLOADS_BASE, "3d_renders")
    os.makedirs(out_dir, exist_ok=True)
    stem_src = os.path.basename(model_ref).split('.')[0] if model_ref else "scene"
    name_stem = str(body.get("output_name") or f"{stem_src}_{engine}_{camera_preset}").strip()
    name_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", name_stem)[:64] or "scene3d"
    out_path = str(body.get("out_path") or os.path.join(out_dir, f"{name_stem}{ext}"))
    wait = bool(body.get("wait", False))

    if engine == "three":
        if output_mode != "overlay":
            raise _b3d.Blender3DError(
                "INVALID_3D_SPEC",
                "engine='three' produces transparent overlay output_mode='overlay' (.mov/.webm). Use engine='blender' for fullscreen broll .mp4.",
            )
        values = dict(body.get("values") or {})
        values.setdefault("modelUrl", model_ref)
        values.setdefault("style", style)
        values.setdefault("cameraPreset", camera_preset)
        values.setdefault("inkOutline", bool(ink_edges_cfg["enabled"]))
        values.setdefault("outlineColor", ink_edges_cfg["color"])
        values.setdefault("outlineThicknessPx", ink_edges_cfg["thickness_px"])
        values.setdefault("background", {k: v for k, v in bg_cfg.items() if k != "texture_path"})
        values.setdefault("ground", dict(ground_cfg))
        values.setdefault("materials", {k: v for k, v in materials_cfg.items() if k != "texture_path"})
        values.setdefault("lighting", dict(lighting_cfg))
        values.setdefault("camera", dict(camera_cfg))
        tpl_name = str(body.get("template") or "three-artifact-spin")
        out_fmt = str(body.get("output_format") or ("webm" if out_path.lower().endswith(".webm") else "prores"))

        if wait:
            return await asyncio.to_thread(
                _cor.render_chrome_overlay,
                tpl_name,
                values,
                out_path,
                duration_sec=duration_sec,
                width=width,
                height=height,
                fps=fps,
                output_format=out_fmt,
            )

        async def _run_three_job(job: Dict[str, Any]) -> Optional[str]:
            result = await asyncio.to_thread(
                _cor.render_chrome_overlay,
                tpl_name,
                values,
                out_path,
                duration_sec=duration_sec,
                width=width,
                height=height,
                fps=fps,
                output_format=out_fmt,
                on_progress=lambda pct, stage, msg: job_queue.queue.update_progress(job["id"], pct, message=msg, stage=stage),
            )
            job["result"] = result
            return out_path

        enq = job_queue.queue.enqueue(
            lane="render",
            job_type="three_3d_render",
            reel_id=slug,
            title=f"3D Three.js: {model_ref} ({camera_preset}, {fps}fps)",
            runner=_run_three_job,
            deduplicate=False,
        )
        return {"ok": True, "queued": True, "job_id": enq["job"]["id"], "lane": "render", "engine": "three", "out_path": out_path}

    # Hero Blender path -> serialized on existing `gpu` queue lane holding gpu_vram_lock
    blender_engine = res["blender_engine"]
    samples = int(body["samples"]) if body.get("samples") is not None else None
    accent = str(body.get("accent") or "hot_red")
    timeout_sec = int(body.get("timeout_sec") or 300)

    if wait:
        async with acquire_gpu_vram_lock(exclusive=True):
            return await asyncio.to_thread(
                _b3d.render_blender_scene,
                model_ref,
                out_path,
                blender_engine=blender_engine,
                style=style,
                camera_preset=camera_preset,
                camera_keyframes=camera_keyframes,
                object_anim=object_anim,
                objects=objects_raw,
                blender_script=blender_script,
                output_mode=output_mode,
                width=width,
                height=height,
                fps=fps,
                duration_sec=duration_sec,
                samples=samples,
                accent=accent,
                background=body.get("background"),
                ground=body.get("ground"),
                materials=body.get("materials"),
                lighting=body.get("lighting"),
                ink_edges=body.get("ink_edges"),
                camera=body.get("camera"),
                post=body.get("post"),
                timeout_sec=timeout_sec,
            )

    async def _run_blender_job(job: Dict[str, Any]) -> Optional[str]:
        async with acquire_gpu_vram_lock(exclusive=True):
            result = await asyncio.to_thread(
                _b3d.render_blender_scene,
                model_ref,
                out_path,
                blender_engine=blender_engine,
                style=style,
                camera_preset=camera_preset,
                camera_keyframes=camera_keyframes,
                object_anim=object_anim,
                objects=objects_raw,
                blender_script=blender_script,
                output_mode=output_mode,
                width=width,
                height=height,
                fps=fps,
                duration_sec=duration_sec,
                samples=samples,
                accent=accent,
                background=body.get("background"),
                ground=body.get("ground"),
                materials=body.get("materials"),
                lighting=body.get("lighting"),
                ink_edges=body.get("ink_edges"),
                camera=body.get("camera"),
                post=body.get("post"),
                timeout_sec=timeout_sec,
                on_progress=lambda pct, stage, msg: job_queue.queue.update_progress(job["id"], pct, message=msg, stage=stage),
            )
            job["result"] = result
            return out_path

    enq = job_queue.queue.enqueue(
        lane="gpu",
        job_type="blender_3d_render",
        reel_id=slug,
        title=f"3D Blender ({blender_engine}): {model_ref} ({camera_preset}, {fps}fps)",
        runner=_run_blender_job,
        deduplicate=False,
    )
    return {"ok": True, "queued": True, "job_id": enq["job"]["id"], "lane": "gpu", "engine": "blender", "out_path": out_path}


@router.post("/reels/api/3d/sculta")
async def api_build_sculta_model(request: Request):
    """Compile Sculta-Pipe code via native sculta CLI into .glb + preview.png and register manifest."""
    import blender_3d_renderer as _b3d
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "code": "INVALID_3D_SPEC", "error": "Invalid JSON body."}, status_code=400)
    try:
        res = await asyncio.to_thread(
            _b3d.build_sculta_model,
            str(body.get("code") or ""),
            str(body.get("slug") or ""),
            name=body.get("name"),
            tags=body.get("tags"),
            view=str(body.get("view") or "iso"),
            size=int(body.get("size") or 512),
            strict=bool(body.get("strict", True)),
            register=bool(body.get("register", True)),
            timeout_sec=int(body.get("timeout_sec") or 60),
        )
        return JSONResponse(res)
    except _b3d.Blender3DError as exc:
        return JSONResponse({"ok": False, "code": exc.code, "error": exc.message}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "code": "SCULTA_BUILD_FAILED", "error": str(exc)}, status_code=500)


@router.get("/reels/api/3d/guide")
async def api_get_3d_guide(request: Request):
    """Return the full guide for the 3D Creations Lane (Sculta-Pipe + Three.js + Blender)."""
    import blender_3d_renderer as _b3d
    return _b3d.get_3d_guide()


@router.get("/reels/api/3d/assets")
async def api_list_3d_assets(request: Request):
    """List manifest-backed and legacy flat 3D assets under libraries/models/."""
    import blender_3d_renderer as _b3d
    return {
        "assets": _b3d.list_3d_assets(),
        "textures": _b3d.list_texture_assets(),
        "blender_bin": _b3d.resolve_blender_bin(),
        "palette": _b3d.PAPER_COLLAGE_PALETTE,
        "camera_presets": list(_b3d.VALID_CAMERA_PRESETS),
        "default_fps": _b3d.DEFAULT_FPS,
    }


@router.post("/reels/api/3d/assets")
async def api_register_3d_asset(request: Request):
    """Register or update a manifest-backed 3D asset under libraries/models/<slug>/."""
    import blender_3d_renderer as _b3d
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "code": "INVALID_3D_SPEC", "error": "Invalid JSON body."}, status_code=400)
    try:
        asset = await asyncio.to_thread(
            _b3d.register_3d_asset,
            str(body.get("slug") or ""),
            name=body.get("name"),
            glb_path=body.get("glb_path"),
            blend_path=body.get("blend_path"),
            source_path=body.get("source_path"),
            preview_path=body.get("preview_path"),
            tags=body.get("tags"),
            dimensions=body.get("dimensions"),
            palette=body.get("palette"),
            license_str=str(body.get("license") or "studio-internal"),
            default_style=str(body.get("default_style") or "paper-collage-3d"),
        )
        return {"ok": True, "asset": asset}
    except _b3d.Blender3DError as exc:
        return JSONResponse({"ok": False, "code": exc.code, "error": exc.message}, status_code=400)


@router.post("/reels/api/3d/validate")
async def api_validate_3d_spec(request: Request):
    """Validate a 3D scene render request spec."""
    import blender_3d_renderer as _b3d
    try:
        body = await request.json()
    except Exception:
        body = {}
    return _b3d.validate_3d_spec(body)


@router.post("/reels/api/3d/render")
async def api_render_3d_scene(request: Request):
    """Render a 3D scene via fast Three.js (chrome_lane) or hero Blender (gpu lane)."""
    import blender_3d_renderer as _b3d
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "code": "INVALID_3D_SPEC", "error": "Invalid JSON body."}, status_code=400)
    try:
        res = await _render_3d_scene_impl(body)
        return JSONResponse(res)
    except _b3d.Blender3DError as exc:
        return JSONResponse({"ok": False, "code": exc.code, "error": exc.message}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "code": "RENDER_3D_FAILED", "error": str(exc)}, status_code=500)


# ---------- Unified Deterministic Handwriting Lane ----------

def _resolve_handwriting_reel_context(
    body: Dict[str, Any],
    *,
    scoped_channel_id: Optional[str] = None,
    require_unlocked: bool = False,
) -> Tuple[Dict[str, Any], Optional[str], Optional[str], List[str]]:
    """Resolve optional reel_id context (channel isolation, default preset, VO/ASR alignment)."""
    import handwriting_renderer as _hw

    spec = dict(body)
    extra_warnings: List[str] = []
    raw_reel = str(spec.get("reel_id") or "").strip()
    slug: Optional[str] = None
    eff_channel: Optional[str] = str(spec.get("channel_id") or "").strip().lower() or None

    if scoped_channel_id:
        if eff_channel and eff_channel != scoped_channel_id:
            raise _hw.HandwritingError(
                "CHANNEL_FORBIDDEN",
                f"Scoped '{scoped_channel_id}' key may not use channel '{eff_channel}'.",
                field="channel_id",
            )
        eff_channel = scoped_channel_id

    if not raw_reel:
        if eff_channel:
            spec["channel_id"] = eff_channel
        return spec, None, eff_channel, extra_warnings

    slug = _sanitize_reel_id(raw_reel)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")

    meta = _load_meta(slug)
    reel_cid = _reel_channel_id_from_meta(meta)
    if scoped_channel_id and reel_cid != scoped_channel_id:
        raise _hw.HandwritingError(
            "CHANNEL_FORBIDDEN",
            f"Reel '{slug}' belongs to channel '{reel_cid}', not '{scoped_channel_id}'.",
            field="reel_id",
        )
    if require_unlocked and _is_reel_locked(slug):
        raise _hw.HandwritingError(
            "REEL_LOCKED",
            f"Reel '{slug}' is locked; unlock before writing rendered handwriting assets.",
            field="reel_id",
        )

    eff_channel = reel_cid
    spec["channel_id"] = reel_cid

    # Default canvas to reel aspect ratio when neither canvas nor width/height was supplied.
    if not spec.get("canvas") and spec.get("width") is None and spec.get("height") is None:
        spec["canvas"] = "1920x1080" if (meta.get("format") or "reel") == "long" else "1080x1920"

    # Optional voice alignment from reel VO (strictly preserving caller's verified text)
    vo_file = _find_asset(rdir, "vo", VOICE_EXTS)
    vo_abs = os.path.join(rdir, vo_file) if vo_file else None
    include_audio = spec.get("include_audio", True)
    if not spec.get("audio") and include_audio and vo_abs and os.path.isfile(vo_abs):
        spec["audio"] = vo_abs

    if bool(spec.get("align_from_reel_vo", False)) and spec.get("words") is None and spec.get("timings") is None:
        if not vo_abs or not os.path.isfile(vo_abs):
            raise _hw.HandwritingError(
                "REEL_VO_MISSING",
                f"Reel '{slug}' has no voiceover file to align timings from.",
                field="align_from_reel_vo",
            )
        text_val = str(spec.get("text") or "").strip()
        if not text_val:
            script_path = os.path.join(rdir, "script.txt")
            if os.path.isfile(script_path):
                text_val = open(script_path, "r", encoding="utf-8").read().strip()
                spec["text"] = text_val
        if not text_val:
            raise _hw.HandwritingError(
                "EMPTY_TEXT",
                "Non-empty 'text' (or reel script.txt) is required when align_from_reel_vo=true.",
                field="text",
            )
        import caption_asr as _casr
        asr_path = os.path.join(rdir, "asr.json")
        lang = str(meta.get("channel_language") or "ar").strip().lower() or "ar"
        aligned_res = _casr.align_script_with_asr(
            vo_abs,
            text_val,
            asr_json_path=asr_path,
            language=lang,
            use_vram_lock=True,
        )
        aligned_words, align_warns = _hw.align_text_to_asr_words(text_val, aligned_res.get("words") or [])
        spec["words"] = aligned_words
        if not spec.get("timing_source") or spec.get("timing_source") == "auto":
            spec["timing_source"] = "voice"
        extra_warnings.extend(align_warns)

    return spec, slug, eff_channel, extra_warnings


def _handwriting_err_response(exc: Exception) -> JSONResponse:
    import handwriting_renderer as _hw
    if isinstance(exc, _hw.HandwritingError):
        status = 403 if exc.code == "CHANNEL_FORBIDDEN" else (423 if exc.code == "REEL_LOCKED" else 400)
        return JSONResponse({"ok": False, **exc.to_dict()}, status_code=status)
    if isinstance(exc, FileNotFoundError):
        return JSONResponse({"ok": False, "code": "NOT_FOUND", "error": str(exc)}, status_code=404)
    return JSONResponse({"ok": False, "code": "HANDWRITING_FAILED", "error": str(exc)}, status_code=500)


async def _upload_handwriting_hand_impl(
    *,
    slug: str,
    image_bytes: Optional[bytes] = None,
    file_path: Optional[str] = None,
    filename: Optional[str] = None,
    name: Optional[str] = None,
    tip_x: Optional[float] = None,
    tip_y: Optional[float] = None,
    tip: Any = None,
    scale: Optional[float] = None,
    rotate: Optional[float] = None,
    set_default: bool = False,
) -> Dict[str, Any]:
    import handwriting_renderer as _hw
    if tip is not None:
        resolved_tip = _hw.parse_hand_tip(tip)
    elif tip_x is not None or tip_y is not None:
        resolved_tip = (
            float(tip_x if tip_x is not None else _hw.DEFAULT_HAND_TIP[0]),
            float(tip_y if tip_y is not None else _hw.DEFAULT_HAND_TIP[1]),
        )
    else:
        resolved_tip = _hw.DEFAULT_HAND_TIP
    manifest = await asyncio.to_thread(
        _hw.register_hand_asset,
        slug,
        image_bytes=image_bytes,
        file_path=file_path,
        filename=filename,
        name=name,
        tip=resolved_tip,
        scale=float(scale) if scale is not None else _hw.DEFAULT_HAND_SCALE,
        rotate=float(rotate) if rotate is not None else _hw.DEFAULT_HAND_ROTATE,
        set_default=bool(set_default),
    )
    return {"ok": True, "hand": manifest}


async def _validate_handwriting_impl(
    body: Dict[str, Any],
    *,
    scoped_channel_id: Optional[str] = None,
) -> Dict[str, Any]:
    import handwriting_renderer as _hw
    spec, _slug, eff_channel, extra_warnings = await asyncio.to_thread(
        _resolve_handwriting_reel_context,
        body,
        scoped_channel_id=scoped_channel_id,
        require_unlocked=False,
    )
    res = await asyncio.to_thread(_hw.validate_handwriting_spec, spec)
    if extra_warnings:
        res["warnings"] = list(res.get("warnings") or []) + extra_warnings
    if eff_channel:
        res["channel_id"] = eff_channel
    return res


async def _preview_handwriting_impl(
    body: Dict[str, Any],
    *,
    scoped_channel_id: Optional[str] = None,
) -> Dict[str, Any]:
    import handwriting_renderer as _hw
    spec, slug, eff_channel, extra_warnings = await asyncio.to_thread(
        _resolve_handwriting_reel_context,
        body,
        scoped_channel_id=scoped_channel_id,
        require_unlocked=False,
    )
    job_tag = _hw.make_job_id()
    jdir = os.path.join(HANDWRITING_DIR, job_tag)
    os.makedirs(jdir, exist_ok=True)
    res = await asyncio.to_thread(_hw.preview_handwriting_spec, spec, output_dir=jdir)
    if extra_warnings:
        res["warnings"] = list(res.get("warnings") or []) + extra_warnings
    if eff_channel:
        res["channel_id"] = eff_channel
    if slug:
        res["reel_id"] = slug
    res["job_id"] = job_tag
    res["contact_sheet_url"] = f"/reels/files/handwriting/{job_tag}/contact_sheet.png"
    res["meta_url"] = f"/reels/files/handwriting/{job_tag}/meta.json"
    # Persist updated meta.json including channel_id for scoped file-access checks
    try:
        with open(os.path.join(jdir, "meta.json"), "w", encoding="utf-8") as mf:
            json.dump(res, mf, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return res


async def _render_handwriting_impl(
    body: Dict[str, Any],
    *,
    scoped_channel_id: Optional[str] = None,
) -> Dict[str, Any]:
    import handwriting_renderer as _hw

    spec, slug, eff_channel, extra_warnings = await asyncio.to_thread(
        _resolve_handwriting_reel_context,
        body,
        scoped_channel_id=scoped_channel_id,
        require_unlocked=True,
    )

    # Preflight validate synchronously before queueing so invalid specs fail fast & loudly.
    val = await asyncio.to_thread(_hw.validate_handwriting_spec, spec)
    if not val.get("ok"):
        first = val["errors"][0]
        raise _hw.HandwritingError(
            first.get("code") or "INVALID_HANDWRITING_SPEC",
            first.get("message") or "Invalid handwriting spec",
            field=first.get("field") or "",
            details=first.get("details"),
        )

    wait = bool(body.get("wait", False))
    job_tag = _hw.make_job_id()

    if slug:
        rdir = _reel_dir(slug)
        raw_scene = str(body.get("scene_id") or body.get("output_name") or job_tag).strip()
        safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_scene).strip("_")[:64] or job_tag
        out_dir = os.path.join(rdir, "overlays")
        file_prefix = safe_scene
    else:
        safe_scene = ""
        out_dir = os.path.join(HANDWRITING_DIR, job_tag)
        file_prefix = ""

    def _run_and_finalize(on_progress: Optional[Any] = None) -> Dict[str, Any]:
        res = _hw.render_handwriting_spec(
            spec,
            output_dir=out_dir,
            file_prefix=file_prefix,
            on_progress=on_progress,
        )
        if extra_warnings:
            res["warnings"] = list(res.get("warnings") or []) + extra_warnings
        if eff_channel:
            res["channel_id"] = eff_channel
        res["job_id"] = job_tag

        urls: Dict[str, str] = {}
        if slug:
            res["reel_id"] = slug
            res["scene_id"] = safe_scene
            rdir = _reel_dir(slug)
            work_ov_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "overlays")
            os.makedirs(work_ov_dir, exist_ok=True)
            primary_asset = ""
            # Prefer universally compatible ProRes 4444 .mov over VP9 .webm when both are produced
            ordered_keys = ["mov", "webm"] + [k for k in (res.get("outputs") or {}) if k not in ("mov", "webm")]
            for key in ordered_keys:
                abs_p = (res.get("outputs") or {}).get(key)
                if not abs_p:
                    continue
                fname = os.path.basename(abs_p)
                urls[key] = f"/reels/files/{slug}/overlays/{fname}"
                if key in ("mov", "webm") and os.path.isfile(abs_p):
                    shutil.copy2(abs_p, os.path.join(work_ov_dir, fname))
                    if not primary_asset:
                        primary_asset = f"overlays/{fname}"
                        res["work_url"] = f"/reels/files/{slug}/work/overlays/{fname}"
            if primary_asset:
                res["asset"] = primary_asset
                # Register overlay in metadata.json scenes[]
                ov_record = {
                    "template": "handwriting",
                    "mode": "overlay",
                    "renderer": "handwriting",
                    "output_format": spec.get("overlay_format") or _hw.DEFAULT_OVERLAY_FORMAT,
                    "preset": res.get("preset") or "",
                    "asset": primary_asset,
                    "duration_sec": res.get("duration"),
                    "timing_source": res.get("timing_source"),
                    "alpha_verified": res.get("alpha_verified", False),
                    "alpha_stats": res.get("alpha_stats"),
                }
                cur_meta = _load_meta(slug)
                scenes_list = list(cur_meta.get("scenes") or []) if isinstance(cur_meta.get("scenes"), list) else []
                found_idx = next(
                    (i for i, sc in enumerate(scenes_list) if isinstance(sc, dict) and str(sc.get("scene_id") or sc.get("id") or "") == safe_scene),
                    None,
                )
                if found_idx is not None:
                    scenes_list[found_idx]["overlay"] = ov_record
                else:
                    scenes_list.append({"scene_id": safe_scene, "overlay": ov_record})
                cur_meta["scenes"] = scenes_list
                _save_meta(slug, cur_meta)
        else:
            for key, abs_p in (res.get("outputs") or {}).items():
                if not abs_p:
                    continue
                fname = os.path.basename(abs_p)
                urls[key] = f"/reels/files/handwriting/{job_tag}/{fname}"
            # Re-write meta.json with channel_id + urls so scoped file reads verify ownership
            meta_file = (res.get("outputs") or {}).get("meta")
            if meta_file:
                res["urls"] = urls
                try:
                    with open(meta_file, "w", encoding="utf-8") as mf:
                        json.dump(res, mf, ensure_ascii=False, indent=2)
                except Exception:
                    pass
        res["urls"] = urls
        return res

    if wait:
        return await asyncio.to_thread(_run_and_finalize)

    async def _run_job(job: Dict[str, Any]) -> Optional[str]:
        result = await asyncio.to_thread(
            _run_and_finalize,
            lambda pct, stage, msg: job_queue.queue.update_progress(job["id"], pct, message=msg, stage=stage),
        )
        job["result"] = result
        outs = result.get("outputs") or {}
        return outs.get("webm") or outs.get("mov") or outs.get("mp4") or outs.get("contact_sheet")

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type="handwriting_render",
        reel_id=slug or job_tag,
        title=f"Handwriting: {safe_scene or job_tag} ({val['resolved']['preset']}, {val['resolved']['fps']}fps)",
        runner=_run_job,
        deduplicate=False,
    )
    return {
        "ok": True,
        "queued": True,
        "job_id": enq["job"]["id"],
        "handwriting_job_id": job_tag,
        "lane": "render",
        "reel_id": slug,
        "scene_id": safe_scene or None,
        "resolved": val["resolved"],
    }


@router.get("/reels/api/handwriting/guide")
async def api_handwriting_guide(request: Request):
    """Return the full guide, dependency status, presets, fonts, and registered hands for the handwriting lane."""
    import handwriting_renderer as _hw
    return JSONResponse(await asyncio.to_thread(_hw.get_handwriting_guide))


@router.get("/reels/api/handwriting/hands")
async def api_list_handwriting_hands(request: Request):
    """List calibrated hand cutout assets under libraries/handwriting/hands/."""
    import handwriting_renderer as _hw
    hands = await asyncio.to_thread(_hw.list_hand_assets)
    return JSONResponse({"ok": True, "hands": hands, "upload_dir": _hw.HANDS_LIB_DIR})


@router.post("/reels/api/handwriting/hands")
async def api_upload_handwriting_hand(request: Request):
    """Upload and register a calibrated transparent PNG/WebP hand cutout asset (multipart or JSON data_base64)."""
    import base64 as _b64
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in ctype:
            form = await request.form()
            up = form.get("file")
            if up is None or not hasattr(up, "read"):
                return JSONResponse(
                    {"ok": False, "code": "HAND_ASSET_INVALID", "error": "Multipart 'file' field is required."},
                    status_code=400,
                )
            raw_bytes = await up.read()
            if len(raw_bytes) > MAX_IMAGE_UPLOAD_BYTES:
                return JSONResponse(
                    {"ok": False, "code": "HAND_ASSET_INVALID", "error": f"Hand asset exceeds {MAX_IMAGE_UPLOAD_MB} MB limit."},
                    status_code=413,
                )
            slug = str(form.get("slug") or Path(getattr(up, "filename", "") or "hand").stem).strip().lower()
            res = await _upload_handwriting_hand_impl(
                slug=slug,
                image_bytes=raw_bytes,
                filename=getattr(up, "filename", None),
                name=str(form.get("name") or "") or None,
                tip_x=float(form["tip_x"]) if form.get("tip_x") not in (None, "") else None,
                tip_y=float(form["tip_y"]) if form.get("tip_y") not in (None, "") else None,
                tip=form.get("tip") if form.get("tip") not in (None, "") else None,
                scale=float(form["scale"]) if form.get("scale") not in (None, "") else None,
                rotate=float(form["rotate"]) if form.get("rotate") not in (None, "") else None,
                set_default=str(form.get("set_default") or "").strip().lower() in ("1", "true", "yes"),
            )
            return JSONResponse(res)

        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "code": "HAND_ASSET_INVALID", "error": "Body must be JSON object."}, status_code=400)
        image_bytes = None
        if body.get("data_base64"):
            b64_str = str(body["data_base64"]).strip()
            if "," in b64_str and b64_str.lower().startswith("data:"):
                b64_str = b64_str.split(",", 1)[1]
            image_bytes = _b64.b64decode(b64_str)
            if len(image_bytes) > MAX_IMAGE_UPLOAD_BYTES:
                return JSONResponse(
                    {"ok": False, "code": "HAND_ASSET_INVALID", "error": f"Hand asset exceeds {MAX_IMAGE_UPLOAD_MB} MB limit."},
                    status_code=413,
                )
        slug = str(body.get("slug") or Path(str(body.get("filename") or "hand")).stem).strip().lower()
        res = await _upload_handwriting_hand_impl(
            slug=slug,
            image_bytes=image_bytes,
            file_path=str(body.get("file_path") or "") or None,
            filename=str(body.get("filename") or "") or None,
            name=str(body.get("name") or "") or None,
            tip_x=float(body["tip_x"]) if body.get("tip_x") is not None else None,
            tip_y=float(body["tip_y"]) if body.get("tip_y") is not None else None,
            tip=body.get("tip") if body.get("tip") is not None else body.get("hand_tip"),
            scale=float(body["scale"]) if body.get("scale") is not None else (float(body["hand_scale"]) if body.get("hand_scale") is not None else None),
            rotate=float(body["rotate"]) if body.get("rotate") is not None else (float(body["hand_rotate"]) if body.get("hand_rotate") is not None else None),
            set_default=bool(body.get("set_default", False)),
        )
        return JSONResponse(res)
    except Exception as exc:
        return _handwriting_err_response(exc)


@router.post("/reels/api/handwriting/validate")
async def api_validate_handwriting(request: Request):
    """Zero-render preflight validation of a handwriting spec."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "code": "INVALID_HANDWRITING_SPEC", "error": "Invalid JSON body."}, status_code=400)
    try:
        res = await _validate_handwriting_impl(body, scoped_channel_id=_resolve_request_scoped_channel(request))
        return JSONResponse(res)
    except Exception as exc:
        return _handwriting_err_response(exc)


@router.post("/reels/api/handwriting/preview")
async def api_preview_handwriting(request: Request):
    """Fast candidate contact-sheet preview (zero video encoding, read-only on reels)."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "code": "INVALID_HANDWRITING_SPEC", "error": "Invalid JSON body."}, status_code=400)
    try:
        res = await _preview_handwriting_impl(body, scoped_channel_id=_resolve_request_scoped_channel(request))
        return JSONResponse(res)
    except Exception as exc:
        return _handwriting_err_response(exc)


@router.post("/reels/api/handwriting/render")
async def api_render_handwriting(request: Request):
    """Render deterministic handwriting transparent overlay + optional preview MP4, frames, contact sheet, and meta."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "code": "INVALID_HANDWRITING_SPEC", "error": "Invalid JSON body."}, status_code=400)
    try:
        res = await _render_handwriting_impl(body, scoped_channel_id=_resolve_request_scoped_channel(request))
        return JSONResponse(res)
    except Exception as exc:
        return _handwriting_err_response(exc)


@router.get("/reels/api/{reel_id}")
async def api_get_reel(reel_id: str, request: Request = None):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    meta = _load_meta(slug)
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid and _reel_channel_id_from_meta(meta) != scoped_cid:
        return _channel_forbidden_response(
            f"Reel '{slug}' belongs to channel '{_reel_channel_id_from_meta(meta)}', not '{scoped_cid}'."
        )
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
    "editor", "title", "category", "description", "hashtags", "status",
    "scheduled_at", "youtube_url", "facebook_url", "instagram_url", "tiktok_url",
    "template_id", "bgm_track", "bgm_offset_sec", "bgm_segments", "cover_mode",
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
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid and _reel_channel_id_from_meta(meta) != scoped_cid:
        return _channel_forbidden_response(
            f"Reel '{slug}' belongs to channel '{_reel_channel_id_from_meta(meta)}', not '{scoped_cid}'."
        )
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object")

        if "locked" in body and bool(body["locked"]) != bool(meta.get("locked", False)):
            return Response(
                content=json.dumps({
                    "error": "Lock state can only be changed from the Studio Web UI.",
                    "code": "LOCK_UI_ONLY",
                }),
                status_code=403,
                media_type="application/json",
            )
        if _is_reel_locked(slug):
            return _locked_response(slug)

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
            "template_id", "bgm_offset_sec", "cover_mode",
            "hook_line1", "hook_line2", "publish_platforms",
            "cover_prompt", "post_prompt",
            "art_style", "caption_style", "audience_tone", "bg_prompt",
        ):
            if key in body and body[key] is not None:
                meta[key] = str(body[key])
        if "publish_mode" in body and body["publish_mode"] is not None:
            meta["publish_mode"] = publish_all.normalize_publish_mode(body["publish_mode"])
        if "bgm_track" in body:
            meta["bgm_track"] = bgm_catalog.validate_bgm_track(body["bgm_track"])
        if "bgm_segments" in body:
            meta["bgm_segments"] = bgm_catalog.validate_bgm_segments(body["bgm_segments"])
        if "editor" in body and body["editor"] is not None:
            meta["editor"] = _normalize_editor(body["editor"])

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
        if ("bgm_track" in body or "bgm_offset_sec" in body or "bgm_segments" in body) and _find_asset(rdir, "vo", VOICE_EXTS):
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
    bgm_segments = meta.get("bgm_segments") if isinstance(meta.get("bgm_segments"), list) else []
    vo_bgm_dst = os.path.join(brolls_dir, "vo_bgm.wav")
    if bgm_segments:
        cmd: List[str] = [ffmpeg, "-y", "-i", vo_dst]
        filter_parts: List[str] = []
        mix_inputs: List[str] = ["[0:a]"]
        valid_count = 0
        for seg in bgm_segments:
            if not isinstance(seg, dict):
                continue
            tname = os.path.basename(str(seg.get("track") or "").strip())
            tpath = os.path.join(BGM_DIR, tname)
            if not tname or not os.path.isfile(tpath):
                continue
            start_s = max(0.0, float(seg.get("start_sec") or 0.0))
            end_s = float(seg.get("end_sec") or 0.0)
            dur_s = end_s - start_s
            if dur_s <= 0:
                continue
            offset_s = max(0.0, float(seg.get("offset_sec") or 0.0))
            fin = min(max(0.0, float(seg.get("fade_in_sec", 0.5))), dur_s * 0.5)
            fout = min(max(0.0, float(seg.get("fade_out_sec", 0.8))), dur_s - fin)
            vol = max(0.0, min(1.5, float(seg.get("volume", 0.22))))
            valid_count += 1
            cmd.extend(["-ss", f"{offset_s:.3f}", "-i", tpath])
            chain = [f"atrim=0:{dur_s:.3f}", "asetpts=PTS-STARTPTS"]
            if fin > 0.01:
                chain.append(f"afade=t=in:st=0:d={fin:.3f}")
            if fout > 0.01:
                fout_st = max(0.0, dur_s - fout)
                chain.append(f"afade=t=out:st={fout_st:.3f}:d={fout:.3f}")
            chain.append(f"volume={vol:.4f}")
            delay_ms = int(round(start_s * 1000.0))
            if delay_ms > 0:
                chain.append(f"adelay={delay_ms}:all=1")
            lbl = f"s{valid_count}"
            filter_parts.append(f"[{valid_count}:a]{','.join(chain)}[{lbl}]")
            mix_inputs.append(f"[{lbl}]")
        if valid_count > 0:
            filter_parts.append(
                f"{''.join(mix_inputs)}amix=inputs={1 + valid_count}:duration=first:dropout_transition=0:normalize=0[out]"
            )
            cmd.extend([
                "-filter_complex", ";".join(filter_parts),
                "-map", "[out]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", vo_bgm_dst,
            ])
            mix = subprocess.run(cmd, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
            if mix.returncode != 0 or not os.path.isfile(vo_bgm_dst):
                raise RuntimeError(f"Failed to mix bgm_segments into work/brolls/vo_bgm.wav: {(mix.stderr or '')[-300:]}")
            updated = _set_plan_audio_track(proj_dir, "brolls/vo_bgm.wav")
            out["vo_bgm_wav"] = vo_bgm_dst
            out["audio_track_asset"] = "brolls/vo_bgm.wav"
            out["bgm_segments_count"] = valid_count
            out["edit_plan_updated"] = updated
        else:
            bgm_segments = []
    if not bgm_segments and bgm_name and os.path.isfile(bgm_path):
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
    elif not bgm_segments and not bgm_name:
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
    if os.path.isdir(rdir) and _is_reel_locked(slug):
        return _locked_response(slug)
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
                        use_vram_lock=False,
                        job_id=job["id"],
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
    if kind == "video":
        if meta["status"] in ("draft", "ready"):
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
    _assert_reel_unlocked(slug)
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    if _is_reel_locked(slug):
        return _locked_response(slug)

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


def _is_master_key_request(request: Request) -> bool:
    state = getattr(request, "state", None)
    if state is None:
        return False
    ak_info = getattr(state, "api_key_info", None)
    if not isinstance(ak_info, dict) or not ak_info.get("is_master"):
        return False
    return getattr(state, "agent_role", None) == "mohamed"


@router.delete("/reels/api/{reel_id}")
async def api_delete_reel(reel_id: str, request: Request):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    if _is_reel_locked(slug) and not _is_master_key_request(request):
        return _locked_response(
            slug,
            f"Reel '{slug}' is locked because it is published on all platforms. Only the master key can delete it.",
        )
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
    _assert_reel_unlocked(slug)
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


def _compress_rendered_final_sync(rdir: str) -> Optional[Dict[str, Any]]:
    """Compress final.mp4 in-place after rendering to an IG-ready <=6Mbps copy (controlled by REELS_AUTO_COMPRESS_FINAL)."""
    enabled = (os.environ.get("REELS_AUTO_COMPRESS_FINAL") or "1").strip().lower() not in ("0", "false", "no", "off")
    if not enabled:
        return None
    final_mp4 = os.path.join(rdir, "final.mp4")
    if not os.path.isfile(final_mp4):
        return None
    import meta_upload
    src_bytes = os.path.getsize(final_mp4)
    if meta_upload.is_ig_compliant_mp4(final_mp4) and src_bytes <= 30 * 1024 * 1024:
        return {"source_bytes": src_bytes, "final_bytes": src_bytes, "reused": True, "encode_sec": 0.0}
    tmp_out = os.path.join(rdir, "final.publish.mp4")
    info = meta_upload.ensure_publish_copy(final_mp4, tmp_out, force=True)
    new_path = info.get("path") or tmp_out
    new_bytes = os.path.getsize(new_path) if os.path.isfile(new_path) else 0
    if new_path != final_mp4 and 0 < new_bytes < src_bytes:
        os.replace(new_path, final_mp4)
        return {
            "source_bytes": src_bytes,
            "final_bytes": new_bytes,
            "reused": False,
            "encode_sec": info.get("encode_sec", 0.0),
            "replaced": True,
        }
    if new_path != final_mp4 and os.path.isfile(new_path):
        try:
            os.remove(new_path)
        except OSError:
            pass
    return {
        "source_bytes": src_bytes,
        "final_bytes": src_bytes,
        "reused": True,
        "encode_sec": info.get("encode_sec", 0.0),
        "replaced": False,
    }


def _cleanup_published_reel_disk_sync(slug: str) -> Dict[str, Any]:
    """After a reel is published, delete heavy intermediate/work data from disk while keeping
    metadata.json, final.mp4, vo.wav, script.txt, cover image/prompt (for platform retries),
    motion_plan.json (small, needed for retries/re-renders), and a cleanup.json tombstone."""
    rdir = _reel_dir(slug)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    kept_files: List[str] = ["metadata.json"]
    if os.path.isdir(rdir):
        vo_name = _find_asset(rdir, "vo", VOICE_EXTS)
        final_name = _find_asset(rdir, "final", VIDEO_EXTS)
        cover_name = (
            _find_asset(rdir, "cover", IMAGE_EXTS)
            or _find_asset(rdir, "thumb", IMAGE_EXTS)
            or _find_asset(rdir, "post", IMAGE_EXTS)
        )
        if final_name:
            kept_files.append(final_name)
        if vo_name:
            kept_files.append(vo_name)
        if cover_name:
            kept_files.append(cover_name)
        for small_keep in ("script.txt", "cover_prompt.txt", "thumb_prompt.txt", "motion_plan.json", "final.publish.mp4", "tester_reviews.json", "social_posts.json"):
            if os.path.isfile(os.path.join(rdir, small_keep)):
                kept_files.append(small_keep)
    kept_files.append("cleanup.json")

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

    manifest = {
        "reel_id": slug,
        "cleaned_at": _now_iso(),
        "kept_files": kept_files,
        "removed_reel_entries": removed_reel_entries,
        "removed_viedit_dir": removed_viedit_dir,
        "freed_bytes": freed_bytes,
    }
    if os.path.isdir(rdir):
        try:
            with open(os.path.join(rdir, "cleanup.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, ensure_ascii=False)
        except OSError:
            pass

    return manifest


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
    _assert_reel_unlocked(slug)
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
    _assert_reel_unlocked(slug)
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
    if _is_reel_locked(slug):
        return _locked_response(slug)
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/templates-assets/{file_name}")
@router.get("/static/templates/{file_name}")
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


@router.get("/reels/files/artcraft/{job_id}/{file_name:path}")
async def api_serve_artcraft_file(job_id: str, file_name: str):
    safe_job = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(job_id or "").strip()).strip("_")
    rel = str(file_name or "").strip().lstrip("/").replace("\\", "/")
    if not safe_job or not rel or ".." in rel.split("/"):
        return Response(content='{"error":"Invalid file path"}', status_code=400, media_type="application/json")
    jdir = os.path.realpath(os.path.join(ARTCRAFT_DIR, safe_job))
    cand = os.path.realpath(os.path.join(jdir, rel))
    if cand.startswith(jdir + os.sep) and os.path.isfile(cand):
        mime_type, _ = mimetypes.guess_type(cand)
        dl_name = os.path.basename(cand)
        return FileResponse(
            cand,
            media_type=mime_type or "application/octet-stream",
            headers={"Content-Disposition": f'inline; filename="{dl_name}"'},
        )
    return Response(content='{"error":"File not found"}', status_code=404, media_type="application/json")


@router.get("/reels/files/handwriting/{job_id}/{file_name:path}")
async def api_serve_handwriting_file(job_id: str, file_name: str):
    safe_job = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(job_id or "").strip()).strip("_")
    rel = str(file_name or "").strip().lstrip("/").replace("\\", "/")
    if not safe_job or not rel or ".." in rel.split("/"):
        return Response(content='{"error":"Invalid file path"}', status_code=400, media_type="application/json")
    jdir = os.path.realpath(os.path.join(HANDWRITING_DIR, safe_job))
    cand = os.path.realpath(os.path.join(jdir, rel))
    if cand.startswith(jdir + os.sep) and os.path.isfile(cand):
        mime_type, _ = mimetypes.guess_type(cand)
        dl_name = os.path.basename(cand)
        return FileResponse(
            cand,
            media_type=mime_type or "application/octet-stream",
            headers={"Content-Disposition": f'inline; filename="{dl_name}"'},
        )
    return Response(content='{"error":"File not found"}', status_code=404, media_type="application/json")


def _resized_webp_thumb(target: str, rdir: str, width: int) -> Optional[str]:
    """Generate/cache a web-friendly WebP thumbnail under <rdir>/.thumbs/."""
    ext = os.path.splitext(target)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        return None
    w = max(120, min(1200, int(width)))
    try:
        st = os.stat(target)
        key = hashlib.sha1(f"{target}:{st.st_mtime_ns}:{st.st_size}:{w}".encode("utf-8")).hexdigest()[:16]
        cache_dir = os.path.join(rdir, ".thumbs")
        cached = os.path.join(cache_dir, f"{key}_w{w}.webp")
        if os.path.isfile(cached):
            return cached
        from PIL import Image, ImageOps
        os.makedirs(cache_dir, exist_ok=True)
        with Image.open(target) as im:
            im = ImageOps.exif_transpose(im)
            if im.width > w:
                ratio = w / float(im.width)
                im = im.resize((w, max(1, int(round(im.height * ratio)))), Image.Resampling.LANCZOS)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            tmp_path = cached + ".tmp"
            im.save(tmp_path, format="WEBP", quality=80, method=4)
            os.replace(tmp_path, cached)
        return cached
    except Exception:
        return None


@router.get("/reels/files/{reel_id}/{file_name:path}")
async def api_serve_reel_file(reel_id: str, file_name: str, w: Optional[int] = None):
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
        if w is not None and w > 0:
            thumb_path = await asyncio.to_thread(_resized_webp_thumb, target, rdir, w)
            if thumb_path:
                return FileResponse(
                    thumb_path,
                    media_type="image/webp",
                    headers={
                        "Cache-Control": "public, max-age=86400",
                        "Vary": "Accept",
                    },
                )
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
        dirs[:] = [d for d in sorted(dirs) if d not in (".trash", ".thumbs")]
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
    env["REELS_CUSTOM_SNIPPETS_PATH"] = snippet_catalog._CUSTOM_SNIPPETS_PATH
    run_id = uuid.uuid4().hex
    temp_name = f".preview_plan_{run_id}.json"
    temp_plan = os.path.join(proj_dir, "work", temp_name)
    out_rel = f"work/preview/{run_id}"
    cli_parts = shlex.split(VIEDIT_CLI)
    cmd = [*cli_parts, "still", proj_dir, "--at", ",".join(str(t) for t in times),
           "--out", out_rel, "--scale", str(scale)]
    try:
        if candidate is not None:
            os.makedirs(os.path.dirname(temp_plan), exist_ok=True)
            with open(temp_plan, "w", encoding="utf-8") as f:
                json.dump(candidate, f, ensure_ascii=False)
            cmd.extend(["--plan", f"work/{temp_name}"])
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

    # Retention cleanup for per-request preview subdirs (keep newest 16, drop > 1h old)
    preview_root = os.path.join(proj_dir, "work", "preview")
    try:
        now = time.time()
        subdirs: List[Tuple[float, str]] = []
        for entry in os.scandir(preview_root):
            if not entry.is_dir() or entry.name == run_id:
                continue
            try:
                subdirs.append((entry.stat().st_mtime, entry.path))
            except OSError:
                continue
        subdirs.sort(key=lambda item: item[0], reverse=True)
        for idx, (mtime, dpath) in enumerate(subdirs):
            if idx >= 15 or (now - mtime) > 3600:
                try:
                    shutil.rmtree(dpath, ignore_errors=True)
                except OSError:
                    pass
    except OSError:
        pass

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
        return await asyncio.to_thread(_brief_payload, _sanitize_reel_id(reel_id))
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
    if _is_reel_locked(slug):
        return _locked_response(slug)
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
    archived_error = _plan_archived_snippets_error(plan_obj)
    if archived_error:
        return Response(
            content=json.dumps(archived_error, ensure_ascii=False),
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


async def _render_motion_reel_impl(slug: str, motion_plan_path: str, rdir: str, meta: dict):
    """Queue and render a full-reel motion_lane video using Playwright -> FFmpeg + audio mix."""
    with open(motion_plan_path, "r", encoding="utf-8") as f:
        plan_obj = json.load(f)
    norm_plan = motion_lane_renderer.validate_and_normalize_plan(plan_obj, reel_dir=rdir)

    async def _run_motion_job(job: dict) -> str:
        jid = job["id"]

        def _on_prog(pct: int, stage: str, msg: str) -> None:
            try:
                job_queue.queue.update_progress(jid, int(pct), msg, stage=stage)
            except Exception:
                pass
            try:
                cur = _load_meta(slug)
                cur["render_job"] = {
                    "status": "running",
                    "job_id": jid,
                    "progress": pct,
                    "stage": stage,
                    "message": msg,
                }
                _save_meta(slug, cur)
            except Exception:
                pass

        _on_prog(5, "audio", f"Mixing motion_lane ({norm_plan['style']}) audio…")
        cur_meta = _load_meta(slug)
        audio_wav = os.path.join(rdir, "motion_mix.wav")
        mixed = await asyncio.to_thread(
            motion_lane_renderer.mix_motion_audio, rdir, norm_plan, cur_meta, audio_wav
        )
        out_mp4 = os.path.join(rdir, "final.mp4")
        res = await asyncio.to_thread(
            motion_lane_renderer.render_motion_video,
            norm_plan,
            out_mp4,
            audio_path=mixed,
            reel_dir=rdir,
            on_progress=_on_prog,
        )
        size_note = ""
        final_bytes = int(res.get("size_bytes") or 0)
        try:
            _on_prog(96, "compress", "Compressing final.mp4 for fast upload…")
            cinfo = await asyncio.to_thread(_compress_rendered_final_sync, rdir)
            if cinfo and cinfo.get("final_bytes"):
                final_bytes = int(cinfo["final_bytes"])
            if cinfo and cinfo.get("replaced"):
                size_note = f" ({cinfo['source_bytes'] / (1024 * 1024):.1f}MB → {cinfo['final_bytes'] / (1024 * 1024):.1f}MB)"
        except Exception as c_err:
            print(f"[render:{slug}] auto-compress skipped: {c_err}", file=sys.stderr, flush=True)
        cur = _load_meta(slug)
        cur["status"] = "rendered"
        cur["motion_qa"] = res.get("qa")
        msg = f"Rendered motion_lane ({norm_plan['style']}, {norm_plan['fps']}fps){size_note} at {_now_iso()}"
        cur["render_job"] = {
            "status": "done",
            "job_id": jid,
            "progress": 100,
            "stage": "done",
            "fps": int(norm_plan["fps"]),
            "final_bytes": final_bytes,
            "message": msg,
        }
        _save_meta(slug, cur)
        return msg

    def _on_cancel_motion(job: dict) -> None:
        cur = _load_meta(slug)
        if cur.get("render_job", {}).get("status") in ("queued", "running"):
            cur["render_job"] = {"status": "idle", "message": "Cancelled from queue"}
            _save_meta(slug, cur)

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type="render",
        reel_id=slug,
        title=meta.get("title") or slug,
        runner=_run_motion_job,
        on_cancel=_on_cancel_motion,
    )
    qjob = enq["job"]
    if not enq["deduplicated"]:
        meta["render_job"] = {
            "status": qjob["status"],
            "job_id": qjob["id"],
            "progress": 0,
            "stage": "queued" if qjob["position"] else "preparing",
            "message": f"Queued motion_lane ({norm_plan['style']}) at {_now_iso()}",
        }
        _save_meta(slug, meta)
    id_warnings = _channel_identity_warnings(meta)
    return {
        "status": qjob["status"],
        "job_id": qjob["id"],
        "reel_id": slug,
        "render_lane": "motion",
        "motion_style": norm_plan["style"],
        "deduplicated": enq["deduplicated"],
        **({"warnings": id_warnings} if id_warnings else {}),
    }


async def _render_reel_impl(slug: str, review_mode: str = "require", force: bool = False,
                            auto_plan: bool = False):
    slug = _assert_reel_unlocked(slug)
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    edit_plan = os.path.join(proj_dir, "work", "edit_plan.json")
    motion_plan_path = os.path.join(rdir, "motion_plan.json")
    if os.path.isfile(motion_plan_path) and (meta.get("render_lane") == "motion" or not os.path.isfile(edit_plan)):
        return await _render_motion_reel_impl(slug, motion_plan_path, rdir, meta)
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
                aprobe = await asyncio.to_thread(
                    subprocess.run,
                    [ffprobe_bin, "-v", "quiet", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "default=nw=1:nk=1", out_mp4],
                    capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                )
                if "audio" not in (aprobe.stdout or "").lower():
                    err_msg = "Render produced a silent video (no audio stream in output/final.mp4 despite VO/audioTrack)."
                    cur["render_job"] = {"status": "error", "job_id": jid, "message": err_msg}
                    _save_meta(slug, cur)
                    raise RuntimeError(err_msg)
                ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
                vdet = await asyncio.to_thread(
                    subprocess.run,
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

            await asyncio.to_thread(shutil.copy2, out_mp4, os.path.join(rdir, "final.mp4"))
            size_note = ""
            try:
                job_queue.queue.update_progress(jid, 96, message="Compressing final.mp4 for fast upload…", stage="compress")
                cinfo = await asyncio.to_thread(_compress_rendered_final_sync, rdir)
                if cinfo and cinfo.get("replaced"):
                    size_note = f" ({cinfo['source_bytes'] / (1024 * 1024):.1f}MB → {cinfo['final_bytes'] / (1024 * 1024):.1f}MB)"
            except Exception as c_err:
                print(f"[render:{slug}] auto-compress skipped: {c_err}", file=sys.stderr, flush=True)
            cur["status"] = "rendered"
            msg = f"Rendered{size_note} at {_now_iso()}"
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
    id_warnings = _channel_identity_warnings(meta)
    return {
        "status": "started" if qjob["status"] == "running" else "queued",
        "deduplicated": enq["deduplicated"],
        "job": qjob,
        "review": review,
        "reel": _load_meta(slug),
        **({"warnings": id_warnings} if id_warnings else {}),
    }


async def _enqueue_auto_plan(
    slug: str,
    scene_count: Optional[int] = None,
    force: bool = False,
    bg_src: Optional[str] = None,
    bg_prompt: Optional[str] = None,
    wait: bool = False,
) -> Dict[str, Any]:
    _assert_reel_unlocked(slug)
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    try:
        return await _render_reel_impl(reel_id, review_mode, force, auto_plan=auto_plan)
    except ReelLockedError as exc:
        return _locked_response(exc.reel_id, str(exc))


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

    try:
        render_res = await _render_reel_impl(reel_id, review_mode, force)
    except ReelLockedError as exc:
        return _locked_response(exc.reel_id, str(exc))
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
    _assert_reel_unlocked(slug)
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
    ch_profile = _channel_profile_safe(_reel_channel_id_from_meta(meta))
    ch_lang = str(ch_profile.get("language") or "ar").strip().lower() or "ar"
    import flow_json_prompt as _fj
    check = _fj.validate_strict_flow_json(
        raw_prompt,
        require_arabic_text=(ch_lang.split("-")[0] == "ar"),
        language=ch_lang,
        role="cover",
    )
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
    _assert_reel_unlocked(slug)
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
    _assert_reel_unlocked(slug)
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
    use_vram_lock: bool = True,
    job_id: Optional[str] = None,
) -> dict:
    _assert_reel_unlocked(slug)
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
        use_vram_lock=use_vram_lock,
        job_id=job_id,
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
        "words": aligned.get("words") or asr.get("words") or [],
        "asr_path": asr_path,
        "asr_words_count": aligned["asr_words_count"],
        "script_words_count": aligned["script_words_count"],
        "aligned_captions": captions,
        "applied_to_plan": applied_to_plan,
        "warnings": aligned.get("asr_warnings") or [],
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
        async with job_queue.acquire_gpu_vram_lock():
            result = await asyncio.to_thread(
                _transcribe_reel_audio_sync,
                slug,
                language=language,
                force=force,
                apply_captions=apply_captions,
                use_vram_lock=False,
            )
        return JSONResponse(result)
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    preset: Optional[str] = None,
    preset_layers: Optional[list] = None,
    comp: str = "Overlay",
    fps: int = 30,
    output_format: str = "prores",
    max_render_sec: Optional[float] = None,
    engine: Optional[str] = None,
    vectorcraft_steps: Optional[list] = None,
    parts: Optional[list] = None,
    vector_assets: Optional[list] = None,
    anicraft_steps: Optional[list] = None,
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
    use_artcraft = (
        str(engine or "").strip().lower() == "artcraft"
        or bool(vectorcraft_steps)
        or bool(parts)
        or bool(vector_assets)
        or bool(anicraft_steps)
    )
    if template and str(template).strip():
        t_clean = str(template).strip().lower()
        ov = snippet_catalog.load_library_overrides()
        for kind_key in ("effectcraft_template", "chrome_overlay"):
            rec = (ov.get(kind_key) or {}).get(t_clean)
            if isinstance(rec, dict) and rec.get("archived") is True:
                raise ValueError(
                    f"LIBRARY_ITEM_ARCHIVED: {kind_key} '{t_clean}' is archived "
                    f"(archived_at={rec.get('archived_at')}, reason={rec.get('archive_reason')!r}). "
                    "Restore it via restore_library_item before rendering."
                )
    if not use_artcraft and not (jsx and str(jsx).strip()) and not (isinstance(commands, list) and commands) and not (template and str(template).strip()):
        raise ValueError("Provide custom 'jsx', 'commands', or a reusable 'template'.")

    meta = _load_meta(slug)
    fmt = meta.get("format") or "reel"
    width, height = (1920, 1080) if fmt == "long" else (1080, 1920)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    overlays_dir = os.path.join(proj_dir, "work", "overlays")
    os.makedirs(overlays_dir, exist_ok=True)
    ov_fmt = str(output_format or "prores").strip().lower()
    ov_ext = ".webm" if ov_fmt == "webm" else ".mov"
    out_abs = os.path.join(overlays_dir, f"{safe_scene}{ov_ext}")

    use_chrome = (
        not use_artcraft and (
            str(engine or "").strip().lower() in ("chrome", "chrome-lane", "webgl")
            or chrome_overlay_renderer.is_chrome_template(template)
        )
    )
    if use_artcraft:
        res = await asyncio.to_thread(
            artcraft_renderer.render_artcraft_pipeline,
            output_path=out_abs,
            output_format=ov_fmt if ov_fmt in ("prores", "webm") else "prores",
            width=width,
            height=height,
            fps=int(fps or 30),
            duration_sec=dur,
            vectorcraft_steps=vectorcraft_steps,
            parts=parts,
            vector_assets=vector_assets,
            anicraft_steps=anicraft_steps,
            effectcraft_steps=commands,
            jsx=jsx,
            comp=comp or "Overlay",
            on_progress=on_progress,
        )
        res.setdefault("template", template or "artcraft-custom")
        res.setdefault("mode", "+".join(res.get("stages") or ["artcraft"]))
    elif use_chrome:
        res = await asyncio.to_thread(
            chrome_overlay_renderer.render_chrome_overlay,
            str(template or ""),
            values,
            out_abs,
            duration_sec=dur,
            width=width,
            height=height,
            fps=int(fps or 30),
            output_format=ov_fmt,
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
            preset=preset,
            preset_layers=preset_layers,
            comp=comp or "Overlay",
            output_format=ov_fmt,
            max_render_sec=max_render_sec,
        )

    # Copy into data/reels/{slug}/overlays/{safe_scene}{ov_ext} so it is listed in reel_files and served at /reels/files/
    reel_overlays_dir = os.path.join(rdir, "overlays")
    os.makedirs(reel_overlays_dir, exist_ok=True)
    reel_ov_abs = os.path.join(reel_overlays_dir, f"{safe_scene}{ov_ext}")
    if os.path.abspath(out_abs) != os.path.abspath(reel_ov_abs):
        shutil.copy2(out_abs, reel_ov_abs)

    # Register overlay in metadata.json scenes[]
    ov_record = {
        "template": res["template"],
        "mode": res["mode"],
        "renderer": res.get("renderer", "chrome-lane" if use_chrome else "effectcraft"),
        "output_format": res.get("output_format", ov_fmt),
        "codec": res.get("codec", ""),
        "asset": f"overlays/{safe_scene}{ov_ext}",
        "duration_sec": res["duration_sec"],
        "pix_fmt": res["pix_fmt"],
        "alpha_verified": res["alpha_verified"],
        "alpha_stats": res["alpha_stats"],
    }
    if res.get("seed") is not None:
        ov_record["seed"] = res["seed"]
    if res.get("preset"):
        ov_record["preset"] = res["preset"]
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
        "asset": f"overlays/{safe_scene}{ov_ext}",
        "url": f"/reels/files/{slug}/overlays/{safe_scene}{ov_ext}",
        "work_url": f"/reels/files/{slug}/work/overlays/{safe_scene}{ov_ext}",
        "renderer": res.get("renderer", "chrome-lane" if use_chrome else "effectcraft"),
        "output_format": res.get("output_format", ov_fmt),
        "codec": res.get("codec", ""),
        "mode": res["mode"],
        "template": res["template"],
        "comp": res["comp"],
        "duration_sec": res["duration_sec"],
        "pix_fmt": res["pix_fmt"],
        "alpha_verified": res["alpha_verified"],
        "alpha_stats": res["alpha_stats"],
        "size_bytes": res["size_bytes"],
        "bytes": res["size_bytes"],
        **({"seed": res["seed"], "deterministic": res.get("deterministic", True)} if res.get("seed") is not None else {}),
        **({"preset": res["preset"]} if res.get("preset") else {}),
        **({"elapsed_sec": res["elapsed_sec"]} if res.get("elapsed_sec") is not None else {}),
    }


async def _preview_overlay_impl(
    slug: str,
    scene_id: str,
    duration_sec: float,
    *,
    template: Optional[str] = None,
    values: Optional[Dict[str, Any]] = None,
    jsx: Optional[str] = None,
    commands: Optional[list] = None,
    preset: Optional[str] = None,
    preset_layers: Optional[list] = None,
    comp: str = "Overlay",
    fps: int = 30,
    times: Optional[list] = None,
    max_side: int = 720,
    max_render_sec: float = 60.0,
) -> dict:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "preview").strip()).strip("_") or "preview"
    dur = float(duration_sec)
    if dur <= 0:
        raise ValueError("duration_sec must be > 0")
    if template and str(template).strip():
        t_clean = str(template).strip().lower()
        ov = snippet_catalog.load_library_overrides()
        for kind_key in ("effectcraft_template", "chrome_overlay"):
            rec = (ov.get(kind_key) or {}).get(t_clean)
            if isinstance(rec, dict) and rec.get("archived") is True:
                raise ValueError(
                    f"LIBRARY_ITEM_ARCHIVED: {kind_key} '{t_clean}' is archived "
                    f"(archived_at={rec.get('archived_at')}, reason={rec.get('archive_reason')!r}). "
                    "Restore it via restore_library_item before previewing."
                )
    if not (jsx and str(jsx).strip()) and not (isinstance(commands, list) and commands) and not (template and str(template).strip()):
        raise ValueError("Provide custom 'jsx', 'commands', or a reusable 'template'.")

    meta = _load_meta(slug)
    fmt = meta.get("format") or "reel"
    width, height = (1920, 1080) if fmt == "long" else (1080, 1920)
    prev_dir = os.path.join(rdir, "overlays", f"preview_{safe_scene}")
    os.makedirs(prev_dir, exist_ok=True)

    res = await asyncio.to_thread(
        overlay_renderer.preview_overlay,
        template,
        values,
        prev_dir,
        duration_sec=dur,
        width=width,
        height=height,
        fps=int(fps or 30),
        jsx=jsx,
        commands=commands,
        preset=preset,
        preset_layers=preset_layers,
        comp=comp or "Overlay",
        times=times,
        max_side=int(max_side or 720),
        max_render_sec=float(max_render_sec or 60.0),
    )

    stills_out = []
    for st in res.get("stills") or []:
        fn = st["filename"]
        stills_out.append({
            **st,
            "url": f"/reels/files/{slug}/overlays/preview_{safe_scene}/{fn}",
        })
    return {
        "status": "ok",
        "reel_id": slug,
        "scene_id": safe_scene,
        "template": res["template"],
        "mode": res["mode"],
        "comp": res["comp"],
        "renderer": res["renderer"],
        "duration_sec": res["duration_sec"],
        "seed": res.get("seed"),
        "deterministic": res.get("deterministic", True),
        "preset": res.get("preset"),
        "elapsed_sec": res.get("elapsed_sec"),
        "any_opaque_still": res.get("any_opaque_still", False),
        "contact_sheet_url": f"/reels/files/{slug}/overlays/preview_{safe_scene}/contact_sheet.png",
        "stills": stills_out,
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
    preset: Optional[str] = None,
    preset_layers: Optional[list] = None,
    comp: str = "Overlay",
    fps: int = 30,
    output_format: str = "prores",
    max_render_sec: Optional[float] = None,
    engine: Optional[str] = None,
    vectorcraft_steps: Optional[list] = None,
    parts: Optional[list] = None,
    vector_assets: Optional[list] = None,
    anicraft_steps: Optional[list] = None,
    wait: Optional[bool] = None,
) -> Dict[str, Any]:
    _assert_reel_unlocked(slug)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_")
    if not safe_scene:
        raise ValueError("scene_id is required")
    dur = float(duration_sec)
    if dur <= 0:
        raise ValueError("duration_sec must be > 0")
    use_artcraft = (
        str(engine or "").strip().lower() == "artcraft"
        or bool(vectorcraft_steps)
        or bool(parts)
        or bool(vector_assets)
        or bool(anicraft_steps)
    )
    if template and str(template).strip():
        t_clean = str(template).strip().lower()
        ov = snippet_catalog.load_library_overrides()
        for kind_key in ("effectcraft_template", "chrome_overlay"):
            rec = (ov.get(kind_key) or {}).get(t_clean)
            if isinstance(rec, dict) and rec.get("archived") is True:
                raise ValueError(
                    f"LIBRARY_ITEM_ARCHIVED: {kind_key} '{t_clean}' is archived "
                    f"(archived_at={rec.get('archived_at')}, reason={rec.get('archive_reason')!r}). "
                    "Restore it via restore_library_item before rendering."
                )
    if not use_artcraft and not (jsx and str(jsx).strip()) and not (isinstance(commands, list) and commands) and not (template and str(template).strip()):
        raise ValueError("Provide custom 'jsx', 'commands', or a reusable 'template'.")

    use_chrome = (
        not use_artcraft and (
            str(engine or "").strip().lower() in ("chrome", "chrome-lane", "webgl")
            or chrome_overlay_renderer.is_chrome_template(template)
        )
    )
    ov_fmt = str(output_format or "prores").strip().lower()
    if ov_fmt not in ("prores", "webm"):
        raise ValueError(f"INVALID_OUTPUT_FORMAT: output_format must be 'prores' or 'webm' (got '{ov_fmt}').")
    ov_ext = ".webm" if ov_fmt == "webm" else ".mov"

    # Validate EffectCraft template props & upfront budget envelope synchronously before queueing
    # so unknown/invalid props or out-of-envelope renders fail immediately with named errors.
    if not use_artcraft and not use_chrome and not (jsx and str(jsx).strip()) and not (isinstance(commands, list) and commands) and template:
        overlay_templates.validate_template_values(str(template), values)
        overlay_renderer.check_render_budget_envelope(
            str(template), values, dur, fps=int(fps or 30), max_render_sec=max_render_sec
        )

    # Chrome WebGL & ArtCraft multi-stage renders default to async queued jobs (wait=False) so MCP requests never time out.
    should_wait = (not use_chrome and not use_artcraft) if wait is None else bool(wait)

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
            preset=preset,
            preset_layers=preset_layers,
            comp=comp,
            fps=fps,
            output_format=ov_fmt,
            max_render_sec=max_render_sec,
            engine=engine,
            vectorcraft_steps=vectorcraft_steps,
            parts=parts,
            vector_assets=vector_assets,
            anicraft_steps=anicraft_steps,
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
        # Cap synchronous wait at 50s so MCP/HTTP clients never hit a 60s timeout with unknown state.
        # If still running, return job_id + status so caller can poll get_queue.
        sync_wait_timeout = float(os.environ.get("REELS_OVERLAY_WAIT_SEC", "50"))
        try:
            final_job = await job_queue.queue.wait_for(qjob["id"], timeout=sync_wait_timeout)
        except asyncio.TimeoutError:
            final_job = job_queue.queue.get_job(qjob["id"]) or qjob
        jstatus = (final_job or {}).get("status")
        if jstatus == "done":
            return {"job_id": qjob["id"], "job": final_job, **result_holder.get("result", {})}
        if jstatus in ("queued", "running"):
            return {
                "status": jstatus,
                "timed_out_waiting": True,
                "job_id": qjob["id"],
                "job": final_job,
                "reel_id": slug,
                "scene_id": safe_scene,
                "template": template or "",
                "renderer": "artcraft" if use_artcraft else ("chrome-lane" if use_chrome else "effectcraft"),
                "output_format": ov_fmt,
                "asset": f"overlays/{safe_scene}{ov_ext}",
                "poll": f"Render exceeded {int(sync_wait_timeout)}s synchronous wait and is still running on the server; call get_queue (or GET /reels/api/queue) with job_id='{qjob['id']}' until job.status == 'done'.",
            }
        raise RuntimeError((final_job or {}).get("message") or f"Overlay render failed ({jstatus})")

    return {
        "status": "queued",
        "deduplicated": bool(enq.get("deduplicated")),
        "job_id": qjob["id"],
        "job": qjob,
        "reel_id": slug,
        "scene_id": safe_scene,
        "template": template or "",
        "renderer": "artcraft" if use_artcraft else ("chrome-lane" if use_chrome else "effectcraft"),
        "output_format": ov_fmt,
        "asset": f"overlays/{safe_scene}{ov_ext}",
        "poll": "Call get_queue (or GET /reels/api/queue) until job.status == 'done', then reference asset in motion_plan.overlays[] or brolls[] with mode='overlay'.",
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
    _assert_reel_unlocked(slug)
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
    _assert_reel_unlocked(slug)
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
    _assert_reel_unlocked(slug)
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


async def _enqueue_gpu_paper(
    slug: str,
    scene_id: str,
    *,
    asset: str,
    crease_asset: str,
    duration_sec: float = 2.0,
    fps: int = 30,
    strength: float = 30.0,
    decay: str = "easeOutCubic",
    light: Optional[Dict[str, Any]] = None,
    resolution: str = "1080x1920",
    wait: bool = False,
) -> Dict[str, Any]:
    _assert_reel_unlocked(slug)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel not found: {slug}")
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_") or "scene"
    plate_path = _resolve_reel_media_file(slug, asset)
    crease_path = _resolve_reel_media_file(slug, crease_asset)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    out_mp4 = os.path.join(proj_dir, "work", "brolls", f"{safe_scene}_paper.mp4")

    result_box: Dict[str, Any] = {}

    async def _runner(job: Dict[str, Any]) -> str:
        jid = job["id"]
        res = await gpu_preprocess.run_paper_pipeline(
            plate_path,
            crease_path,
            out_mp4,
            duration_sec=duration_sec,
            fps=fps,
            strength=strength,
            decay=decay,
            light=light,
            resolution=resolution,
            job_id=jid,
            on_progress=lambda p, st, msg: job_queue.queue.update_progress(jid, p, msg, stage=st),
        )
        result_box["result"] = res
        return f"Paper unfold clip ready: {os.path.basename(out_mp4)}"

    enq = job_queue.queue.enqueue(
        lane="gpu",
        job_type=f"gpu_paper:{safe_scene}",
        reel_id=slug,
        title=f"{slug} paper ({safe_scene})",
        runner=_runner,
    )
    if wait:
        final_job = await job_queue.queue.wait_for(enq["job"]["id"], timeout=360.0)
        res = result_box.get("result") or {}
        return {
            "ok": final_job.get("status") == "done",
            "status": final_job.get("status"),
            "asset": f"brolls/{safe_scene}_paper.mp4",
            "frames": res.get("frames"),
            "seconds": res.get("seconds"),
            "job": final_job,
            "result": res,
        }
    return {"ok": True, "queued": True, **enq, "asset": f"brolls/{safe_scene}_paper.mp4", "output_mp4": out_mp4}


@router.post("/reels/api/{reel_id}/preprocess/parallax")
async def api_preprocess_parallax(reel_id: str, request: Request):
    """Run Depth Anything V2 + BiRefNet/LaMa -> 2.5D parallax clip on the serialized GPU lane."""
    slug = _sanitize_reel_id(reel_id)
    if _is_reel_locked(slug):
        return _locked_response(slug)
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
    if _is_reel_locked(slug):
        return _locked_response(slug)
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


@router.post("/reels/api/motion/templates/{template_id}/assets")
async def api_upload_motion_template_asset(template_id: str, request: Request):
    """Upload a PNG/JPEG image asset for a custom motion template (multipart: file, name)."""
    try:
        form = await request.form()
        file_obj = form.get("file")
        name = str(form.get("name") or "").strip()
        if file_obj is None or not hasattr(file_obj, "read"):
            return Response(content='{"error":"file is required (multipart)"}', status_code=400, media_type="application/json")
        if not name:
            return Response(content='{"error":"name is required"}', status_code=400, media_type="application/json")
        raw_bytes = await file_obj.read()
        content_type = str(getattr(file_obj, "content_type", "") or "")
        res = await asyncio.to_thread(
            motion_lane_renderer.upload_custom_motion_template_asset,
            template_id,
            name,
            raw_bytes,
            content_type,
        )
        return res
    except KeyError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/api/motion/templates/{template_id}/assets/{filename}")
async def api_get_motion_template_asset(template_id: str, filename: str):
    """Serve a stored image asset for a custom motion template."""
    safe_tid = re.sub(r"[^a-z0-9_-]+", "_", str(template_id or "").strip().lower()).strip("_")
    safe_file = os.path.basename(str(filename or "").strip())
    if not safe_tid or not safe_file or ".." in safe_file:
        return Response(content='{"error":"Invalid template asset path"}', status_code=400, media_type="application/json")
    full_path = os.path.join(motion_lane_renderer.CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR, safe_tid, safe_file)
    if not os.path.isfile(full_path):
        return Response(content='{"error":"Template asset not found"}', status_code=404, media_type="application/json")
    media_type = "image/png" if safe_file.lower().endswith(".png") else "image/jpeg"
    return FileResponse(full_path, media_type=media_type)


@router.post("/reels/api/{reel_id}/preprocess/paper")
async def api_preprocess_paper(reel_id: str, request: Request):
    """Warp a still plate along a crease normal map and relight with Lambert shading on the GPU lane."""
    slug = _sanitize_reel_id(reel_id)
    if _is_reel_locked(slug):
        return _locked_response(slug)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    scene_id = str(body.get("scene_id") or "").strip()
    asset = str(body.get("asset") or "").strip()
    crease_asset = str(body.get("crease_asset") or "").strip()
    if not scene_id or not asset or not crease_asset:
        return Response(
            content='{"error":"scene_id, asset, and crease_asset are required"}',
            status_code=400,
            media_type="application/json",
        )
    try:
        return await _enqueue_gpu_paper(
            slug=slug,
            scene_id=scene_id,
            asset=asset,
            crease_asset=crease_asset,
            duration_sec=float(body.get("duration_sec") or 2.0),
            fps=int(body.get("fps") or 30),
            strength=float(body.get("strength") if body.get("strength") is not None else 30.0),
            decay=str(body.get("decay") or "easeOutCubic"),
            light=body.get("light") if isinstance(body.get("light"), dict) else None,
            resolution=str(body.get("resolution") or "1080x1920"),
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
    if _is_reel_locked(slug):
        return _locked_response(slug)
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
    if _is_reel_locked(slug):
        return _locked_response(slug)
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
            preset=body.get("preset"),
            preset_layers=body.get("preset_layers") if isinstance(body.get("preset_layers"), list) else None,
            comp=str(body.get("comp") or "Overlay"),
            fps=int(body.get("fps") or 30),
            output_format=str(body.get("output_format") or "prores"),
            max_render_sec=float(body["max_render_sec"]) if body.get("max_render_sec") is not None else None,
            engine=body.get("engine"),
            vectorcraft_steps=body.get("vectorcraft_steps") if isinstance(body.get("vectorcraft_steps"), list) else None,
            parts=body.get("parts") if isinstance(body.get("parts"), list) else None,
            vector_assets=body.get("vector_assets") if isinstance(body.get("vector_assets"), list) else None,
            anicraft_steps=body.get("anicraft_steps") if isinstance(body.get("anicraft_steps"), list) else None,
            wait=body.get("wait") if "wait" in body else None,
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except overlay_renderer.OverlayRenderBudgetError as exc:
        code = "OVERLAY_BUDGET_ENVELOPE_EXCEEDED" if "OVERLAY_BUDGET_ENVELOPE_EXCEEDED" in str(exc) else "OVERLAY_RENDER_TIMEOUT"
        return Response(content=json.dumps({"error": str(exc), "code": code}), status_code=400, media_type="application/json")
    except ValueError as exc:
        code = getattr(exc, "code", None)
        payload = {"error": str(exc)}
        if code:
            payload["code"] = code
        return Response(content=json.dumps(payload), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/overlays/preview")
async def api_preview_overlay(reel_id: str, request: Request):
    """Render fast transparent candidate PNG stills + checkerboard contact sheet for an EffectCraft overlay."""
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
        return await _preview_overlay_impl(
            slug=slug,
            scene_id=str(body.get("scene_id") or "preview"),
            duration_sec=float(raw_dur or 3.0),
            template=body.get("template"),
            values=body.get("values") if isinstance(body.get("values"), dict) else None,
            jsx=body.get("jsx"),
            commands=body.get("commands") if isinstance(body.get("commands"), list) else None,
            preset=body.get("preset"),
            preset_layers=body.get("preset_layers") if isinstance(body.get("preset_layers"), list) else None,
            comp=str(body.get("comp") or "Overlay"),
            fps=int(body.get("fps") or 30),
            times=body.get("times") if isinstance(body.get("times"), list) else None,
            max_side=int(body.get("max_side") or 720),
            max_render_sec=float(body.get("max_render_sec") or 60.0),
        )
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        code = getattr(exc, "code", None)
        payload = {"error": str(exc)}
        if code:
            payload["code"] = code
        return Response(content=json.dumps(payload), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/api/effectcraft/effects")
async def api_list_effectcraft_effects(
    filter: str = "",
    q: str = "",
    category: str = "",
    include_params: bool = True,
    limit: int = 100,
):
    """Discover built-in EffectCraft effects, categories, and exact parameter schemas from the installed CLI."""
    try:
        return await asyncio.to_thread(
            overlay_renderer.list_effectcraft_effects,
            filter_str=(filter or q or ""),
            category=category or "",
            include_params=bool(include_params),
            limit=int(limit or 100),
        )
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.get("/reels/api/effectcraft/presets")
async def api_list_effectcraft_presets(filter: str = "", q: str = "", category: str = ""):
    """List custom .ecpreset files in libraries/ecpresets/ and EffectCraft built-in animation presets."""
    try:
        return await asyncio.to_thread(
            overlay_renderer.list_effectcraft_presets,
            filter_str=(filter or q or ""),
            category=category or "",
        )
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/effectcraft/presets")
async def api_save_effectcraft_preset(request: Request):
    """Save a designer-authored .ecpreset file into libraries/ecpresets/ (JSON with name + content_base64 or content_json)."""
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON object"}', status_code=400, media_type="application/json")
    name = str(body.get("name") or "").strip()
    if not name:
        return Response(content='{"error":"name is required"}', status_code=400, media_type="application/json")
    raw_bytes: bytes = b""
    if body.get("content_base64"):
        import base64
        try:
            raw_bytes = base64.b64decode(str(body["content_base64"]))
        except Exception as exc:
            return Response(content=json.dumps({"error": f"Invalid base64: {exc}"}), status_code=400, media_type="application/json")
    elif body.get("content_json") is not None:
        raw_bytes = json.dumps(body["content_json"], ensure_ascii=False, indent=2).encode("utf-8")
    elif body.get("content"):
        raw_bytes = str(body["content"]).encode("utf-8")
    else:
        return Response(content='{"error":"Provide content_base64, content_json, or content"}', status_code=400, media_type="application/json")
    try:
        return await asyncio.to_thread(overlay_renderer.save_effectcraft_preset, name, raw_bytes)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


async def _enqueue_artcraft_render(
    *,
    output_format: str = "prores",
    width: Optional[int] = None,
    height: Optional[int] = None,
    fps: int = 30,
    duration_sec: float = 3.0,
    vectorcraft_steps: Optional[list] = None,
    parts: Optional[list] = None,
    vector_assets: Optional[list] = None,
    anicraft_steps: Optional[list] = None,
    effectcraft_steps: Optional[list] = None,
    jsx: Optional[str] = None,
    comp: str = "Overlay",
    auto_import_svg: bool = True,
    reel_id: Optional[str] = None,
    scene_id: Optional[str] = None,
    qa_sheet: bool = False,
    wait: Optional[bool] = None,
) -> Dict[str, Any]:
    fmt = str(output_format or "prores").strip().lower()
    ext = artcraft_renderer._output_ext(fmt)
    slug = _sanitize_reel_id(reel_id) if reel_id else ""
    safe_scene = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene_id or "").strip()).strip("_") if scene_id else ""

    if slug:
        _assert_reel_unlocked(slug)
        rdir = _reel_dir(slug)
        if not os.path.isdir(rdir):
            raise FileNotFoundError(f"Reel not found: {slug}")
        if width is None or height is None:
            meta = _load_meta(slug)
            w_def, h_def = (1920, 1080) if (meta.get("format") or "reel") == "long" else (1080, 1920)
            width = width or w_def
            height = height or h_def
        base_name = safe_scene or f"artcraft_{artcraft_renderer.make_job_id()}"
        out_rel = f"overlays/{base_name}{ext}" if fmt in artcraft_renderer.VIDEO_OUTPUT_FORMATS else f"assets/{base_name}{ext}"
        out_abs = os.path.join(rdir, out_rel)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        out_url = f"/reels/files/{slug}/{out_rel}"
        qa_abs = os.path.join(os.path.dirname(out_abs), f"{base_name}_qa.png") if qa_sheet else None
        qa_url = f"/reels/files/{slug}/{os.path.dirname(out_rel)}/{base_name}_qa.png" if qa_sheet else None
    else:
        job_tag = artcraft_renderer.make_job_id()
        jdir = os.path.join(ARTCRAFT_DIR, job_tag)
        os.makedirs(jdir, exist_ok=True)
        width = width or 512
        height = height or 512
        fname = f"element{ext}"
        out_abs = os.path.join(jdir, fname)
        out_url = f"/reels/files/artcraft/{job_tag}/{fname}"
        qa_abs = os.path.join(jdir, "qa_sheet.png") if qa_sheet else None
        qa_url = f"/reels/files/artcraft/{job_tag}/qa_sheet.png" if qa_sheet else None

    is_video = fmt in artcraft_renderer.VIDEO_OUTPUT_FORMATS
    is_multi = sum(bool(x) for x in (vectorcraft_steps or parts or vector_assets, anicraft_steps, effectcraft_steps or jsx)) > 1
    should_wait = (not is_video and not is_multi) if wait is None else bool(wait)

    async def _run_sync(on_progress: Optional[Any] = None) -> Dict[str, Any]:
        res = await asyncio.to_thread(
            artcraft_renderer.render_artcraft_pipeline,
            output_path=out_abs,
            output_format=fmt,
            width=int(width),
            height=int(height),
            fps=int(fps or 30),
            duration_sec=float(duration_sec or 3.0),
            vectorcraft_steps=vectorcraft_steps,
            parts=parts,
            vector_assets=vector_assets,
            anicraft_steps=anicraft_steps,
            effectcraft_steps=effectcraft_steps,
            jsx=jsx,
            comp=comp or "Overlay",
            auto_import_svg=bool(auto_import_svg),
            qa_sheet_path=qa_abs,
            on_progress=on_progress,
        )
        if slug and fmt in artcraft_renderer.VIDEO_OUTPUT_FORMATS:
            work_ov = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", out_rel)
            os.makedirs(os.path.dirname(work_ov), exist_ok=True)
            shutil.copy2(out_abs, work_ov)
            if safe_scene:
                cur_meta = _load_meta(slug)
                scenes_list = list(cur_meta.get("scenes") or []) if isinstance(cur_meta.get("scenes"), list) else []
                ov_record = {
                    "template": "artcraft-custom",
                    "mode": "+".join(res.get("stages") or ["artcraft"]),
                    "renderer": "artcraft",
                    "asset": out_rel,
                    "duration_sec": float(duration_sec or 3.0),
                    "pix_fmt": res.get("pix_fmt", ""),
                    "alpha_verified": bool(res.get("alpha_verified")),
                    "alpha_stats": res.get("alpha_stats"),
                }
                found_idx = next(
                    (i for i, sc in enumerate(scenes_list) if isinstance(sc, dict) and str(sc.get("scene_id") or sc.get("id") or "") == safe_scene),
                    None,
                )
                if found_idx is not None:
                    scenes_list[found_idx]["overlay"] = ov_record
                else:
                    scenes_list.append({"scene_id": safe_scene, "overlay": ov_record})
                cur_meta["scenes"] = scenes_list
                _save_meta(slug, cur_meta)
        payload = {
            "status": "ok",
            "renderer": "artcraft",
            "stages": res.get("stages"),
            "output_format": fmt,
            "url": out_url,
            "asset": out_rel if slug else out_url,
            "alpha_verified": res.get("alpha_verified"),
            "alpha_stats": res.get("alpha_stats"),
            "size_bytes": res.get("size_bytes"),
        }
        if slug:
            payload["reel_id"] = slug
        if safe_scene:
            payload["scene_id"] = safe_scene
        if res.get("qa_sheet_path") and qa_url:
            payload["qa_sheet_url"] = qa_url
        if res.get("sprite_grid"):
            payload["sprite_grid"] = res["sprite_grid"]
        if res.get("pix_fmt"):
            payload["pix_fmt"] = res["pix_fmt"]
        return payload

    if should_wait:
        return await _run_sync()

    result_holder: Dict[str, Any] = {}

    async def _runner(job: Dict[str, Any]) -> Optional[str]:
        job_id = job["id"]
        job_queue.queue.update_progress(job_id, 5, "Starting ArtCraft pipeline…", stage="starting")
        res = await _run_sync(
            on_progress=lambda pct, st, msg: job_queue.queue.update_progress(job_id, pct, msg, stage=st)
        )
        result_holder["result"] = res
        extra_payload = {
            "url": res.get("url"),
            "asset": res.get("asset"),
            "output_format": res.get("output_format"),
            "size_bytes": res.get("size_bytes"),
            "alpha_verified": res.get("alpha_verified"),
            "alpha_stats": res.get("alpha_stats"),
            "pix_fmt": res.get("pix_fmt"),
            "stages": res.get("stages"),
        }
        if res.get("qa_sheet_url"):
            extra_payload["qa_sheet_url"] = res["qa_sheet_url"]
        if res.get("sprite_grid"):
            extra_payload["sprite_grid"] = res["sprite_grid"]
        job_queue.queue.update_progress(
            job_id,
            100,
            f"ArtCraft ready: {res['url']} ({res['output_format']})",
            stage="done",
            extra=extra_payload,
        )
        return f"ArtCraft ready: {res['url']} ({res['output_format']})"

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type=f"artcraft:{safe_scene or fmt}",
        reel_id=slug or "artcraft",
        title=f"ArtCraft ({fmt})",
        runner=_runner,
    )
    qjob = enq["job"]
    initial_extra: Dict[str, Any] = {
        "url": out_url,
        "output_format": fmt,
    }
    if qa_url:
        initial_extra["qa_sheet_url"] = qa_url
    if not enq.get("deduplicated"):
        job_queue.queue.update_progress(qjob["id"], 0, extra=initial_extra)
        qjob = dict(qjob)
        qjob["extra"] = {**(qjob.get("extra") or {}), **initial_extra}
    queued_resp: Dict[str, Any] = {
        "status": "queued",
        "deduplicated": bool(enq.get("deduplicated")),
        "job_id": qjob["id"],
        "job": qjob,
        "renderer": "artcraft",
        "output_format": fmt,
        "url": out_url,
        "poll": "Call get_queue (or GET /reels/api/queue) until job.status == 'done'; completion details appear in job.extra.",
    }
    if qa_url:
        queued_resp["qa_sheet_url"] = qa_url
    return queued_resp


@router.get("/reels/api/artcraft/guide")
async def api_artcraft_guide(tool: Optional[str] = None, filter: str = ""):
    """Compact ArtCraft guide + optional live CLI command schema discovery."""
    try:
        return JSONResponse({"ok": True, **artcraft_renderer.guide_payload(tool=tool, filter_str=filter)})
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/artcraft/render")
async def api_artcraft_render(request: Request):
    """Run the 1/2/3-stage ArtCraft pipeline (VectorCraft -> AniCraft -> EffectCraft)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        res = await _enqueue_artcraft_render(
            output_format=str(body.get("output_format") or "prores"),
            width=int(body["width"]) if body.get("width") is not None else None,
            height=int(body["height"]) if body.get("height") is not None else None,
            fps=int(body.get("fps") or 30),
            duration_sec=float(body.get("duration_sec") or 3.0),
            vectorcraft_steps=body.get("vectorcraft_steps") if isinstance(body.get("vectorcraft_steps"), list) else None,
            parts=body.get("parts") if isinstance(body.get("parts"), list) else None,
            vector_assets=body.get("vector_assets") if isinstance(body.get("vector_assets"), list) else None,
            anicraft_steps=body.get("anicraft_steps") if isinstance(body.get("anicraft_steps"), list) else None,
            effectcraft_steps=body.get("effectcraft_steps") if isinstance(body.get("effectcraft_steps"), list) else None,
            jsx=body.get("jsx"),
            comp=str(body.get("comp") or "Overlay"),
            auto_import_svg=bool(body.get("auto_import_svg", True)),
            reel_id=body.get("reel_id"),
            scene_id=body.get("scene_id"),
            qa_sheet=bool(body.get("qa_sheet", False)),
            wait=body.get("wait") if "wait" in body else None,
        )
        return JSONResponse(res)
    except ReelLockedError as exc:
        return _locked_response(exc.reel_id, str(exc))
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    except ReelLockedError as exc:
        return _locked_response(slug, str(exc))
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
    expected_channel_id: Optional[str] = None,
    scheduled_at: Optional[str] = None,
):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    meta = _load_meta(slug)
    reel_cid = _reel_channel_id_from_meta(meta)
    if expected_channel_id and str(expected_channel_id).strip().lower() != reel_cid:
        return _channel_forbidden_response(
            f"Reel '{slug}' belongs to channel '{reel_cid}', not '{expected_channel_id}'."
        )
    sched_raw = str(scheduled_at or "").strip() or None
    if sched_raw:
        try:
            publish_all.parse_scheduled_at(sched_raw, require_future=True)
        except ValueError as exc:
            return Response(
                content=json.dumps({"error": str(exc), "code": "INVALID_SCHEDULED_AT"}),
                status_code=400,
                media_type="application/json",
            )
    is_schedule = bool(sched_raw)
    action_gerund = "Scheduling" if is_schedule else "Publishing"
    action_noun = "Schedule" if is_schedule else "Publish"
    job_prefix = "schedule" if is_schedule else "publish"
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
    ch_profile = _channel_profile_safe(reel_cid)
    enabled_map = ch_profile.get("enabled_platforms") or channels.DEFAULT_ENABLED_PLATFORMS
    fmt = meta.get("format", "reel")
    if platforms_arg:
        try:
            requested_platforms = publish_all.normalize_platforms(platforms_arg, fmt)
        except ValueError as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
        disabled = [p for p in requested_platforms if not enabled_map.get(p, False)]
        if len(disabled) == len(requested_platforms):
            return Response(
                content=json.dumps({
                    "error": (
                        f"Platform(s) {', '.join(disabled)} are turned OFF in Settings for channel '{reel_cid}'."
                    ),
                    "code": "PLATFORM_DISABLED",
                    "channel_id": reel_cid,
                    "disabled_platforms": disabled,
                }),
                status_code=403,
                media_type="application/json",
            )
        target_platforms = requested_platforms
    else:
        allowed_for_fmt = publish_all.ALL_LONG_PLATFORMS if fmt == "long" else publish_all.ALL_REEL_PLATFORMS
        target_platforms = [p for p in allowed_for_fmt if bool(enabled_map.get(p, False))]
        if not target_platforms:
            return Response(
                content=json.dumps({
                    "error": f"All publishing platforms are turned OFF in Settings for channel '{reel_cid}'.",
                    "code": "ALL_PLATFORMS_DISABLED",
                    "channel_id": reel_cid,
                }),
                status_code=403,
                media_type="application/json",
            )

    async def _run_publish_job(job: dict) -> str:
        jid = job["id"]
        job_queue.queue.update_progress(
            jid,
            0,
            message=f"{action_gerund} to {', '.join(target_platforms)}…",
            stage=target_platforms[0],
            extra={
                "platforms": target_platforms,
                "current_platform": target_platforms[0],
                "results": {},
                **({"scheduled_at": sched_raw} if sched_raw else {}),
            },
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
                    **({"scheduled_at": sched_raw} if sched_raw else {}),
                },
            )

        results = await asyncio.to_thread(
            publish_all.publish_unified,
            slug,
            target_platforms,
            privacy,
            force,
            _on_pub_progress,
            reel_cid,
            sched_raw,
        )
        ok_count = sum(1 for v in results.values() if isinstance(v, dict) and v.get("url") and not v.get("skipped"))
        skip_count = sum(1 for v in results.values() if isinstance(v, dict) and v.get("skipped"))
        err_count = sum(1 for v in results.values() if isinstance(v, dict) and v.get("error"))
        parts = []
        if ok_count:
            parts.append(f"{ok_count} {'scheduled' if is_schedule else 'published'}")
        if skip_count:
            parts.append(f"{skip_count} skipped")
        if err_count:
            parts.append(f"{err_count} failed")
        summary_msg = ", ".join(parts) or f"{action_noun} complete"
        all_failed = bool(err_count and ok_count == 0 and skip_count == 0)

        disk_cleanup: Optional[Dict[str, Any]] = None
        if not all_failed and ok_count > 0 and _is_all_platforms_published(_load_meta(slug)):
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
        job_type=f"{job_prefix}:{','.join(target_platforms)}",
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
            **({"scheduled_at": sched_raw} if sched_raw else {}),
            "message": (
                f"Queued (#{qjob['position']}) for {', '.join(target_platforms)}"
                if qjob["position"]
                else f"{action_gerund} to {', '.join(target_platforms)}…"
            ),
        }
        _save_meta(slug, meta)

    pub_warnings = _channel_publishing_warnings(reel_cid, is_schedule)
    if async_mode:
        return {
            "status": "started" if qjob["status"] == "running" else "queued",
            "deduplicated": enq["deduplicated"],
            "job": qjob,
            "platforms": target_platforms,
            **({"scheduled_at": sched_raw} if sched_raw else {}),
            **({"warnings": pub_warnings} if pub_warnings else {}),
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
        **({"warnings": pub_warnings} if pub_warnings else {}),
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
    return await _publish_reel_impl(
        reel_id,
        platforms,
        force=force,
        privacy=privacy,
        async_mode=async_mode,
        expected_channel_id=_resolve_request_scoped_channel(request),
    )


@router.post("/reels/api/{reel_id}/schedule")
async def api_schedule_reel(reel_id: str, request: Request):
    """Native multi-platform schedule (YouTube publishAt + Facebook scheduled_publish_time) at exact scheduled_at."""
    limited = _rate_limited(request, "publish", 60)
    if limited:
        return limited
    platforms = None
    force = False
    privacy = "public"
    async_mode = False
    scheduled_at = ""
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
            scheduled_at = str(body.get("scheduled_at") or "").strip()
    except Exception:
        pass
    if not scheduled_at:
        return Response(
            content=json.dumps({
                "error": "scheduled_at is required (ISO-8601 with timezone, e.g. '2026-12-27T14:00:00+02:00').",
                "code": "INVALID_SCHEDULED_AT",
            }),
            status_code=400,
            media_type="application/json",
        )
    return await _publish_reel_impl(
        reel_id,
        platforms,
        force=force,
        privacy=privacy,
        async_mode=async_mode,
        expected_channel_id=_resolve_request_scoped_channel(request),
        scheduled_at=scheduled_at,
    )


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
    return await _publish_reel_impl(
        reel_id,
        [plat],
        force=force,
        privacy=privacy,
        async_mode=async_mode,
        expected_channel_id=_resolve_request_scoped_channel(request),
    )


def _save_motion_plan_sync(slug: str, plan_obj: dict, auto_align: Optional[bool] = None) -> dict:
    slug = _assert_reel_unlocked(slug)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise FileNotFoundError(f"Reel '{slug}' not found.")
    norm = motion_lane_renderer.validate_and_normalize_plan(plan_obj, reel_dir=rdir, reject_archived=True)
    should_align = norm["auto_align"] if auto_align is None else bool(auto_align)
    norm["auto_align"] = should_align
    align_warnings: list = []
    if should_align:
        proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
        asr_words = motion_lane_renderer.load_asr_words(rdir, proj_dir)
        if asr_words:
            norm = motion_lane_renderer.align_plan_to_asr(norm, asr_words)
            align_warnings = list((norm.get("meta") or {}).get("align_warnings") or [])
    plan_path = os.path.join(rdir, "motion_plan.json")
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(norm, f, indent=2, ensure_ascii=False)
    meta = _load_meta(slug)
    meta["render_lane"] = "motion"
    meta["motion_style"] = norm["style"]
    _save_meta(slug, meta)
    sfx_events = motion_lane_renderer.build_motion_sfx_events(norm)
    qa = motion_lane_renderer.qa_motion_plan_and_video(norm)
    return {
        "status": "ok",
        "reel_id": slug,
        "render_lane": "motion",
        "motion_style": norm["style"],
        "auto_align": should_align,
        "align_warnings": align_warnings,
        "plan": norm,
        "sfx_events_count": len(sfx_events),
        "qa": qa,
    }


def _preview_motion_stills_sync(
    slug: str,
    times: Optional[list] = None,
    scale: float = 0.5,
    candidate_plan: Optional[dict] = None,
) -> dict:
    slug = _sanitize_reel_id(slug)
    rdir = _reel_dir(slug)
    if isinstance(candidate_plan, dict) and candidate_plan:
        plan_obj = motion_lane_renderer.validate_and_normalize_plan(candidate_plan, reel_dir=rdir, reject_archived=True)
    else:
        plan_path = os.path.join(rdir, "motion_plan.json")
        if not os.path.isfile(plan_path):
            raise FileNotFoundError(
                f"No motion_plan.json found for reel '{slug}'. Save one via POST /reels/api/{slug}/motion-plan first, or pass an unsaved candidate 'plan' object."
            )
        with open(plan_path, "r", encoding="utf-8") as f:
            plan_obj = json.load(f)
    out_dir = os.path.join(rdir, "motion_preview")
    res = motion_lane_renderer.render_motion_stills(
        plan_obj, out_dir, times=times, contact_sheet=True, reel_dir=rdir, scale=scale
    )
    stills_out = [
        {
            "time_sec": s["time_sec"],
            "filename": s["filename"],
            "url": f"/reels/files/{slug}/motion_preview/{s['filename']}",
        }
        for s in res["stills"]
    ]
    sheet_url = f"/reels/files/{slug}/motion_preview/contact_sheet.png" if res.get("contact_sheet") else None
    return {
        "status": "ok",
        "reel_id": slug,
        "style": res["style"],
        "contact_sheet_url": sheet_url,
        "stills": stills_out,
    }


@router.get("/reels/api/{reel_id}/motion-plan")
async def api_get_motion_plan(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    plan_path = os.path.join(_reel_dir(slug), "motion_plan.json")
    if not os.path.isfile(plan_path):
        return Response(content='{"error":"No motion_plan.json for this reel"}', status_code=404, media_type="application/json")
    with open(plan_path, "r", encoding="utf-8") as f:
        return json.load(f)


@router.post("/reels/api/{reel_id}/motion-plan")
async def api_save_motion_plan(reel_id: str, request: Request):
    """Validate, optionally ASR-align, and save motion_plan.json for a reel."""
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    plan_obj = body.get("plan") if isinstance(body.get("plan"), dict) else body
    raw_align = body.get("auto_align")
    auto_align: Optional[bool] = None if raw_align is None else bool(raw_align)
    try:
        return await asyncio.to_thread(_save_motion_plan_sync, reel_id, plan_obj, auto_align)
    except ReelLockedError as exc:
        return _locked_response(exc.reel_id, str(exc))
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.post("/reels/api/{reel_id}/motion-preview")
async def api_preview_motion_stills(reel_id: str, request: Request):
    """Render fast motion_lane preview stills + contact sheet PNG for visual QA (supports optional unsaved candidate plan)."""
    times = None
    scale = 0.5
    candidate_plan = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            if isinstance(body.get("times"), list):
                times = [float(x) for x in body["times"]]
            if body.get("scale") is not None:
                scale = max(0.25, min(1.0, float(body["scale"])))
            if isinstance(body.get("plan"), dict):
                candidate_plan = body["plan"]
    except Exception:
        pass
    try:
        return await asyncio.to_thread(_preview_motion_stills_sync, reel_id, times, scale, candidate_plan)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


# ---------- P2.13 Tester Reviews & Recommendations ----------


@router.get("/reels/api/{reel_id}/tester-reviews")
async def api_list_tester_reviews(
    reel_id: str,
    version: Optional[str] = None,
    verdict: Optional[str] = None,
    tester: Optional[str] = None,
    has_open_recommendations: Optional[bool] = None,
):
    """List append-only tester review entries for a reel (newest first)."""
    import tester_reviews as _tr
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content=json.dumps({"error": f"Reel '{slug}' not found"}), status_code=404, media_type="application/json")
    return await asyncio.to_thread(
        _tr.list_tester_reviews,
        slug,
        version=version,
        verdict=verdict,
        tester=tester,
        has_open_recommendations=has_open_recommendations,
        reels_dir=REELS_BASE,
    )


@router.post("/reels/api/{reel_id}/tester-reviews")
async def api_save_tester_review(reel_id: str, request: Request):
    """Append a tester review entry bound to the reel's current or specified version."""
    import tester_reviews as _tr
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content=json.dumps({"error": f"Reel '{slug}' not found"}), status_code=404, media_type="application/json")
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    entry = body.get("entry") if isinstance(body, dict) and isinstance(body.get("entry"), dict) else body
    try:
        rec = await asyncio.to_thread(
            _tr.save_tester_review,
            slug,
            entry,
            reels_dir=REELS_BASE,
            viedit_dir=VIEDIT_PROJECTS_DIR,
        )
        return {"status": "ok", "review": rec}
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.patch("/reels/api/{reel_id}/tester-reviews/{review_id}/recommendations/{item_index}")
async def api_update_recommendation_status(reel_id: str, review_id: str, item_index: int, request: Request):
    """Update a recommendation's status (open|applied|rejected) without changing its text."""
    import tester_reviews as _tr
    slug = _sanitize_reel_id(reel_id)
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    status_val = str((body or {}).get("status") or "").strip()
    decided_by = str((body or {}).get("decided_by") or "").strip()
    try:
        item = await asyncio.to_thread(
            _tr.update_recommendation_status,
            slug,
            review_id,
            item_index,
            status_val,
            decided_by=decided_by,
            reels_dir=REELS_BASE,
        )
        return {"status": "ok", "recommendation": item}
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except IndexError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")


# ---------- Social Posts & Comments (YouTube-only, API-only, bypasses REEL_LOCKED) ----------


def _check_social_reel_access(slug: str, request: Request) -> Optional[Response]:
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(
            content=json.dumps({"error": f"Reel '{slug}' not found", "code": "REEL_NOT_FOUND", "error_code": "REEL_NOT_FOUND"}),
            status_code=404,
            media_type="application/json",
        )
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        mpath = os.path.join(rdir, "metadata.json")
        meta: Dict[str, Any] = {}
        if os.path.isfile(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as mf:
                    loaded = json.load(mf)
                    if isinstance(loaded, dict):
                        meta = loaded
            except Exception:
                meta = {}
        reel_cid = _reel_channel_id_from_meta(meta)
        if reel_cid != scoped_cid:
            return _channel_forbidden_response(
                f"Scoped key for '{scoped_cid}' cannot access reel '{slug}' (channel '{reel_cid}')."
            )
    return None


def _social_actor(request: Request) -> str:
    role = _agent_role(request)
    if role:
        return role
    scoped_cid = _resolve_request_scoped_channel(request)
    if scoped_cid:
        return f"channel:{scoped_cid}"
    return "mohamed"


def _social_err_response(exc: Exception) -> Response:
    import social_posts as _sp
    if isinstance(exc, _sp.SocialPostError):
        return Response(
            content=json.dumps(exc.to_dict(), ensure_ascii=False),
            status_code=exc.status_code,
            media_type="application/json",
        )
    return Response(
        content=json.dumps({"error": str(exc), "code": "SOCIAL_ERROR", "error_code": "SOCIAL_ERROR"}),
        status_code=400,
        media_type="application/json",
    )


@router.get("/reels/api/{reel_id}/social-items")
async def api_list_social_items(
    reel_id: str,
    request: Request,
    kind: Optional[str] = None,
    platform: Optional[str] = None,
    status: Optional[str] = None,
):
    """List social teaser drafts and YouTube comment items for a reel (bypasses REEL_LOCKED)."""
    import social_posts as _sp
    slug = _sanitize_reel_id(reel_id)
    guard = _check_social_reel_access(slug, request)
    if guard is not None:
        return guard
    try:
        return await asyncio.to_thread(
            _sp.list_social_items,
            slug,
            kind=kind,
            platform=platform,
            status=status,
            reels_dir=REELS_BASE,
        )
    except Exception as exc:
        return _social_err_response(exc)


@router.post("/reels/api/{reel_id}/social-items")
async def api_create_social_item(reel_id: str, request: Request):
    """Create a YouTube teaser draft or comment draft for a reel (bypasses REEL_LOCKED)."""
    import social_posts as _sp
    slug = _sanitize_reel_id(reel_id)
    guard = _check_social_reel_access(slug, request)
    if guard is not None:
        return guard
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON","code":"INVALID_JSON"}', status_code=400, media_type="application/json")
    try:
        item = await asyncio.to_thread(
            _sp.create_social_item,
            slug,
            body if isinstance(body, dict) else {},
            actor=_social_actor(request),
            reels_dir=REELS_BASE,
        )
        return {"status": "ok", "deduplicated": bool(item.get("deduplicated", False)), "item": item}
    except Exception as exc:
        return _social_err_response(exc)


@router.patch("/reels/api/{reel_id}/social-items/{item_id}")
async def api_update_social_item(reel_id: str, item_id: str, request: Request):
    """Edit a draft/approved/failed social item; resets approval if text or cover changes."""
    import social_posts as _sp
    slug = _sanitize_reel_id(reel_id)
    guard = _check_social_reel_access(slug, request)
    if guard is not None:
        return guard
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON","code":"INVALID_JSON"}', status_code=400, media_type="application/json")
    try:
        item = await asyncio.to_thread(
            _sp.update_social_item,
            slug,
            str(item_id or "").strip(),
            body if isinstance(body, dict) else {},
            actor=_social_actor(request),
            reels_dir=REELS_BASE,
        )
        return {"status": "ok", "item": item}
    except Exception as exc:
        return _social_err_response(exc)


@router.post("/reels/api/{reel_id}/social-items/{item_id}/approve")
async def api_approve_social_item(reel_id: str, item_id: str, request: Request):
    """Approve a social item using server-derived actor identity (never caller-supplied)."""
    import social_posts as _sp
    slug = _sanitize_reel_id(reel_id)
    guard = _check_social_reel_access(slug, request)
    if guard is not None:
        return guard
    try:
        item = await asyncio.to_thread(
            _sp.approve_social_item,
            slug,
            str(item_id or "").strip(),
            actor=_social_actor(request),
            reels_dir=REELS_BASE,
        )
        return {"status": "ok", "item": item}
    except Exception as exc:
        return _social_err_response(exc)


@router.post("/reels/api/{reel_id}/social-items/{item_id}/send")
async def api_send_social_item(reel_id: str, item_id: str, request: Request):
    """Send an approved social item via API (YouTube comments only; zero browser fallback)."""
    import social_posts as _sp
    slug = _sanitize_reel_id(reel_id)
    guard = _check_social_reel_access(slug, request)
    if guard is not None:
        return guard
    body: Dict[str, Any] = {}
    try:
        raw = await request.json()
        if isinstance(raw, dict):
            body = raw
    except Exception:
        body = {}
    dry_run = bool(body.get("dry_run", False))
    try:
        res = await asyncio.to_thread(
            _sp.send_social_item,
            slug,
            str(item_id or "").strip(),
            actor=_social_actor(request),
            dry_run=dry_run,
            reels_dir=REELS_BASE,
        )
        return {"status": "ok", **res}
    except Exception as exc:
        return _social_err_response(exc)


@router.post("/reels/api/{reel_id}/social-items/{item_id}/cancel")
async def api_cancel_social_item(reel_id: str, item_id: str, request: Request):
    """Cancel an unsent social item."""
    import social_posts as _sp
    slug = _sanitize_reel_id(reel_id)
    guard = _check_social_reel_access(slug, request)
    if guard is not None:
        return guard
    try:
        item = await asyncio.to_thread(
            _sp.cancel_social_item,
            slug,
            str(item_id or "").strip(),
            actor=_social_actor(request),
            reels_dir=REELS_BASE,
        )
        return {"status": "ok", "item": item}
    except Exception as exc:
        return _social_err_response(exc)


# ---------- Remote Streamable HTTP MCP Endpoint (Auth via REELS_API_KEY) ----------


from reels_mcp import (
    MCP_TOOLS_SPEC, _mcp_require, _dispatch_mcp_tool, _mcp_server_info_payload, mcp_jsonrpc_endpoint,
    router as _mcp_router,
)

router.routes.extend(_mcp_router.routes)
