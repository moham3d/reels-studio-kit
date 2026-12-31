"""Unified API key store with granular scopes and channel allow-lists.

Keys use the ``rsk_`` prefix and are persisted ONLY as SHA-256 hashes inside
``data/api_keys.json`` (mode 0600). Supports in-place permission updates
(adding/removing channels and scopes) without rotating the secret token.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_KEYS_PATH = os.path.join(BASE_DIR, "data", "api_keys.json")
KEY_PREFIX = "rsk_"

_LOCK = threading.Lock()
_LAST_USED_WRITE_INTERVAL_SEC = 60.0
_UNSET: Any = object()

# ------------------------------------------------------------------ Scope Tree

SCOPE_GROUPS: List[Dict[str, Any]] = [
    {
        "id": "channels",
        "title": "القنوات (Channels)",
        "scopes": [
            {"id": "channels:read", "label": "قراءة القنوات", "desc": "عرض قائمة القنوات وتفاصيلها والهوية"},
            {"id": "channels:identity:write", "label": "تعديل الهوية", "desc": "تعديل هوية القناة (identity)"},
            {"id": "channels:settings:write", "label": "تعديل الإعدادات", "desc": "إنشاء/حذف/تعديل إعدادات القنوات"},
        ],
    },
    {
        "id": "reels",
        "title": "الريلز (Reels)",
        "scopes": [
            {"id": "reels:read", "label": "قراءة الريلز", "desc": "عرض الريلز والغلاف والروابط والحالة"},
            {"id": "reels:create", "label": "إنشاء سجل ريل", "desc": "إنشاء/رفع ريل جديد للرفع"},
            {"id": "reels:edit", "label": "تعديل بيانات ريل", "desc": "تعديل العنوان/الوصف/الهاشتاجات/الغلاف"},
            {"id": "reels:delete", "label": "حذف ريل", "desc": "حذف الريل من السيرفر/المنصات"},
            {"id": "reels:assets:upload", "label": "رفع الفيديو والغلاف", "desc": "إرسال فيديو وغلاف للنشر المؤقت"},
        ],
    },
    {
        "id": "publish",
        "title": "النشر والجدولة (Publish)",
        "scopes": [
            {"id": "publish:youtube", "label": "نشر YouTube", "desc": "رفع ونشر على YouTube (API فقط)"},
            {"id": "publish:youtube:delete", "label": "حذف فيديو YouTube", "desc": "حذف فيديو من YouTube عبر videos.delete (صلاحية منفصلة عن الرفع)"},
            {"id": "publish:facebook", "label": "نشر Facebook", "desc": "نشر على Facebook Page (API + CDP fallback)"},
            {"id": "publish:instagram", "label": "نشر Instagram", "desc": "نشر على Instagram Reels (API + CDP fallback)"},
            {"id": "publish:tiktok", "label": "نشر TikTok", "desc": "نشر على TikTok (CDP)"},
            {"id": "publish:schedule", "label": "الجدولة وإعادة الجدولة", "desc": "جدولة وتعديل مواعيد النشر"},
            {"id": "publish:delete", "label": "الحذف من المنصات", "desc": "حذف الريل من المنصات المنشورة"},
            {"id": "publish:comments", "label": "التعليقات والسوشيال", "desc": "مسودات السوشيال وتعليقات YouTube"},
        ],
    },
    {
        "id": "other",
        "title": "أخرى (Other)",
        "scopes": [
            {"id": "mcp:access", "label": "MCP Access", "desc": "استخدام نقطة اتصال /reels/mcp"},
            {"id": "queue:manage", "label": "إدارة المهام المجدولة", "desc": "عرض/إدارة مهام النشر المجدولة"},
        ],
    },
]

ALL_SCOPES: Tuple[str, ...] = tuple(
    scope["id"]
    for group in SCOPE_GROUPS
    for scope in group["scopes"]
)
ALL_SCOPES_SET = frozenset(ALL_SCOPES)


class ApiKeyError(ValueError):
    """Validation or policy error for unified API keys."""


# ------------------------------------------------------------------ Helpers


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _now_utc()).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse_iso(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    s = str(val).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _read_store(path: str) -> List[Dict[str, Any]]:
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return list(data)
    except Exception:
        return []
    return []


def _write_store(path: str, records: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{secrets.token_hex(3)}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _normalize_channels(channels: Optional[Iterable[str]]) -> List[str]:
    if not channels:
        return []
    out: List[str] = []
    seen = set()
    for ch in channels:
        cid = str(ch or "").strip().lower()
        if not cid:
            continue
        if cid in ("*", "all"):
            return ["*"]
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


def _normalize_scopes(scopes: Optional[Iterable[str]]) -> List[str]:
    if not scopes:
        return []
    out: List[str] = []
    seen = set()
    invalid: List[str] = []
    for sc in scopes:
        sid = str(sc or "").strip()
        if not sid:
            continue
        if sid not in ALL_SCOPES_SET:
            invalid.append(sid)
            continue
        if sid not in seen:
            seen.add(sid)
            out.append(sid)
    if invalid:
        raise ApiKeyError(f"Unknown scope(s): {', '.join(invalid)}")
    return out


def _validate_expires_at(expires_at: Optional[str]) -> Optional[str]:
    if expires_at is None or str(expires_at).strip() == "":
        return None
    try:
        exp_dt = _parse_iso(str(expires_at))
    except Exception as exc:
        raise ApiKeyError(f"Invalid expires_at timestamp: {expires_at}") from exc
    if exp_dt is None:
        raise ApiKeyError(f"Invalid expires_at timestamp: {expires_at}")
    if exp_dt <= _now_utc():
        raise ApiKeyError("expires_at must be in the future.")
    return _now_iso(exp_dt)


def _public_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in rec.items() if k != "key_hash"}


def _is_expired(rec: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    exp_raw = rec.get("expires_at")
    if not exp_raw:
        return False
    try:
        exp_dt = _parse_iso(str(exp_raw))
    except Exception:
        return True
    if exp_dt is None:
        return False
    return (now or _now_utc()) >= exp_dt


def get_scopes_catalog() -> List[Dict[str, Any]]:
    return SCOPE_GROUPS


# ------------------------------------------------------------------ Public API


def issue_key(
    name: str,
    channels: Optional[Sequence[str]],
    scopes: Optional[Sequence[str]],
    expires_at: Optional[str] = None,
    *,
    keys_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Issue a new unified API key. Plaintext ``api_key`` is returned once only."""
    store_path = keys_path or DEFAULT_KEYS_PATH
    clean_name = str(name or "").strip()[:80]
    if not clean_name:
        raise ApiKeyError("Key name is required.")

    clean_channels = _normalize_channels(channels)
    if not clean_channels:
        raise ApiKeyError("Select at least one channel (or '*').")

    clean_scopes = _normalize_scopes(scopes)
    if not clean_scopes:
        raise ApiKeyError("Select at least one scope.")

    exp_iso = _validate_expires_at(expires_at)

    raw_key = f"{KEY_PREFIX}{secrets.token_urlsafe(32)}"
    key_id = f"rk_{secrets.token_hex(6)}"
    now_iso = _now_iso()

    rec: Dict[str, Any] = {
        "key_id": key_id,
        "name": clean_name,
        "key_prefix": raw_key[: len(KEY_PREFIX) + 8] + "…",
        "key_hash": _sha256_text(raw_key),
        "channels": clean_channels,
        "scopes": clean_scopes,
        "created_at": now_iso,
        "updated_at": now_iso,
        "expires_at": exp_iso,
        "last_used_at": None,
        "revoked": False,
        "revoked_at": None,
    }
    with _LOCK:
        records = _read_store(store_path)
        records.append(rec)
        _write_store(store_path, records)

    out = _public_record(rec)
    out["api_key"] = raw_key
    return out


