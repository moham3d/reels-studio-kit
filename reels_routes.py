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
import json
import mimetypes
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

import flow_media
import job_queue
import rate_limit
import reel_review
import reels_session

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
    thumb_file = _find_asset(rdir, "thumb", IMAGE_EXTS)
    post_file = _find_asset(rdir, "post", IMAGE_EXTS)
    video_file = _find_asset(rdir, "final", VIDEO_EXTS)
    has_script = os.path.isfile(os.path.join(rdir, "script.txt"))
    has_thumb_prompt = os.path.isfile(os.path.join(rdir, "thumb_prompt.txt"))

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
            "url": f"/reels/files/{reel_id}/{fname}",
        }

    return {
        "vo": _file_info(vo_file),
        "thumb": _file_info(thumb_file),
        "post": _file_info(post_file),
        "video": _file_info(video_file),
        "script": _file_info("script.txt") if has_script else None,
        "thumb_prompt": _file_info("thumb_prompt.txt") if has_thumb_prompt else None,
    }


def _normalize_format(val: Any) -> str:
    return "long" if str(val or "").strip().lower() == "long" else "reel"


def _derived_aspect(fmt: str) -> str:
    return "16:9" if fmt == "long" else "9:16"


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
        "template_id": meta.get("template_id", ""),
        "bgm_track": meta.get("bgm_track", ""),
        "bgm_offset_sec": meta.get("bgm_offset_sec", "0"),
        "cover_mode": meta.get("cover_mode", "keep"),
        "hook_line1": meta.get("hook_line1", ""),
        "hook_line2": meta.get("hook_line2", ""),
        "publish_mode": meta.get("publish_mode", "render_only"),
        "publish_platforms": meta.get("publish_platforms", "youtube,facebook"),
        "post_prompt": meta.get("post_prompt", ""),
        "art_style": meta.get("art_style", ""),
        "caption_style": meta.get("caption_style", "cairo_bottom_pop"),
        "audience_tone": meta.get("audience_tone", "curious-documentary"),
        "format": _normalize_format(meta.get("format")),
        "aspect_ratio": _derived_aspect(_normalize_format(meta.get("format"))),
        "created_at": meta.get("created_at") or _now_iso(),
        "updated_at": meta.get("updated_at") or _now_iso(),
        "render_job": meta.get("render_job") or {"status": "idle", "message": ""},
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


