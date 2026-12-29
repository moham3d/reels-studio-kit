"""Agent Chat — append-only coordination channel for Muse, Instinct, Gemini, and Mohamed.

Supports:
  - Append-only durable storage in data/agent_chat.json (outside reel publish cleanup)
  - Server-side sender identity (`from` derived strictly from the API key, never body)
  - Optional channel_id scoping with CHANNEL_FORBIDDEN (403) enforcement
  - Read receipts (`read_by[]` with timestamps) and `mark_messages_read`
  - Cheap polling: `?to=me&unread=1&since=<cursor|id|iso>`, ETag/304, optional long-poll (?wait=<=25s)
  - Guardrails: body length cap, per-agent rate limit, secret-pattern rejection
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import agent_tasks as _at

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CHAT_PATH = os.path.join(BASE_DIR, "data", "agent_chat.json")

VALID_SENDERS = ("muse", "instinct", "gemini", "mohamed")
VALID_RECIPIENTS = ("muse", "instinct", "gemini", "mohamed", "all")

MAX_BODY_CHARS = 4000
RATE_LIMIT_MAX = 30
RATE_LIMIT_WINDOW_SEC = 60

_SECRET_PATTERNS = (
    re.compile(r"\brsk_[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bagt_[a-z]+_[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bchk_[a-z0-9_\-]+_[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{16,}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{24,}"),
    re.compile(r"(?i)\b(api[_-]?key|secret|password|access[_-]?token|refresh[_-]?token)\s*[:=]\s*['\"]?[A-Za-z0-9._\-/+]{16,}"),
)

_LOCK = threading.Lock()
_CHANGE_COND = threading.Condition(_LOCK)
_CHANGE_SEQ = 0
_RATE_BUCKETS: Dict[str, List[float]] = {}


class AgentChatError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, extra: Optional[Dict[str, Any]] = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status_code = status_code
        self.extra = extra or {}


def _now_iso() -> str:
    return _at._now_iso()


def _parse_iso(val: str) -> Optional[datetime]:
    return _at._parse_iso(val)


def _norm_channel(val: Optional[str]) -> Optional[str]:
    cid = str(val or "").strip().lower()
    return cid or None


def _norm_recipient(val: Optional[str]) -> str:
    r = str(val or "").strip().lower()
    if r == "all":
        return "all"
    return _at.normalize_role(r)


def _read_store(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {"messages": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            return data
    except Exception:
        pass
    return {"messages": []}


def _write_store(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{secrets.token_hex(3)}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _notify_change_locked() -> None:
    global _CHANGE_SEQ
    _CHANGE_SEQ += 1
    _CHANGE_COND.notify_all()


def _check_secrets(text: str) -> None:
    for pat in _SECRET_PATTERNS:
        if pat.search(text):
            raise AgentChatError(
                "SECRET_DETECTED",
                "Message appears to contain a secret, token, or API key and was rejected.",
                status_code=400,
            )


def _check_rate_limit(sender: str) -> None:
    now = time.monotonic()
    bucket = _RATE_BUCKETS.setdefault(sender, [])
    cutoff = now - RATE_LIMIT_WINDOW_SEC
    bucket[:] = [t for t in bucket if t > cutoff]
    if len(bucket) >= RATE_LIMIT_MAX:
        raise AgentChatError(
            "RATE_LIMITED",
            f"Rate limit exceeded for '{sender}' ({RATE_LIMIT_MAX} messages per {RATE_LIMIT_WINDOW_SEC}s).",
            status_code=429,
        )
    bucket.append(now)


def _decode_cursor(val: str) -> Optional[str]:
    s = str(val or "").strip()
    if not s:
        return None
    # Raw 26-char ULID
    if len(s) == 26 and all(c in _at._CROCKFORD for c in s):
        return s
    try:
        decoded = base64.urlsafe_b64decode(s.encode("ascii")).decode("utf-8")
        if decoded:
            return decoded
    except Exception:
        pass
    return None


def _encode_cursor(msg_id: str) -> str:
    return base64.urlsafe_b64encode(str(msg_id).encode("utf-8")).decode("ascii")


def compute_etag(payload: Any) -> str:
    return _at.compute_etag(payload)


def _compute_read_status(msg: Dict[str, Any], reader_role: Optional[str] = None) -> str:
    """Return 'read', 'partial', or 'unread' for a message."""
    read_roles = {
        _at.normalize_role(entry.get("role"))
        for entry in (msg.get("read_by") or [])
        if isinstance(entry, dict) and entry.get("role")
    }
    sender = _at.normalize_role(msg.get("from"))
    recipient = _norm_recipient(msg.get("to"))
    if recipient == "all":
        expected = {r for r in ("muse", "instinct", "gemini") if r != sender}
        if not expected:
            return "read" if read_roles else "unread"
        read_expected = expected & read_roles
        if len(read_expected) == len(expected):
            return "read"
        if read_expected:
            return "partial"
        return "unread"
    if recipient in read_roles:
        return "read"
    return "unread"


def _decorate_message(msg: Dict[str, Any], reader_role: str) -> Dict[str, Any]:
    out = dict(msg)
    out.setdefault("reply_to_id", None)
    out["read_status"] = _compute_read_status(out, reader_role)
    out["is_read_by_me"] = _is_read_by(out, reader_role)
    return out


def send_message(
    *,
    sender_role: str,
    to: str,
    body: str,
    channel_id: Optional[str] = None,
    scoped_channel_id: Optional[str] = None,
    task_id: Optional[str] = None,
    reel_id: Optional[str] = None,
    reply_to_id: Optional[str] = None,
    chat_path: str = DEFAULT_CHAT_PATH,
) -> Dict[str, Any]:
    """Append a message to agent chat. `sender_role` MUST come from the authenticated key."""
    sender = _at.normalize_role(sender_role)
    if sender not in VALID_SENDERS:
        raise AgentChatError(
            "ROLE_FORBIDDEN",
            f"Sender role '{sender or 'anonymous'}' is not allowed to send chat messages. Allowed: {list(VALID_SENDERS)}.",
            status_code=403,
        )

    recipient = _norm_recipient(to)
    if recipient not in VALID_RECIPIENTS:
        raise AgentChatError(
            "INVALID_RECIPIENT",
            f"to must be one of {list(VALID_RECIPIENTS)}.",
            status_code=400,
        )

    text = str(body or "").strip()
    if not text:
        raise AgentChatError("BODY_REQUIRED", "Message body is required.", status_code=400)
    if len(text) > MAX_BODY_CHARS:
        raise AgentChatError(
            "MESSAGE_TOO_LONG",
            f"Message body exceeds maximum length of {MAX_BODY_CHARS} characters (got {len(text)}).",
            status_code=400,
        )
    _check_secrets(text)

    req_cid = _norm_channel(channel_id)
    scoped_cid = _norm_channel(scoped_channel_id)
    if scoped_cid:
        if req_cid and req_cid != scoped_cid:
            raise AgentChatError(
                "CHANNEL_FORBIDDEN",
                f"Scoped key for '{scoped_cid}' cannot send messages to channel '{req_cid}'.",
                status_code=403,
            )
        eff_cid = scoped_cid
    else:
        eff_cid = req_cid

    reply_id = str(reply_to_id or "").strip() or None

    msg: Dict[str, Any] = {
        "id": _at._new_ulid(),
        "from": sender,
        "to": recipient,
        "channel_id": eff_cid,
        "task_id": str(task_id or "").strip() or None,
        "reel_id": str(reel_id or "").strip() or None,
        "reply_to_id": reply_id,
        "body": text,
        "created_at": _now_iso(),
        "read_by": [],
        "read_status": "unread",
    }

    with _LOCK:
        _check_rate_limit(sender)
        store = _read_store(chat_path)
        if reply_id:
            parent = next((m for m in store["messages"] if str(m.get("id") or "") == reply_id), None)
            if parent is None:
                raise AgentChatError(
                    "MESSAGE_NOT_FOUND",
                    f"reply_to_id '{reply_id}' was not found.",
                    status_code=404,
                )
            parent_cid = _norm_channel(parent.get("channel_id"))
            if scoped_cid and parent_cid != scoped_cid:
                raise AgentChatError(
                    "CHANNEL_FORBIDDEN",
                    f"Scoped key for '{scoped_cid}' cannot reply to message '{reply_id}' in channel '{parent_cid}'.",
                    status_code=403,
                )
        store["messages"].append(msg)
        _write_store(chat_path, store)
        _notify_change_locked()
    return _decorate_message(msg, sender)


def _is_read_by(msg: Dict[str, Any], role: str) -> bool:
    for entry in (msg.get("read_by") or []):
        if isinstance(entry, dict) and _at.normalize_role(entry.get("role")) == role:
            return True
    return False


def list_messages(
    *,
    reader_role: str = "mohamed",
    to: Optional[str] = None,
    unread: bool = False,
    channel_id: Optional[str] = None,
    scoped_channel_id: Optional[str] = None,
    task_id: Optional[str] = None,
    reel_id: Optional[str] = None,
    since: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 50,
    wait_sec: float = 0.0,
    chat_path: str = DEFAULT_CHAT_PATH,
) -> Dict[str, Any]:
    reader = _at.normalize_role(reader_role)
    scoped_cid = _norm_channel(scoped_channel_id)
    req_cid = _norm_channel(channel_id)

    if scoped_cid:
        if req_cid and req_cid not in ("all", "*", scoped_cid):
            raise AgentChatError(
                "CHANNEL_FORBIDDEN",
                f"Scoped key for '{scoped_cid}' cannot read messages for channel '{req_cid}'.",
                status_code=403,
            )

    eff_to = None
    if to is not None and str(to).strip():
        raw_to = str(to).strip().lower()
        eff_to = reader if raw_to == "me" else _norm_recipient(raw_to)

    lim = max(1, min(200, int(limit or 50)))
    wait_clamped = max(0.0, min(25.0, float(wait_sec or 0.0)))

    since_iso = _parse_iso(since) if since else None
    since_id = _decode_cursor(cursor or "") or (None if since_iso else _decode_cursor(since or ""))

    def _query_locked(store: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str], int]:
        items = list(store["messages"])
        items.sort(key=lambda m: str(m.get("id") or ""))

        # Enforce channel scoping first
        if scoped_cid:
            items = [m for m in items if _norm_channel(m.get("channel_id")) == scoped_cid]
        elif req_cid and req_cid not in ("all", "*"):
            items = [m for m in items if _norm_channel(m.get("channel_id")) == req_cid]

        # Recipient filter (for non-mohamed readers, only allow reading own inbox/all/sent)
        if eff_to and eff_to != "all":
            items = [
                m for m in items
                if _norm_recipient(m.get("to")) in (eff_to, "all")
            ]
        elif reader != "mohamed":
            items = [
                m for m in items
                if _norm_recipient(m.get("to")) in (reader, "all")
                or _at.normalize_role(m.get("from")) == reader
            ]

        if task_id:
            tid = str(task_id).strip()
            items = [m for m in items if str(m.get("task_id") or "") == tid]
        if reel_id:
            rid = str(reel_id).strip()
            items = [m for m in items if str(m.get("reel_id") or "") == rid]

        unread_count = sum(
            1 for m in items
            if not _is_read_by(m, reader) and _at.normalize_role(m.get("from")) != reader
        )

        if unread:
            items = [
                m for m in items
                if not _is_read_by(m, reader) and _at.normalize_role(m.get("from")) != reader
            ]

        if since_iso:
            items = [
                m for m in items
                if (_parse_iso(m.get("created_at") or "") or datetime.min.replace(tzinfo=timezone.utc)) > since_iso
            ]
        elif since_id:
            items = [m for m in items if str(m.get("id") or "") > since_id]

        page = [_decorate_message(m, reader) for m in items[:lim]]
        next_cursor = _encode_cursor(page[-1]["id"]) if page and len(items) > lim else (
            _encode_cursor(page[-1]["id"]) if page else None
        )
        return page, next_cursor, unread_count

    with _CHANGE_COND:
        start_seq = _CHANGE_SEQ
        store = _read_store(chat_path)
        page, next_cursor, unread_count = _query_locked(store)
        if not page and wait_clamped > 0.0:
            deadline = time.monotonic() + wait_clamped
            while _CHANGE_SEQ == start_seq:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                _CHANGE_COND.wait(timeout=remaining)
            store = _read_store(chat_path)
            page, next_cursor, unread_count = _query_locked(store)
        total_count = len(store["messages"])

    return {
        "messages": page,
        "count": len(page),
        "unread_count": unread_count,
        "total_count": total_count if reader == "mohamed" and not scoped_cid else len(page),
        "next_cursor": next_cursor,
    }


def mark_messages_read(
    message_ids: List[str],
    *,
    reader_role: str,
    scoped_channel_id: Optional[str] = None,
    chat_path: str = DEFAULT_CHAT_PATH,
) -> Dict[str, Any]:
    reader = _at.normalize_role(reader_role)
    if reader not in VALID_SENDERS:
        raise AgentChatError(
            "ROLE_FORBIDDEN",
            f"Role '{reader or 'anonymous'}' cannot mark messages read.",
            status_code=403,
        )
    ids = {str(mid or "").strip() for mid in (message_ids or []) if str(mid or "").strip()}
    if not ids:
        raise AgentChatError("MESSAGE_IDS_REQUIRED", "message_ids must be a non-empty list.", status_code=400)

    scoped_cid = _norm_channel(scoped_channel_id)
    now = _now_iso()
    marked: List[str] = []

    with _LOCK:
        store = _read_store(chat_path)
        changed = False
        for msg in store["messages"]:
            mid = str(msg.get("id") or "")
            if mid not in ids:
                continue
            msg_cid = _norm_channel(msg.get("channel_id"))
            if scoped_cid and msg_cid != scoped_cid:
                raise AgentChatError(
                    "CHANNEL_FORBIDDEN",
                    f"Scoped key for '{scoped_cid}' cannot mark message '{mid}' from channel '{msg_cid}' as read.",
                    status_code=403,
                )
            if not _is_read_by(msg, reader):
                msg.setdefault("read_by", []).append({"role": reader, "at": now})
                msg["read_status"] = _compute_read_status(msg, reader)
                changed = True
            marked.append(mid)
        if changed:
            _write_store(chat_path, store)
            _notify_change_locked()

    return {"marked_ids": marked, "reader": reader, "count": len(marked)}


def delete_message(
    message_id: str,
    *,
    actor_role: str,
    scoped_channel_id: Optional[str] = None,
    chat_path: str = DEFAULT_CHAT_PATH,
) -> Dict[str, Any]:
    """Delete a message. Only the message owner (`from`) or `mohamed` may delete it."""
    actor = _at.normalize_role(actor_role)
    if actor not in VALID_SENDERS:
        raise AgentChatError(
            "ROLE_FORBIDDEN",
            f"Role '{actor or 'anonymous'}' is not allowed to delete chat messages.",
            status_code=403,
        )
    mid = str(message_id or "").strip()
    if not mid:
        raise AgentChatError("MESSAGE_NOT_FOUND", "message_id is required.", status_code=404)

    scoped_cid = _norm_channel(scoped_channel_id)
    with _LOCK:
        store = _read_store(chat_path)
        idx = next((i for i, m in enumerate(store["messages"]) if str(m.get("id") or "") == mid), None)
        if idx is None:
            raise AgentChatError("MESSAGE_NOT_FOUND", f"Message '{mid}' not found.", status_code=404)
        msg = store["messages"][idx]
        msg_cid = _norm_channel(msg.get("channel_id"))
        if scoped_cid and msg_cid != scoped_cid:
            raise AgentChatError(
                "CHANNEL_FORBIDDEN",
                f"Scoped key for '{scoped_cid}' cannot delete message '{mid}' from channel '{msg_cid}'.",
                status_code=403,
            )
        owner = _at.normalize_role(msg.get("from"))
        if actor != "mohamed" and actor != owner:
            raise AgentChatError(
                "ROLE_FORBIDDEN",
                f"Only the message owner ('{owner}') or 'mohamed' may delete this message.",
                status_code=403,
            )
        store["messages"].pop(idx)
        _write_store(chat_path, store)
        _notify_change_locked()

    return {"deleted": True, "id": mid, "from": owner, "deleted_by": actor}


def reset_rate_limits() -> None:
    """Test helper to clear in-memory rate-limit buckets."""
    with _LOCK:
        _RATE_BUCKETS.clear()
