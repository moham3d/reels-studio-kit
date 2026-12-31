"""Clean Publisher-Only FastAPI router for Reels Studio."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import secrets
import shutil
import tempfile
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

import api_keys
import channels
import platform_ops
import publish_all
import reel_store
import reels_capabilities
import reels_mcp
import reels_session
import social_posts
import web_push
import youtube_upload

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
STUDIO_VERSION = reels_capabilities.STUDIO_VERSION
MCP_TOOLS_SPEC = reels_mcp.MCP_TOOLS_SPEC

router = APIRouter()


class UploadTooLarge(Exception):
    pass


def _allowed_channels(request: Request) -> Optional[List[str]]:
    return getattr(request.state, "allowed_channels", None)


def _key_info(request: Request) -> Optional[Dict[str, Any]]:
    return getattr(request.state, "api_key_info", None)


def _ensure_channel_access(request: Request, channel_id: str) -> Optional[JSONResponse]:
    ki = _key_info(request)
    if ki and not api_keys.has_channel_access(ki, channel_id):
        return JSONResponse(
            {
                "error": f"CHANNEL_FORBIDDEN: key '{ki.get('name')}' may not access channel '{channel_id}'.",
                "error_code": "CHANNEL_FORBIDDEN",
            },
            status_code=403,
        )
    return None


def _parse_list_field(val: Any) -> List[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    text = str(val).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
    return [x.strip() for x in text.replace(",", " ").split() if x.strip()]


async def _save_upload_to_temp(upload_file: Any, *, suffix: str, max_bytes: int) -> str:
    fd, tmp_path = tempfile.mkstemp(prefix="rsk_up_", suffix=suffix)
    os.close(fd)
    total = 0
    try:
        with open(tmp_path, "wb") as out:
            while True:
                chunk = await upload_file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise UploadTooLarge(f"Uploaded file exceeds max size ({max_bytes} bytes).")
                out.write(chunk)
        if total == 0:
            raise ValueError("Uploaded file is empty.")
        return tmp_path
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _cleanup(path: Optional[str]) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


# ------------------------------------------------------------------ Web UI


@router.get("/reels", response_class=HTMLResponse)
@router.get("/reels/", response_class=HTMLResponse)
async def ui_home(request: Request):
    html_path = os.path.join(TEMPLATES_DIR, "publisher.html")
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read().replace("{{ version }}", STUDIO_VERSION)
    return HTMLResponse(content=html)


# ------------------------------------------------------------------ Session / Push / Capabilities


@router.post("/reels/api/session")
async def create_session_cookie(request: Request, response: Response):
    api_key = os.environ.get("REELS_API_KEY", "")
    res = JSONResponse({"ok": True})
    reels_session.set_cookie(res, request, api_key)
    return res


@router.get("/reels/api/capabilities")
async def get_capabilities():
    return reels_capabilities.CAPABILITIES


@router.get("/reels/api/push/vapid-public-key")
async def push_vapid_key():
    return {"public_key": web_push.get_public_key()}


@router.post("/reels/api/push/subscribe")
async def push_subscribe(request: Request):
    body = await request.json()
    return web_push.save_subscription(body)


# ------------------------------------------------------------------ Agent Keys (Owner-only)


@router.get("/reels/api/keys")
async def keys_list():
    return {
        "keys": api_keys.list_keys(),
        "scope_groups": api_keys.get_scopes_catalog(),
    }


@router.post("/reels/api/keys")
async def keys_create(request: Request):
    body = await request.json()
    try:
        created = api_keys.issue_key(
            name=body.get("name", ""),
            channels=body.get("channels"),
            scopes=body.get("scopes"),
            expires_at=body.get("expires_at"),
        )
        return JSONResponse(created, status_code=201)
    except api_keys.ApiKeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.patch("/reels/api/keys/{key_id}")
async def keys_update(key_id: str, request: Request):
    """Edit an existing key's name, allowed channels, scopes, or expiry WITHOUT rotating its secret token."""
    body = await request.json()
    try:
        kwargs: Dict[str, Any] = {}
        for field in ("name", "channels", "add_channels", "remove_channels", "scopes", "add_scopes", "remove_scopes"):
            if field in body:
                kwargs[field] = body[field]
        if "expires_at" in body:
            kwargs["expires_at"] = body["expires_at"]
        updated = api_keys.update_key(key_id, **kwargs)
        return {"ok": True, "key": updated}
    except KeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    except api_keys.ApiKeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/reels/api/keys/{key_id}/revoke")
async def keys_revoke(key_id: str):
    if not api_keys.revoke_key(key_id):
        return JSONResponse({"error": "Key not found."}, status_code=404)
    return {"ok": True, "key_id": key_id, "revoked": True}


