"""BGM, Fonts, and Snippet Catalog routes for Reels Studio."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import shutil
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, File, Request, Response, UploadFile
from fastapi.responses import FileResponse

import artcraft_renderer
import bgm_catalog
import motion_lane_renderer
import snippet_catalog

router = APIRouter()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BGM_DIR = os.path.join(BASE_DIR, "static", "bgm")
FONTS_DIR = os.path.join(BASE_DIR, "viedit", "assets", "fonts")
CUSTOM_FONTS_DIR = os.path.join(BASE_DIR, "data", "fonts")
BUILTIN_FONT_MAP = {
    "lalezar": "Lalezar-Regular.ttf",
}


@router.get("/reels/api/bgm")
async def api_list_bgm():
    return await asyncio.to_thread(bgm_catalog.public_catalog)


@router.get("/reels/api/bgm/place-sting")
async def api_place_sting_get(
    sting: str,
    reveal_sec: float,
    max_build_sec: Optional[float] = None,
    tail_sec: Optional[float] = None,
    volume: Optional[float] = None,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.4,
):
    """Compute a ready bgm_segments entry so a sting's measured t_hit lands on reveal_sec."""
    try:
        return await asyncio.to_thread(
            bgm_catalog.place_sting,
            sting,
            reveal_sec,
            max_build_sec,
            tail_sec,
            volume,
            fade_in_sec,
            fade_out_sec,
        )
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.post("/reels/api/bgm/place-sting")
async def api_place_sting_post(request: Request):
    """Compute a ready bgm_segments entry so a sting's measured t_hit lands on reveal_sec."""
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    if "reveal_sec" not in body:
        return Response(content='{"error":"reveal_sec is required"}', status_code=400, media_type="application/json")
    try:
        return await asyncio.to_thread(
            bgm_catalog.place_sting,
            str(body.get("sting") or body.get("track") or ""),
            float(body["reveal_sec"]),
            float(body["max_build_sec"]) if body.get("max_build_sec") is not None else None,
            float(body["tail_sec"]) if body.get("tail_sec") is not None else None,
            float(body["volume"]) if body.get("volume") is not None else None,
            float(body.get("fade_in_sec", 0.0)),
            float(body.get("fade_out_sec", 0.4)),
        )
    except (TypeError, ValueError) as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.get("/reels/api/sfx")
async def api_list_sfx():
    """List bundled SFX with measured duration, peak hit timing (t_hit), audible bounds, and download URLs."""
    return await asyncio.to_thread(bgm_catalog.sfx_catalog)


@router.get("/reels/api/motion/styles")
async def api_list_motion_styles(include_archived: bool = False):
    """List full-reel motion_lane styles (evidence-board, glass-ui, neon-glow, editorial-cutout, custom) and schema."""
    return motion_lane_renderer.list_motion_styles(include_archived=include_archived)


@router.get("/reels/api/motion/templates")
async def api_list_custom_motion_templates(include_archived: bool = False):
    """List all agent-submitted custom motion_lane HTML/CSS/JS templates with PNG preview URLs."""
    return await asyncio.to_thread(motion_lane_renderer.list_custom_motion_templates, include_archived)


@router.post("/reels/api/motion/templates")
async def api_register_custom_motion_template(request: Request):
    """Submit or update a reusable custom motion_lane HTML/CSS/JS template and auto-render its PNG preview."""
    try:
        body = await request.json()
    except Exception:
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        render_preview = bool(body.get("render_preview", True))
        return await asyncio.to_thread(motion_lane_renderer.register_custom_motion_template, body, render_preview)
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")
    except Exception as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=500, media_type="application/json")


@router.delete("/reels/api/motion/templates/{template_id}")
async def api_delete_custom_motion_template(template_id: str):
    """Delete an agent-submitted custom motion_lane template and its preview PNG."""
    deleted = await asyncio.to_thread(motion_lane_renderer.delete_custom_motion_template, template_id)
    if not deleted:
        return Response(content=json.dumps({"error": f"Custom motion template '{template_id}' not found"}), status_code=404, media_type="application/json")
    return {"status": "ok", "deleted": template_id}


@router.get("/reels/sfx/{file_name}")
async def api_serve_sfx(file_name: str):
    """Download a bundled SFX audio file (accepts 'whoosh-in' or 'whoosh-in.wav')."""
    target = bgm_catalog.get_sfx_file_path(file_name)
    if target and os.path.isfile(target):
        mime_type, _ = mimetypes.guess_type(target)
        return FileResponse(target, media_type=mime_type or "audio/wav")
    return Response(content='{"error":"SFX not found"}', status_code=404, media_type="application/json")


