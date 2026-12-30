#!/usr/bin/env python3
"""
Publisher-Only Reels & Shorts Studio Server (FastAPI + Uvicorn).
Run:
  python3 server.py
"""
import asyncio
import json
import logging
import os
import re
import secrets
import sys
import uuid
from datetime import datetime, timezone

os.environ.pop("NODE_CHANNEL_FD", None)
os.environ.pop("NODE_CHANNEL_SERIALIZATION_MODE", None)

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

# Load .env if present
ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.isfile(ENV_PATH):
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    try:
        mode = os.stat(ENV_PATH).st_mode & 0o777
        if mode & 0o077:
            os.chmod(ENV_PATH, 0o600)
            print(f"[security] restricted {ENV_PATH} to 0600", file=sys.stderr)
    except OSError:
        pass

os.environ.setdefault("YOUTUBE_PYTHON", sys.executable)

import api_keys as _ak
import channels as _ch
import platform_ops
import rate_limit
import reel_store
import reels_session
from reels_oauth import (
    router as oauth_router,
    validate_access_token,
    www_authenticate_header,
)
from reels_routes import UploadTooLarge, router as reels_router
from uploads_routes import router as uploads_router

API_KEY = os.environ.get("REELS_API_KEY", "CHANGE_ME_API_KEY")
HOST = os.environ.get("REELS_HOST", "0.0.0.0")
PORT = int(os.environ.get("REELS_PORT", "8000"))

INSECURE_API_KEYS = {"", "CHANGE_ME", "CHANGE_ME_API_KEY", "CHANGE_ME_TO_A_STRONG_KEY"}
if API_KEY in INSECURE_API_KEYS:
    print("[security] REELS_API_KEY is missing or still the placeholder; refusing to start.", file=sys.stderr)
    sys.exit(1)
if len(API_KEY) < 24:
    print("[security] REELS_API_KEY is short; use at least 24 random characters.", file=sys.stderr)

BOOT_ID = uuid.uuid4().hex
STARTED_AT = datetime.now(timezone.utc).isoformat()

app = FastAPI(title="Reels Studio Publisher")

_QUERY_SECRET_RE = re.compile(
    r"(?i)\b(api_?key|access_token|refresh_token|id_token)=([^&\s\"']+)"
)