@router.get("/reels/settings")
async def reels_settings_removed():
    return Response(content='{"error":"Settings page removed (zero-token mode)"}', status_code=404, media_type="application/json")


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
    art_style: str = Form(""),
    caption_style: str = Form("cairo_bottom_pop"),
    audience_tone: str = Form("curious-documentary"),
    format: str = Form("reel"),
    template_id: str = Form(""),
    bgm_track: str = Form(""),
    bgm_offset_sec: str = Form("0"),
    cover_mode: str = Form("keep"),
    hook_line1: str = Form(""),
    hook_line2: str = Form(""),
    publish_mode: str = Form("render_only"),
    publish_platforms: str = Form("youtube,facebook"),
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
        ("art_style", art_style),
        ("caption_style", caption_style),
        ("audience_tone", audience_tone),
    ):
        if pval is not None and str(pval).strip() != "":
            existing[pkey] = str(pval).strip()
    existing["format"] = _normalize_format(format if format.strip() else existing.get("format"))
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
        "id": "smart-hybrid",
        "name": "المخرج الذكي المدمج (Smart Hybrid Studio)",
        "desc": "القالب الذكي الوحيد الموصى به: يمزج لكل مشهد أنسب أداة من السيرفر (Google Flow + Remotion 16 motionOverlays + HyperFrames + Stickman + VFX + Paper/Whoosh SFX + 8 خطوط عربية).",
        "tools": "Google Flow + Remotion motionOverlays + HyperFrames + Stickman + VFX + Paper SFX + 8 Arabic Fonts",
        "visual_source": "hybrid_multi_engine",
        "ken_burns": True,
        "overlays": ["motionOverlays[] (16 Remotion snippets)", "brolls[] (Flow video/images)", "hyperframes[]", "stickman-broll", "vfx-overlay"],
        "caption_style": "editorial / word-pill / karaoke-pill",
        "example_reel": "water-body",
        "font_spec": "8 Arabic Fonts: cairo, amiri, tajawal, ibm-plex, changa, lalezar, playpen, markazi",
        "caption_spec": "Adaptive (Editorial Parchment Inline or Word-Pill · Solid PaintOrder)",
        "motion_spec": "Beat-by-beat mix: Flow/AI hooks + Remotion SVG charts + Stickman/HyperFrames + Paper/Whoosh SFX",
        "best_for": "All Reels & 16:9 Documentaries (mixes every server snippet dynamically)",
        "agent_recipe": "1) Fetch GET /reels/api/capabilities -> 2) Pick matching Arabic font per scene (amiri for parchment/history, ibm-plex/tajawal for science/data, lalezar/changa for hooks) -> 3) Mix brolls[], motionOverlays[], hyperframes[], sfx[] -> 4) POST /reels/api/{reel_id}/edit-plan -> 5) POST /reels/api/{reel_id}/render.",
        "preview_url": "/reels/templates-assets/smart-hybrid.png",
    },
    {
        "id": "paper-3d-motion",
        "name": "الورق ثلاثي الأبعاد والرسوم المتحركة (Paper-Cut 2.5D Motion)",
        "desc": "قالب بصري يجمع بين ورق البردي الدافئ ورسوم توضيحية متحركة مقصوصة متعددة الطبقات (أمواج، قطرات، كريستالات، مجسمات علمية) بظلال ساقطة وعمق 2.5D وحركة مستمرة بدل الكروت المسطحة.",
        "tools": "HyperFrames (Paper-Cut SVG + GSAP 2.5D) + Remotion Editorial Backdrop & Captions + Paper/Whoosh SFX",
        "visual_source": "paper_cut_25d_hyperframes",
        "ken_burns": False,
        "overlays": [
            "hyperframes[] (layered paper-cut SVG + drop-shadow depth)",
            "motionOverlays[] (editorial-cover + grid-bg / charts with shadows)",
            "visualEffects (vignette, filmGrain)",
        ],
        "caption_style": "editorial_inline_no_box",
        "example_reel": "",
        "font_spec": "Recommended: tajawal, amiri, lalezar (solid paintOrder editorial ink)",
        "caption_spec": "Editorial Inline (no dark box · #1F1812 ink · crimson/coral keyword highlight)",
        "motion_spec": "Multi-layer SVG parallax + continuous ambient motion (waves, droplets, floating crystals) + layered soft drop-shadows (2.5D paper-cut depth)",
        "best_for": "Science, Nature, Geography & Documentary Reels needing rich illustrated motion and tangible depth on parchment paper",
        "agent_recipe": (
            "1) Use editorial parchment palette (#EADBC0 / #F4E8CE) via grid-bg or editorial shell -> "
            "2) Build custom HyperFrames HTML/SVG scenes (transparent background) with 3+ depth layers, SVG feDropShadow / CSS drop-shadow, subtle 3D tilt/parallax, and continuous ambient motion (waves, droplets, rotating crystals, particles) -> "
            "3) Place HyperFrames in hyperframes[] (layer:'below-captions') paired with editorial captions (captionStyle.preset:'editorial') and paper-turn/shimmer/whoosh SFX."
        ),
        "preview_url": "/reels/templates-assets/paper-3d-motion.png",
    },
    {
        "id": "snippet-remotion-charts",
        "name": "Snippet: Remotion Data & Charts",
        "desc": "حزمة Snippets للرسوم البيانية والأرقام داخل motionOverlays[]: stat-counter, donut-chart, bar-chart, comparison-chart, funnel-chart, bullet-chart.",
        "tools": "Remotion motionOverlays[] (theme: editorial | dark | custom)",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["stat-counter", "donut-chart", "bar-chart", "comparison-chart", "funnel-chart", "bullet-chart"],
        "caption_style": "editorial / word-pill",
        "example_reel": "water-body",
        "font_spec": "Supports all 8 Arabic fonts via overlay.font (recommended: ibm-plex, tajawal, lalezar)",
        "caption_spec": "Compatible with editorial & word-pill presets",
        "motion_spec": "SVG strokeDashoffset arcs, easeOutExpo counting, staggered bars",
        "best_for": "Statistics, Comparisons, Health/Finance metrics & Study breakdowns",
        "agent_recipe": "Add to motionOverlays[]: {template:'donut-chart'|'bar-chart'|'stat-counter'|'comparison-chart'|'funnel-chart'|'bullet-chart', startSec, endSec, theme:'editorial'|'dark', font:'ibm-plex', items:[...], values:[...], metric:'%'}",
        "preview_url": "/reels/templates-assets/remotion-data-viz.png",
    },
    {
        "id": "snippet-remotion-editorial",
        "name": "Snippet: Parchment Covers & Quotes",
        "desc": "حزمة Snippets للأغلفة والعناوين والاقتباسات على ورق البردي: editorial-cover, chapter-title, quote-highlight, lower-third, subscribe-cta.",
        "tools": "Remotion motionOverlays[] + paper-turn / paper-rustle SFX",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["editorial-cover", "chapter-title", "quote-highlight", "lower-third", "subscribe-cta"],
        "caption_style": "editorial",
        "example_reel": "water-body",
        "font_spec": "Recommended: amiri, markazi, cairo, lalezar",
        "caption_spec": "Editorial Inline (solid paintOrder, no dark box)",
        "motion_spec": "Masthead rules, highlighter marker wipe, spring CTA & aged parchment fibers",
        "best_for": "Hooks, Documentary Chapters, Quotes, Speaker Lower-Thirds & CTAs",
        "agent_recipe": "Add to motionOverlays[]: {template:'editorial-cover'|'quote-highlight'|'lower-third'|'subscribe-cta', startSec, endSec, theme:'editorial', font:'amiri', kicker, title, subtitle, highlightText}",
        "preview_url": "/reels/templates-assets/remotion-editorial-cover.png",
    },
    {
        "id": "snippet-remotion-timeline",
        "name": "Snippet: Timeline, Flow & Steps",
        "desc": "حزمة Snippets للشرح المتسلسل والتواريخ والخطوات: timeline-era, explainer-flow, progress-steps.",
        "tools": "Remotion motionOverlays[] + paper-turn SFX",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["timeline-era", "explainer-flow", "progress-steps"],
        "caption_style": "editorial",
        "example_reel": "",
        "font_spec": "Recommended: tajawal, ibm-plex, cairo",
        "caption_spec": "Editorial Inline / Word-Pill",
        "motion_spec": "Growing timeline track, staggered steps & directional cause-effect arrows",
        "best_for": "History eras ('Year | Event'), Biological processes & Actionable steps",
        "agent_recipe": "Add to motionOverlays[]: {template:'timeline-era'|'explainer-flow'|'progress-steps', startSec, endSec, items:[...], theme:'editorial', font:'tajawal'}",
        "preview_url": "/reels/templates-assets/remotion-timeline-flow.png",
    },
    {
        "id": "snippet-arabic-fonts",
        "name": "Snippet: 8 Arabic Fonts & Caption Presets",
        "desc": "الخطوط العربية الـ 8 المدمجة (cairo, amiri, tajawal, ibm-plex, changa, lalezar, playpen, markazi) + 5 أنماط كابشن (editorial, word-pill, boxed, clean-shadow, neon).",
        "tools": "Viedit Bundled Fonts + Captions.tsx (paintOrder: stroke fill)",
        "visual_source": "captions_and_fonts",
        "ken_burns": False,
        "overlays": ["captionStyle.font", "motionOverlays[].font", "captionStyle.preset", "captionStyle.animation"],
        "caption_style": "editorial / word-pill / boxed / clean-shadow / neon",
        "example_reel": "water-body",
        "font_spec": "amiri (Heritage/Parchment) · ibm-plex/tajawal (Tech/Med) · lalezar/changa (Bold Hooks) · cairo/playpen/markazi",
        "caption_spec": "7 Animations: pop, slide-up, fade, karaoke-pill, typewriter, bounce, none",
        "motion_spec": "Per-scene font override supported on every motionOverlay",
        "best_for": "Matching typography tone to every niche & visual backdrop",
        "agent_recipe": "Set captionStyle.font ('tajawal'|'amiri'|'ibm-plex'|'cairo'|'lalezar'|'changa'|'playpen'|'markazi') & per-overlay font in motionOverlays[].",
        "preview_url": "/reels/templates-assets/remotion-editorial-motion.png",
    },
    {
        "id": "snippet-hyperframes-svg",
        "name": "Snippet: HyperFrames Custom SVG + GSAP",
        "desc": "مشاهد HTML/CSS/SVG + GSAP مخصصة بالكامل لرسوم متجهة غنية (>8 مسارات) أو خلفيات ملونة (editorial-paper, pop-coral, mint-breeze, lavender-dream, sunset-citrus).",
        "tools": "Viedit hyperframe CLI (HTML/CSS/SVG + GSAP)",
        "visual_source": "hyperframes_svg",
        "ken_burns": False,
        "overlays": ["hyperframes[] (rendered HTML/SVG+GSAP scenes)"],
        "caption_style": "editorial_inline_no_box",
        "example_reel": "",
        "font_spec": "Cairo / Custom Web Fonts in HTML",
        "caption_spec": "Editorial Inline or Dark Pill",
        "motion_spec": "GSAP stroke-dashoffset draw-on, pulsing rings & custom vector diagrams",
        "best_for": "Bespoke anatomical/scientific illustrations not covered by standard charts",
        "agent_recipe": "Render custom HTML/SVG+GSAP scene via `viedit hyperframe <proj> <sceneId> --html ...` and reference in hyperframes[].",
        "preview_url": "/reels/templates-assets/editorial-paper.png",
    },
    {
        "id": "snippet-stickman-vfx",
        "name": "Snippet: Stickman, Motion-Copy & WebGL VFX",
        "desc": "حزمة Snippets للشخصيات والحركات الجاهزة والمؤثرات البصرية: stickman-broll, motion-copy (10 وصفات), vfx-overlay (rgb-glitch, holo-pixel, crt-retro).",
        "tools": "Viedit stickman-broll + motion-copy + vfx-overlay",
        "visual_source": "viedit_stickman",
        "ken_burns": False,
        "overlays": ["stickman-broll", "motion-copy (whip-blur, morph-orbit, node-journey, blobs-reveal, glass-card, word-bars, liquid-shape, scramble-title, end-card, manifesto-reel)", "vfx-overlay"],
        "caption_style": "word-pill / neon",
        "example_reel": "",
        "font_spec": "Cairo / Changa / Lalezar",
        "caption_spec": "Bottom Pop / Neon",
        "motion_spec": "3-beat Stickman + 10 Motion-Copy recipes + WebGL shader overlays",
        "best_for": "Fast-paced explainers, tech/glitch hooks & animated character beats",
        "agent_recipe": "Render via `viedit stickman-broll`, `viedit motion-copy`, or `viedit vfx-overlay` and place in brolls[]/hyperframes[].",
        "preview_url": "/reels/templates-assets/stickman-dark.png",
    },
    {
        "id": "snippet-flow-kenburns",
        "name": "Snippet: Google Flow AI Video & Ken Burns",
        "desc": "توليد لقطات فيديو 9:16/16:9 عبر Google Flow Veo أو 5 صور AI متحركة بـ Ken Burns zoompan ودمجها كـ brolls[] تحت الكروت الشفافة.",
        "tools": "Google Flow (CDP 9223) + ffmpeg zoompan + Remotion visualEffects",
        "visual_source": "google_flow",
        "ken_burns": True,
        "overlays": ["brolls[] (fullscreen | pip, opacity 0..1)", "visualEffects (vignette, filmGrain, lightLeak, scanlines, particles)"],
        "caption_style": "word-pill / boxed",
        "example_reel": "egyptian-blue",
        "font_spec": "Cairo / Tajawal / Lalezar",
        "caption_spec": "Bottom Pop · Dark Pill",
        "motion_spec": "Cinematic AI video or alternating Ken Burns zoom/pan (30fps)",
        "best_for": "Photorealistic / dramatic period / nature scenes behind transparent overlays",
        "agent_recipe": "Generate images/videos in open Flow tab (CDP 9223), place in brolls[], and layer transparent dark motionOverlays[] on top.",
        "preview_url": "/reels/templates-assets/flow-images-ken-burns.png",
    },
]

