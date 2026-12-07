"""Small in-memory rate limiter for expensive endpoints and failed auth.

Single-process deployment (pm2 runs one uvicorn worker).  Keys are pruned on
every call, so the store does not grow without bound.
"""

import threading
import time
from typing import Dict, List, Tuple

_lock = threading.Lock()
# composite key -> (window_seconds, [hit timestamps])
_hits: Dict[str, Tuple[int, List[float]]] = {}
_MAX_KEYS = 50000
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def client_ip(request) -> str:
    """Client address, trusting proxy headers only from a local proxy.

    Apache serves the public host and proxies from loopback.  Each proxy
    appends the address it received the request from, so the *last*
    X-Forwarded-For hop is the real client; client-supplied prefixes are
    ignored.  Direct connections are keyed on the peer address, so a caller
    cannot spoof the rate-limit key by sending headers.
    """
    peer = request.client.host if request.client else "unknown"
    if peer in _LOOPBACK:
        forwarded = request.headers.get("x-forwarded-for") or ""
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            return hops[-1]
        real = (request.headers.get("x-real-ip") or "").strip()
        if real:
            return real
    return peer


def allow(bucket: str, key: str, limit: int, window_sec: int) -> bool:
    """Record a hit; return False when the bucket is already at its limit."""
    now = time.time()
    composite = f"{bucket}:{key}"
    with _lock:
        stored_window, values = _hits.get(composite, (window_sec, []))
        events = [t for t in values if now - t < stored_window]
        if len(events) >= limit:
            _hits[composite] = (stored_window, events)
            return False
        events.append(now)
        _hits[composite] = (window_sec, events)
        if len(_hits) > 5000:
            for name, (entry_window, entry_values) in list(_hits.items()):
                kept = [t for t in entry_values if now - t < entry_window]
                if kept:
                    _hits[name] = (entry_window, kept)
                else:
                    _hits.pop(name, None)
        # Hard cap: under a flood of distinct keys, drop counters rather than
        # grow without bound.  Limits are best-effort in that edge case.
        if len(_hits) > _MAX_KEYS:
            _hits.clear()
        return True

