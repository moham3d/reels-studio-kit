"""Categorized Upload Studio (/uploads) backed by /media/data/uploads."""

from __future__ import annotations

import mimetypes
import os
import re
import shutil
import time
from typing import List, Optional

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOADS_BASE = os.environ.get("REELS_UPLOADS_DIR", "/media/data/uploads")
BLENDER_SCENES_DIR = os.environ.get("BLENDER_SCENES_DIR", "/home/mohamed/blender-mcp-server/workspace/scenes")
UPLOAD_CATEGORIES = ("voice", "videos", "documents", "blender")
VOICE_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma", ".amr"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".m4v", ".ts"}
BLENDER_EXTS = {
    ".blend", ".blend1", ".glb", ".gltf", ".fbx", ".obj", ".mtl",
    ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".dae",
    ".hdr", ".exr",
}


def _ensure_dirs() -> None:
    for cat in UPLOAD_CATEGORIES:
        os.makedirs(os.path.join(UPLOADS_BASE, cat), exist_ok=True)


def _classify_upload(filename: str, content_type: str = "", requested_category: str = "") -> str:
    req = (requested_category or "").strip().lower()
    if req in UPLOAD_CATEGORIES:
        return req
    ext = os.path.splitext(filename)[1].lower()
    ctype = (content_type or "").lower()
    if ext in VOICE_EXTS or ctype.startswith("audio/"):
        return "voice"
    if ext in VIDEO_EXTS or ctype.startswith("video/"):
        return "videos"
    if ext in BLENDER_EXTS:
        return "blender"
    return "documents"


def _sanitize_filename(filename: str) -> str:
    base = os.path.basename((filename or "").strip())
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base)
    return base if base and base not in (".", "..") else f"upload_{int(time.time())}"


@router.get("/uploads", response_class=HTMLResponse)
@router.get("/uploads/", response_class=HTMLResponse)
@router.get("/upload", response_class=HTMLResponse)
@router.get("/upload/", response_class=HTMLResponse)
async def uploads_studio():
    template_path = os.path.join(BASE_DIR, "templates", "uploads.html")
    if os.path.exists(template_path):
        with open(template_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Upload Studio template not found</h1>", status_code=404)


@router.post("/uploads")
@router.post("/uploads/")
async def upload_files(
    request: Request,
    category: str = Form("auto"),
    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),
):
    _ensure_dirs()
    incoming: List[UploadFile] = []
    if files:
        incoming.extend(files)
    if file:
        incoming.append(file)
    if not incoming:
        return Response(
            content='{"error":"No files provided"}',
            status_code=400,
            media_type="application/json",
        )

    q_category = request.query_params.get("category", "")
    chosen_cat = q_category or category
    uploaded = []

    for up in incoming:
        safe_name = _sanitize_filename(up.filename or "file")
        target_cat = _classify_upload(safe_name, up.content_type or "", chosen_cat)
        cat_dir = os.path.join(UPLOADS_BASE, target_cat)
        os.makedirs(cat_dir, exist_ok=True)

        dest_path = os.path.join(cat_dir, safe_name)
        if os.path.exists(dest_path):
            stem, ext = os.path.splitext(safe_name)
            safe_name = f"{stem}_{int(time.time())}{ext}"
            dest_path = os.path.join(cat_dir, safe_name)

        total_bytes = 0
        with open(dest_path, "wb") as out_f:
            while True:
                chunk = await up.read(1024 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
                total_bytes += len(chunk)

        item_info = {
            "name": safe_name,
            "category": target_cat,
            "path": dest_path,
            "size_bytes": total_bytes,
            "url": f"/uploads/files/{target_cat}/{safe_name}",
        }
        if safe_name.lower().endswith(".blend") and os.path.isdir(BLENDER_SCENES_DIR):
            scene_dest = os.path.join(BLENDER_SCENES_DIR, safe_name)
            shutil.copy2(dest_path, scene_dest)
            item_info["blender_scene_path"] = scene_dest
        uploaded.append(item_info)

    return {"status": "ok", "uploaded": uploaded}


@router.get("/uploads/list")
async def list_uploads():
    _ensure_dirs()
    items = []
    counts = {c: 0 for c in UPLOAD_CATEGORIES}
    total_bytes = 0

    for cat in UPLOAD_CATEGORIES:
        cat_dir = os.path.join(UPLOADS_BASE, cat)
        if not os.path.isdir(cat_dir):
            continue
        for fname in os.listdir(cat_dir):
            fpath = os.path.join(cat_dir, fname)
            if not os.path.isfile(fpath):
                continue
            stat = os.stat(fpath)
            counts[cat] += 1
            total_bytes += stat.st_size
            items.append({
                "name": fname,
                "category": cat,
                "size_bytes": stat.st_size,
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
                "mtime_raw": stat.st_mtime,
                "url": f"/uploads/files/{cat}/{fname}",
            })

    items.sort(key=lambda x: x["mtime_raw"], reverse=True)
    disk_free_gb = round(shutil.disk_usage(UPLOADS_BASE).free / (1024 ** 3), 2)
    return {
        "files": items,
        "stats": {
            "total_files": len(items),
            "total_bytes": total_bytes,
            "free_gb": disk_free_gb,
            "counts": counts,
            "base_dir": UPLOADS_BASE,
        },
    }


@router.api_route("/uploads/files/{category}/{file_name:path}", methods=["GET", "HEAD"])
async def get_uploaded_file(category: str, file_name: str):
    if category not in UPLOAD_CATEGORIES:
        return Response(
            content='{"error":"Invalid category"}',
            status_code=400,
            media_type="application/json",
        )
    safe_name = os.path.basename(file_name)
    target = os.path.join(UPLOADS_BASE, category, safe_name)
    if os.path.exists(target) and os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(
            target,
            media_type=mime_type or "application/octet-stream",
            headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
        )
    return Response(
        content='{"error":"File not found"}',
        status_code=404,
        media_type="application/json",
    )


@router.delete("/uploads/blender/clear")
async def clear_blender_uploads():
    blender_dir = os.path.join(UPLOADS_BASE, "blender")
    os.makedirs(blender_dir, exist_ok=True)
    deleted_count = 0
    freed_bytes = 0
    for entry in os.listdir(blender_dir):
        entry_path = os.path.join(blender_dir, entry)
        try:
            if os.path.isfile(entry_path) or os.path.islink(entry_path):
                if os.path.isfile(entry_path):
                    freed_bytes += os.path.getsize(entry_path)
                os.remove(entry_path)
                deleted_count += 1
            elif os.path.isdir(entry_path):
                for root, _, files in os.walk(entry_path):
                    for fn in files:
                        fp = os.path.join(root, fn)
                        if os.path.isfile(fp):
                            freed_bytes += os.path.getsize(fp)
                            deleted_count += 1
                shutil.rmtree(entry_path)
        except OSError:
            continue
    return {"status": "ok", "category": "blender", "deleted_count": deleted_count, "freed_bytes": freed_bytes}


@router.delete("/uploads/files/{category}/{file_name:path}")
async def delete_uploaded_file(category: str, file_name: str):
    if category not in UPLOAD_CATEGORIES:
        return Response(
            content='{"error":"Invalid category"}',
            status_code=400,
            media_type="application/json",
        )
    safe_name = os.path.basename(file_name)
    target = os.path.join(UPLOADS_BASE, category, safe_name)
    if os.path.exists(target) and os.path.isfile(target):
        os.remove(target)
        return {"status": "deleted", "category": category, "name": safe_name}
    return Response(
        content='{"error":"File not found"}',
        status_code=404,
        media_type="application/json",
    )