@router.post("/reels/api/sfx/upload")
async def api_upload_sfx(file: UploadFile = File(...)):
    os.makedirs(bgm_catalog.SFX_DIR, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", os.path.basename(file.filename or "sfx.wav")).strip("-")
    stem, ext = os.path.splitext(safe_name)
    if not stem or stem == ".":
        safe_name = f"sfx-{int(datetime.now().timestamp())}{ext or '.wav'}"
    if not safe_name.lower().endswith((".mp3", ".wav", ".m4a", ".ogg")):
        return Response(content='{"error":"Only mp3/wav/m4a/ogg allowed"}', status_code=400, media_type="application/json")
    dest = os.path.join(bgm_catalog.SFX_DIR, safe_name)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    catalog = await asyncio.to_thread(bgm_catalog.sfx_catalog, True)
    sfx_item = next((x for x in (catalog.get("sfx") or []) if x.get("filename") == safe_name), None)
    return {"uploaded": safe_name, "url": f"/reels/sfx/{safe_name}", "sfx": sfx_item}


@router.delete("/reels/api/sfx/{file_name}")
async def api_delete_sfx(file_name: str):
    target = bgm_catalog.get_sfx_file_path(file_name)
    if target and os.path.isfile(target):
        deleted_name = os.path.basename(target)
        os.remove(target)
        await asyncio.to_thread(bgm_catalog.sfx_catalog, True)
        return {"deleted": deleted_name}
    return Response(content='{"error":"SFX not found"}', status_code=404, media_type="application/json")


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
    await asyncio.to_thread(bgm_catalog.sync_catalog, True)
    track = await asyncio.to_thread(bgm_catalog.get_track, safe_name)
    return {"uploaded": safe_name, "url": f"/reels/bgm/{safe_name}", "track": track}


@router.patch("/reels/api/bgm/{file_name}")
async def api_patch_bgm(file_name: str, request: Request):
    safe_name = os.path.basename(file_name)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        updated = await asyncio.to_thread(bgm_catalog.update_track_metadata, safe_name, body)
        return {"status": "ok", "track": updated}
    except FileNotFoundError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")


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
        await asyncio.to_thread(bgm_catalog.sync_catalog, True)
        return {"deleted": safe_name}
    return Response(content='{"error":"BGM not found"}', status_code=404, media_type="application/json")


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


@router.get("/reels/api/vectors")
async def api_list_vectors(q: str = "", source: str = "all", limit: int = 100):
    """List custom SVGs in libraries/vectors/ and built-in Lucide SVGs."""
    return await asyncio.to_thread(artcraft_renderer.list_vectors, q, source, limit)


@router.post("/reels/api/vectors")
async def api_save_vector(request: Request):
    """Save a custom SVG string into libraries/vectors/<name>.svg."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return Response(content='{"error":"Body must be JSON"}', status_code=400, media_type="application/json")
    try:
        saved = await asyncio.to_thread(
            artcraft_renderer.save_vector_svg,
            str(body.get("name") or ""),
            str(body.get("svg") or ""),
        )
        return {"status": "ok", "vector": saved}
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.post("/reels/api/vectors/upload")
async def api_upload_vector(file: UploadFile = File(...)):
    """Upload a .svg file into libraries/vectors/."""
    raw = await file.read()
    try:
        saved = await asyncio.to_thread(
            artcraft_renderer.save_vector_svg,
            file.filename or "vector.svg",
            raw.decode("utf-8", errors="replace"),
        )
        return {"status": "ok", "vector": saved}
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.get("/reels/vectors/lucide/{file_name}")
async def api_serve_lucide_vector(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(artcraft_renderer.LUCIDE_ICONS_DIR, safe_name)
    if os.path.isfile(target) and safe_name.lower().endswith(".svg"):
        return FileResponse(target, media_type="image/svg+xml")
    return Response(content='{"error":"Vector not found"}', status_code=404, media_type="application/json")


@router.get("/reels/vectors/{file_name}")
async def api_serve_custom_vector(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(artcraft_renderer.VECTOR_LIB_DIR, safe_name)
    if os.path.isfile(target) and safe_name.lower().endswith(".svg"):
        return FileResponse(target, media_type="image/svg+xml")
    return Response(content='{"error":"Vector not found"}', status_code=404, media_type="application/json")


@router.delete("/reels/api/vectors/{file_name}")
async def api_delete_custom_vector(file_name: str):
    safe_name = os.path.basename(file_name)
    target = os.path.join(artcraft_renderer.VECTOR_LIB_DIR, safe_name)
    if os.path.isfile(target) and safe_name.lower().endswith(".svg"):
        os.remove(target)
        return {"deleted": safe_name}
    return Response(content='{"error":"Vector not found"}', status_code=404, media_type="application/json")


@router.get("/reels/api/catalog/categories")
async def api_catalog_categories(library: Optional[str] = None, include_archived: bool = False):
    return snippet_catalog.get_categories_summary(library=library, include_archived=include_archived)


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
    include_archived: bool = False,
):
    """Search snippets. Defaults to aspect=9:16 (reels); pass 16:9 only for long videos."""
    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    return snippet_catalog.search_snippets(
        q=q, category=category, library=library, tags=tag_list, limit=limit,
        aspect=aspect, include_incompatible=include_incompatible,
        narrative_role=narrative_role, include_archived=include_archived,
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
async def api_list_custom_snippets(include_archived: bool = False):
    """List all custom agent-registered snippets from data/custom_snippets.json."""
    return await asyncio.to_thread(snippet_catalog.list_custom_snippets, include_archived)


@router.post("/reels/api/library/archive")
async def api_archive_library_item(request: Request):
    """Temporarily archive (hide/disable) a custom_snippet, custom_motion_template, or motion_style."""
    try:
        payload = await request.json()
    except Exception:
        return Response(content='{"error":"Invalid JSON body"}', status_code=400, media_type="application/json")
    if not isinstance(payload, dict) or not payload.get("kind") or not payload.get("id"):
        return Response(content='{"error":"kind and id are required"}', status_code=400, media_type="application/json")
    kind = str(payload["kind"]).strip().lower()
    item_id = str(payload["id"]).strip()
    reason = str(payload.get("reason") or "")
    try:
        if kind == "custom_snippet":
            return await asyncio.to_thread(snippet_catalog.archive_custom_snippet, item_id, reason)
        if kind == "custom_motion_template":
            return await asyncio.to_thread(motion_lane_renderer.archive_custom_motion_template, item_id, reason)
        if kind == "motion_style":
            return await asyncio.to_thread(motion_lane_renderer.archive_motion_style, item_id, reason)
        if kind in ("builtin_snippet", "effectcraft_template", "chrome_overlay", "motion_brick"):
            return await asyncio.to_thread(snippet_catalog.archive_override_item, kind, item_id, reason)
        return Response(
            content=json.dumps({"error": f"Invalid kind '{kind}'."}),
            status_code=400,
            media_type="application/json",
        )
    except KeyError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


@router.post("/reels/api/library/restore")
async def api_restore_library_item(request: Request):
    """Restore a previously archived custom_snippet, custom_motion_template, or motion_style."""
    try:
        payload = await request.json()
    except Exception:
        return Response(content='{"error":"Invalid JSON body"}', status_code=400, media_type="application/json")
    if not isinstance(payload, dict) or not payload.get("kind") or not payload.get("id"):
        return Response(content='{"error":"kind and id are required"}', status_code=400, media_type="application/json")
    kind = str(payload["kind"]).strip().lower()
    item_id = str(payload["id"]).strip()
    try:
        if kind == "custom_snippet":
            return await asyncio.to_thread(snippet_catalog.restore_custom_snippet, item_id)
        if kind == "custom_motion_template":
            return await asyncio.to_thread(motion_lane_renderer.restore_custom_motion_template, item_id)
        if kind == "motion_style":
            return await asyncio.to_thread(motion_lane_renderer.restore_motion_style, item_id)
        if kind in ("builtin_snippet", "effectcraft_template", "chrome_overlay", "motion_brick"):
            return await asyncio.to_thread(snippet_catalog.restore_override_item, kind, item_id)
        return Response(
            content=json.dumps({"error": f"Invalid kind '{kind}'."}),
            status_code=400,
            media_type="application/json",
        )
    except KeyError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=404, media_type="application/json")
    except ValueError as exc:
        return Response(content=json.dumps({"error": str(exc)}), status_code=400, media_type="application/json")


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