class _RedactQuerySecrets(logging.Filter):
    def filter(self, record):
        if record.args:
            try:
                record.args = tuple(
                    _QUERY_SECRET_RE.sub(r"\1=[redacted]", arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            except (TypeError, ValueError):
                pass
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactQuerySecrets())


@app.exception_handler(UploadTooLarge)
async def upload_too_large_handler(request: Request, exc: UploadTooLarge):
    return JSONResponse({"error": str(exc)}, status_code=413)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    request.state.scoped_channel_id = None
    request.state.api_key_info = None
    request.state.allowed_channels = None

    if (
        request.method == "OPTIONS"
        or path in ("/health", "/")
        or path.startswith(("/.well-known/", "/oauth/", "/reels/public-tmp/"))
    ):
        return await call_next(request)

    is_reels_html = (
        (path in ("/reels", "/reels/"))
        and request.method in ("GET", "HEAD")
    )
    is_uploads_html = (
        path in ("/uploads", "/uploads/", "/upload", "/upload/")
        and request.method in ("GET", "HEAD")
    )
    if is_reels_html or is_uploads_html:
        return await call_next(request)

    auth_header = (request.headers.get("Authorization") or "").strip()
    is_bearer = auth_header.lower().startswith("bearer ")
    bearer = auth_header[7:].strip() if is_bearer else ""
    raw_auth = "" if is_bearer else auth_header
    x_api_key = (request.headers.get("X-Api-Key") or request.headers.get("x-api-key") or "").strip()

    # Master key
    if any(
        candidate and secrets.compare_digest(candidate.encode("utf-8"), API_KEY.encode("utf-8"))
        for candidate in (raw_auth, x_api_key, bearer)
    ):
        request.state.agent_role = "mohamed"
        request.state.api_key_info = _ak.master_key_info()
        return await call_next(request)

    # Scoped agent keys (rsk_...)
    for candidate in (bearer, x_api_key, raw_auth):
        if not candidate or not candidate.startswith(_ak.KEY_PREFIX):
            continue
        key_info = _ak.resolve_key(candidate)
        if not key_info:
            continue

        allowed_chs = _ak.allowed_channels_for_key(key_info)
        single_cid = allowed_chs[0] if (allowed_chs is not None and len(allowed_chs) == 1) else None
        request.state.api_key_info = key_info
        request.state.agent_role = f"key:{key_info['key_id']}"
        request.state.allowed_channels = allowed_chs
        request.state.scoped_channel_id = single_cid

        req_scope = _ak.required_scope_for_request(request.method, path)
        if req_scope == "__owner__":
            return JSONResponse(
                {
                    "error": f"OWNER_KEY_REQUIRED: scoped key '{key_info['key_id']}' may not access '{path}'.",
                    "error_code": "OWNER_KEY_REQUIRED",
                },
                status_code=403,
            )
        if req_scope and not _ak.has_scope(key_info, req_scope):
            return JSONResponse(
                {
                    "error": f"SCOPE_FORBIDDEN: key '{key_info['name']}' lacks required scope '{req_scope}' for {request.method} '{path}'.",
                    "error_code": "SCOPE_FORBIDDEN",
                    "required_scope": req_scope,
                },
                status_code=403,
            )

        # Channel allow-list enforcement on channel and cover file paths
        if allowed_chs is not None:
            if path.startswith("/reels/api/channels/"):
                parts = [p.strip().lower() for p in path[len("/reels/api/channels/"):].split("/") if p]
                target_cid = parts[0] if parts else ""
                if target_cid and not _ak.has_channel_access(key_info, target_cid):
                    return JSONResponse(
                        {
                            "error": f"CHANNEL_FORBIDDEN: key '{key_info['name']}' may not access channel '{target_cid}'.",
                            "error_code": "CHANNEL_FORBIDDEN",
                        },
                        status_code=403,
                    )
            elif path.startswith("/reels/files/"):
                parts = path[len("/reels/files/"):].split("/")
                target_reel = parts[0].strip() if parts else ""
                if target_reel:
                    try:
                        mpath = os.path.join(reel_store.reel_dir(target_reel), "metadata.json")
                    except ValueError:
                        mpath = ""
                    reel_cid = _ch.DEFAULT_CHANNEL_ID
                    if mpath and os.path.isfile(mpath):
                        try:
                            with open(mpath, "r", encoding="utf-8") as _mf:
                                reel_cid = str((json.load(_mf) or {}).get("channel_id") or _ch.DEFAULT_CHANNEL_ID).strip().lower()
                        except Exception:
                            reel_cid = _ch.DEFAULT_CHANNEL_ID
                    if not _ak.has_channel_access(key_info, reel_cid):
                        return JSONResponse(
                            {
                                "error": f"CHANNEL_FORBIDDEN: reel '{target_reel}' belongs to channel '{reel_cid}'.",
                                "error_code": "CHANNEL_FORBIDDEN",
                            },
                            status_code=403,
                        )
        return await call_next(request)

    # Browser media cookie (cover images & owner-only /uploads/files/*)
    if (path.startswith("/reels/files/") or path.startswith("/uploads/files/")) and request.method in ("GET", "HEAD"):
        session_cookie = request.cookies.get(reels_session.COOKIE_NAME)
        if reels_session.valid(API_KEY, session_cookie):
            return await call_next(request)

    # OAuth 2.1 bearer tokens (MCP endpoint only)
    if path.rstrip("/") == "/reels/mcp" and bearer and validate_access_token(bearer):
        request.state.agent_role = "mohamed"
        request.state.api_key_info = _ak.master_key_info()
        return await call_next(request)

    # Rate-limit wrong credentials
    had_credential = bool(raw_auth or x_api_key or bearer)
    if had_credential and not rate_limit.allow("auth-fail", rate_limit.client_ip(request), 30, 300):
        return Response(
            content='{"error":{"message":"Too many failed attempts","code":429}}',
            status_code=429,
            media_type="application/json",
            headers={"Retry-After": "300"},
        )

    headers = {}
    if path.rstrip("/") == "/reels/mcp":
        headers["WWW-Authenticate"] = www_authenticate_header()
        content = '{"jsonrpc":"2.0","id":null,"error":{"code":-32001,"message":"Unauthorized"}}'
    else:
        content = '{"error":{"message":"Invalid API Key","code":401}}'
    return Response(content=content, status_code=401, media_type="application/json", headers=headers)


@app.get("/health")
async def health():
    import reels_routes as _rr

    return {
        "status": "ok",
        "service": "reels-studio",
        "mode": "publisher_only",
        "boot_id": BOOT_ID,
        "started_at": STARTED_AT,
        "capabilities_version": _rr.STUDIO_VERSION,
        "mcp_tool_count": len(_rr.MCP_TOOLS_SPEC),
    }


@app.get("/")
async def root():
    return RedirectResponse(url="/reels")


app.include_router(oauth_router)
app.include_router(reels_router)
app.include_router(uploads_router)


@app.on_event("startup")
async def _start_ig_scheduler():
    async def _ig_loop():
        while True:
            try:
                await asyncio.to_thread(platform_ops.process_due_instagram_schedules)
            except Exception as exc:
                logging.getLogger("uvicorn.error").warning("IG scheduler error: %s", exc)
            await asyncio.sleep(60)

    asyncio.create_task(_ig_loop())


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