SERVER_CAPABILITIES = {
    "service": "reels-studio + viedit",
    "version": "2.1",
    "smart_template": "smart-hybrid",
    "paper_3d_motion_spec": {
        "template_id": "paper-3d-motion",
        "style": "Paper-cut 2.5D layered SVG/HTML illustrations with soft cast shadows over warm parchment paper",
        "palette": {
            "parchment_bg": "#EADBC0",
            "parchment_center": "#F4E8CE",
            "ink": "#1F1812",
            "accent_terracotta": "#8B3A2B",
            "water_deep": "#2A5775",
            "water_mid": "#4A7C9B",
            "water_light": "#78A7C2",
            "highlight_red": "#DC2626",
        },
        "depth_and_shadows": [
            "Every foreground illustration uses SVG feDropShadow or CSS drop-shadow(0 12px 20px rgba(31,24,18,0.22)) so elements feel lifted off the paper.",
            "Layer 1: parchment grid-bg (layer:'background'). Layer 2: mid-ground waves/diagrams. Layer 3: foreground hero objects (droplets, faceted crystals, callouts) with stronger shadows and parallax.",
            "Keep continuous ambient motion (gentle wave oscillation, falling droplets with ripples, rotating 3D-shaded polygons) instead of static cards.",
        ],
    },
    "recommended_workflow": [
        "1. Inspect GET /reels/api/capabilities and GET /reels/api/{reel_id}.",
        "2. Inspect actual speech timing of vo.wav / vo_bgm.wav (silencedetect or ASR) so captions and scenes match spoken words.",
        "3. Build edit_plan.json combining brolls[], motionOverlays[], hyperframes[], captions[], visualEffects, and sfx[] beat-by-beat.",
        "4. Upload plan via POST /reels/api/{reel_id}/edit-plan (JSON body or multipart file).",
        "5. Run POST /reels/api/{reel_id}/review (or MCP review_reel) and apply the modification plan.",
        "6. Trigger render via POST /reels/api/{reel_id}/render (review runs first; 409 + review if needs_changes) and poll GET /reels/api/{reel_id}.",
    ],
    "aspect_presets": {
        "9:16": {"width": 1080, "height": 1920, "use": "Reels / Shorts / TikTok"},
        "16:9": {"width": 1920, "height": 1080, "use": "YouTube Long Videos"},
        "4:5": {"width": 1080, "height": 1350, "use": "Instagram Feed"},
        "1:1": {"width": 1080, "height": 1080, "use": "Square Social"},
    },
    "fonts": [
        {"id": "cairo", "family": "Cairo", "best_for": "General modern Arabic & clean UI"},
        {"id": "amiri", "family": "Amiri", "best_for": "Aged parchment, history, quotes & editorial covers"},
        {"id": "tajawal", "family": "Tajawal", "best_for": "Clean readable science, steps & captions"},
        {"id": "ibm-plex", "family": "IBM Plex Sans Arabic", "best_for": "Medical, technical & data charts"},
        {"id": "changa", "family": "Changa", "best_for": "Wide bold titles & social hooks"},
        {"id": "lalezar", "family": "Lalezar", "best_for": "Heavy high-impact numbers & hooks"},
        {"id": "playpen", "family": "Playpen Sans Arabic", "best_for": "Casual, friendly handwritten storytelling"},
        {"id": "markazi", "family": "Markazi Text", "best_for": "Classic editorial & documentary subtitles"},
        {"id": "system", "family": "Segoe UI / Tahoma", "best_for": "Fallback system font"},
    ],
    "caption_presets": ["editorial", "word-pill", "boxed", "clean-shadow", "neon"],
    "caption_animations": ["pop", "slide-up", "fade", "karaoke-pill", "typewriter", "bounce", "none"],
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
        "layer": ["background", "below-captions", "above-captions"],
        "placement": ["top", "center", "bottom", "fullscreen"],
        "theme": ["editorial", "dark", "custom"],
        "transparent": "boolean (true to overlay over brolls/video, false for full parchment/dark card)",
        "rtl": "boolean (default true)",
        "font": "any of the 8 Arabic fonts (optional, inherits captionStyle.font)",
        "custom_colors": ["bgColor", "accentColor", "inkColor"],
    },
    "sfx_bundled": ["paper-turn", "paper-rustle", "whoosh-in", "whoosh-out", "pop", "shimmer", "tick", "thump", "ding", "swoosh-soft"],
    "visual_effects": {
        "vignette": {"enabled": "boolean", "strength": "0..1"},
        "filmGrain": {"enabled": "boolean", "amount": "0..1"},
        "lightLeak": {"enabled": "boolean", "seed": "number", "hueShift": "0..360", "opacity": "0..1", "atSec": "number", "durationSec": "number"},
        "scanlines": {"enabled": "boolean", "opacity": "0..1"},
        "particles": ["none", "snow", "rain", "starburst"],
    },
    "other_viedit_engines": {
        "hyperframes": "Custom HTML/CSS/SVG + GSAP scenes via `viedit hyperframe`",
        "stickman_broll": "3-beat transparent Stickman explainer via `viedit stickman-broll`",
        "motion_copy_recipes": ["whip-blur", "morph-orbit", "node-journey", "blobs-reveal", "glass-card", "word-bars", "liquid-shape", "scramble-title", "end-card", "manifesto-reel"],
        "vfx_overlay": ["rgb-glitch", "holo-pixel", "crt-retro"],
    },
    "edit_plan_endpoints": {
        "get_plan": "GET /reels/api/{reel_id}/edit-plan",
        "upload_or_update_plan": "POST /reels/api/{reel_id}/edit-plan (accepts JSON body or multipart file)",
        "trigger_render": "POST /reels/api/{reel_id}/render (body: {review: require|skip, force: bool})",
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
        "generate_cover": "POST /reels/api/{reel_id}/generate-cover (Google Flow over CDP 9223 -> cover_bg.jpg + thumb.jpg)",
        "generate_post": "POST /reels/api/{reel_id}/generate-post (Google Flow over CDP 9223 -> post.jpg)",
    },
}