def update_key(
    key_id: str,
    *,
    name: Optional[str] = None,
    channels: Optional[Sequence[str]] = None,
    add_channels: Optional[Sequence[str]] = None,
    remove_channels: Optional[Sequence[str]] = None,
    scopes: Optional[Sequence[str]] = None,
    add_scopes: Optional[Sequence[str]] = None,
    remove_scopes: Optional[Sequence[str]] = None,
    expires_at: Any = _UNSET,
    keys_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Update an existing key's name, channels, scopes, or expiry WITHOUT rotating its secret token."""
    store_path = keys_path or DEFAULT_KEYS_PATH
    kid = str(key_id or "").strip()
    if not kid:
        raise ApiKeyError("key_id is required.")

    with _LOCK:
        records = _read_store(store_path)
        target = next((r for r in records if r.get("key_id") == kid), None)
        if not target:
            raise KeyError(f"API key '{kid}' not found.")
        if target.get("revoked"):
            raise ApiKeyError(f"Cannot update revoked key '{kid}'.")

        if name is not None:
            clean_name = str(name).strip()[:80]
            if not clean_name:
                raise ApiKeyError("Key name cannot be empty.")
            target["name"] = clean_name

        # Channels update
        cur_channels = list(_normalize_channels(target.get("channels") or []))
        if channels is not None:
            cur_channels = _normalize_channels(channels)
        if add_channels:
            merged = _normalize_channels(cur_channels + list(add_channels))
            cur_channels = merged
        if remove_channels:
            rm_set = {str(c).strip().lower() for c in remove_channels if str(c).strip()}
            if "*" in rm_set:
                cur_channels = [c for c in cur_channels if c != "*"]
            else:
                cur_channels = [c for c in cur_channels if c.lower() not in rm_set]
        if not cur_channels:
            raise ApiKeyError("Key must retain at least one channel (or '*').")
        target["channels"] = cur_channels

        # Scopes update
        cur_scopes = list(target.get("scopes") or [])
        if scopes is not None:
            cur_scopes = _normalize_scopes(scopes)
        if add_scopes:
            valid_add = _normalize_scopes(add_scopes)
            seen = set(cur_scopes)
            for s in valid_add:
                if s not in seen:
                    cur_scopes.append(s)
                    seen.add(s)
        if remove_scopes:
            rm_scopes = {str(s).strip() for s in remove_scopes if str(s).strip()}
            cur_scopes = [s for s in cur_scopes if s not in rm_scopes]
        # Ensure all remaining scopes are valid
        cur_scopes = _normalize_scopes([s for s in cur_scopes if s in ALL_SCOPES_SET])
        if not cur_scopes:
            raise ApiKeyError("Key must retain at least one valid scope.")
        target["scopes"] = cur_scopes

        if expires_at is not _UNSET:
            target["expires_at"] = _validate_expires_at(expires_at)

        target["updated_at"] = _now_iso()
        _write_store(store_path, records)
        return _public_record(target)


def migrate_store_scopes(*, keys_path: Optional[str] = None) -> Dict[str, Any]:
    """Prune obsolete production scopes while keeping all key hashes and channel allow-lists intact."""
    store_path = keys_path or DEFAULT_KEYS_PATH
    changed = 0
    details: List[Dict[str, Any]] = []
    with _LOCK:
        records = _read_store(store_path)
        for rec in records:
            old_scopes = list(rec.get("scopes") or [])
            new_scopes: List[str] = []
            seen = set()
            for s in old_scopes:
                if s in ALL_SCOPES_SET and s not in seen:
                    new_scopes.append(s)
                    seen.add(s)
            # Carry over delete ability from reels:delete -> publish:delete
            if "reels:delete" in old_scopes and "publish:delete" not in seen:
                new_scopes.append("publish:delete")
                seen.add("publish:delete")
            if new_scopes != old_scopes:
                removed = [s for s in old_scopes if s not in seen]
                rec["scopes"] = new_scopes
                rec["updated_at"] = _now_iso()
                changed += 1
                details.append({
                    "key_id": rec.get("key_id"),
                    "name": rec.get("name"),
                    "removed_scopes": removed,
                    "kept_count": len(new_scopes),
                })
        if changed:
            _write_store(store_path, records)
    return {"migrated_keys": changed, "details": details}


def list_keys(*, keys_path: Optional[str] = None) -> List[Dict[str, Any]]:
    store_path = keys_path or DEFAULT_KEYS_PATH
    with _LOCK:
        records = _read_store(store_path)
    return [_public_record(rec) for rec in records]


def revoke_key(key_id: str, *, keys_path: Optional[str] = None) -> bool:
    store_path = keys_path or DEFAULT_KEYS_PATH
    kid = str(key_id or "").strip()
    if not kid:
        return False
    with _LOCK:
        records = _read_store(store_path)
        for rec in records:
            if rec.get("key_id") == kid:
                rec["revoked"] = True
                rec["revoked_at"] = _now_iso()
                _write_store(store_path, records)
                return True
    return False


def delete_key(key_id: str, *, keys_path: Optional[str] = None) -> bool:
    store_path = keys_path or DEFAULT_KEYS_PATH
    kid = str(key_id or "").strip()
    if not kid:
        return False
    with _LOCK:
        records = _read_store(store_path)
        new_records = [rec for rec in records if rec.get("key_id") != kid]
        if len(new_records) == len(records):
            return False
        _write_store(store_path, new_records)
        return True


def resolve_key(
    raw_key: str,
    *,
    keys_path: Optional[str] = None,
    touch_last_used: bool = True,
) -> Optional[Dict[str, Any]]:
    """Resolve a bearer/header key to its public metadata dict, or None if invalid."""
    store_path = keys_path or DEFAULT_KEYS_PATH
    tok = str(raw_key or "").strip()
    if not tok or not tok.startswith(KEY_PREFIX):
        return None
    tok_hash = _sha256_text(tok)
    now = _now_utc()
    with _LOCK:
        records = _read_store(store_path)
        for rec in records:
            stored_hash = str(rec.get("key_hash") or "")
            if not stored_hash or not secrets.compare_digest(stored_hash, tok_hash):
                continue
            if rec.get("revoked"):
                return None
            if _is_expired(rec, now=now):
                return None
            if touch_last_used:
                prev_raw = rec.get("last_used_at")
                should_write = True
                if prev_raw:
                    try:
                        prev_dt = _parse_iso(str(prev_raw))
                        if prev_dt and (now - prev_dt).total_seconds() < _LAST_USED_WRITE_INTERVAL_SEC:
                            should_write = False
                    except Exception:
                        should_write = True
                if should_write:
                    rec["last_used_at"] = _now_iso(now)
                    try:
                        _write_store(store_path, records)
                    except OSError:
                        pass
            pub = _public_record(rec)
            pub["is_master"] = False
            return pub
    return None


def has_scope(key_info: Optional[Dict[str, Any]], scope: Optional[str]) -> bool:
    """Return True if ``key_info`` grants ``scope`` (master grants everything)."""
    if not key_info:
        return False
    if key_info.get("is_master"):
        return True
    if not scope:
        return True
    scopes = key_info.get("scopes") or []
    if "*" in scopes:
        return True
    return scope in scopes


def has_channel_access(key_info: Optional[Dict[str, Any]], channel_id: Optional[str]) -> bool:
    """Return True if ``key_info`` may access ``channel_id``."""
    if not key_info:
        return False
    if key_info.get("is_master"):
        return True
    allowed = [str(c).strip().lower() for c in (key_info.get("channels") or []) if str(c).strip()]
    if "*" in allowed:
        return True
    if not channel_id:
        return False
    return str(channel_id).strip().lower() in allowed


def allowed_channels_for_key(key_info: Optional[Dict[str, Any]]) -> Optional[List[str]]:
    """Return list of allowed channel IDs, or None if unrestricted (master or '*')."""
    if not key_info or key_info.get("is_master"):
        return None
    allowed = [str(c).strip().lower() for c in (key_info.get("channels") or []) if str(c).strip()]
    if "*" in allowed:
        return None
    return allowed


def master_key_info() -> Dict[str, Any]:
    return {
        "key_id": "master",
        "name": "master",
        "channels": ["*"],
        "scopes": ["*"],
        "is_master": True,
        "revoked": False,
    }


def required_scope_for_request(method: str, path: str) -> Optional[str]:
    """Map an HTTP (method, path) to its required scope, or ``"__owner__"`` for owner-only routes."""
    m = (method or "GET").upper()
    p = path.rstrip("/") or "/"
    is_read = m in ("GET", "HEAD")

    # Owner-only management endpoints
    if (
        p == "/reels/api/keys"
        or p.startswith("/reels/api/keys/")
        or p == "/reels/api/session"
        or p.startswith("/reels/api/push/")
        or p.startswith("/reels/api/service/")
        or p == "/uploads"
        or p.startswith("/uploads/")
        or p == "/upload"
        or p.startswith("/upload/")
    ):
        return "__owner__"

    # MCP endpoint
    if p == "/reels/mcp":
        return "mcp:access"

    # Queue / scheduled publish jobs
    if p == "/reels/api/queue" or p.startswith("/reels/api/queue/"):
        return "reels:read" if is_read else "queue:manage"

    # Channels API
    if p == "/reels/api/channels":
        return "channels:read" if is_read else "channels:settings:write"
    if p.startswith("/reels/api/channels/") or p.startswith("/channels/"):
        prefix = "/reels/api/channels/" if p.startswith("/reels/api/channels/") else "/channels/"
        parts = [seg.strip().lower() for seg in p[len(prefix):].split("/") if seg]
        if len(parts) >= 2 and parts[1] == "identity":
            return "channels:read" if is_read else "channels:identity:write"
        if "/youtube/oauth/" in p or "/youtube/token" in p:
            return "__owner__"
        if "/youtube/verify" in p or "/youtube/sync-stats" in p:
            return "channels:read"
        return "channels:read" if is_read else "channels:settings:write"

    # Media files (covers only in publisher-only mode)
    if p.startswith("/reels/files/"):
        return "reels:read"

    # Reel-scoped API routes: /reels/api/{reel_id}/...
    if p.startswith("/reels/api/"):
        rest = p[len("/reels/api/"):]
        parts = [seg for seg in rest.split("/") if seg]
        if not parts:
            return "reels:read" if is_read else "reels:create"

        head = parts[0].lower()
        tail = "/".join(x.lower() for x in parts[1:])

        if head in ("list", "reels", "summary", "capabilities"):
            return "reels:read"
        if head in ("create", "upload"):
            return "reels:create"
        if head == "delete":
            return "reels:delete"

        if tail.startswith("social-items") or tail.startswith("comments"):
            return "publish:comments"
        if "reschedule" in tail or "schedule" in tail:
            return "publish:schedule"
        if m == "DELETE" and tail == "youtube":
            return "publish:youtube:delete"
        if m == "DELETE" or "unpublish" in tail:
            if "platform" in tail:
                return "publish:delete"
            return "reels:delete"
        if "publish" in tail:
            if "youtube" in tail or tail.startswith("yt"):
                return "publish:youtube"
            if "facebook" in tail or tail.startswith("fb"):
                return "publish:facebook"
            if "instagram" in tail or tail.startswith("ig"):
                return "publish:instagram"
            if "tiktok" in tail or tail.startswith("tt"):
                return "publish:tiktok"
            return "publish:youtube"
        if any(seg in tail for seg in ("cover", "upload", "media", "video")):
            return "reels:read" if is_read else "reels:assets:upload"
        if is_read:
            return "reels:read"
        return "reels:edit"

    return "reels:read" if is_read else "reels:edit"


def required_scope_for_mcp_tool(tool_name: str, args: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Map an MCP tool name to its required granular scope."""
    name = str(tool_name or "").strip()
    if not name:
        return "mcp:access"

    if name == "get_queue":
        return "reels:read"
    if "queue" in name:
        return "queue:manage"

    if name in ("list_channels", "get_channel", "sync_channel_youtube_stats"):
        return "channels:read"
    if "channel_identity" in name:
        return "channels:identity:write"
    if "channel" in name and any(k in name for k in ("create", "update", "delete", "set")):
        return "channels:settings:write"

    if "social" in name or "comment" in name:
        return "publish:comments"

    if "reschedule" in name or "schedule" in name:
        return "publish:schedule"

    if name == "delete_youtube_video":
        return "publish:youtube:delete"

    if "delete" in name:
        if "platform" in name or (args and (args.get("platforms") or args.get("platform"))):
            return "publish:delete"
        return "reels:delete"

    if "publish" in name or "upload_reel" in name:
        plat = str((args or {}).get("platform") or "").strip().lower()
        if "youtube" in name or plat == "youtube":
            return "publish:youtube"
        if "facebook" in name or plat == "facebook":
            return "publish:facebook"
        if "instagram" in name or plat == "instagram":
            return "publish:instagram"
        if "tiktok" in name or plat == "tiktok":
            return "publish:tiktok"
        return "publish:youtube"

    if "cover" in name or "upload" in name:
        return "reels:assets:upload"

    if "create" in name:
        return "reels:create"

    if any(name.startswith(p) for p in ("list_", "get_", "verify_", "check_")):
        return "reels:read"

    return "reels:edit"
