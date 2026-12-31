"""Clean Publisher-Only MCP tools registry & dispatcher for /reels/mcp."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

import api_keys
import channels
import platform_ops
import publish_all
import reel_store
import social_posts
import youtube_upload

MCP_TOOLS_SPEC: List[Dict[str, Any]] = [
    {
        "name": "list_channels",
        "description": "List channels accessible to the current API key.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_channel",
        "description": "Get details and platform readiness for a channel.",
        "inputSchema": {
            "type": "object",
            "properties": {"channel_id": {"type": "string"}},
            "required": ["channel_id"],
        },
    },
    {
        "name": "list_reels",
        "description": "List published/scheduled reels (covers and platform links only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string"},
                "status": {"type": "string", "enum": ["published", "scheduled", "partial", "failed", "pending"]},
            },
        },
    },
    {
        "name": "get_reel",
        "description": "Get metadata, cover URL, and platform links for a single reel.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "upload_reel",
        "description": "Upload a reel video directly to platforms (via video_url or local_path). Deletes the temporary video immediately after upload (except scheduled Instagram, deleted right after publishing). Retains cover + links only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
                "format": {"type": "string", "enum": ["reel", "long"]},
                "platforms": {"type": "array", "items": {"type": "string"}},
                "scheduled_at": {"type": "string", "description": "Optional ISO-8601 timestamp with timezone."},
                "video_url": {"type": "string"},
                "local_path": {"type": "string"},
                "cover_url": {"type": "string"},
                "cover_local_path": {"type": "string"},
                "reel_id": {"type": "string"},
            },
            "required": ["title", "platforms"],
        },
    },
    {
        "name": "reschedule_reel",
        "description": "Reschedule an already-scheduled reel to a new future ISO-8601 timestamp.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scheduled_at": {"type": "string"},
                "platforms": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["reel_id", "scheduled_at"],
        },
    },
    {
        "name": "delete_youtube_video",
        "description": "Delete a reel's YouTube video via videos.delete. Requires confirm=true and the separate publish:youtube:delete scope. Marks publish_results.youtube.status='deleted' and sets scheduled_at=null without removing other fields or the cover.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "confirm": {"type": "boolean", "description": "Must be true to confirm deletion."},
            },
            "required": ["reel_id", "confirm"],
        },
    },
    {
        "name": "delete_reel",
        "description": "Delete a reel from specified platforms (partial delete). If no platform URLs remain or force_purge=true, removes the cover and record from the server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "platforms": {"type": "array", "items": {"type": "string"}},
                "force_purge": {"type": "boolean"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "sync_channel_youtube_stats",
        "description": "Sync YouTube views/likes/comments stats for reels belonging to a channel.",
        "inputSchema": {
            "type": "object",
            "properties": {"channel_id": {"type": "string"}},
            "required": ["channel_id"],
        },
    },
    {
        "name": "list_social_items",
        "description": "List comments/social drafts attached to a reel.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
]


def _check_channel(key_info: Optional[Dict[str, Any]], channel_id: str) -> None:
    if key_info and not api_keys.has_channel_access(key_info, channel_id):
        raise PermissionError(f"CHANNEL_FORBIDDEN: key does not have access to channel '{channel_id}'.")


def _cleanup_tmp(path: Optional[str], should_del: bool) -> None:
    if path and should_del and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def call_tool(
    name: str,
    args: Optional[Dict[str, Any]],
    *,
    key_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    a = dict(args or {})
    allowed_chs = api_keys.allowed_channels_for_key(key_info)

    # Scope enforcement for scoped rsk_* keys
    if key_info and not key_info.get("is_master"):
        req_scope = api_keys.required_scope_for_mcp_tool(name, a)
        if req_scope and not api_keys.has_scope(key_info, req_scope):
            raise PermissionError(f"SCOPE_FORBIDDEN: missing scope '{req_scope}' for tool '{name}'.")

    if name == "list_channels":
        chs = channels.list_channels()
        if allowed_chs is not None:
            allow_set = set(allowed_chs)
            chs = [c for c in chs if str(c.get("channel_id") or c.get("id") or "").lower() in allow_set]
        return {"channels": chs}

    if name == "get_channel":
        cid = str(a.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower()
        _check_channel(key_info, cid)
        ch = channels.get_channel(cid)
        return {"channel": ch, "publish_keys": publish_all.verify_publish_keys(cid)}

    if name == "list_reels":
        cid = str(a.get("channel_id") or "").strip().lower() or None
        if cid:
            _check_channel(key_info, cid)
        items = reel_store.list_reels(
            channel_id=cid,
            allowed_channels=allowed_chs,
            status=a.get("status"),
        )
        return {"count": len(items), "reels": items}

    if name == "get_reel":
        rid = str(a.get("reel_id") or "").strip()
        meta = reel_store.read_reel(rid)
        _check_channel(key_info, meta["channel_id"])
        return {"reel": meta}

    if name == "upload_reel":
        cid = str(a.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower()
        _check_channel(key_info, cid)
        channels.get_channel(cid)

        rid = str(a.get("reel_id") or "").strip() or reel_store.generate_reel_id(prefix=cid)
        rid = reel_store.sanitize_reel_id(rid)

        vid_tmp, del_vid = reel_store.resolve_video_source(
            video_url=a.get("video_url"),
            local_path=a.get("local_path"),
        )
        cover_tmp = None
        try:
            if a.get("cover_url"):
                cover_tmp = reel_store.download_url_to_temp(
                    str(a["cover_url"]),
                    allowed_exts=reel_store._SAFE_COVER_EXTS,
                    max_bytes=reel_store.MAX_COVER_BYTES,
                )
            elif a.get("cover_local_path"):
                validated_cover = reel_store.validate_local_path(
                    str(a["cover_local_path"]),
                    allowed_exts=reel_store._SAFE_COVER_EXTS,
                    max_bytes=reel_store.MAX_COVER_BYTES,
                )
                cover_tmp = reel_store.copy_to_temp(
                    validated_cover,
                    suffix=os.path.splitext(validated_cover)[1].lower() or ".jpg",
                )

            cover_name = reel_store.save_cover_file(rid, cover_tmp) if cover_tmp else None
            reel_store.save_reel({
                "reel_id": rid,
                "channel_id": cid,
                "format": a.get("format") or "reel",
                "title": a.get("title") or rid,
                "description": a.get("description") or "",
                "hashtags": a.get("hashtags") or [],
                "cover_file": cover_name,
                "status": "pending",
            })

            res = platform_ops.publish_reel_video(
                rid,
                vid_tmp,
                platforms=list(a.get("platforms") or []),
                scheduled_at=a.get("scheduled_at"),
            )
            return res
        finally:
            _cleanup_tmp(vid_tmp, del_vid)
            _cleanup_tmp(cover_tmp, True)

    if name == "reschedule_reel":
        rid = str(a.get("reel_id") or "").strip()
        meta = reel_store.read_reel(rid)
        _check_channel(key_info, meta["channel_id"])
        return platform_ops.reschedule_reel(
            rid,
            scheduled_at=str(a["scheduled_at"]),
            platforms=a.get("platforms"),
        )

    if name == "delete_youtube_video":
        rid = str(a.get("reel_id") or "").strip()
        meta = reel_store.read_reel(rid)
        _check_channel(key_info, meta["channel_id"])
        return platform_ops.delete_youtube_video_only(
            rid,
            confirm=bool(a.get("confirm", False)),
        )

    if name == "delete_reel":
        rid = str(a.get("reel_id") or "").strip()
        meta = reel_store.read_reel(rid)
        _check_channel(key_info, meta["channel_id"])
        return platform_ops.delete_reel_platforms(
            rid,
            platforms=a.get("platforms"),
            force_purge=bool(a.get("force_purge", False)),
        )

    if name == "sync_channel_youtube_stats":
        cid = str(a.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower()
        _check_channel(key_info, cid)
        return youtube_upload.sync_channel_youtube_stats(cid)

    if name == "list_social_items":
        rid = str(a.get("reel_id") or "").strip()
        meta = reel_store.read_reel(rid)
        _check_channel(key_info, meta["channel_id"])
        return {"items": social_posts.list_items(rid)}

    raise ValueError(f"Unknown MCP tool: {name}")


def handle_jsonrpc(payload: Dict[str, Any], *, key_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "reels-studio-publisher", "version": "2.0.0"},
            },
        }
    if method in ("notifications/initialized", "ping"):
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SPEC}}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        try:
            res = call_tool(tname, targs, key_info=key_info)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }
