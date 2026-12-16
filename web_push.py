"""Web Push notification manager (VAPID + pywebpush) for Taaraf Studio.

Persists auto-generated VAPID keys & event preferences in ``data/push_config.json``
and browser PushSubscription records in ``data/push_subscriptions.json`` (both 0600).
Dispatches notifications asynchronously on a background thread pool so HTTP/MCP
handlers and queue workers are never blocked.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
import os
import threading
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.abspath(
    os.environ.get("REELS_PUSH_CONFIG_PATH") or os.path.join(BASE_DIR, "data", "push_config.json")
)
DEFAULT_SUBS_PATH = os.path.abspath(
    os.environ.get("REELS_PUSH_SUBS_PATH") or os.path.join(BASE_DIR, "data", "push_subscriptions.json")
)

DEFAULT_EVENTS: Dict[str, bool] = {
    "job_queued": True,
    "reel_created": True,
    "job_finished": False,
    "job_failed": False,
}

logger = logging.getLogger("uvicorn.error")


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _atomic_write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _default_vapid_subject() -> str:
    env_sub = (os.environ.get("REELS_VAPID_SUBJECT") or "").strip()
    if env_sub:
        return env_sub
    base = (os.environ.get("REELS_PUBLIC_BASE_URL") or "").strip()
    if base.startswith("https://"):
        return base
    return "mailto:studio@localhost"


def _generate_vapid_keypair() -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid02

    vapid = Vapid02()
    vapid.generate_keys()
    raw_pub = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    pub_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")
    priv_pem = vapid.private_pem().decode("ascii")
    return pub_b64, priv_pem


def _default_sender(
    subscription_info: Dict[str, Any],
    data: str,
    vapid_private_key: Any,
    vapid_claims: Dict[str, Any],
    timeout: float = 10.0,
) -> Any:
    from py_vapid import Vapid02
    from pywebpush import webpush

    key_obj = (
        Vapid02.from_pem(vapid_private_key.encode("ascii"))
        if isinstance(vapid_private_key, str) and "BEGIN " in vapid_private_key
        else vapid_private_key
    )
    return webpush(
        subscription_info=subscription_info,
        data=data,
        vapid_private_key=key_obj,
        vapid_claims=vapid_claims,
        timeout=timeout,
        ttl=300,
    )


def _extract_http_status(exc: Exception) -> Optional[int]:
    resp = getattr(exc, "response", None)
    if resp is not None:
        code = getattr(resp, "status_code", None)
        if isinstance(code, int):
            return code
    return None


class WebPushManager:
    def __init__(
        self,
        config_path: str = DEFAULT_CONFIG_PATH,
        subs_path: str = DEFAULT_SUBS_PATH,
        sender: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._config_path = config_path
        self._subs_path = subs_path
        self._sender = sender or _default_sender
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webpush")
        self._config: Optional[Dict[str, Any]] = None
        self._subs: Optional[Dict[str, Dict[str, Any]]] = None

    def _is_available(self) -> bool:
        if self._sender is not _default_sender:
            return True
        try:
            import pywebpush  # noqa: F401
            import py_vapid  # noqa: F401
            return True
        except ImportError:
            return False

    def _ensure_config(self) -> Dict[str, Any]:
        with self._lock:
            if self._config is not None:
                return self._config
            cfg: Dict[str, Any] = {}
            if os.path.isfile(self._config_path):
                try:
                    with open(self._config_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        cfg = loaded
                except Exception as exc:
                    logger.warning("Failed to load push config %s: %s", self._config_path, exc)

            dirty = False
            if not cfg.get("vapid_public_key") or not cfg.get("vapid_private_pem"):
                pub, priv = _generate_vapid_keypair()
                cfg["vapid_public_key"] = pub
                cfg["vapid_private_pem"] = priv
                cfg.setdefault("created_at", _now_iso())
                dirty = True

            events = dict(DEFAULT_EVENTS)
            saved_events = cfg.get("events")
            if isinstance(saved_events, dict):
                for k in DEFAULT_EVENTS:
                    if k in saved_events:
                        events[k] = bool(saved_events[k])
            if cfg.get("events") != events:
                cfg["events"] = events
                dirty = True

            if dirty or not os.path.isfile(self._config_path):
                _atomic_write_json(self._config_path, cfg)

            self._config = cfg
            return cfg

    def _ensure_subs(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            if self._subs is not None:
                return self._subs
            subs: Dict[str, Dict[str, Any]] = {}
            if os.path.isfile(self._subs_path):
                try:
                    with open(self._subs_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    items = loaded.get("subscriptions") if isinstance(loaded, dict) else loaded
                    if isinstance(items, list):
                        for item in items:
                            if isinstance(item, dict) and item.get("endpoint"):
                                subs[str(item["endpoint"])] = item
                except Exception as exc:
                    logger.warning("Failed to load push subscriptions %s: %s", self._subs_path, exc)
            self._subs = subs
            return subs

    def _save_subs(self) -> None:
        with self._lock:
            subs = self._ensure_subs()
            _atomic_write_json(self._subs_path, {"subscriptions": list(subs.values())})

    def get_status(self) -> Dict[str, Any]:
        if not self._is_available():
            return {
                "enabled": False,
                "error": "pywebpush is not installed",
                "vapid_public_key": "",
                "subscription_count": 0,
                "events": dict(DEFAULT_EVENTS),
            }
        with self._lock:
            cfg = self._ensure_config()
            subs = self._ensure_subs()
            return {
                "enabled": True,
                "vapid_public_key": cfg["vapid_public_key"],
                "subscription_count": len(subs),
                "events": dict(cfg["events"]),
            }

    def subscribe(self, sub: Dict[str, Any], user_agent: str = "") -> Dict[str, Any]:
        if not isinstance(sub, dict):
            raise ValueError("Subscription payload must be an object")
        endpoint = str(sub.get("endpoint") or "").strip()
        parsed = urlparse(endpoint)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            raise ValueError("Invalid push subscription endpoint")
        keys = sub.get("keys")
        if not isinstance(keys, dict):
            raise ValueError("Missing push subscription keys")
        p256dh = str(keys.get("p256dh") or "").strip()
        auth = str(keys.get("auth") or "").strip()
        if not p256dh or not auth:
            raise ValueError("Push subscription keys.p256dh and keys.auth are required")

        with self._lock:
            self._ensure_config()
            subs = self._ensure_subs()
            now = _now_iso()
            existing = subs.get(endpoint)
            subs[endpoint] = {
                "endpoint": endpoint,
                "keys": {"p256dh": p256dh, "auth": auth},
                "user_agent": str(user_agent or "")[:200],
                "created_at": existing.get("created_at", now) if existing else now,
                "updated_at": now,
            }
            self._save_subs()
            return {"status": "subscribed", "subscription_count": len(subs)}

    def unsubscribe(self, endpoint: str) -> Dict[str, Any]:
        ep = str(endpoint or "").strip()
        with self._lock:
            subs = self._ensure_subs()
            removed = subs.pop(ep, None) is not None
            if removed:
                self._save_subs()
            return {"status": "unsubscribed", "removed": removed, "subscription_count": len(subs)}

    def update_events(self, events: Dict[str, Any]) -> Dict[str, bool]:
        if not isinstance(events, dict):
            raise ValueError("events must be an object")
        with self._lock:
            cfg = self._ensure_config()
            cur = dict(cfg["events"])
            for key in DEFAULT_EVENTS:
                if key in events:
                    cur[key] = bool(events[key])
            cfg["events"] = cur
            _atomic_write_json(self._config_path, cfg)
            return dict(cur)

    def _send_to_targets(
        self,
        targets: List[Dict[str, Any]],
        payload: Dict[str, Any],
    ) -> Dict[str, int]:
        if not targets:
            return {"total": 0, "sent": 0, "failed": 0, "pruned": 0}
        with self._lock:
            cfg = self._ensure_config()
            priv_pem = cfg["vapid_private_pem"]

        data_str = json.dumps(payload, ensure_ascii=False)
        claims = {"sub": _default_vapid_subject()}
        sent = 0
        failed = 0
        pruned_endpoints: List[str] = []

        for sub in targets:
            sub_info = {"endpoint": sub["endpoint"], "keys": sub["keys"]}
            try:
                self._sender(
                    subscription_info=sub_info,
                    data=data_str,
                    vapid_private_key=priv_pem,
                    vapid_claims=claims,
                    timeout=10.0,
                )
                sent += 1
            except Exception as exc:
                status_code = _extract_http_status(exc)
                if status_code in (404, 410):
                    pruned_endpoints.append(sub["endpoint"])
                else:
                    failed += 1
                    logger.warning(
                        "Web push delivery failed (status=%s, endpoint=%s...): %s",
                        status_code,
                        sub["endpoint"][:48],
                        exc,
                    )

        if pruned_endpoints:
            with self._lock:
                subs = self._ensure_subs()
                changed = False
                for ep in pruned_endpoints:
                    if subs.pop(ep, None) is not None:
                        changed = True
                if changed:
                    self._save_subs()

        return {
            "total": len(targets),
            "sent": sent,
            "failed": failed,
            "pruned": len(pruned_endpoints),
        }

    def dispatch_sync(
        self,
        event_type: str,
        title: str,
        body: str,
        url: str = "/reels",
        tag: str = "",
        force: bool = False,
        endpoint: Optional[str] = None,
    ) -> Dict[str, int]:
        if not self._is_available():
            return {"total": 0, "sent": 0, "failed": 0, "pruned": 0}
        with self._lock:
            cfg = self._ensure_config()
            if not force and not cfg["events"].get(event_type, False):
                return {"total": 0, "sent": 0, "failed": 0, "pruned": 0}
            subs = self._ensure_subs()
            if endpoint:
                target = subs.get(endpoint)
                targets = [dict(target)] if target else []
            else:
                targets = [dict(s) for s in subs.values()]

        if not targets:
            return {"total": 0, "sent": 0, "failed": 0, "pruned": 0}

        payload = {
            "title": str(title or "Taaraf Studio"),
            "body": str(body or ""),
            "url": str(url or "/reels"),
            "tag": str(tag or event_type),
            "event": event_type,
            "icon": "/reels/ui/favicon.svg",
            "timestamp": _now_iso(),
        }
        return self._send_to_targets(targets, payload)

    def notify_event(
        self,
        event_type: str,
        title: str,
        body: str,
        url: str = "/reels",
        tag: str = "",
    ) -> None:
        """Fire-and-forget notification dispatch on background thread pool."""
        if not self._is_available():
            return
        with self._lock:
            cfg = self._ensure_config()
            if not cfg["events"].get(event_type, False):
                return
            subs = self._ensure_subs()
            if not subs:
                return
        try:
            self._executor.submit(self.dispatch_sync, event_type, title, body, url, tag, False, None)
        except Exception as exc:
            logger.warning("Failed to submit web push task: %s", exc)

    def send_test(self, endpoint: Optional[str] = None) -> Dict[str, int]:
        return self.dispatch_sync(
            event_type="test",
            title="Taaraf Studio",
            body="Push notifications are active on this device.",
            url="/reels/settings",
            tag="studio-push-test",
            force=True,
            endpoint=endpoint,
        )


push_manager = WebPushManager()


def notify_reel_created(
    reel_id: str,
    title: str = "",
    editor: str = "",
    fmt: str = "reel",
) -> None:
    label = title.strip() or reel_id
    kind = "video" if fmt == "long" else "reel"
    by = f" by {editor}" if editor else ""
    push_manager.notify_event(
        event_type="reel_created",
        title=f"New {kind} created",
        body=f"{label}{by}",
        url=f"/reels/{reel_id}",
        tag=f"reel-created-{reel_id}",
    )


def notify_job_event(event_type: str, job: Dict[str, Any]) -> None:
    jtype = str(job.get("type") or "job")
    lane = str(job.get("lane") or "")
    reel_id = str(job.get("reel_id") or "")
    label = str(job.get("title") or reel_id or "Studio job")
    url = f"/reels/{reel_id}" if reel_id else "/reels/queue"

    if event_type == "job_queued":
        pos = job.get("position")
        pos_str = f" (#{pos})" if pos and int(pos) > 1 else ""
        title = f"Job queued: {jtype}"
        body = f"{label} · {lane} lane{pos_str}" if lane else f"{label}{pos_str}"
    elif event_type == "job_finished":
        title = f"Job finished: {jtype}"
        body = f"{label} — {job.get('message') or 'Done'}"
    elif event_type == "job_failed":
        title = f"Job failed: {jtype}"
        body = f"{label} — {job.get('message') or 'Failed'}"
    else:
        return

    push_manager.notify_event(
        event_type=event_type,
        title=title,
        body=body,
        url=url,
        tag=f"job-{job.get('id') or reel_id}-{event_type}",
    )
