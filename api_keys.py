"""Unified API key store with granular scopes and channel allow-lists.

Replaces the legacy ``chk_*`` (channel keys) and ``agt_*`` (agent keys) systems.
Keys use the ``rsk_`` prefix and are persisted ONLY as SHA-256 hashes inside
``data/api_keys.json`` (mode 0600).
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

# ------------------------------------------------------------------ Scope Tree

SCOPE_GROUPS: List[Dict[str, Any]] = [
    {
        "id": "channels",
        "title": "القنوات (Channels)",
        "scopes": [
            {"id": "channels:read", "label": "قراءة القنوات", "desc": "عرض قائمة القنوات وتفاصيلها والهوية"},
            {"id": "channels:identity:write", "label": "تعديل الهوية", "desc": "تعديل هوية القناة (identity)"},
            {"id": "channels:settings:write", "label": "تعديل الإعدادات", "desc": "إنشاء/حذف/تعديل إعدادات القنوات"},
            {"id": "channels:oauth:manage", "label": "إدارة OAuth", "desc": "ربط/فصل/التحقق من حساب YouTube OAuth"},
        ],
    },
    {
        "id": "reels",
        "title": "إنشاء الريلز (Reels)",
        "scopes": [
            {"id": "reels:read", "label": "قراءة الريلز", "desc": "عرض الريلز والملفات والبيانات"},
            {"id": "reels:create", "label": "إنشاء ريل", "desc": "إنشاء ريل جديد"},
            {"id": "reels:edit", "label": "تعديل ريل", "desc": "تعديل بيانات/حالة الريل"},
            {"id": "reels:delete", "label": "حذف ريل", "desc": "حذف الريل أو إعادة ضبطه"},
            {"id": "reels:assets:upload", "label": "رفع الملفات", "desc": "رفع صور/فيديو/صوت/ملفات للريل"},
            {"id": "reels:script_vo", "label": "السكربت والتعليق الصوتي", "desc": "تعديل السكربت والـ VO والكابشن"},
            {"id": "reels:montage:read", "label": "قراءة المونتاج", "desc": "عرض مهام وتحليل وملفات المونتاج"},
            {"id": "reels:montage:edl", "label": "تعديل المونتاج (EDL)", "desc": "إنشاء/تعديل EDL ومهام المونتاج"},
        ],
    },
    {
        "id": "render",
        "title": "الريندر (Render)",
        "scopes": [
            {"id": "render:proxy", "label": "ريندر Proxy", "desc": "تشغيل ريندر معاينة (proxy)"},
            {"id": "render:final", "label": "ريندر Final", "desc": "تشغيل الريندر النهائي (final)"},
            {"id": "render:motion", "label": "Motion Lane", "desc": "ريندر مشاهد الموشن/البلان"},
            {"id": "render:3d", "label": "3D / Blender", "desc": "ريندر والتحقق من مشاهد 3D/Sculta"},
            {"id": "render:handwriting", "label": "Handwriting", "desc": "ريندر ومعاينة خط اليد"},
            {"id": "render:artcraft", "label": "ArtCraft", "desc": "ريندر ArtCraft/overlays"},
            {"id": "render:cancel", "label": "إلغاء الريندر", "desc": "إلغاء/إيقاف مهام الريندر"},
            {"id": "render:status", "label": "حالة الريندر", "desc": "متابعة حالة وسجلات الريندر"},
        ],
    },
    {
        "id": "publish",
        "title": "النشر (Publish)",
        "scopes": [
            {"id": "publish:youtube", "label": "نشر YouTube", "desc": "رفع ونشر على YouTube"},
            {"id": "publish:facebook", "label": "نشر Facebook", "desc": "نشر على Facebook Page"},
            {"id": "publish:instagram", "label": "نشر Instagram", "desc": "نشر على Instagram Reels"},
            {"id": "publish:schedule", "label": "جدولة النشر", "desc": "جدولة وتعديل مواعيد النشر"},
            {"id": "publish:comments", "label": "التعليقات والسوشيال", "desc": "مسودات السوشيال وتعليقات YouTube"},
        ],
    },
    {
        "id": "other",
        "title": "أدوات أخرى اختيارية (Other)",
        "scopes": [
            {"id": "mcp:access", "label": "MCP Access", "desc": "استخدام نقطة اتصال /reels/mcp"},
            {"id": "agent:chat", "label": "Agent Chat", "desc": "قراءة وإرسال رسائل Agent Chat"},
            {"id": "agent:tasks", "label": "Agent Tasks", "desc": "إدارة مهام الـ Agents"},
            {"id": "tester:reviews", "label": "Tester Reviews", "desc": "قراءة وحفظ مراجعات الاختبار"},
            {"id": "queue:manage", "label": "إدارة الطابور", "desc": "عرض/إدارة/مسح طابور المهام"},
            {"id": "settings:prompts", "label": "إعدادات البرومبت", "desc": "قراءة وتعديل Prompt Prefixes"},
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

    exp_iso: Optional[str] = None
    if expires_at is not None and str(expires_at).strip() != "":
        try:
            exp_dt = _parse_iso(str(expires_at))
        except Exception as exc:
            raise ApiKeyError(f"Invalid expires_at timestamp: {expires_at}") from exc
        if exp_dt is None:
            raise ApiKeyError(f"Invalid expires_at timestamp: {expires_at}")
        if exp_dt <= _now_utc():
            raise ApiKeyError("expires_at must be in the future.")
        exp_iso = _now_iso(exp_dt)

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
    """Resolve a bearer/header key to its public metadata dict, or None if invalid.

    Explicitly rejects legacy ``chk_*`` and ``agt_*`` keys.
    """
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
    """Map an HTTP (method, path) to its required scope, or None for owner-only routes.

    Returns ``"__owner__"`` when the route is strictly reserved for the master key.
    """
    m = (method or "GET").upper()
    p = path.rstrip("/") or "/"
    is_read = m in ("GET", "HEAD")

    # Owner-only management endpoints
    if (
        p == "/reels/api/keys"
        or p.startswith("/reels/api/keys/")
        or p == "/reels/api/session"
        or p.startswith("/reels/api/push/")
        or p.startswith("/reels/api/migrate")
        or p.startswith("/reels/api/service/")
    ):
        return "__owner__"

    # MCP endpoint
    if p == "/reels/mcp":
        return "mcp:access"

    # Settings / prompts
    if p.startswith("/reels/api/settings/prompts"):
        return "settings:prompts"

    # Queue management
    if p == "/reels/api/queue/clear":
        return "queue:manage"
    if p == "/reels/api/queue" or p.startswith("/reels/api/queue/"):
        return "render:status" if is_read else "queue:manage"

    # Agent tasks / chat / tester reviews
    if p.startswith("/reels/api/agent-tasks"):
        return "agent:tasks"
    if p.startswith("/reels/api/agent-chat") or p.startswith("/reels/api/coder-inbox"):
        return "agent:chat"
    if "/tester-reviews" in p:
        return "tester:reviews"

    # Channels API
    if p == "/reels/api/channels":
        return "channels:read" if is_read else "channels:settings:write"
    if p.startswith("/reels/api/channels/"):
        parts = [seg.strip().lower() for seg in p[len("/reels/api/channels/"):].split("/") if seg]
        if len(parts) >= 2 and parts[1] == "identity":
            return "channels:read" if is_read else "channels:identity:write"
        if "/youtube/oauth/" in p or "/youtube/token" in p:
            return "channels:oauth:manage"
        if "/youtube/verify" in p or "/youtube/sync-stats" in p:
            return "channels:read"
        return "channels:read" if is_read else "channels:settings:write"
    if p.startswith("/channels/"):
        parts = [seg.strip().lower() for seg in p[len("/channels/"):].split("/") if seg]
        if len(parts) >= 2 and parts[1] == "identity":
            return "channels:read" if is_read else "channels:identity:write"
        return "channels:read" if is_read else "channels:settings:write"

    # Montage API
    if p == "/montage/api" or p.startswith("/montage/api/"):
        if is_read:
            return "reels:montage:read"
        if m == "DELETE":
            return "reels:delete"
        if p.endswith("/approve") or p.endswith("/review"):
            return "__owner__"
        if p.endswith("/edl") or "/edl/" in p:
            return "reels:montage:edl"
        if p.endswith("/render") or "/render/" in p:
            return "render:final"
        return "reels:montage:edl"

    # Uploads API
    if p == "/uploads" or p.startswith("/uploads/"):
        return "reels:read" if is_read else "reels:assets:upload"

    # Render / specialized lanes
    if p.startswith("/reels/api/handwriting"):
        return "render:status" if is_read else "render:handwriting"
    if p.startswith("/reels/api/3d") or p.startswith("/reels/api/sculta"):
        return "render:status" if is_read else "render:3d"
    if p.startswith("/reels/api/artcraft"):
        return "render:status" if is_read else "render:artcraft"
    if p.startswith("/reels/api/motion"):
        return "render:status" if is_read else "render:motion"
    if p.startswith("/reels/api/jobs/"):
        if is_read:
            return "render:status"
        if p.endswith("/cancel") or p.endswith("/stop"):
            return "render:cancel"
        return "queue:manage"

    # Media files
    if p.startswith("/reels/files/"):
        if p.startswith("/reels/files/handwriting/"):
            return "render:handwriting"
        return "reels:read"

    # Reel-scoped API routes: /reels/api/{reel_id}/...
    if p.startswith("/reels/api/"):
        rest = p[len("/reels/api/"):]
        parts = [seg for seg in rest.split("/") if seg]
        if not parts:
            return "reels:read" if is_read else "reels:create"

        head = parts[0].lower()
        tail = "/".join(x.lower() for x in parts[1:])

        # Top-level non-reel endpoints
        if head in ("list", "reels", "summary", "capabilities", "templates", "snippets", "bgm", "flow-json", "overlays"):
            return "reels:read" if is_read else "reels:edit"
        if head == "create":
            return "reels:create"
        if head == "delete":
            return "reels:delete"

        # Specific reel sub-routes
        if tail.startswith("social-items") or tail.startswith("comments"):
            return "publish:comments"
        if "publish" in tail:
            if "youtube" in tail or tail.startswith("yt"):
                return "publish:youtube"
            if "facebook" in tail or tail.startswith("fb"):
                return "publish:facebook"
            if "instagram" in tail or tail.startswith("ig"):
                return "publish:instagram"
            if "schedule" in tail:
                return "publish:schedule"
            return "publish:youtube"
        if "schedule" in tail:
            return "publish:schedule"
        if "render" in tail:
            if "cancel" in tail or "stop" in tail:
                return "render:cancel"
            if "status" in tail or is_read:
                return "render:status"
            if "proxy" in tail or "preview" in tail:
                return "render:proxy"
            if "motion" in tail:
                return "render:motion"
            if "3d" in tail or "blender" in tail or "sculta" in tail:
                return "render:3d"
            if "handwriting" in tail:
                return "render:handwriting"
            if "artcraft" in tail:
                return "render:artcraft"
            return "render:final"
        if any(seg in tail for seg in ("script", "vo", "voice", "caption", "narration", "tts")):
            return "reels:read" if is_read else "reels:script_vo"
        if any(seg in tail for seg in ("upload", "asset", "broll", "image", "cover", "bg", "media")):
            return "reels:read" if is_read else "reels:assets:upload"
        if "motion" in tail:
            return "reels:read" if is_read else "render:motion"
        if "handwriting" in tail:
            return "reels:read" if is_read else "render:handwriting"
        if "3d" in tail or "sculta" in tail:
            return "reels:read" if is_read else "render:3d"
        if "artcraft" in tail:
            return "reels:read" if is_read else "render:artcraft"
        if "reset" in tail or m == "DELETE":
            return "reels:delete"
        if is_read:
            return "reels:read"
        return "reels:edit"

    return "reels:read" if is_read else "reels:edit"


def required_scope_for_mcp_tool(tool_name: str, args: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Map an MCP tool name to its required granular scope."""
    name = str(tool_name or "").strip()
    if not name:
        return "mcp:access"

    # Agent tasks
    if name in (
        "create_agent_task",
        "list_agent_tasks",
        "get_agent_task",
        "claim_agent_task",
        "deliver_agent_task",
        "sign_agent_task",
        "return_agent_task",
        "append_task_thread",
    ):
        return "agent:tasks"

    # Agent chat
    if name in ("list_agent_messages", "send_agent_message", "mark_agent_messages_read"):
        return "agent:chat"

    # Tester reviews
    if name in ("list_tester_reviews", "save_tester_review"):
        return "tester:reviews"

    # Queue
    if name == "get_queue":
        return "render:status"
    if "queue" in name:
        return "queue:manage"

    # Channels
    if name in ("list_channels", "get_channel", "sync_channel_youtube_stats"):
        return "channels:read"
    if "channel_identity" in name:
        return "channels:identity:write"
    if "channel" in name and any(k in name for k in ("create", "update", "delete", "set")):
        return "channels:settings:write"

    # Handwriting
    if "handwriting" in name:
        return "render:handwriting"

    # 3D / Blender / Sculta
    if "3d" in name or "sculta" in name or "blender" in name:
        return "render:3d"

    # ArtCraft
    if "artcraft" in name:
        return "render:artcraft"

    # Motion
    if "motion" in name:
        return "render:motion"

    # Social / comments
    if "social" in name or "comment" in name:
        return "publish:comments"

    # Publish
    if "publish" in name:
        plat = str((args or {}).get("platform") or "").strip().lower()
        if "youtube" in name or plat == "youtube":
            return "publish:youtube"
        if "facebook" in name or plat == "facebook":
            return "publish:facebook"
        if "instagram" in name or plat == "instagram":
            return "publish:instagram"
        if "schedule" in name:
            return "publish:schedule"
        return "publish:youtube"
    if "schedule" in name:
        return "publish:schedule"

    # Render
    if "render" in name:
        if "cancel" in name or "stop" in name:
            return "render:cancel"
        if "status" in name:
            return "render:status"
        if "proxy" in name or "preview" in name:
            return "render:proxy"
        return "render:final"

    # Montage
    if "montage" in name:
        if any(k in name for k in ("list", "get", "read")):
            return "reels:montage:read"
        return "reels:montage:edl"

    # Script / VO / Captions
    if any(k in name for k in ("script", "vo", "voice", "caption", "tts", "narration")):
        return "reels:script_vo"

    # Assets / uploads
    if any(k in name for k in ("upload", "asset", "broll", "cover", "bg", "image")):
        return "reels:assets:upload"

    # Delete / reset
    if "delete" in name or "reset" in name:
        return "reels:delete"

    # Create
    if "create" in name:
        return "reels:create"

    # Read / list / get / search / guide
    if any(name.startswith(p) for p in ("list_", "get_", "search_", "read_", "inspect_", "validate_")):
        return "reels:read"

    return "reels:edit"
