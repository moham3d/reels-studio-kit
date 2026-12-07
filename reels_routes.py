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
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse

UPLOADS_BASE = os.environ.get("REELS_UPLOADS_BASE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
REELS_BASE = os.environ.get("REELS_DATA_DIR", os.path.join(UPLOADS_BASE, "reels"))
DOCS_DIR = os.path.join(UPLOADS_BASE, "documents")
VOICE_DIR = os.path.join(UPLOADS_BASE, "voice")
VIDEOS_DIR = os.path.join(UPLOADS_BASE, "videos")

VIEDIT_PROJECTS_DIR = os.environ.get("VIEDIT_PROJECTS_DIR", os.path.join(UPLOADS_BASE, "viedit_projects"))
VIEDIT_CLI = os.environ.get("VIEDIT_CLI", "viedit")
YOUTUBE_SCRIPT_DIR = os.environ.get("YOUTUBE_SCRIPT_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "credentials"))
YOUTUBE_PYTHON = os.environ.get("YOUTUBE_PYTHON", os.sys.executable if hasattr(os, "sys") else "python3")

VOICE_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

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
    with open(dest_path, "wb") as f:
        while True:
            chunk = await up.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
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
    tpl = os.path.join(os.path.dirname(__file__), "templates", "reels.html")
    if os.path.isfile(tpl):
        with open(tpl, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h1>Reels template not found</h1>", status_code=404)


@router.get("/reels/docs", response_class=HTMLResponse)
async def reels_docs_page():
    tpl = os.path.join(os.path.dirname(__file__), "templates", "docs.html")
    if os.path.isfile(tpl):
        with open(tpl, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h1>Docs template not found</h1>", status_code=404)


@router.get("/reels/{reel_id}", response_class=HTMLResponse)
async def reel_detail_page(reel_id: str):
    tpl = os.path.join(os.path.dirname(__file__), "templates", "reel_detail.html")
    if os.path.isfile(tpl):
        with open(tpl, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h1>Reel detail template not found</h1>", status_code=404)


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


TEMPLATES_CATALOG = [
    {
        "id": "smart-hybrid",
        "name": "المخرج الذكي المدمج (Smart Hybrid Studio)",
        "desc": "Adaptive beat-by-beat director combining ALL Viedit engines: Google Flow/AI visuals, Remotion 16 motionOverlays, HyperFrames, Stickman, VFX, Paper/Whoosh SFX, and 8 Arabic fonts.",
        "tools": "Google Flow + Remotion motionOverlays + HyperFrames + Stickman + VFX + Paper SFX + 8 Arabic Fonts",
        "visual_source": "hybrid_multi_engine",
        "ken_burns": True,
        "overlays": ["motionOverlays[] (editorial-cover, stat-counter, donut-chart, explainer-flow, timeline-era, progress-steps, quote-highlight)", "brolls (Flow video/images)", "hyperframes", "stickman-broll", "vfx-overlay"],
        "caption_style": "editorial / word-pill / karaoke-pill",
        "example_reel": "",
        "font_spec": "8 Arabic Fonts: cairo, amiri, tajawal, ibm-plex, changa, lalezar, playpen, markazi",
        "caption_spec": "Adaptive (Editorial Inline or Word-Pill · Solid PaintOrder)",
        "motion_spec": "Beat-by-beat mix: Flow/AI hooks + Remotion SVG charts + Stickman/Flow + Paper/Whoosh SFX",
        "best_for": "Flagship viral Reels & 16:9 Documentaries with maximum visual variety",
        "agent_recipe": "1) Pick matching Arabic font (amiri for history/parchment, tajawal/ibm-plex for science/medical, lalezar/changa for high-energy hooks) -> 2) Mix per-beat: Flow/AI brolls for real scenes + Remotion motionOverlays[] for stats/charts/timelines/steps + stickman/vfx where expressive -> 3) Sync paper-turn/whoosh/pop SFX -> 4) Render via viedit.",
        "preview_url": "/reels/templates-assets/smart-hybrid.png",
    },
    {
        "id": "flow-images-ken-burns",
        "name": "Flow Images + Ken Burns",
        "desc": "5 custom 9:16 (or 16:9) Google Flow images animated smoothly with Ken Burns zoom/pan + VFX hook card.",
        "tools": "Google Flow Images (CDP 9223) + ffmpeg zoompan + Cairo Captions",
        "visual_source": "google_flow_images",
        "ken_burns": True,
        "overlays": ["vfx-overlay (hook_card)"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "egyptian-blue",
        "font_spec": "Cairo ExtraBold 52px + Gold Keyword Highlight",
        "caption_spec": "Bottom Pop · Dark Pill rgba(10,12,18,0.78)",
        "motion_spec": "Slow alternating Ken Burns zoom-in / zoom-out (30fps)",
        "best_for": "History, Science & Period stories without burning video quota",
        "agent_recipe": "1) Generate 5 images in open Flow tab (CDP 9223) using art_style -> 2) Animate each with ffmpeg zoompan & concat into visuals.mp4 -> 3) Render hook_card -> 4) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/flow-images-ken-burns.png",
    },
    {
        "id": "ken-burns-hybrid",
        "name": "Hybrid (Flow Images + Stickman + Stats)",
        "desc": "Google Flow images with Ken Burns motion + animated Stickman explainer + documentary stat counters.",
        "tools": "Google Flow Images (CDP 9223) + ffmpeg zoompan + Viedit Stickman & Motion",
        "visual_source": "google_flow_images",
        "ken_burns": True,
        "overlays": ["vfx-overlay", "stickman-broll", "motion-broll"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "egyptian-blue",
        "font_spec": "Cairo ExtraBold 52px + Cyan/Gold Badges",
        "caption_spec": "Bottom Pop · Dark Pill rgba(10,12,18,0.78)",
        "motion_spec": "Ken Burns + Top Stickman 3-beat & Stat Counter overlays",
        "best_for": "Educational explainers with recipes, steps & numbers",
        "agent_recipe": "1) Generate 5 images in Flow -> 2) Ken Burns into visuals.mp4 -> 3) Render hook_card + stickman-broll + stat-counter -> 4) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/ken-burns-hybrid.png",
    },
    {
        "id": "cinematic-flow",
        "name": "Cinematic Google Flow Videos",
        "desc": "Real 8-second AI video clips generated in Google Flow + Viedit VFX & stat overlays.",
        "tools": "Google Flow Veo Videos (CDP 9223) + Viedit VFX + Cairo Captions",
        "visual_source": "google_flow_video",
        "ken_burns": False,
        "overlays": ["vfx-overlay", "motion-broll"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "dinosaur-birds",
        "font_spec": "Cairo ExtraBold 52px + Gold Keyword Highlight",
        "caption_spec": "Bottom Pop · Dark Pill rgba(10,12,18,0.78)",
        "motion_spec": "Full-motion AI video clips looped cleanly (30fps)",
        "best_for": "Action, Nature, Dinosaurs, Space & high-retention hooks",
        "agent_recipe": "1) Generate 8s videos in Flow -> 2) Download via Videos tab, strip audio (-an), loop/normalize -> 3) Render overlays -> 4) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/cinematic-flow.png",
    },
    {
        "id": "editorial-paper",
        "name": "Editorial Paper Infographic",
        "desc": "Warm #EFE9D8 paper, double ink border, 24px grid paper, multi-layer 2D vector SVG + GSAP motion.",
        "tools": "Viedit HyperFrames (HTML/CSS/SVG + GSAP) + Cairo Captions",
        "visual_source": "hyperframes_svg",
        "ken_burns": False,
        "overlays": ["hyperframe (multi-layer SVG+GSAP on grid paper, >=8 paths)"],
        "caption_style": "editorial_inline_no_box",
        "example_reel": "",
        "font_spec": "Cairo 700–800 · Steel Blue (#4A7C9B) & Terracotta (#8B3A2B)",
        "caption_spec": "Inline Editorial Text · No dark box",
        "motion_spec": "GSAP SVG stroke-draw, pulsing rings & animated timers",
        "best_for": "Medical, Biology, Physics & diagram-heavy explanations",
        "agent_recipe": "1) Build HTML/SVG+GSAP scenes on #EFE9D8 paper with 24px grid & double ink border (no bare circles/lines) -> 2) Render each with viedit hyperframe -> 3) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/editorial-paper.png",
    },
    {
        "id": "stickman-dark",
        "name": "Dark Stickman & Motion-Copy",
        "desc": "Fast dark-mode explainer with animated Stickman character & glassmorphic motion cards (no AI images).",
        "tools": "Viedit stickman-broll + motion-copy + Cairo Captions",
        "visual_source": "viedit_stickman",
        "ken_burns": False,
        "overlays": ["stickman-broll", "motion-copy"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "",
        "font_spec": "Cairo Bold 50px + Cyan/Amber Accents",
        "caption_spec": "Bottom Pop · Dark Pill",
        "motion_spec": "Animated 3-beat Stickman + whip-blur / glass-card",
        "best_for": "Quick 3-step tips & fast production with zero image gen",
        "agent_recipe": "1) Render 3-beat stickman-broll + motion-copy glass-card/whip-blur scenes -> 2) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/stickman-dark.png",
    },
    {
        "id": "split-compare",
        "name": "Split-Compare Documentary (VS)",
        "desc": "Top/bottom or side-by-side VS comparison cards with animated number counters.",
        "tools": "Viedit motion-broll (split-compare) + Flow/KenBurns",
        "visual_source": "viedit_motion",
        "ken_burns": False,
        "overlays": ["motion-broll (--kind split-compare)", "motion-broll (--kind stat-counter)"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "",
        "font_spec": "Cairo Black 54px + Contrasting Cyan/Rose Panels",
        "caption_spec": "Bottom Pop · Dark Pill",
        "motion_spec": "Animated split panels & rolling number counters",
        "best_for": "Before/After, Era comparisons & surprising stats",
        "agent_recipe": "1) Render split-compare & stat-counter overlays -> 2) Combine with Flow visuals or dark background -> 3) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/split-compare.png",
    },
    {
        "id": "pop-coral",
        "name": "Sunny Coral Pop",
        "desc": "Warm cheerful coral-to-peach gradient (#FF758C → #FFD166) with crisp white rounded cards.",
        "tools": "Viedit HyperFrames / Motion-Copy + Cairo Captions",
        "visual_source": "hyperframes_svg",
        "ken_burns": False,
        "overlays": ["hyperframe (coral gradient #FF758C->#FFD166 + rounded white cards)"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "",
        "font_spec": "Cairo ExtraBold · Dark Slate on White + Coral Accents",
        "caption_spec": "Bottom Pop · High-contrast Dark Pill",
        "motion_spec": "Bouncy card entrances & playful icon pop",
        "best_for": "Lifestyle, Psychology & upbeat everyday facts",
        "agent_recipe": "1) Build HyperFrames scenes using coral-peach gradient & crisp white cards -> 2) Render with viedit hyperframe -> 3) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/pop-coral.png",
    },
    {
        "id": "mint-breeze",
        "name": "Fresh Mint & Sky Breeze",
        "desc": "Refreshing mint-to-sky gradient (#06D6A0 → #38BDF8) with clean white cards and counters.",
        "tools": "Viedit HyperFrames + Stat Counter + Cairo Captions",
        "visual_source": "hyperframes_svg",
        "ken_burns": False,
        "overlays": ["hyperframe (mint-sky gradient #06D6A0->#38BDF8)", "motion-broll"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "",
        "font_spec": "Cairo ExtraBold · Deep Teal & Sky Highlights",
        "caption_spec": "Bottom Pop · Clean White/Dark Card",
        "motion_spec": "Smooth slide transitions + stat counters",
        "best_for": "Health, Habits, Nutrition & Science facts",
        "agent_recipe": "1) Build HyperFrames scenes in mint/sky palette -> 2) Render with viedit hyperframe -> 3) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/mint-breeze.png",
    },
    {
        "id": "lavender-dream",
        "name": "Pastel Lavender & Rose",
        "desc": "Soft pastel lavender-to-rose gradient (#C77DFF → #F7A8B8) with rounded glass cards.",
        "tools": "Viedit HyperFrames + Glass Cards + Cairo Captions",
        "visual_source": "hyperframes_svg",
        "ken_burns": False,
        "overlays": ["hyperframe (lavender-rose pastel #C77DFF->#F7A8B8)"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "",
        "font_spec": "Cairo Bold · Deep Plum (#2D1B4E) & Rose Highlights",
        "caption_spec": "Bottom Pop · Plum Pill",
        "motion_spec": "Gentle float & soft fade transitions",
        "best_for": "Music, Mind, Sleep & Culture stories",
        "agent_recipe": "1) Build HyperFrames scenes in pastel lavender/rose -> 2) Render with viedit hyperframe -> 3) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/lavender-dream.png",
    },
    {
        "id": "sunset-citrus",
        "name": "Vibrant Sunset Citrus",
        "desc": "High-energy tangerine, magenta & violet gradient (#FF7B00 → #FF006E) with bold hooks.",
        "tools": "Viedit Motion-Copy + VFX + Cairo Captions",
        "visual_source": "hyperframes_svg",
        "ken_burns": False,
        "overlays": ["hyperframe (citrus-magenta #FF7B00->#FF006E)", "vfx-overlay"],
        "caption_style": "cairo_bottom_pop",
        "example_reel": "",
        "font_spec": "Cairo Black · Bright White & Lemon Yellow (#FFE66D)",
        "caption_spec": "Bottom Pop · Crisp White/Magenta Pill",
        "motion_spec": "Fast kinetic text & energetic VFX",
        "best_for": "Productivity, Challenges & High-energy hooks",
        "agent_recipe": "1) Build HyperFrames scenes in vibrant orange/magenta -> 2) Render with viedit hyperframe -> 3) Render via viedit CLI.",
        "preview_url": "/reels/templates-assets/sunset-citrus.png",
    },
    {
        "id": "remotion-editorial-motion",
        "name": "Remotion Editorial Parchment Motion",
        "desc": "Native Remotion 16-template suite on aged parchment/papyrus paper with double ink borders, Cairo editorial captions, and paper-turn SFX.",
        "tools": "Viedit Native Remotion (motionOverlays[]) + Editorial Captions + Paper SFX",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["motionOverlays (stat-counter, donut-chart, comparison-chart, explainer-flow, progress-steps, editorial-cover)", "sfx (paper-turn, paper-rustle)"],
        "caption_style": "editorial",
        "example_reel": "",
        "font_spec": "Cairo 800-900 · Aged Parchment (#EADBC0) & Terracotta (#8B3A2B)",
        "caption_spec": "Editorial Inline · Solid Cairo with Terracotta Highlights (no stroke hollowing)",
        "motion_spec": "Spring physics, easeOutExpo counters, FadeEdges & paper-turn/rustle SFX",
        "best_for": "Medical, Science, History, Documentary & Data-driven Arabic Shorts",
        "agent_recipe": "1) Build motionOverlays[] in edit_plan.json using any of the 16 templates with theme='editorial' -> 2) Set captionStyle.preset='editorial' & strokeWidth=0 -> 3) Add paper-turn / paper-rustle SFX -> 4) Render via viedit.",
        "preview_url": "/reels/templates-assets/remotion-editorial-motion.png",
    },
    {
        "id": "remotion-data-viz",
        "name": "Remotion Data Viz (Charts & Counters)",
        "desc": "Animated SVG data charts (donut-chart, bar-chart, comparison-chart, funnel-chart, bullet-chart, stat-counter) for crisp numbers and comparisons.",
        "tools": "Viedit Native Remotion (motionOverlays[]) + Cairo Captions",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["motionOverlays (donut-chart, bar-chart, comparison-chart, funnel-chart, bullet-chart, stat-counter)"],
        "caption_style": "editorial",
        "example_reel": "",
        "font_spec": "Cairo 800-900 · High-contrast Ink & Accent Bars",
        "caption_spec": "Editorial / Word-Pill · RTL Numeric Formatting",
        "motion_spec": "SVG strokeDashoffset arcs, staggered bar growth & easeOutExpo counting",
        "best_for": "Statistics, Health Risks, Finance, Market & Study Comparisons",
        "agent_recipe": "1) Add donut-chart / bar-chart / comparison-chart / funnel-chart / bullet-chart entries to motionOverlays[] -> 2) Pair with paper-turn SFX -> 3) Render via viedit.",
        "preview_url": "/reels/templates-assets/remotion-data-viz.png",
    },
    {
        "id": "remotion-timeline-flow",
        "name": "Remotion Timeline & Explainer Flow",
        "desc": "Sequential cause-effect diagrams, vertical era timelines, and numbered action steps (explainer-flow, timeline-era, progress-steps).",
        "tools": "Viedit Native Remotion (motionOverlays[]) + Paper SFX",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["motionOverlays (explainer-flow, timeline-era, progress-steps)"],
        "caption_style": "editorial",
        "example_reel": "",
        "font_spec": "Cairo 800 · Parchment Cards with Double Ink Borders",
        "caption_spec": "Editorial Inline · Zero Dark Box",
        "motion_spec": "Staggered step reveals, animated timeline track & directional flow arrows",
        "best_for": "Historical timelines, Biological processes, How-to steps & Takeaways",
        "agent_recipe": "1) Use timeline-era (items as 'Year | Event'), explainer-flow, and progress-steps in motionOverlays[] -> 2) Render via viedit.",
        "preview_url": "/reels/templates-assets/remotion-timeline-flow.png",
    },
    {
        "id": "remotion-editorial-cover",
        "name": "Remotion Editorial Cover & Quotes",
        "desc": "Newspaper/magazine masthead covers, chapter titles, lower-thirds, and marker-highlighted quote cards.",
        "tools": "Viedit Native Remotion (motionOverlays[]) + Paper SFX",
        "visual_source": "remotion_motion_overlays",
        "ken_burns": False,
        "overlays": ["motionOverlays (editorial-cover, chapter-title, quote-highlight, lower-third, subscribe-cta)"],
        "caption_style": "editorial",
        "example_reel": "",
        "font_spec": "Cairo 900 Headlines · Editorial Serif/Sans Hierarchy",
        "caption_spec": "Editorial Inline · Terracotta & Ink Highlights",
        "motion_spec": "Animated masthead rules, highlight marker wipe & spring card reveals",
        "best_for": "Strong Video Hooks, Quote Reels, Case Studies & Documentary Chapters",
        "agent_recipe": "1) Open with editorial-cover -> 2) Highlight key statements with quote-highlight & lower-third -> 3) Close with subscribe-cta.",
        "preview_url": "/reels/templates-assets/remotion-editorial-cover.png",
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
    return {"templates": TEMPLATES_CATALOG}


@router.get("/reels/api/system")
async def api_system_manifest():
    os.makedirs(BGM_DIR, exist_ok=True)
    bgm = sorted([f for f in os.listdir(BGM_DIR) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))])
    return {
        "service": "reels-studio",
        "version": "2.0",
        "docs_ui": "/reels/docs",
        "endpoints": {
            "list_reels": "GET /reels/api/list",
            "create_reel": "POST /reels/api/create",
            "get_reel": "GET /reels/api/{reel_id}",
            "update_reel": "PUT /reels/api/{reel_id}",
            "upload_asset": "POST /reels/api/{reel_id}/upload",
            "delete_reel": "DELETE /reels/api/{reel_id}",
            "render_reel": "POST /reels/api/{reel_id}/render",
            "publish_youtube": "POST /reels/api/{reel_id}/publish/youtube",
            "list_templates": "GET /reels/api/templates",
            "list_bgm": "GET /reels/api/bgm",
            "upload_bgm": "POST /reels/api/bgm/upload",
            "delete_bgm": "DELETE /reels/api/bgm/{file_name}",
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


@router.get("/reels/api/{reel_id}")
async def api_get_reel(reel_id: str):
    slug = _sanitize_reel_id(reel_id)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        return Response(content='{"error":"Reel not found"}', status_code=404, media_type="application/json")
    meta = _load_meta(slug)
    meta["script_text"] = _read_text_safe(os.path.join(rdir, "script.txt"))
    meta["thumb_prompt_text"] = _read_text_safe(os.path.join(rdir, "thumb_prompt.txt"))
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
    elif kind == "video":
        ext = ext if ext in VIDEO_EXTS else ".mp4"
        _remove_existing_prefix(rdir, "final", VIDEO_EXTS)
        dest = os.path.join(rdir, f"final{ext}")
    else:
        return Response(content='{"error":"Invalid asset kind"}', status_code=400, media_type="application/json")

    await _save_upload_file(file, dest)
    meta = _load_meta(slug)
    if kind == "video" and meta["status"] in ("draft", "ready"):
        meta["status"] = "rendered"
    saved = _save_meta(slug, meta)
    return {"status": "ok", "kind": kind, "reel": saved}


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
async def api_publish_youtube(reel_id: str):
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


@router.post("/reels/api/{reel_id}/render")
async def api_render_reel(reel_id: str):
    """Trigger a background Viedit render for a reel if a Viedit project exists at /media/data/viedit_projects/{reel_id}."""
    slug = _sanitize_reel_id(reel_id)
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

    meta["render_job"] = {"status": "running", "message": f"Rendering via viedit at {_now_iso()}"}
    _save_meta(slug, meta)

    async def _run_render():
        try:
            proc = await asyncio.create_subprocess_exec(
                *shlex.split(VIEDIT_CLI), "render", proj_dir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            cur = _load_meta(slug)
            out_mp4 = os.path.join(proj_dir, "output", "final.mp4")
            if proc.returncode == 0 and os.path.isfile(out_mp4):
                shutil.copy2(out_mp4, os.path.join(rdir, "final.mp4"))
                cur["status"] = "rendered"
                cur["render_job"] = {"status": "done", "message": f"Rendered at {_now_iso()}"}
            else:
                err = stderr.decode("utf-8", errors="replace")[-500:]
                cur["render_job"] = {"status": "error", "message": err or "Render failed"}
            _save_meta(slug, cur)
        except Exception as exc:
            cur = _load_meta(slug)
            cur["render_job"] = {"status": "error", "message": str(exc)}
            _save_meta(slug, cur)

    asyncio.create_task(_run_render())
    return {"status": "started", "reel": _load_meta(slug)}


@router.post("/reels/api/{reel_id}/publish/all")
async def api_publish_all(reel_id: str, request: Request):
    """Unified multi-platform publish (YouTube + Facebook + Instagram) via publish_all.py."""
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