CAPTION_TEMPLATES = [
    {
        "id": "cairo_bottom_pop",
        "name": "Cairo Bottom Pop",
        "desc": "كابشن عربي عصري بكبسولة داكنة أسفل الشاشة مع تمييز ذهبي.",
        "best_for": "smart-hybrid, dark/cinematic brolls",
        "captionStyle": {
            "font": "cairo",
            "preset": "word-pill",
            "animation": "pop",
            "position": "bottom",
            "fontSize": 52,
            "textColor": "#FFFFFF",
            "highlightColor": "#FACC15",
            "backgroundColor": "rgba(10, 12, 18, 0.78)",
        },
    },
    {
        "id": "editorial_inline_no_box",
        "name": "Editorial Parchment Inline",
        "desc": "حبر داكن أنيق مباشرة على ورق البردي بدون صندوق خلفي مع تمييز طيني/قرمزي.",
        "best_for": "paper-3d-motion, editorial parchment reels",
        "captionStyle": {
            "font": "tajawal",
            "preset": "editorial",
            "animation": "pop",
            "position": "bottom",
            "fontSize": 48,
            "textColor": "#1F1812",
            "highlightColor": "#8B3A2B",
            "strokeColor": "#EADBC0",
            "strokeWidth": 0,
        },
    },
    {
        "id": "paper_tarot_serif",
        "name": "Tarot Ink & Crimson (Amiri)",
        "desc": "خط أميري كلاسيكي على ورق البردي مع تمييز قرمزي — مثالي مع أغلفة التاروت وpaper-3d-motion.",
        "best_for": "paper-3d-motion, tarot-parchment covers, history/science stories",
        "captionStyle": {
            "font": "amiri",
            "preset": "editorial",
            "animation": "fade",
            "position": "bottom",
            "fontSize": 50,
            "textColor": "#1F1812",
            "highlightColor": "#DC2626",
            "strokeColor": "#EADBC0",
            "strokeWidth": 0,
        },
    },
    {
        "id": "science_clean_shadow",
        "name": "Science Clean Shadow (IBM Plex)",
        "desc": "خط علمي واضح بظل نظيف وتمييز سماوي للأرقام والحقائق.",
        "best_for": "Science & medical explainers over visuals",
        "captionStyle": {
            "font": "ibm-plex",
            "preset": "clean-shadow",
            "animation": "slide-up",
            "position": "bottom",
            "fontSize": 48,
            "textColor": "#FFFFFF",
            "highlightColor": "#38BDF8",
            "strokeColor": "rgba(0, 0, 0, 0.85)",
            "strokeWidth": 2,
        },
    },
    {
        "id": "neon_high_impact",
        "name": "Bold Hook Neon (Lalezar)",
        "desc": "خط ثقيل عالي التأثير في المنتصف بوهج ذهبي للهوك السريع.",
        "best_for": "Fast hooks & dramatic reveals",
        "captionStyle": {
            "font": "lalezar",
            "preset": "neon",
            "animation": "bounce",
            "position": "center",
            "fontSize": 58,
            "textColor": "#FFFFFF",
            "highlightColor": "#FACC15",
            "strokeColor": "rgba(0, 0, 0, 0.9)",
            "strokeWidth": 2,
        },
    },
    {
        "id": "boxed_documentary",
        "name": "Documentary Boxed (Markazi)",
        "desc": "صندوق داكن دافئ مع خط مركزي وثائقي واضح.",
        "best_for": "16:9 & 9:16 documentaries",
        "captionStyle": {
            "font": "markazi",
            "preset": "boxed",
            "animation": "fade",
            "position": "bottom",
            "fontSize": 52,
            "textColor": "#F8FAFC",
            "highlightColor": "#F59E0B",
            "backgroundColor": "rgba(24, 20, 16, 0.84)",
        },
    },
]

