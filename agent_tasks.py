"""Agent Meeting Place — durable task coordination for Muse, Voice, Gemini, and Mohamed.

Supports:
  - Sortable ULID-like task IDs, monotonic version, audit trail
  - Server-side role enforcement via scoped API keys (muse | voice | gemini | mohamed)
  - Atomic claims with 2h renewable lease (409 TASK_ALREADY_CLAIMED)
  - Version-bound signatures (409 VERSION_CONFLICT); signed tasks are immutable
  - Rework loop (delivered -> returned -> claimed -> delivered -> signed_done)
  - Idempotency-Key replay protection for all mutations
  - Cheap polling: ETag / If-None-Match (304), since/cursor, optional long-poll (?wait=<=25s)
  - Survives post-publish cleanup (stored in data/agent_tasks.json outside reel work dirs)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TASKS_PATH = os.path.join(BASE_DIR, "data", "agent_tasks.json")
DEFAULT_KEYS_PATH = os.path.join(BASE_DIR, "data", "agent_keys.json")
DEFAULT_ASSETS_DIR = os.path.join(BASE_DIR, "data", "agent_task_assets")

VALID_ROLES = ("muse", "instinct", "gemini", "mohamed")
VALID_ASSIGNEE_ROLES = ("instinct", "gemini", "muse")
VALID_KINDS = ("voice", "review", "research", "cover", "visual", "montage")


def normalize_role(role: Optional[str]) -> str:
    r = str(role or "").strip().lower()
    if r == "voice":
        return "instinct"
    return r
VALID_STATUSES = (
    "open",
    "claimed",
    "in_progress",
    "delivered",
    "returned",
    "signed_done",
    "signed_failed",
    "cancelled",
)
IMMUTABLE_STATUSES = ("signed_done", "signed_failed", "cancelled")
VALID_THREAD_KINDS = ("note", "return", "question", "answer")

DEFAULT_LEASE_SECONDS = 2 * 3600  # 2 hours
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

_LOCK = threading.Lock()
_CHANGE_COND = threading.Condition(_LOCK)
_CHANGE_SEQ = 0


class AgentTaskError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, extra: Optional[Dict[str, Any]] = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status_code = status_code
        self.extra = extra or {}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _now_utc()).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse_iso(val: str) -> Optional[datetime]:
    s = str(val or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _new_ulid() -> str:
    ts_ms = int(time.time() * 1000)
    rand_bits = secrets.randbits(80)
    val = (ts_ms << 80) | rand_bits
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[val & 0x1F])
        val >>= 5
    return "".join(reversed(chars))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes((text or "").encode("utf-8"))


def _read_store(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {"tasks": [], "idempotency": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            data.setdefault("idempotency", {})
            return data
    except Exception:
        pass
    return {"tasks": [], "idempotency": {}}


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


# ------------------------------------------------------------------ Scoped API keys


def _read_keys(path: str = DEFAULT_KEYS_PATH) -> List[Dict[str, Any]]:
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return list(data) if isinstance(data, list) else []
    except Exception:
        return []


def _write_keys(keys: List[Dict[str, Any]], path: str = DEFAULT_KEYS_PATH) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(keys, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def issue_agent_key(
    role: str,
    label: str = "",
    *,
    channel_id: Optional[str] = None,
    keys_path: str = DEFAULT_KEYS_PATH,
) -> Dict[str, Any]:
    r = normalize_role(role)
    if r not in VALID_ROLES:
        raise AgentTaskError("INVALID_ROLE", f"role must be one of {list(VALID_ROLES)}")
    cid = str(channel_id or "").strip().lower() or None
    if cid in ("all", "*"):
        cid = None
    raw_key = f"agt_{r}_{secrets.token_urlsafe(24)}"
    key_id = f"k_{secrets.token_hex(6)}"
    rec = {
        "key_id": key_id,
        "role": r,
        "label": str(label or r).strip()[:64],
        "channel_id": cid,
        "key_hash": _sha256_text(raw_key),
        "created_at": _now_iso(),
        "revoked": False,
    }
    with _LOCK:
        keys = _read_keys(keys_path)
        keys.append(rec)
        _write_keys(keys, keys_path)
    return {
        "key_id": key_id,
        "role": r,
        "label": rec["label"],
        "channel_id": cid,
        "api_key": raw_key,  # shown only once
        "created_at": rec["created_at"],
    }


def list_agent_keys(*, keys_path: str = DEFAULT_KEYS_PATH) -> List[Dict[str, Any]]:
    with _LOCK:
        keys = _read_keys(keys_path)
    return [
        {k: v for k, v in item.items() if k != "key_hash"}
        for item in keys
    ]


def revoke_agent_key(key_id: str, *, keys_path: str = DEFAULT_KEYS_PATH) -> bool:
    with _LOCK:
        keys = _read_keys(keys_path)
        for item in keys:
            if item.get("key_id") == key_id:
                item["revoked"] = True
                item["revoked_at"] = _now_iso()
                _write_keys(keys, keys_path)
                return True
    return False


def resolve_key_info(
    bearer_token: str,
    *,
    master_key: str = "",
    keys_path: str = DEFAULT_KEYS_PATH,
) -> Optional[Dict[str, Any]]:
    tok = str(bearer_token or "").strip()
    if not tok:
        return None
    if master_key and secrets.compare_digest(tok, master_key):
        return {"role": "mohamed", "channel_id": None}
    tok_hash = _sha256_text(tok)
    with _LOCK:
        keys = _read_keys(keys_path)
    for item in keys:
        if not item.get("revoked") and secrets.compare_digest(str(item.get("key_hash") or ""), tok_hash):
            cid = str(item.get("channel_id") or "").strip().lower() or None
            return {"role": normalize_role(item.get("role") or ""), "channel_id": cid}
    return None


def resolve_role_from_key(bearer_token: str, *, master_key: str = "", keys_path: str = DEFAULT_KEYS_PATH) -> Optional[str]:
    info = resolve_key_info(bearer_token, master_key=master_key, keys_path=keys_path)
    return info["role"] if info else None


def assert_role(role: Optional[str], allowed: Tuple[str, ...], action: str = "this action") -> str:
    r = normalize_role(role)
    allowed_norm = tuple(normalize_role(x) for x in allowed)
    if r == "mohamed":
        return r
    if not r or r not in allowed_norm:
        raise AgentTaskError(
            "ROLE_FORBIDDEN",
            f"Role '{r or 'anonymous'}' is not allowed to perform {action}. Allowed: {list(allowed_norm)}.",
            status_code=403,
        )
    return r


# ------------------------------------------------------------------ Helpers


def _find_task(store: Dict[str, Any], task_id: str) -> Dict[str, Any]:
    for t in store["tasks"]:
        if t.get("id") == task_id:
            return t
    raise AgentTaskError("TASK_NOT_FOUND", f"Task '{task_id}' not found.", status_code=404)


def _audit(task: Dict[str, Any], by: str, from_status: str, to_status: str, note: str = "") -> None:
    task.setdefault("audit", []).append({
        "at": _now_iso(),
        "by": by,
        "from_status": from_status,
        "to_status": to_status,
        "version": int(task.get("version") or 1),
        "note": str(note or "")[:500],
    })


def _bump(task: Dict[str, Any]) -> None:
    task["version"] = int(task.get("version") or 0) + 1
    task["updated_at"] = _now_iso()


def _release_expired_leases_locked(store: Dict[str, Any]) -> bool:
    now = _now_utc()
    changed = False
    for t in store["tasks"]:
        if t.get("status") not in ("claimed", "in_progress"):
            continue
        claim = t.get("claim")
        if not isinstance(claim, dict):
            continue
        exp = _parse_iso(claim.get("lease_expires_at") or "")
        if exp and exp <= now:
            old_status = t["status"]
            old_by = claim.get("by") or "unknown"
            t["claim"] = None
            t["status"] = "open"
            _bump(t)
            _audit(t, "system", old_status, "open", f"Lease expired for '{old_by}' (released automatically)")
            changed = True
    return changed


def _check_idem(store: Dict[str, Any], idem_key: Optional[str]) -> Optional[Dict[str, Any]]:
    k = str(idem_key or "").strip()
    if not k:
        return None
    cached = (store.get("idempotency") or {}).get(k)
    return dict(cached) if isinstance(cached, dict) else None


def _save_idem(store: Dict[str, Any], idem_key: Optional[str], result: Dict[str, Any]) -> None:
    k = str(idem_key or "").strip()
    if not k:
        return
    idem = store.setdefault("idempotency", {})
    idem[k] = result
    # Cap idempotency cache size deterministically
    if len(idem) > 2000:
        for old_k in list(idem.keys())[:-1500]:
            idem.pop(old_k, None)


def _save_binary_asset(data: bytes, ext: str, assets_dir: str = DEFAULT_ASSETS_DIR) -> Dict[str, str]:
    os.makedirs(assets_dir, exist_ok=True)
    sha = _sha256_bytes(data)
    safe_ext = "".join(c for c in (ext or ".bin").lower() if c.isalnum() or c == ".")[:10] or ".bin"
    if not safe_ext.startswith("."):
        safe_ext = "." + safe_ext
    asset_id = f"ast_{sha[:16]}"
    fname = f"{asset_id}{safe_ext}"
    fpath = os.path.join(assets_dir, fname)
    if not os.path.isfile(fpath):
        tmp = f"{fpath}.tmp-{os.getpid()}"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, fpath)
    return {"asset_id": asset_id, "filename": fname, "sha256": sha, "size_bytes": str(len(data))}


def compute_etag(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f'"{_sha256_text(canonical)[:24]}"'


# ------------------------------------------------------------------ Public API


def create_task(
    payload: Dict[str, Any],
    *,
    actor_role: str = "muse",
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    actor_role = assert_role(actor_role, ("muse", "gemini", "instinct", "mohamed"), "create_task")
    if not isinstance(payload, dict):
        raise AgentTaskError("INVALID_PAYLOAD", "Task payload must be a JSON object.")
    title = str(payload.get("title") or "").strip()
    if not title:
        raise AgentTaskError("TITLE_REQUIRED", "task.title is required.")
    kind = str(payload.get("kind") or "voice").strip().lower()
    if kind not in VALID_KINDS:
        raise AgentTaskError("INVALID_KIND", f"kind must be one of {list(VALID_KINDS)}")
    assignee_role = normalize_role(payload.get("assignee_role") or ("instinct" if kind == "voice" else ("gemini" if kind in ("review", "research") else "muse")))
    if assignee_role not in VALID_ASSIGNEE_ROLES:
        raise AgentTaskError("INVALID_ASSIGNEE", f"assignee_role must be one of {list(VALID_ASSIGNEE_ROLES)}")

    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed

        now = _now_iso()
        task: Dict[str, Any] = {
            "id": _new_ulid(),
            "reel_id": str(payload.get("reel_id") or "").strip() or None,
            "channel_id": str(payload.get("channel_id") or "").strip().lower() or "taaraf",
            "parent_task_id": str(payload.get("parent_task_id") or "").strip() or None,
            "kind": kind,
            "title": title[:200],
            "topic": str(payload.get("topic") or "").strip(),
            "script_text": payload.get("script_text") if payload.get("script_text") is not None else None,
            "cover_prompt": payload.get("cover_prompt") if payload.get("cover_prompt") is not None else None,
            "cover_asset_id": payload.get("cover_asset_id") if payload.get("cover_asset_id") is not None else None,
            "hook": str(payload.get("hook") or "").strip(),
            "cover_text": str(payload.get("cover_text") or "").strip(),
            "honesty_limits": [str(x).strip() for x in (payload.get("honesty_limits") or []) if str(x).strip()],
            "target_duration_sec": payload.get("target_duration_sec") or None,
            "assignee_role": assignee_role,
            "status": "open",
            "version": 1,
            "created_by": actor_role,
            "created_at": now,
            "updated_at": now,
            "claim": None,
            "deliverables": [],
            "signature": None,
            "thread": [],
            "audit": [],
        }
        _audit(task, actor_role, "", "open", f"Created {kind} task for {assignee_role}")
        store["tasks"].append(task)
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def get_task(task_id: str, *, tasks_path: str = DEFAULT_TASKS_PATH) -> Dict[str, Any]:
    with _LOCK:
        store = _read_store(tasks_path)
        if _release_expired_leases_locked(store):
            _write_store(tasks_path, store)
            _notify_change_locked()
        return dict(_find_task(store, task_id))


def list_tasks(
    *,
    assignee_role: Optional[str] = None,
    status: Optional[str] = None,
    reel_id: Optional[str] = None,
    channel_id: Optional[str] = None,
    since: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 50,
    wait_sec: float = 0.0,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    lim = max(1, min(200, int(limit or 50)))
    wait_clamped = max(0.0, min(25.0, float(wait_sec or 0.0)))

    def _query_locked(store: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        if _release_expired_leases_locked(store):
            _write_store(tasks_path, store)
        items = list(store["tasks"])
        # Sort deterministically by ULID ascending (chronological) for cursor paging
        items.sort(key=lambda t: str(t.get("id") or ""))
        if channel_id and str(channel_id).strip().lower() not in ("all", "*"):
            fcid = str(channel_id).strip().lower()
            items = [t for t in items if (str(t.get("channel_id") or "taaraf").strip().lower() or "taaraf") == fcid]
        if assignee_role:
            ar = normalize_role(assignee_role)
            items = [t for t in items if normalize_role(t.get("assignee_role") or "") == ar]
        if status:
            st = str(status).strip().lower()
            items = [t for t in items if str(t.get("status") or "").lower() == st]
        if reel_id:
            rid = str(reel_id).strip()
            items = [t for t in items if str(t.get("reel_id") or "") == rid]
        if since:
            s_dt = _parse_iso(since)
            if s_dt:
                items = [
                    t for t in items
                    if (_parse_iso(t.get("updated_at") or "") or datetime.min.replace(tzinfo=timezone.utc)) > s_dt
                ]
        if cursor:
            try:
                cur_id = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
                items = [t for t in items if str(t.get("id") or "") > cur_id]
            except Exception:
                pass
        page = items[:lim]
        next_cursor = None
        if len(items) > lim and page:
            next_cursor = base64.urlsafe_b64encode(str(page[-1]["id"]).encode("utf-8")).decode("ascii")
        return page, next_cursor

    with _CHANGE_COND:
        start_seq = _CHANGE_SEQ
        store = _read_store(tasks_path)
        page, next_cursor = _query_locked(store)
        if not page and wait_clamped > 0.0:
            deadline = time.monotonic() + wait_clamped
            while _CHANGE_SEQ == start_seq:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                _CHANGE_COND.wait(timeout=remaining)
            store = _read_store(tasks_path)
            page, next_cursor = _query_locked(store)
        all_tasks = store["tasks"]

    # Compact per-agent summary for minimal tracking UI
    agents_summary: Dict[str, Dict[str, int]] = {
        r: {"open": 0, "claimed": 0, "delivered": 0, "returned": 0, "signed_done": 0}
        for r in VALID_ASSIGNEE_ROLES
    }
    for t in all_tasks:
        ar = normalize_role(t.get("assignee_role") or "")
        st = str(t.get("status") or "")
        if ar in agents_summary and st in agents_summary[ar]:
            agents_summary[ar][st] += 1

    return {
        "tasks": page,
        "count": len(page),
        "total_count": len(all_tasks),
        "next_cursor": next_cursor,
        "agents": agents_summary,
    }


def update_task(
    task_id: str,
    patch: Dict[str, Any],
    *,
    actor_role: str,
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        task = _find_task(store, task_id)
        if task["status"] in IMMUTABLE_STATUSES:
            raise AgentTaskError("TASK_IMMUTABLE", f"Task is '{task['status']}' and immutable.", status_code=409)
        actor_role = normalize_role(actor_role)
        if actor_role != "mohamed" and actor_role != normalize_role(task.get("created_by")):
            raise AgentTaskError("ROLE_FORBIDDEN", "Only task creator or Mohamed can PATCH this task.", status_code=403)
        old_status = task["status"]
        for field in ("title", "topic", "hook", "cover_text", "cover_prompt", "cover_asset_id", "honesty_limits", "target_duration_sec", "reel_id"):
            if field in patch:
                task[field] = patch[field]
        _bump(task)
        _audit(task, actor_role, old_status, task["status"], "Updated task fields")
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def claim_task(
    task_id: str,
    *,
    actor_role: str,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    actor_role = assert_role(actor_role, ("instinct", "gemini", "muse", "mohamed"), "claim_task")
    lease_sec = max(60, min(6 * 3600, int(lease_seconds or DEFAULT_LEASE_SECONDS)))
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        _release_expired_leases_locked(store)
        task = _find_task(store, task_id)
        if task["status"] in IMMUTABLE_STATUSES:
            raise AgentTaskError("TASK_IMMUTABLE", f"Task is '{task['status']}' and immutable.", status_code=409)
        if actor_role != "mohamed" and task.get("assignee_role") and normalize_role(task["assignee_role"]) != actor_role:
            raise AgentTaskError("ROLE_FORBIDDEN", f"Task is assigned to '{normalize_role(task['assignee_role'])}', not '{actor_role}'.", status_code=403)
        existing = task.get("claim")
        if isinstance(existing, dict) and existing.get("by"):
            if normalize_role(existing.get("by")) != actor_role and actor_role != "mohamed":
                raise AgentTaskError(
                    "TASK_ALREADY_CLAIMED",
                    f"Task already claimed by '{existing['by']}' until {existing.get('lease_expires_at')}.",
                    status_code=409,
                    extra={"claimed_by": existing["by"], "lease_expires_at": existing.get("lease_expires_at")},
                )
        old_status = task["status"]
        now_dt = _now_utc()
        exp_iso = _now_iso(now_dt + timedelta(seconds=lease_sec))
        task["claim"] = {"by": actor_role, "at": _now_iso(now_dt), "lease_expires_at": exp_iso}
        task["status"] = "claimed"
        _bump(task)
        _audit(task, actor_role, old_status, "claimed", f"Claimed (lease until {exp_iso})")
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def deliver_task(
    task_id: str,
    *,
    actor_role: str,
    script_text: Optional[str] = None,
    deliverables: Optional[List[Dict[str, Any]]] = None,
    binary_content: Optional[bytes] = None,
    binary_ext: str = ".wav",
    binary_type: str = "vo_audio",
    duration_sec: Optional[float] = None,
    note: str = "",
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
    assets_dir: str = DEFAULT_ASSETS_DIR,
) -> Dict[str, Any]:
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        task = _find_task(store, task_id)
        if task["status"] in IMMUTABLE_STATUSES:
            raise AgentTaskError("TASK_IMMUTABLE", f"Task is '{task['status']}' and immutable.", status_code=409)
        kind = str(task.get("kind") or "")
        actor_role = normalize_role(actor_role)
        # Strict role boundaries by task kind
        if kind == "voice":
            assert_role(actor_role, ("instinct", "mohamed"), "deliver voice task")
        elif kind in ("cover", "visual"):
            assert_role(actor_role, ("muse", "mohamed"), f"deliver {kind} task")
        elif kind in ("review", "research"):
            assert_role(actor_role, ("gemini", "muse", "mohamed"), f"deliver {kind} task")
        elif kind == "montage":
            assert_role(actor_role, ("muse", "instinct", "gemini", "mohamed"), "deliver montage task")

        old_status = task["status"]
        if script_text is not None:
            task["script_text"] = str(script_text)
            task.setdefault("deliverables", []).append({
                "asset_id": f"scr_{_sha256_text(script_text)[:12]}",
                "type": "script",
                "sha256": _sha256_text(script_text),
            })
        if binary_content is not None:
            meta = _save_binary_asset(binary_content, binary_ext, assets_dir=assets_dir)
            d_item: Dict[str, Any] = {
                "asset_id": meta["asset_id"],
                "type": binary_type,
                "sha256": meta["sha256"],
                "filename": meta["filename"],
            }
            if duration_sec is not None:
                d_item["duration_sec"] = round(float(duration_sec), 3)
            task.setdefault("deliverables", []).append(d_item)
        for d in (deliverables or []):
            if isinstance(d, dict):
                task.setdefault("deliverables", []).append(dict(d))

        if note:
            task.setdefault("thread", []).append({
                "id": _new_ulid(),
                "by": actor_role,
                "at": _now_iso(),
                "kind": "note",
                "text": str(note).strip()[:2000],
            })
        task["status"] = "delivered"
        _bump(task)
        _audit(task, actor_role, old_status, "delivered", note or "Delivered work")
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def sign_task(
    task_id: str,
    *,
    actor_role: str,
    verdict: str,
    version_signed: Optional[int] = None,
    note: str = "",
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    v = str(verdict or "").strip().lower()
    if v not in ("done", "failed"):
        raise AgentTaskError("INVALID_VERDICT", "verdict must be 'done' or 'failed'.")
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        task = _find_task(store, task_id)
        if task["status"] in IMMUTABLE_STATUSES:
            raise AgentTaskError("TASK_IMMUTABLE", f"Task is '{task['status']}' and immutable.", status_code=409)
        actor_role = normalize_role(actor_role)
        if actor_role != "mohamed" and task.get("assignee_role") and normalize_role(task["assignee_role"]) != actor_role:
            raise AgentTaskError("ROLE_FORBIDDEN", f"Only '{normalize_role(task['assignee_role'])}' or Mohamed may sign this task.", status_code=403)
        cur_ver = int(task.get("version") or 1)
        if version_signed is not None and int(version_signed) != cur_ver:
            raise AgentTaskError(
                "VERSION_CONFLICT",
                f"Expected version {cur_ver} but version_signed was {version_signed}. Re-poll before signing.",
                status_code=409,
                extra={"current_version": cur_ver, "version_signed": int(version_signed)},
            )
        old_status = task["status"]
        new_status = "signed_done" if v == "done" else "signed_failed"
        task["signature"] = {
            "by": actor_role,
            "verdict": v,
            "at": _now_iso(),
            "note": str(note or "").strip()[:2000],
            "version_signed": cur_ver,
        }
        task["status"] = new_status
        _bump(task)
        _audit(task, actor_role, old_status, new_status, note or f"Signed {v}")
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def return_task(
    task_id: str,
    *,
    actor_role: str,
    note: str,
    release_claim: bool = False,
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    assert_role(actor_role, ("muse", "gemini", "mohamed"), "return_task")
    msg = str(note or "").strip()
    if not msg:
        raise AgentTaskError("NOTE_REQUIRED", "A return note explaining what is missing is required.")
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        task = _find_task(store, task_id)
        if task["status"] in IMMUTABLE_STATUSES:
            raise AgentTaskError("TASK_IMMUTABLE", f"Task is '{task['status']}' and immutable.", status_code=409)
        old_status = task["status"]
        task["status"] = "returned"
        if release_claim:
            task["claim"] = None
        task.setdefault("thread", []).append({
            "id": _new_ulid(),
            "by": actor_role,
            "at": _now_iso(),
            "kind": "return",
            "text": msg[:2000],
        })
        _bump(task)
        _audit(task, actor_role, old_status, "returned", msg)
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def append_thread(
    task_id: str,
    *,
    actor_role: str,
    text: str,
    kind: str = "note",
    idem_key: Optional[str] = None,
    attach_to_tester_reviews: bool = False,
    reels_dir: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    assert_role(actor_role, VALID_ROLES, "append_thread")
    k = str(kind or "note").strip().lower()
    if k not in VALID_THREAD_KINDS:
        k = "note"
    msg = str(text or "").strip()
    if not msg:
        raise AgentTaskError("TEXT_REQUIRED", "Thread message text is required.")
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        task = _find_task(store, task_id)
        entry = {
            "id": _new_ulid(),
            "by": actor_role,
            "at": _now_iso(),
            "kind": k,
            "text": msg[:2000],
        }
        task.setdefault("thread", []).append(entry)
        _bump(task)
        _audit(task, actor_role, task["status"], task["status"], f"Thread ({k}): {msg[:80]}")
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        reel_id = task.get("reel_id")

    if attach_to_tester_reviews and reel_id and actor_role in ("gemini", "muse", "mohamed"):
        try:
            import tester_reviews as _tr
            _tr.save_tester_review(
                str(reel_id),
                {
                    "tester": actor_role,
                    "verdict": "needs_changes" if k == "return" else "ok",
                    "notes": msg,
                    "source": f"agent_task:{task_id}",
                },
                reels_dir=reels_dir,
            )
        except Exception:
            pass
    return dict(task)


def cancel_task(
    task_id: str,
    *,
    actor_role: str,
    reason: str = "",
    idem_key: Optional[str] = None,
    tasks_path: str = DEFAULT_TASKS_PATH,
) -> Dict[str, Any]:
    with _LOCK:
        store = _read_store(tasks_path)
        replayed = _check_idem(store, idem_key)
        if replayed is not None:
            return replayed
        task = _find_task(store, task_id)
        actor_role = normalize_role(actor_role)
        if actor_role != "mohamed" and actor_role != normalize_role(task.get("created_by")):
            raise AgentTaskError("ROLE_FORBIDDEN", "Only creator or Mohamed can cancel this task.", status_code=403)
        if task["status"] in IMMUTABLE_STATUSES:
            raise AgentTaskError("TASK_IMMUTABLE", f"Task is '{task['status']}' and immutable.", status_code=409)
        old_status = task["status"]
        task["status"] = "cancelled"
        task["claim"] = None
        _bump(task)
        _audit(task, actor_role, old_status, "cancelled", reason or "Cancelled")
        _save_idem(store, idem_key, task)
        _write_store(tasks_path, store)
        _notify_change_locked()
        return dict(task)


def count_open_tasks_for_reel(reel_id: str, *, tasks_path: str = DEFAULT_TASKS_PATH) -> int:
    if not reel_id:
        return 0
    with _LOCK:
        store = _read_store(tasks_path)
    return sum(
        1
        for t in store["tasks"]
        if t.get("reel_id") == reel_id and t.get("status") not in IMMUTABLE_STATUSES
    )
