"""Stateless signed session cookie for protected media.

Media tags (<img>/<video>/<audio>) cannot send an X-Api-Key header.  Instead of
putting the API key in the URL, the browser exchanges the key once for an
HttpOnly session cookie signed with a key derived from REELS_API_KEY.  The
cookie is accepted only for GET /reels/files/*, never for API/MCP calls.
"""

import hashlib
import hmac
import os
import time
from typing import Optional, Tuple

COOKIE_NAME = "reels_session"
COOKIE_PATH = "/"
TTL = int(os.environ.get("REELS_SESSION_TTL_SECONDS", str(7 * 24 * 3600)))


def _api_key() -> str:
    return (os.environ.get("REELS_API_KEY") or "").strip()


def _secret(api_key: str) -> bytes:
    return hashlib.sha256(("reels-media-session:" + api_key).encode("utf-8")).digest()


def make(api_key: str) -> Tuple[str, int]:
    exp = int(time.time()) + TTL
    payload = str(exp)
    sig = hmac.new(_secret(api_key), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}", TTL


def valid(api_key: str, value: Optional[str]) -> bool:
    if not api_key or not value:
        return False
    try:
        exp_text, signature = str(value).split(".", 1)
        exp = int(exp_text)
    except (TypeError, ValueError):
        return False
    if exp <= int(time.time()):
        return False
    expected = hmac.new(_secret(api_key), exp_text.encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def cookie_secure(request) -> bool:
    override = (os.environ.get("REELS_COOKIE_SECURE") or "").strip().lower()
    if override in ("0", "false", "no", "off"):
        return False
    if override in ("1", "true", "yes", "on"):
        return True
    host_header = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    host = host_header.split(",")[0].split(":")[0].strip().lower()
    if host in ("localhost", "127.0.0.1", "testserver", "::1"):
        return False
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
    proto = proto.split(",")[0].strip().lower()
    if proto == "https":
        return True
    # Apache does not set X-Forwarded-Proto for every vhost, so fall back to
    # the configured public origin (mirrors reels_oauth's default).
    public = (os.environ.get("REELS_PUBLIC_BASE_URL") or "https://co.undo.it").strip()
    return public.startswith("https")


def set_cookie(response, request, api_key: str) -> None:
    value, ttl = make(api_key)
    response.set_cookie(
        COOKIE_NAME,
        value,
        max_age=ttl,
        httponly=True,
        secure=cookie_secure(request),
        samesite="lax",
        path=COOKIE_PATH,
    )


def clear_cookie(response) -> None:
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    response.delete_cookie(COOKIE_NAME, path="/reels")