COVER_PROMPT_TEMPLATES = [
    {
        "id": "tarot-parchment",
        "name": "Tarot Card on Parchment (9:16 · paper-3d-motion)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "paper-3d-motion",
        "desc": "كارت تاروت مرسوم بالألوان والحبر على نفس ورق البردي الدافئ (#EADBC0) بإطار مزخرف وظلال 2.5D.",
        "prompt_template": (
            "Vertical 9:16 vintage tarot card illustration drawn in rich colored ink and watercolor on the exact same warm aged parchment paper (#EADBC0), "
            "ornate double-line tarot border frame with subtle geometric corner ornaments and layered paper-cut 2.5D drop shadows. "
            "In the center, a symbolic, vivid colored editorial illustration representing: {title}. "
            "Top ornate parchment ribbon reading \"{hook_line1}\" in bold dark ink Arabic letters (#1F1812) with subtle terracotta and gold outline, "
            "and a clean lower ribbon reading \"{hook_line2}\". Hand-drawn archival engraving texture, crisp focus, high contrast, no watermark."
        ),
    },
    {
        "id": "tarot-post-16x9",
        "name": "Tarot Parchment Post (16:9 · Teaser)",
        "kind": "post",
        "aspect_ratio": "16:9",
        "recommended_template": "paper-3d-motion",
        "desc": "بوست تشويقي أفقي 16:9 بأسلوب كروت التاروت الملونة على ورق البردي (#EADBC0).",
        "prompt_template": (
            "Landscape 16:9 editorial tarot-card diptych illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0) "
            "with a classic double-line tarot frame and soft 2.5D paper-cut drop shadows depicting: {title}. "
            "Bold Arabic headline on the left: \"{hook_line1}\" in crisp dark ink with warm gold glow, and a smaller second line: \"{hook_line2}\". "
            "High contrast, archival paper grain, no watermark, no clutter."
        ),
    },
    {
        "id": "macro-crystal-parchment",
        "name": "Macro Realistic + Parchment Border (9:16)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "smart-hybrid",
        "desc": "لقطة ماكرو واقعية عالية التباين مؤطرة بحافة ورقية مع نص عربي عريض في الثلث العلوي.",
        "prompt_template": (
            "Vertical 9:16 documentary thumbnail framed with a subtle hand-drawn ink border and distressed parchment margin (#EADBC0). "
            "Dramatic macro photograph representing {title}, moody natural lighting, crisp specular highlights and depth. "
            "Large bold Arabic text in the upper third: \"{hook_line1}\" in thick white letters with a dark outline, and a smaller second line below: \"{hook_line2}\". "
            "High contrast, no watermark, no clutter."
        ),
    },
    {
        "id": "dramatic-period-poster",
        "name": "Dramatic Period Illustration (9:16)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "smart-hybrid",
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
        "recommended_template": "paper-3d-motion",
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


@router.get("/reels/api/templates")
async def api_list_templates():
    return {
        "templates": TEMPLATES_CATALOG,
        "caption_templates": CAPTION_TEMPLATES,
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
        "cover_prompt_templates": COVER_PROMPT_TEMPLATES,
        "templates_and_snippets": TEMPLATES_CATALOG,
    }


@router.get("/reels/api/system")
async def api_system_manifest():
    os.makedirs(BGM_DIR, exist_ok=True)
    bgm = sorted([f for f in os.listdir(BGM_DIR) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))])
    return {
        "service": "reels-studio",
        "version": "2.1",
        "docs_ui": "/reels/docs",
        "endpoints": {
            "list_reels": "GET /reels/api/list",
            "create_reel": "POST /reels/api/create",
            "get_reel": "GET /reels/api/{reel_id}",
            "update_reel": "PUT /reels/api/{reel_id}",
            "upload_asset": "POST /reels/api/{reel_id}/upload",
            "get_edit_plan": "GET /reels/api/{reel_id}/edit-plan",
            "upload_edit_plan": "POST /reels/api/{reel_id}/edit-plan",
            "delete_reel": "DELETE /reels/api/{reel_id}",
            "render_reel": "POST /reels/api/{reel_id}/render (body: review, force)",
            "review_reel": "POST /reels/api/{reel_id}/review",
            "get_reel_review": "GET /reels/api/{reel_id}/review",
            "generate_cover": "POST /reels/api/{reel_id}/generate-cover",
            "generate_post": "POST /reels/api/{reel_id}/generate-post",
            "publish_youtube": "POST /reels/api/{reel_id}/publish/youtube",
            "list_templates": "GET /reels/api/templates",
            "capabilities": "GET /reels/api/capabilities",
            "list_bgm": "GET /reels/api/bgm",
            "upload_bgm": "POST /reels/api/bgm/upload",
            "delete_bgm": "DELETE /reels/api/bgm/{file_name}",
            "list_fonts": "GET /reels/api/fonts",
            "upload_font": "POST /reels/api/fonts/upload",
            "delete_font": "DELETE /reels/api/fonts/{file_name}",
            "system_manifest": "GET /reels/api/system",
        },
        "preset_fields": [
            "format", "template_id", "art_style", "caption_style", "audience_tone",
            "bgm_track", "bgm_offset_sec", "cover_mode", "hook_line1", "hook_line2",
            "publish_mode", "publish_platforms", "scheduled_at", "post_prompt",
        ],
        "art_styles": ART_STYLES,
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
        "cover_protocol": {
            "source": "google_flow_from_thumb_prompt_txt",
            "renderer": "make_reel_thumb.py",
            "fallback": "keep existing thumb.jpg when cover_mode=keep",
        },
    }


# ---------- Media session ----------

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