@router.delete("/reels/api/keys/{key_id}")
async def keys_delete(key_id: str):
    if not api_keys.delete_key(key_id):
        return JSONResponse({"error": "Key not found."}, status_code=404)
    return {"ok": True, "key_id": key_id, "deleted": True}


# ------------------------------------------------------------------ Channels


@router.get("/reels/api/channels")
async def channels_list(request: Request):
    allowed = _allowed_channels(request)
    items = channels.list_channels()
    if allowed is not None:
        allow_set = set(allowed)
        items = [c for c in items if str(c.get("channel_id") or c.get("id") or "").lower() in allow_set]
    out = []
    for c in items:
        cid = str(c.get("channel_id") or c.get("id") or "")
        entry = dict(c)
        entry["channel_id"] = cid
        entry["id"] = cid
        entry["publish_keys"] = publish_all.verify_publish_keys(cid)
        entry["youtube_auth"] = youtube_upload.get_auth_status(cid)
        out.append(entry)
    return {"channels": out}


@router.post("/reels/api/channels")
async def channels_create(request: Request):
    body = await request.json()
    try:
        ch = channels.create_channel(body)
        return JSONResponse({"channel": ch}, status_code=201)
    except channels.ChannelError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.get("/reels/api/channels/{channel_id}")
async def channels_get(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    try:
        ch = channels.get_channel(channel_id)
        return {"channel": ch, "publish_keys": publish_all.verify_publish_keys(channel_id)}
    except channels.ChannelError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@router.patch("/reels/api/channels/{channel_id}")
async def channels_update(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    body = await request.json()
    try:
        ch = channels.update_channel(channel_id, body)
        return {"channel": ch}
    except channels.ChannelError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.delete("/reels/api/channels/{channel_id}")
async def channels_delete(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    try:
        res = channels.delete_channel(channel_id)
        return {"ok": True, "result": res}
    except channels.ChannelError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.get("/reels/api/channels/{channel_id}/youtube/verify")
async def channels_yt_verify(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    try:
        return await asyncio.to_thread(youtube_upload.verify_channel_token, channel_id)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/reels/api/channels/{channel_id}/youtube/sync-stats")
async def channels_yt_sync_stats(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    try:
        return await asyncio.to_thread(youtube_upload.sync_channel_youtube_stats, channel_id)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/reels/api/channels/{channel_id}/youtube/oauth/start")
async def channels_yt_oauth_start(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    body = await request.json() if (await request.body()) else {}
    try:
        return youtube_upload.start_oauth_flow(channel_id, allow_rebind=bool(body.get("allow_rebind")))
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.post("/reels/api/channels/{channel_id}/youtube/oauth/complete")
async def channels_yt_oauth_complete(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    body = await request.json()
    try:
        return await asyncio.to_thread(
            youtube_upload.complete_oauth_flow,
            channel_id,
            body.get("redirect_url") or body.get("code") or "",
            state=body.get("state"),
            allow_rebind=bool(body.get("allow_rebind")),
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.delete("/reels/api/channels/{channel_id}/youtube/token")
async def channels_yt_disconnect(channel_id: str, request: Request):
    denied = _ensure_channel_access(request, channel_id)
    if denied:
        return denied
    try:
        return youtube_upload.disconnect_channel_token(channel_id)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


# ------------------------------------------------------------------ Reels (List / Get / Upload / Reschedule / Delete)


@router.get("/reels/api/list")
async def reels_list(request: Request, channel_id: Optional[str] = None, status: Optional[str] = None):
    cid = str(channel_id or "").strip().lower() or None
    if cid:
        denied = _ensure_channel_access(request, cid)
        if denied:
            return denied
    items = reel_store.list_reels(
        channel_id=cid,
        allowed_channels=_allowed_channels(request),
        status=status,
    )
    return {"count": len(items), "reels": items}


@router.post("/reels/api/upload")
async def reels_upload(request: Request):
    """Upload a reel via multipart form, remote video_url, or validated local_path.

    Publishes immediately with native scheduling (YT/FB) and deletes the temp video
    right away. Exception: scheduled Instagram holds a temp copy until due.
    """
    ctype = (request.headers.get("content-type") or "").lower()
    uploaded_vid_tmp: Optional[str] = None
    uploaded_cover_tmp: Optional[str] = None
    video_url: Optional[str] = None
    local_path: Optional[str] = None
    cover_url: Optional[str] = None
    cover_local_path: Optional[str] = None

    if "multipart/form-data" in ctype:
        form = await request.form()
        cid = str(form.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower()
        title = str(form.get("title") or "").strip()
        description = str(form.get("description") or "").strip()
        hashtags = _parse_list_field(form.get("hashtags"))
        fmt = str(form.get("format") or "reel").strip().lower()
        platforms = _parse_list_field(form.get("platforms"))
        scheduled_at = str(form.get("scheduled_at") or "").strip() or None
        reel_id = str(form.get("reel_id") or "").strip()
        video_url = str(form.get("video_url") or "").strip() or None
        local_path = str(form.get("local_path") or "").strip() or None
        cover_url = str(form.get("cover_url") or "").strip() or None
        cover_local_path = str(form.get("cover_local_path") or "").strip() or None
        force = str(form.get("force") or "").lower() in ("1", "true", "yes")

        vid_field = form.get("video")
        if vid_field is not None and hasattr(vid_field, "read"):
            ext = os.path.splitext(getattr(vid_field, "filename", "") or "")[1].lower()
            if ext not in reel_store._SAFE_VIDEO_EXTS:
                ext = ".mp4"
            uploaded_vid_tmp = await _save_upload_to_temp(
                vid_field, suffix=ext, max_bytes=reel_store.MAX_VIDEO_BYTES
            )

        cover_field = form.get("cover")
        if cover_field is not None and hasattr(cover_field, "read"):
            cext = os.path.splitext(getattr(cover_field, "filename", "") or "")[1].lower()
            if cext not in reel_store._SAFE_COVER_EXTS:
                cext = ".jpg"
            uploaded_cover_tmp = await _save_upload_to_temp(
                cover_field, suffix=cext, max_bytes=reel_store.MAX_COVER_BYTES
            )
    else:
        body = await request.json()
        cid = str(body.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower()
        title = str(body.get("title") or "").strip()
        description = str(body.get("description") or "").strip()
        hashtags = _parse_list_field(body.get("hashtags"))
        fmt = str(body.get("format") or "reel").strip().lower()
        platforms = _parse_list_field(body.get("platforms"))
        scheduled_at = str(body.get("scheduled_at") or "").strip() or None
        reel_id = str(body.get("reel_id") or "").strip()
        video_url = str(body.get("video_url") or "").strip() or None
        local_path = str(body.get("local_path") or "").strip() or None
        cover_url = str(body.get("cover_url") or "").strip() or None
        cover_local_path = str(body.get("cover_local_path") or "").strip() or None
        force = bool(body.get("force", False))

    denied = _ensure_channel_access(request, cid)
    if denied:
        _cleanup(uploaded_vid_tmp)
        _cleanup(uploaded_cover_tmp)
        return denied

    try:
        channels.get_channel(cid)
        rid = reel_store.sanitize_reel_id(reel_id) if reel_id else reel_store.generate_reel_id(prefix=cid)

        vid_path, _ = reel_store.resolve_video_source(
            uploaded_temp_path=uploaded_vid_tmp,
            video_url=video_url,
            local_path=local_path,
        )
        # Ensure we track the resolved temp file for cleanup
        uploaded_vid_tmp = vid_path

        cover_name = None
        if uploaded_cover_tmp:
            cover_name = reel_store.save_cover_file(rid, uploaded_cover_tmp)
        elif cover_url:
            ctmp = reel_store.download_url_to_temp(
                cover_url,
                allowed_exts=reel_store._SAFE_COVER_EXTS,
                max_bytes=reel_store.MAX_COVER_BYTES,
            )
            try:
                cover_name = reel_store.save_cover_file(rid, ctmp)
            finally:
                _cleanup(ctmp)
        elif cover_local_path:
            cvalid = reel_store.validate_local_path(
                cover_local_path,
                allowed_exts=reel_store._SAFE_COVER_EXTS,
                max_bytes=reel_store.MAX_COVER_BYTES,
            )
            cover_name = reel_store.save_cover_file(rid, cvalid)

        reel_store.save_reel({
            "reel_id": rid,
            "channel_id": cid,
            "format": fmt,
            "title": title or rid,
            "description": description,
            "hashtags": hashtags,
            "cover_file": cover_name,
            "status": "pending",
        })

        result = await asyncio.to_thread(
            platform_ops.publish_reel_video,
            rid,
            vid_path,
            platforms,
            scheduled_at=scheduled_at,
            force=force,
        )
        return JSONResponse(result, status_code=200 if result["ok"] else 207)
    except (ValueError, FileNotFoundError, PermissionError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        _cleanup(uploaded_vid_tmp)
        _cleanup(uploaded_cover_tmp)


@router.get("/reels/api/{reel_id}")
async def reel_get(reel_id: str, request: Request):
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied
    return {"reel": meta}


@router.post("/reels/api/{reel_id}/cover")
async def reel_upload_cover(reel_id: str, request: Request):
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied

    form = await request.form()
    cover_field = form.get("cover")
    if not cover_field or not hasattr(cover_field, "read"):
        return JSONResponse({"error": "Missing 'cover' file."}, status_code=400)
    ext = os.path.splitext(getattr(cover_field, "filename", "") or "")[1].lower()
    if ext not in reel_store._SAFE_COVER_EXTS:
        ext = ".jpg"
    tmp = await _save_upload_to_temp(cover_field, suffix=ext, max_bytes=reel_store.MAX_COVER_BYTES)
    try:
        cname = reel_store.save_cover_file(reel_id, tmp, original_filename=getattr(cover_field, "filename", "") or "")
        meta["cover_file"] = cname
        saved = reel_store.save_reel(meta)
        return {"ok": True, "reel": saved}
    finally:
        _cleanup(tmp)


@router.post("/reels/api/{reel_id}/reschedule")
async def reel_reschedule(reel_id: str, request: Request):
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied

    body = await request.json()
    sched_at = str(body.get("scheduled_at") or "").strip()
    if not sched_at:
        return JSONResponse({"error": "scheduled_at is required."}, status_code=400)
    try:
        res = await asyncio.to_thread(
            platform_ops.reschedule_reel,
            reel_id,
            sched_at,
            platforms=body.get("platforms"),
        )
        return JSONResponse(res, status_code=200 if res["ok"] else 207)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


@router.delete("/reels/api/{reel_id}/youtube")
async def reel_delete_youtube_only(reel_id: str, request: Request, confirm: bool = False):
    """Delete a reel's YouTube video via videos.delete (requires confirm=true and publish:youtube:delete scope)."""
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)

    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied

    try:
        res = await asyncio.to_thread(
            platform_ops.delete_youtube_video_only,
            reel_id,
            confirm=confirm,
        )
        return JSONResponse(res, status_code=200)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except platform_ops.NotUploadedToYouTubeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except platform_ops.MissingYouTubeScopeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


@router.post("/reels/api/{reel_id}/delete")
@router.delete("/reels/api/{reel_id}")
async def reel_delete(reel_id: str, request: Request):
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied

    platforms = None
    force_purge = False
    raw_body = await request.body()
    if raw_body:
        try:
            body = json.loads(raw_body)
            platforms = body.get("platforms")
            force_purge = bool(body.get("force_purge", False))
        except Exception:
            pass
    if platforms is None and request.query_params.get("platforms"):
        platforms = _parse_list_field(request.query_params.get("platforms"))
    if not force_purge and request.query_params.get("force_purge") in ("1", "true", "yes"):
        force_purge = True

    res = await asyncio.to_thread(
        platform_ops.delete_reel_platforms,
        reel_id,
        platforms=platforms,
        force_purge=force_purge,
    )
    return JSONResponse(res, status_code=200 if res["ok"] else 207)


# ------------------------------------------------------------------ Social / Comments


@router.get("/reels/api/{reel_id}/social-items")
async def social_items_list(reel_id: str, request: Request):
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied
    return {"items": social_posts.list_items(reel_id)}


@router.post("/reels/api/{reel_id}/social-items")
async def social_items_create(reel_id: str, request: Request):
    try:
        meta = reel_store.read_reel(reel_id)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    denied = _ensure_channel_access(request, meta["channel_id"])
    if denied:
        return denied
    body = await request.json()
    try:
        item = social_posts.create_item(reel_id, body)
        return JSONResponse({"item": item}, status_code=201)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


# ------------------------------------------------------------------ Cover Files & IG Staging


@router.get("/reels/files/{reel_id}/{filename}")
async def serve_reel_cover(reel_id: str, filename: str):
    if filename.startswith(".") or ".." in filename or "/" in filename or "\\" in filename:
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in reel_store._SAFE_COVER_EXTS:
        return JSONResponse({"error": "Only cover image files are retained and served."}, status_code=404)
    try:
        fpath = os.path.join(reel_store.reel_dir(reel_id), filename)
    except ValueError:
        return JSONResponse({"error": "Invalid reel_id"}, status_code=400)
    if not os.path.isfile(fpath):
        return JSONResponse({"error": "File not found"}, status_code=404)
    media_type = mimetypes.guess_type(fpath)[0] or "image/jpeg"
    if ext == ".webp":
        media_type = "image/webp"
    return FileResponse(
        fpath,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/reels/public-tmp/{fname}")
async def serve_public_tmp(fname: str):
    if ".." in fname or "/" in fname or "\\" in fname or fname.startswith("."):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    fpath = os.path.join(reel_store.PUBLIC_TMP_DIR, fname)
    if not os.path.isfile(fpath):
        return JSONResponse({"error": "Not found"}, status_code=404)
    return FileResponse(fpath)


# ------------------------------------------------------------------ MCP Endpoint


@router.post("/reels/mcp")
async def mcp_endpoint(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )
    res = await asyncio.to_thread(
        reels_mcp.handle_jsonrpc,
        payload,
        key_info=_key_info(request),
    )
    return JSONResponse(res)
