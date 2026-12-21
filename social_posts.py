"""Durable per-reel social posts & comments store (YouTube-only, API-only).

Survives post-publish cleanup (stored in data/reels/<slug>/social_posts.json).
Enforces:
  - Explicit per-item lifecycle: draft -> approved -> sent | failed | unverified | unsupported (or cancelled)
  - Zero browser/CDP fallback anywhere
  - Cross-channel brand-leak rejection on create, update, and send
  - Deterministic idempotency keys (channel + reel + kind + platform + normalized text + cover hash + schedule)
  - Cross-reel duplicate receipt scanning across social_posts.json
  - Server-derived audit actor fields (created_by, approved_by, sent_by)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import channels
import youtube_upload

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REELS_DIR = os.path.join(BASE_DIR, "data", "reels")
SOCIAL_POSTS_FILENAME = "social_posts.json"

VALID_KINDS = ("teaser", "comment")
VALID_PLATFORMS = ("youtube", "facebook", "instagram", "tiktok")
VALID_STATUSES = ("draft", "approved", "sent", "failed", "unverified", "unsupported", "cancelled")
TERMINAL_STATUSES = ("sent", "cancelled", "unsupported")
MAX_TEXT_CHARS = 10000

_LOCK = threading.Lock()
_IN_FLIGHT_SENDS: set = set()


class SocialPostError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.status_code = int(status_code)
        self.extra = dict(extra or {})

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "error": self.message,
            "code": self.code,
            "error_code": self.code,
        }
        if self.extra:
            out.update(self.extra)
        return out


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_text(text: str, length: int = 24) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def _sha256_file(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return ""


def _store_path(reel_id: str, reels_dir: Optional[str] = None) -> str:
    root = reels_dir or DEFAULT_REELS_DIR
    return os.path.join(root, reel_id, SOCIAL_POSTS_FILENAME)


def _reel_dir(reel_id: str, reels_dir: Optional[str] = None) -> str:
    root = reels_dir or DEFAULT_REELS_DIR
    return os.path.join(root, reel_id)


def _read_metadata(reel_id: str, reels_dir: Optional[str] = None) -> Dict[str, Any]:
    rdir = _reel_dir(reel_id, reels_dir)
    if not os.path.isdir(rdir):
        raise SocialPostError("REEL_NOT_FOUND", f"Reel '{reel_id}' not found.", status_code=404)
    mpath = os.path.join(rdir, "metadata.json")
    if not os.path.isfile(mpath):
        return {"channel_id": channels.DEFAULT_CHANNEL_ID}
    try:
        with open(mpath, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"channel_id": channels.DEFAULT_CHANNEL_ID}
    except Exception:
        return {"channel_id": channels.DEFAULT_CHANNEL_ID}


def _reel_channel_id(meta: Dict[str, Any]) -> str:
    return str(meta.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID


def _read_store_unlocked(path: str, reel_id: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {"reel_id": reel_id, "items": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except Exception:
        pass
    return {"reel_id": reel_id, "items": []}


def _write_store_unlocked(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _normalize_text(text: Any) -> str:
    cleaned = str(text if text is not None else "").strip()
    if not cleaned:
        raise SocialPostError("INVALID_TEXT", "Field 'text' is required and must be non-empty.", status_code=400)
    if len(cleaned) > MAX_TEXT_CHARS:
        raise SocialPostError(
            "INVALID_TEXT",
            f"Field 'text' exceeds maximum length of {MAX_TEXT_CHARS} characters.",
            status_code=400,
        )
    return cleaned


def _norm_ws(text: str) -> str:
    return " ".join(str(text or "").strip().split())


def _normalize_scheduled_for(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if len(val) > 64:
        raise SocialPostError("INVALID_SCHEDULE", "Field 'scheduled_for' is too long.", status_code=400)
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise SocialPostError(
            "INVALID_SCHEDULE",
            f"Invalid ISO-8601 timestamp for 'scheduled_for': {val!r}",
            status_code=400,
        ) from exc


def _resolve_cover(reel_id: str, requested_cover: Optional[str], *, reels_dir: Optional[str] = None) -> Tuple[str, str]:
    rdir = _reel_dir(reel_id, reels_dir)
    if requested_cover is not None:
        raw = str(requested_cover).strip()
        if not raw:
            return "", ""
        safe = os.path.basename(raw)
        if safe != raw or ".." in raw or "/" in raw or "\\" in raw:
            raise SocialPostError("INVALID_COVER", "cover_file must be a filename inside the reel directory.", status_code=400)
        full = os.path.join(rdir, safe)
        if not os.path.isfile(full):
            raise SocialPostError("INVALID_COVER", f"Cover file '{safe}' not found in reel '{reel_id}'.", status_code=400)
        return safe, _sha256_file(full)
    for prefix in ("cover", "thumb", "post"):
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            name = f"{prefix}{ext}"
            full = os.path.join(rdir, name)
            if os.path.isfile(full):
                return name, _sha256_file(full)
    return "", ""


def _compute_hashes(
    channel_id: str,
    reel_id: str,
    kind: str,
    platform: str,
    text: str,
    cover_hash: str,
    scheduled_for: str,
) -> Tuple[str, str]:
    ntext = _norm_ws(text)
    content_hash = _sha256_text(f"{kind}|{platform}|{ntext}|{cover_hash}", length=16)
    idempotency_key = _sha256_text(
        f"{channel_id}:{reel_id}:{kind}:{platform}:{ntext}:{cover_hash}:{scheduled_for}",
        length=24,
    )
    return content_hash, idempotency_key


def find_brand_leaks(channel_id: str, text: str) -> List[str]:
    """Return human-readable cross-channel brand leak findings using channels.get_other_channels_brand_markers."""
    low = str(text or "").lower()
    if not low:
        return []
    try:
        markers = channels.get_other_channels_brand_markers(channel_id)
    except Exception:
        markers = []
    leaks: List[str] = []
    seen = set()
    for item in markers:
        marker = str(item.get("marker") or "").lower()
        owner = str(item.get("owner_channel_id") or "")
        if not marker:
            continue
        if marker.startswith("@") or "." in marker or "/" in marker:
            matched = marker in low
        else:
            matched = bool(re.search(rf"(?<!\w){re.escape(marker)}(?!\w)", low))
        if matched:
            key = (marker, owner)
            if key not in seen:
                seen.add(key)
                leaks.append(f"text references '{marker}' (belongs to channel '{owner}')")
    return leaks


def _assert_no_brand_leaks(channel_id: str, text: str) -> None:
    leaks = find_brand_leaks(channel_id, text)
    if leaks:
        raise SocialPostError(
            "CROSS_CHANNEL_BRAND_LEAK",
            "Cross-channel brand leak detected: " + "; ".join(leaks),
            status_code=400,
            extra={"leaks": leaks, "channel_id": channel_id},
        )


def _check_platform_gate(channel_id: str, platform: str) -> None:
    try:
        ch = channels.get_channel(channel_id)
        enabled_map = ch.get("enabled_platforms") or {}
    except Exception:
        enabled_map = dict(channels.DEFAULT_ENABLED_PLATFORMS)
    if not bool(enabled_map.get(platform, False)):
        raise SocialPostError(
            "PLATFORM_DISABLED",
            f"Platform '{platform}' is turned OFF in Settings for channel '{channel_id}'.",
            status_code=403,
            extra={"platform": platform, "channel_id": channel_id},
        )
    if platform != "youtube":
        raise SocialPostError(
            "PLATFORM_UNSUPPORTED",
            f"Only YouTube is supported in v1; '{platform}' is not enabled for social posts/comments.",
            status_code=501,
            extra={"platform": platform, "channel_id": channel_id},
        )


def _find_item_unlocked(store: Dict[str, Any], item_id: str) -> Optional[Dict[str, Any]]:
    for item in store.get("items") or []:
        if item.get("id") == item_id:
            return item
    return None


def _append_history(item: Dict[str, Any], event: str, actor: str, note: str = "") -> None:
    hist = item.setdefault("history", [])
    hist.append(
        {
            "event": event,
            "actor": str(actor or "unknown")[:80],
            "at": _now_iso(),
            **({"note": note} if note else {}),
        }
    )


def _cover_url(reel_id: str, cover_file: str) -> str:
    if not cover_file:
        return ""
    return f"/reels/files/{reel_id}/{cover_file}"


def _scan_cross_reel_duplicates(
    reel_id: str,
    receipt: Dict[str, Any],
    *,
    reels_dir: Optional[str] = None,
) -> Optional[str]:
    root = reels_dir or DEFAULT_REELS_DIR
    if not os.path.isdir(root):
        return None
    cand_id = str(receipt.get("id") or "").strip()
    cand_thread = str(receipt.get("thread_id") or "").strip()
    cand_url = str(receipt.get("url") or "").strip().rstrip("/")
    if not (cand_id or cand_thread or cand_url):
        return None
    for other in os.listdir(root):
        if other == reel_id:
            continue
        spath = os.path.join(root, other, SOCIAL_POSTS_FILENAME)
        if not os.path.isfile(spath):
            continue
        try:
            with open(spath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        for item in (data or {}).get("items") or []:
            rec = item.get("receipt") if isinstance(item.get("receipt"), dict) else {}
            if not rec:
                continue
            rid = str(rec.get("id") or "").strip()
            tid = str(rec.get("thread_id") or "").strip()
            url = str(rec.get("url") or "").strip().rstrip("/")
            if cand_id and rid and cand_id == rid:
                return other
            if cand_thread and tid and cand_thread == tid:
                return other
            if cand_url and url and cand_url == url:
                return other
    return None


def create_social_item(
    reel_id: str,
    payload: Dict[str, Any],
    *,
    actor: str,
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise SocialPostError("INVALID_PAYLOAD", "Payload must be a JSON object.", status_code=400)
    meta = _read_metadata(reel_id, reels_dir)
    channel_id = _reel_channel_id(meta)

    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in VALID_KINDS:
        raise SocialPostError(
            "INVALID_KIND",
            f"Invalid kind {kind!r}. Allowed: {', '.join(VALID_KINDS)}.",
            status_code=400,
        )
    platform = str(payload.get("platform") or "youtube").strip().lower()
    if platform not in VALID_PLATFORMS:
        raise SocialPostError(
            "INVALID_PLATFORM",
            f"Invalid platform {platform!r}. Allowed: {', '.join(VALID_PLATFORMS)}.",
            status_code=400,
        )
    text = _normalize_text(payload.get("text"))
    _assert_no_brand_leaks(channel_id, text)

    scheduled_for = _normalize_scheduled_for(payload.get("scheduled_for"))
    cover_file = ""
    cover_hash = ""
    if kind == "teaser" or payload.get("cover_file"):
        cover_file, cover_hash = _resolve_cover(reel_id, payload.get("cover_file"), reels_dir=reels_dir)

    content_hash, idempotency_key = _compute_hashes(
        channel_id, reel_id, kind, platform, text, cover_hash, scheduled_for
    )
    warnings: List[str] = []
    if kind == "teaser" and platform == "youtube" and str(meta.get("youtube_url") or "").strip():
        warnings.append("ALREADY_PUBLISHED")

    now = _now_iso()
    server_actor = str(actor or "mohamed").strip()[:80] or "mohamed"
    item: Dict[str, Any] = {
        "id": f"sp_{uuid.uuid4().hex[:12]}",
        "reel_id": reel_id,
        "channel_id": channel_id,
        "kind": kind,
        "platform": platform,
        "text": text,
        "content_hash": content_hash,
        "cover_file": cover_file,
        "cover_hash": cover_hash,
        "cover_url": _cover_url(reel_id, cover_file),
        "scheduled_for": scheduled_for,
        "status": "draft",
        "idempotency_key": idempotency_key,
        "warnings": warnings,
        "created_by": server_actor,
        "approved_by": "",
        "approved_at": "",
        "sent_by": "",
        "receipt": None,
        "error_code": "",
        "error": "",
        "created_at": now,
        "updated_at": now,
        "history": [{"event": "created", "actor": server_actor, "at": now}],
    }

    path = _store_path(reel_id, reels_dir)
    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
        for existing in store.get("items") or []:
            if (
                existing.get("status") != "cancelled"
                and str(existing.get("kind") or "") == kind
                and str(existing.get("platform") or "") == platform
                and str(existing.get("idempotency_key") or "") == idempotency_key
            ):
                dup = dict(existing)
                dup["deduplicated"] = True
                return dup
        store["reel_id"] = reel_id
        store["items"].append(item)
        _write_store_unlocked(path, store)
    return dict(item)


def list_social_items(
    reel_id: str,
    *,
    kind: Optional[str] = None,
    platform: Optional[str] = None,
    status: Optional[str] = None,
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    _read_metadata(reel_id, reels_dir)
    path = _store_path(reel_id, reels_dir)
    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
    items = list(reversed(store.get("items") or []))
    kf = str(kind or "").strip().lower()
    pf = str(platform or "").strip().lower()
    sf = str(status or "").strip().lower()
    if kf:
        items = [i for i in items if str(i.get("kind") or "").lower() == kf]
    if pf:
        items = [i for i in items if str(i.get("platform") or "").lower() == pf]
    if sf:
        items = [i for i in items if str(i.get("status") or "").lower() == sf]
    return {
        "reel_id": reel_id,
        "count": len(items),
        "total_count": len(store.get("items") or []),
        "items": items,
    }


def get_social_item(reel_id: str, item_id: str, *, reels_dir: Optional[str] = None) -> Dict[str, Any]:
    _read_metadata(reel_id, reels_dir)
    path = _store_path(reel_id, reels_dir)
    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
        item = _find_item_unlocked(store, item_id)
    if item is None:
        raise SocialPostError("ITEM_NOT_FOUND", f"Social item '{item_id}' not found for reel '{reel_id}'.", status_code=404)
    return dict(item)


def update_social_item(
    reel_id: str,
    item_id: str,
    payload: Dict[str, Any],
    *,
    actor: str,
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise SocialPostError("INVALID_PAYLOAD", "Payload must be a JSON object.", status_code=400)
    meta = _read_metadata(reel_id, reels_dir)
    channel_id = _reel_channel_id(meta)
    server_actor = str(actor or "mohamed").strip()[:80] or "mohamed"

    path = _store_path(reel_id, reels_dir)
    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
        item = _find_item_unlocked(store, item_id)
        if item is None:
            raise SocialPostError("ITEM_NOT_FOUND", f"Social item '{item_id}' not found for reel '{reel_id}'.", status_code=404)
        cur_status = str(item.get("status") or "")
        if cur_status in TERMINAL_STATUSES or cur_status == "unverified":
            raise SocialPostError(
                "ITEM_TERMINAL",
                f"Social item '{item_id}' is in state '{cur_status}' and cannot be edited.",
                status_code=409,
            )

        new_text = _normalize_text(payload["text"]) if "text" in payload and payload["text"] is not None else str(item.get("text") or "")
        _assert_no_brand_leaks(channel_id, new_text)

        new_cover_file = str(item.get("cover_file") or "")
        new_cover_hash = str(item.get("cover_hash") or "")
        if "cover_file" in payload:
            new_cover_file, new_cover_hash = _resolve_cover(reel_id, payload.get("cover_file"), reels_dir=reels_dir)

        new_sched = (
            _normalize_scheduled_for(payload.get("scheduled_for"))
            if "scheduled_for" in payload
            else str(item.get("scheduled_for") or "")
        )

        old_content_hash = str(item.get("content_hash") or "")
        new_content_hash, new_idem = _compute_hashes(
            channel_id,
            reel_id,
            str(item.get("kind") or ""),
            str(item.get("platform") or ""),
            new_text,
            new_cover_hash,
            new_sched,
        )

        item["text"] = new_text
        item["cover_file"] = new_cover_file
        item["cover_hash"] = new_cover_hash
        item["cover_url"] = _cover_url(reel_id, new_cover_file)
        item["scheduled_for"] = new_sched
        item["content_hash"] = new_content_hash
        item["idempotency_key"] = new_idem
        item["updated_at"] = _now_iso()

        reset_approval = new_content_hash != old_content_hash
        if reset_approval:
            item["status"] = "draft"
            item["approved_by"] = ""
            item["approved_at"] = ""
            item["error_code"] = ""
            item["error"] = ""
            _append_history(item, "updated_approval_reset", server_actor)
        else:
            _append_history(item, "updated", server_actor)

        _write_store_unlocked(path, store)
        return dict(item)


def approve_social_item(
    reel_id: str,
    item_id: str,
    *,
    actor: str,
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    meta = _read_metadata(reel_id, reels_dir)
    channel_id = _reel_channel_id(meta)
    server_actor = str(actor or "mohamed").strip()[:80] or "mohamed"

    path = _store_path(reel_id, reels_dir)
    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
        item = _find_item_unlocked(store, item_id)
        if item is None:
            raise SocialPostError("ITEM_NOT_FOUND", f"Social item '{item_id}' not found for reel '{reel_id}'.", status_code=404)
        cur_status = str(item.get("status") or "")
        if cur_status in TERMINAL_STATUSES or cur_status == "unverified":
            raise SocialPostError(
                "ITEM_TERMINAL",
                f"Social item '{item_id}' is in state '{cur_status}' and cannot be approved.",
                status_code=409,
            )
        _assert_no_brand_leaks(channel_id, str(item.get("text") or ""))
        now = _now_iso()
        item["status"] = "approved"
        item["approved_by"] = server_actor
        item["approved_at"] = now
        item["updated_at"] = now
        item["error_code"] = ""
        item["error"] = ""
        _append_history(item, "approved", server_actor)
        _write_store_unlocked(path, store)
        return dict(item)


def cancel_social_item(
    reel_id: str,
    item_id: str,
    *,
    actor: str,
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    _read_metadata(reel_id, reels_dir)
    server_actor = str(actor or "mohamed").strip()[:80] or "mohamed"

    path = _store_path(reel_id, reels_dir)
    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
        item = _find_item_unlocked(store, item_id)
        if item is None:
            raise SocialPostError("ITEM_NOT_FOUND", f"Social item '{item_id}' not found for reel '{reel_id}'.", status_code=404)
        cur_status = str(item.get("status") or "")
        if cur_status in TERMINAL_STATUSES or cur_status == "unverified":
            raise SocialPostError(
                "ITEM_TERMINAL",
                f"Social item '{item_id}' is in state '{cur_status}' and cannot be cancelled.",
                status_code=409,
            )
        item["status"] = "cancelled"
        item["updated_at"] = _now_iso()
        _append_history(item, "cancelled", server_actor)
        _write_store_unlocked(path, store)
        return dict(item)


def send_social_item(
    reel_id: str,
    item_id: str,
    *,
    actor: str,
    dry_run: bool = False,
    reels_dir: Optional[str] = None,
    yt_poster: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    meta = _read_metadata(reel_id, reels_dir)
    channel_id = _reel_channel_id(meta)
    server_actor = str(actor or "mohamed").strip()[:80] or "mohamed"
    path = _store_path(reel_id, reels_dir)

    with _LOCK:
        store = _read_store_unlocked(path, reel_id)
        item = _find_item_unlocked(store, item_id)
        if item is None:
            raise SocialPostError("ITEM_NOT_FOUND", f"Social item '{item_id}' not found for reel '{reel_id}'.", status_code=404)

        cur_status = str(item.get("status") or "")
        idem_key = str(item.get("idempotency_key") or "")

        # 1. Idempotency check BEFORE checking metadata.json youtube_url.
        if cur_status == "sent" and isinstance(item.get("receipt"), dict) and item["receipt"].get("verified"):
            return {"deduplicated": True, "item": dict(item)}
        if idem_key:
            for other in store.get("items") or []:
                if (
                    other.get("status") == "sent"
                    and other.get("idempotency_key") == idem_key
                    and isinstance(other.get("receipt"), dict)
                    and other["receipt"].get("verified")
                ):
                    return {"deduplicated": True, "item": dict(other)}

        # 2. State gate.
        if cur_status == "unverified":
            raise SocialPostError(
                "ITEM_UNVERIFIED",
                f"Social item '{item_id}' is in 'unverified' state. Create a new draft before retrying to avoid duplicates.",
                status_code=409,
                extra={"item": dict(item)},
            )
        if cur_status == "unsupported":
            raise SocialPostError(
                "POST_UNSUPPORTED",
                "YouTube Community/teaser posts are not exposed by the YouTube Data API v3 (no browser fallback).",
                status_code=501,
                extra={
                    "item": dict(item),
                    "manual_copy": {
                        "text": item.get("text", ""),
                        "cover_file": item.get("cover_file", ""),
                        "cover_url": item.get("cover_url", ""),
                    },
                },
            )
        if cur_status == "cancelled":
            raise SocialPostError(
                "ITEM_TERMINAL",
                f"Social item '{item_id}' is cancelled and cannot be sent.",
                status_code=409,
            )
        if cur_status not in ("approved", "failed"):
            raise SocialPostError(
                "ITEM_NOT_APPROVED",
                f"Social item '{item_id}' must be approved before sending (current status: '{cur_status}').",
                status_code=409,
            )
        if not item.get("approved_by"):
            raise SocialPostError(
                "ITEM_NOT_APPROVED",
                f"Social item '{item_id}' is missing an approval record.",
                status_code=409,
            )

        snapshot = dict(item)

    # 3. Re-check brand leaks and platform gates.
    _assert_no_brand_leaks(channel_id, str(snapshot.get("text") or ""))
    platform = str(snapshot.get("platform") or "youtube").lower()
    kind = str(snapshot.get("kind") or "").lower()
    _check_platform_gate(channel_id, platform)

    # 4. YouTube teaser: API unsupported (zero browser fallback).
    if kind == "teaser":
        if str(meta.get("youtube_url") or "").strip():
            raise SocialPostError(
                "ALREADY_PUBLISHED",
                f"Reel '{reel_id}' already has a published YouTube URL ({meta.get('youtube_url')}). Teaser send blocked.",
                status_code=409,
                extra={"youtube_url": meta.get("youtube_url")},
            )
        manual_copy = {
            "text": snapshot.get("text", ""),
            "cover_file": snapshot.get("cover_file", ""),
            "cover_url": snapshot.get("cover_url", ""),
        }
        if dry_run:
            return {
                "dry_run": True,
                "would_send": False,
                "reason_code": "POST_UNSUPPORTED",
                "manual_copy": manual_copy,
                "item": snapshot,
            }
        with _LOCK:
            store = _read_store_unlocked(path, reel_id)
            target = _find_item_unlocked(store, item_id)
            if target is not None:
                target["status"] = "unsupported"
                target["error_code"] = "POST_UNSUPPORTED"
                target["error"] = "YouTube Community/teaser posts are not exposed by YouTube Data API v3 (no browser fallback)."
                target["updated_at"] = _now_iso()
                _append_history(target, "unsupported", server_actor, "POST_UNSUPPORTED")
                _write_store_unlocked(path, store)
                snapshot = dict(target)
        raise SocialPostError(
            "POST_UNSUPPORTED",
            "YouTube Community/teaser posts are not exposed by YouTube Data API v3 (no browser fallback).",
            status_code=501,
            extra={"item": snapshot, "manual_copy": manual_copy},
        )

    # 5. YouTube comment.
    yt_url = str(meta.get("youtube_url") or "").strip()
    video_id = youtube_upload.extract_youtube_video_id(yt_url)
    if dry_run:
        has_scope = youtube_upload.has_comments_scope(channel_id)
        if not video_id:
            return {
                "dry_run": True,
                "would_send": False,
                "reason_code": "NOT_PUBLISHED",
                "video_id": None,
                "youtube_url": "",
                "has_comments_scope": has_scope,
                "brand_leaks": [],
                "item": snapshot,
            }
        return {
            "dry_run": True,
            "would_send": True,
            "video_id": video_id,
            "youtube_url": yt_url,
            "has_comments_scope": has_scope,
            "brand_leaks": [],
            "item": snapshot,
        }

    if not video_id:
        raise SocialPostError(
            "NOT_PUBLISHED",
            f"Reel '{reel_id}' has no published YouTube video URL in metadata.json.",
            status_code=409,
        )

    flight_key = (reel_id, str(snapshot.get("idempotency_key") or item_id))
    with _LOCK:
        if flight_key in _IN_FLIGHT_SENDS:
            raise SocialPostError(
                "SEND_IN_PROGRESS",
                f"A send is already in progress for reel '{reel_id}' (item '{item_id}').",
                status_code=409,
            )
        _IN_FLIGHT_SENDS.add(flight_key)

    try:
        poster = yt_poster or youtube_upload.post_youtube_comment
        try:
            raw_receipt = poster(video_id, str(snapshot.get("text") or ""), channel_id=channel_id)
        except channels.ChannelError as exc:
            with _LOCK:
                store = _read_store_unlocked(path, reel_id)
                target = _find_item_unlocked(store, item_id)
                if target is not None:
                    target["error_code"] = exc.code
                    target["error"] = exc.message
                    target["updated_at"] = _now_iso()
                    if exc.code == "PUBLISH_UNVERIFIED":
                        if target.get("status") not in TERMINAL_STATUSES:
                            target["status"] = "unverified"
                        if isinstance(exc.extra.get("receipt"), dict):
                            rec = dict(exc.extra["receipt"])
                            rec["verified"] = False
                            target["receipt"] = rec
                        _append_history(target, "unverified", server_actor, exc.code)
                    else:
                        if target.get("status") not in TERMINAL_STATUSES:
                            target["status"] = "failed"
                        _append_history(target, "failed", server_actor, exc.code)
                    _write_store_unlocked(path, store)
                    snapshot = dict(target)
            raise SocialPostError(exc.code, exc.message, status_code=exc.status_code, extra={"item": snapshot}) from exc
        except Exception as exc:
            msg = str(exc)
            with _LOCK:
                store = _read_store_unlocked(path, reel_id)
                target = _find_item_unlocked(store, item_id)
                if target is not None:
                    if target.get("status") not in TERMINAL_STATUSES:
                        target["status"] = "failed"
                    target["error_code"] = "SEND_FAILED"
                    target["error"] = msg
                    target["updated_at"] = _now_iso()
                    _append_history(target, "failed", server_actor, msg[:200])
                    _write_store_unlocked(path, store)
                    snapshot = dict(target)
            raise SocialPostError("SEND_FAILED", msg, status_code=502, extra={"item": snapshot}) from exc

        receipt = dict(raw_receipt or {})
        receipt.setdefault("verified", False)
        receipt.setdefault("pinned", False)
        receipt.setdefault("pin_status", "PIN_MANUAL_REQUIRED")
        receipt["sent_at"] = _now_iso()

        # 6. Cross-reel duplicate receipt check.
        dup_reel = _scan_cross_reel_duplicates(reel_id, receipt, reels_dir=reels_dir)
        if dup_reel or not receipt.get("verified"):
            receipt["verified"] = False
            err_msg = (
                f"PUBLISH_UNVERIFIED: YouTube returned comment/thread already recorded on reel '{dup_reel}'."
                if dup_reel
                else "PUBLISH_UNVERIFIED: YouTube comment receipt was not verified by read-back."
            )
            with _LOCK:
                store = _read_store_unlocked(path, reel_id)
                target = _find_item_unlocked(store, item_id)
                if target is not None:
                    if target.get("status") not in TERMINAL_STATUSES:
                        target["status"] = "unverified"
                    target["receipt"] = receipt
                    target["error_code"] = "PUBLISH_UNVERIFIED"
                    target["error"] = err_msg
                    target["updated_at"] = _now_iso()
                    _append_history(target, "unverified", server_actor, err_msg)
                    _write_store_unlocked(path, store)
                    snapshot = dict(target)
            extra: Dict[str, Any] = {"item": snapshot}
            if dup_reel:
                extra["duplicate_of"] = dup_reel
            raise SocialPostError("PUBLISH_UNVERIFIED", err_msg, status_code=502, extra=extra)

        with _LOCK:
            store = _read_store_unlocked(path, reel_id)
            target = _find_item_unlocked(store, item_id)
            if target is None:
                raise SocialPostError("ITEM_NOT_FOUND", f"Social item '{item_id}' disappeared during send.", status_code=500)
            target["sent_by"] = server_actor
            target["receipt"] = receipt
            target["updated_at"] = _now_iso()
            # Preserve mid-flight cancel or content change while keeping the real receipt on record.
            if (
                target.get("status") == "cancelled"
                or target.get("content_hash") != snapshot.get("content_hash")
            ):
                _append_history(
                    target,
                    "sent_after_state_change",
                    server_actor,
                    f"status={target.get('status')}, comment_id={receipt.get('id') or ''}",
                )
            else:
                target["status"] = "sent"
                target["error_code"] = ""
                target["error"] = ""
                _append_history(target, "sent", server_actor, str(receipt.get("id") or ""))
            _write_store_unlocked(path, store)
            return {"deduplicated": False, "item": dict(target)}
    finally:
        with _LOCK:
            _IN_FLIGHT_SENDS.discard(flight_key)