@router.get("/reels/api/{reel_id}")
async def api_get_reel(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    meta = _load_meta(slug)
    meta["script_text"] = _read_text_safe(os.path.join(rdir, "script.txt"))
    meta["thumb_prompt_text"] = _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
    review = reel_review.latest_review(slug)
    if review:
        meta["review"] = {
            key: review.get(key)
            for key in ("verdict", "ok", "score", "summary", "blocking", "model", "generated_at")
        }
    return meta


@router.put("/reels/api/{reel_id}")
async def api_update_reel(reel_id: str, request: Request):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")

    body = await request.json()
    meta = _load_meta(slug)

    for key in (
        "title", "category", "description", "hashtags", "status",
        "scheduled_at", "youtube_url", "facebook_url", "instagram_url", "tiktok_url",
        "template_id", "bgm_track", "bgm_offset_sec", "cover_mode",
        "hook_line1", "hook_line2", "publish_mode", "publish_platforms", "post_prompt",
        "art_style", "caption_style", "audience_tone",
    ):
        if key in body and body[key] is not None:
            meta[key] = str(body[key])

    if "format" in body and body["format"] is not None:
        meta["format"] = _normalize_format(body["format"])

    if "script_text" in body and body["script_text"] is not None:
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write(str(body["script_text"]))

    if "thumb_prompt_text" in body and body["thumb_prompt_text"] is not None:
        with open(os.path.join(rdir, "thumb_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(str(body["thumb_prompt_text"]))

    saved = _save_meta(slug, meta)
    saved["script_text"] = _read_text_safe(os.path.join(rdir, "script.txt"))
    saved["thumb_prompt_text"] = _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
    return saved


def _sync_vo_to_viedit(slug: str) -> Dict[str, Any]:
    """Normalize & pad data/reels/{slug}/vo.* into work/brolls/vo.wav (and mix vo_bgm.wav if bgm_track is set)."""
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
            "-af", "adelay=150:all=1",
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
    if bgm_name and os.path.isfile(bgm_path):
        try:
            offset = max(0.0, float(meta.get("bgm_offset_sec") or 0))
        except Exception:
            offset = 0.0
        vo_bgm_dst = os.path.join(brolls_dir, "vo_bgm.wav")
        mix = subprocess.run(
            [
                ffmpeg, "-y",
                "-i", vo_dst,
                "-ss", str(offset), "-stream_loop", "-1", "-i", bgm_path,
                "-filter_complex", "[1:a]volume=0.22[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[out]",
                "-map", "[out]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", vo_bgm_dst,
            ],
            capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
        )
        if mix.returncode == 0 and os.path.isfile(vo_bgm_dst):
            out["vo_bgm_wav"] = vo_bgm_dst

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


@router.post("/reels/api/{reel_id}/upload")
async def api_upload_reel_asset(
    reel_id: str,
    kind: str = Form(...),  # vo | script | thumb_prompt | thumb | video
    file: UploadFile = File(...),
    force: bool = Form(False),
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
    if kind == "vo":
        ext = ext if ext in VOICE_EXTS else ".wav"
        _remove_existing_prefix(rdir, "vo", VOICE_EXTS)
        dest = os.path.join(rdir, f"vo{ext}")
    elif kind == "script":
        dest = os.path.join(rdir, "script.txt")
    elif kind == "thumb_prompt":
        dest = os.path.join(rdir, "thumb_prompt.txt")
    elif kind == "thumb":
        ext = ext if ext in IMAGE_EXTS else ".jpg"
        _remove_existing_prefix(rdir, "thumb", IMAGE_EXTS)
        dest = os.path.join(rdir, f"thumb{ext}")
    elif kind == "post":
        ext = ext if ext in IMAGE_EXTS else ".jpg"
        _remove_existing_prefix(rdir, "post", IMAGE_EXTS)
        dest = os.path.join(rdir, f"post{ext}")
    elif kind == "video":
        ext = ext if ext in VIDEO_EXTS else ".mp4"
        _remove_existing_prefix(rdir, "final", VIDEO_EXTS)
        dest = os.path.join(rdir, f"final{ext}")
    else:
        return Response(content='{"error":"Invalid asset kind"}', status_code=400, media_type="application/json")

    await _save_upload_file(file, dest)
    sync_info: Dict[str, Any] = {}
    if kind == "vo":
        try:
            sync_info = await asyncio.to_thread(_sync_vo_to_viedit, slug)
        except Exception as exc:
            return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")
    meta = _load_meta(slug)
    if kind == "video" and meta["status"] in ("draft", "ready"):
        meta["status"] = "rendered"
    saved = _save_meta(slug, meta)
    return {"status": "ok", "kind": kind, "sync": sync_info, "reel": saved}


@router.delete("/reels/api/{reel_id}")
async def api_delete_reel(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    shutil.rmtree(rdir)
    return {"status": "deleted", "reel_id": slug}


@router.get("/reels/templates-assets/{file_name}")
async def api_serve_template_asset(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "templates", safe_name)
    if os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(target, media_type=mime_type or "image/png")
    return Response(content='{"error":"Template asset not found"}', status_code=404, media_type="application/json")





@router.get("/reels/files/{reel_id}/{file_name:path}")
async def api_serve_reel_file(reel_id: str, file_name: str):
    slug = _sanitize_reel_id(reel_id)
    safe_name = os.path.basename(file_name)
    target = os.path.join(_reel_dir(slug), safe_name)
    if os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(
            target,
            media_type=mime_type or "application/octet-stream",
            headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
        )
    return Response(content='{"error":"File not found"}', status_code=404, media_type="application/json")


@router.post("/reels/api/{reel_id}/publish/youtube")
async def api_publish_youtube(reel_id: str, request: Request):
    limited = _rate_limited(request, "publish", 5)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)
    video_info = meta["assets"].get("video")
    if not video_info:
        return Response(content='{"error":"No final video (final.mp4) found for this reel"}', status_code=400, media_type="application/json")

    mp4_path = os.path.join(rdir, video_info["name"])
    thumb_info = meta["assets"].get("thumb")
    thumb_path = os.path.join(rdir, thumb_info["name"]) if thumb_info else ""

    title = (meta.get("title") or slug)[:95]
    if "#shorts" not in title.lower():
        title = f"{title[:87]} #Shorts"
    desc = f"{meta.get('description', '')}\n\n{meta.get('hashtags', '#shorts #reels')}".strip()
    tags = [t.lstrip("#") for t in (meta.get("hashtags") or "").split() if t.strip()] or ["shorts", "reels"]

    payload = json.dumps({
        "mp4": mp4_path,
        "thumb": thumb_path,
        "meta": {
            "title": title,
            "description": desc,
            "tags": tags,
            "privacy": "public",
        },
    })

    cmd = [
        YOUTUBE_PYTHON,
        "-c",
        (
            "import sys, json; sys.path.insert(0, %r); sys.path.insert(0, %r); "
            "import youtube_upload as youtube; "
            "d = json.loads(sys.argv[1]); "
            "res = youtube.upload_video(d['mp4'], d['meta'], d['thumb'] or None); "
            "print(json.dumps(res))"
        ) % (os.path.dirname(os.path.abspath(__file__)), YOUTUBE_SCRIPT_DIR),
        payload,
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        out_txt = stdout.decode("utf-8", errors="replace").strip()
        err_txt = stderr.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            return Response(
                content=json.dumps({"error": err_txt or out_txt or "YouTube upload failed"}),
                status_code=500,
                media_type="application/json",
            )
        last_line = out_txt.splitlines()[-1] if out_txt else "{}"
        res = json.loads(last_line)
        yt_url = res.get("url") or ""
        if yt_url:
            meta["youtube_url"] = yt_url
            meta["status"] = "published"
            meta = _save_meta(slug, meta)
        return {"status": "ok", "youtube_url": yt_url, "reel": meta}
    except Exception as e:
        return Response(
            content=json.dumps({"error": str(e)}),
            status_code=500,
            media_type="application/json",
        )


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
    """Upload or replace work/edit_plan.json for a reel (accepts raw JSON body or multipart file)."""
    slug = _sanitize_reel_id(reel_id)
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    work_dir = os.path.join(proj_dir, "work")
    brolls_dir = _ensure_brolls_symlink(proj_dir)
    vo_src_name = _find_asset(rdir, "vo", VOICE_EXTS)
    vo_dst = os.path.join(brolls_dir, "vo.wav")
    if vo_src_name:
        vo_src = os.path.join(rdir, vo_src_name)
        if not os.path.isfile(vo_dst) or os.path.getmtime(vo_src) > os.path.getmtime(vo_dst) + 1.0:
            await asyncio.to_thread(_sync_vo_to_viedit, slug)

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


async def _render_reel_impl(slug: str, review_mode: str = "require", force: bool = False):
    slug = _sanitize_reel_id(slug)
    rdir = _reel_dir(slug)
    meta = _load_meta(slug)

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    edit_plan = os.path.join(proj_dir, "work", "edit_plan.json")
    if not os.path.isfile(edit_plan):
        return Response(
            content=json.dumps({
                "error": f"No Viedit edit_plan.json found at {edit_plan}. Generate scenes & edit plan with Viedit first."
            }),
            status_code=400,
            media_type="application/json",
        )
    brolls_dir = _ensure_brolls_symlink(proj_dir)
    vo_src_name = _find_asset(rdir, "vo", VOICE_EXTS)
    vo_dst = os.path.join(brolls_dir, "vo.wav")
    if vo_src_name:
        vo_src = os.path.join(rdir, vo_src_name)
        if not os.path.isfile(vo_dst) or os.path.getmtime(vo_src) > os.path.getmtime(vo_dst) + 1.0:
            await asyncio.to_thread(_sync_vo_to_viedit, slug)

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
                    "review": review,
                }, ensure_ascii=False),
                status_code=409,
                media_type="application/json",
            )

    async def _run_render_job(job: dict) -> str:
        jid = job["id"]
        cur = _load_meta(slug)
        cur["render_job"] = {
            "status": "running",
            "job_id": jid,
            "message": f"Rendering via viedit at {_now_iso()}",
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
        _save_meta(slug, cur)

        env = {
            k: v for k, v in os.environ.items()
            if k not in ("NODE_CHANNEL_FD", "NODE_CHANNEL_SERIALIZATION_MODE")
        }
        proc = await asyncio.create_subprocess_exec(
            *shlex.split(VIEDIT_CLI), "render", proj_dir,
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        job_queue.queue.attach_process(jid, proc)
        try:
            stdout, stderr = await proc.communicate()
        except asyncio.CancelledError:
            try:
                proc.terminate()
            except Exception:
                pass
            cur = _load_meta(slug)
            cur["render_job"] = {"status": "error", "job_id": jid, "message": "Cancelled by user"}
            _save_meta(slug, cur)
            raise
        finally:
            job_queue.queue.detach_process(jid)

        cur = _load_meta(slug)
        out_mp4 = os.path.join(proj_dir, "output", "final.mp4")
        if proc.returncode == 0 and os.path.isfile(out_mp4):
            shutil.copy2(out_mp4, os.path.join(rdir, "final.mp4"))
            cur["status"] = "rendered"
            msg = f"Rendered at {_now_iso()}"
            cur["render_job"] = {"status": "done", "job_id": jid, "message": msg}
            _save_meta(slug, cur)
            return msg

        stderr_txt = (stderr or b"").decode("utf-8", errors="replace").strip()
        stdout_lines = [
            line.split("\r")[-1].strip()
            for line in (stdout or b"").decode("utf-8", errors="replace").splitlines()
        ]
        stdout_txt = "\n".join(
            line for line in stdout_lines if line and not line.startswith("Rendering:")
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
            "message": f"Queued (#{qjob['position']}) at {_now_iso()}" if qjob["position"] else f"Rendering via viedit at {_now_iso()}",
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


@router.post("/reels/api/{reel_id}/render")
async def api_render_reel(reel_id: str, request: Request):
    """Run the pre-render review (default) and then start a background Viedit render."""
    limited = _rate_limited(request, "render", 10)
    if limited:
        return limited
    review_mode = "require"
    force = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            requested = str(body.get("review") or "require").strip().lower()
            if requested in ("require", "skip"):
                review_mode = requested
            force = bool(body.get("force", False))
    except Exception:
        pass
    return await _render_reel_impl(reel_id, review_mode, force)


@router.post("/reels/api/{reel_id}/render-all")
async def api_render_all(reel_id: str, request: Request):
    """Queue Viedit render + Google Flow Cover + Post image generation together."""
    limited = _rate_limited(request, "render-all", 10)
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

    thumb_prompt = _read_text_safe(os.path.join(rdir, "thumb_prompt.txt")).strip()
    if thumb_prompt:
        aspect = str(meta.get("aspect_ratio") or "9:16").strip()
        h1 = str(meta.get("hook_line1") or "").strip()
        h2 = str(meta.get("hook_line2") or "").strip()

        async def _run_cov(job: dict) -> str:
            res = await flow_media.generate_reel_cover(
                rdir=rdir, prompt=thumb_prompt, aspect_ratio=aspect,
                hook_line1=h1, hook_line2=h2, apply_hooks=True,
            )
            return f"Cover saved ({res.get('size_bytes', 0)} bytes)"

        queued_media["cover"] = job_queue.queue.enqueue(
            lane="flow", job_type="cover", reel_id=slug,
            title=meta.get("title") or slug, runner=_run_cov,
        )["job"]

    post_prompt = str(meta.get("post_prompt") or "").strip()
    if post_prompt:
        p_aspect = "16:9" if "16:9" in post_prompt else (meta.get("aspect_ratio") or "16:9")

        async def _run_pst(job: dict) -> str:
            res = await flow_media.generate_reel_post(rdir=rdir, prompt=post_prompt, aspect_ratio=p_aspect)
            return f"Post saved ({res.get('size_bytes', 0)} bytes)"

        queued_media["post"] = job_queue.queue.enqueue(
            lane="flow", job_type="post", reel_id=slug,
            title=meta.get("title") or slug, runner=_run_pst,
        )["job"]

    return {
        **render_res,
        "cover_job": queued_media.get("cover"),
        "post_job": queued_media.get("post"),
    }


@router.post("/reels/api/{reel_id}/review")
async def api_review_reel(reel_id: str, request: Request):
    limited = _rate_limited(request, "review", 10)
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


@router.post("/reels/api/{reel_id}/generate-cover")
async def api_generate_cover(reel_id: str, request: Request):
    limited = _rate_limited(request, "flow-cover", 10)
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

    meta = _load_meta(slug)
    prompt = str(body.get("prompt") or _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))).strip()
    if not prompt:
        return Response(content='{"error":"thumb_prompt.txt is empty. Write a Thumbnail prompt first."}', status_code=400, media_type="application/json")

    aspect = str(body.get("aspect_ratio") or meta.get("aspect_ratio") or "9:16").strip()
    apply_hooks = bool(body.get("apply_hooks", True))
    hook1 = str(body.get("hook_line1") if body.get("hook_line1") is not None else meta.get("hook_line1", "")).strip()
    hook2 = str(body.get("hook_line2") if body.get("hook_line2") is not None else meta.get("hook_line2", "")).strip()
    wait = bool(body.get("wait", False))

    async def _run_cover_job(job: dict) -> str:
        res = await flow_media.generate_reel_cover(
            rdir=rdir,
            prompt=prompt,
            aspect_ratio=aspect,
            hook_line1=hook1,
            hook_line2=hook2,
            apply_hooks=apply_hooks,
        )
        return f"Cover saved ({res.get('size_bytes', 0)} bytes)"

    enq = job_queue.queue.enqueue(
        lane="flow",
        job_type="cover",
        reel_id=slug,
        title=meta.get("title") or slug,
        runner=_run_cover_job,
    )
    qjob = enq["job"]
    if not wait:
        return {"status": "queued", "deduplicated": enq["deduplicated"], "job": qjob, "reel": _load_meta(slug)}

    try:
        done_job = await job_queue.queue.wait_for(qjob["id"], timeout=180.0)
        if done_job and done_job.get("status") == "error":
            msg = done_job.get("message") or "Cover generation failed"
            code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
            return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")
        return {"status": "ok", "job": done_job, "reel": _load_meta(slug)}
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/generate-post")
async def api_generate_post(reel_id: str, request: Request):
    limited = _rate_limited(request, "flow-post", 10)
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

    meta = _load_meta(slug)
    prompt = str(body.get("prompt") or meta.get("post_prompt") or "").strip()
    if not prompt:
        return Response(content='{"error":"post_prompt is empty. Write a Post image prompt first."}', status_code=400, media_type="application/json")

    aspect = str(body.get("aspect_ratio") or ("16:9" if "16:9" in prompt else meta.get("aspect_ratio") or "16:9")).strip()
    wait = bool(body.get("wait", False))

    async def _run_post_job(job: dict) -> str:
        res = await flow_media.generate_reel_post(rdir=rdir, prompt=prompt, aspect_ratio=aspect)
        return f"Post image saved ({res.get('size_bytes', 0)} bytes)"

    enq = job_queue.queue.enqueue(
        lane="flow",
        job_type="post",
        reel_id=slug,
        title=meta.get("title") or slug,
        runner=_run_post_job,
    )
    qjob = enq["job"]
    if not wait:
        return {"status": "queued", "deduplicated": enq["deduplicated"], "job": qjob, "reel": _load_meta(slug)}

    try:
        done_job = await job_queue.queue.wait_for(qjob["id"], timeout=180.0)
        if done_job and done_job.get("status") == "error":
            msg = done_job.get("message") or "Post generation failed"
            code = 409 if ("login" in msg.lower() or "cdp" in msg.lower() or "captcha" in msg.lower()) else 500
            return Response(content=json.dumps({"error": msg}), status_code=code, media_type="application/json")
        return {"status": "ok", "job": done_job, "reel": _load_meta(slug)}
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.post("/reels/api/{reel_id}/publish/all")
async def api_publish_all(reel_id: str, request: Request):
    """Unified multi-platform publish (YouTube + Facebook + Instagram) via publish_all.py."""
    limited = _rate_limited(request, "publish", 5)
    if limited:
        return limited
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isfile(os.path.join(rdir, "final.mp4")):
        return Response(
            content=json.dumps({"error": "No final.mp4 found. Render the video first."}),
            status_code=400,
            media_type="application/json",
        )
    platforms = None
    force = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            if isinstance(body.get("platforms"), list) and body["platforms"]:
                platforms = [str(x).strip().lower() for x in body["platforms"] if str(x).strip()]
            force = bool(body.get("force", False))
    except Exception:
        pass

    import publish_all
    results = await asyncio.to_thread(publish_all.publish_unified, slug, platforms, "public", force)
    return {"status": "ok", "results": results, "reel": _load_meta(slug)}


# ---------- Remote Streamable HTTP MCP Endpoint (Auth via REELS_API_KEY) ----------

MCP_TOOLS_SPEC = [
    {
        "name": "get_capabilities",
        "description": "Get full server capabilities: smart-hybrid & paper-3d-motion templates, caption_templates, cover_prompt_templates (including tarot-parchment), 16 Remotion snippets, 8+ Arabic fonts, SFX, VFX, and edit_plan.json guide.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_templates",
        "description": "List video templates (smart-hybrid, paper-3d-motion), caption_templates, and cover_prompt_templates (tarot-parchment, etc.).",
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
            "script_text / thumb_prompt text. Binary media (vo, thumb, video) must be uploaded via "
            "POST /reels/api/{reel_id}/upload."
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
                "thumb_prompt": {"type": "string", "description": "Thumbnail prompt (written to thumb_prompt.txt)"},
                "post_prompt": {"type": "string"},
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
        "description": "Get metadata, script_text, and thumb_prompt_text for a specific reel_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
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
        "description": "Save or replace work/edit_plan.json for a reel_id.",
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
            },
            "required": ["reel_id"],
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
    brolls_dir = _ensure_brolls_symlink(proj_dir)
    vo_src_name = _find_asset(rdir, "vo", VOICE_EXTS)
    vo_dst = os.path.join(brolls_dir, "vo.wav")
    if vo_src_name:
        vo_src = os.path.join(rdir, vo_src_name)
        if not os.path.isfile(vo_dst) or os.path.getmtime(vo_src) > os.path.getmtime(vo_dst) + 1.0:
            await asyncio.to_thread(_sync_vo_to_viedit, slug)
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
    thumb_prompt = str(args.get("thumb_prompt") or "")

    if os.path.isdir(rdir) and not force:
        cur_st = _load_meta(slug).get("status", "")
        if cur_st in ("published", "scheduled") and (script_text.strip() or thumb_prompt.strip()):
            return {"error": f"Reel '{slug}' is already {cur_st}; pass force=true to overwrite script/thumb prompt."}
    os.makedirs(rdir, exist_ok=True)

    if script_text.strip():
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write(script_text)
    if thumb_prompt.strip():
        with open(os.path.join(rdir, "thumb_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(thumb_prompt)

    existing = _load_meta(slug)
    for key in ("title", "category", "description", "hashtags"):
        val = str(args.get(key) or "").strip()
        if val:
            existing[key] = val
    for pkey in (
        "template_id", "bgm_track", "bgm_offset_sec", "cover_mode",
        "hook_line1", "hook_line2", "publish_mode", "publish_platforms", "scheduled_at",
        "post_prompt", "art_style", "caption_style", "audience_tone",
    ):
        pval = args.get(pkey)
        if pval is not None and str(pval).strip() != "":
            existing[pkey] = str(pval).strip()
    if args.get("format"):
        existing["format"] = _normalize_format(args.get("format"))
    if existing.get("status") not in ("published", "scheduled"):
        existing["status"] = ""  # recompute from assets

    saved = _save_meta(slug, existing)
    return {"status": "ok", "reel_id": slug, "page_url": f"/reels/{slug}", "reel": saved}


def _mcp_require(args: dict, *keys: str) -> None:
    missing = [k for k in keys if args.get(k) in (None, "")]
    if missing:
        raise ValueError(f"Missing required argument(s): {', '.join(missing)}")


async def _dispatch_mcp_tool(name: str, args: dict):
    if name in ("render_reel", "review_reel"):
        if not rate_limit.allow("mcp:" + name, "global", 30, 600):
            return {"error": "Too many requests. Try again later."}
    if name == "get_capabilities":
        return await api_server_capabilities()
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
    if name == "get_edit_plan":
        _mcp_require(args, "reel_id")
        return await api_get_edit_plan(args["reel_id"])
    if name == "upload_edit_plan":
        _mcp_require(args, "reel_id")
        plan = args.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("plan must be a JSON object")
        return _save_edit_plan_obj(_sanitize_reel_id(args["reel_id"]), plan)
    if name == "render_reel":
        _mcp_require(args, "reel_id")
        review_mode = str(args.get("review") or "require").strip().lower()
        if review_mode not in ("require", "skip"):
            raise ValueError("review must be 'require' or 'skip'")
        return await _render_reel_impl(args["reel_id"], review_mode, bool(args.get("force", False)))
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
        "version": "2.1.0",
        "transport": "streamable-http (POST-only)",
        "protocol_versions": list(MCP_SUPPORTED_PROTOCOL_VERSIONS),
        "endpoint": "/reels/mcp",
        "auth": "REELS_API_KEY via Authorization: Bearer <key> or X-Api-Key: <key>",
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
