#!/usr/bin/env python3
"""
Standalone Reels & Shorts Studio Server (FastAPI + Uvicorn).
Run:
  python3 server.py
"""
import os
import logging
import re
import secrets
import sys
import uuid
from datetime import datetime, timezone

# PM2 injects NODE_CHANNEL_FD / NODE_CHANNEL_SERIALIZATION_MODE when spawning
# Python; child Node processes (e.g. viedit CLI) inherit it with FD closed and
# abort with SIGABRT (-6) on exit.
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

from reels_routes import router as reels_router, UploadTooLarge
from uploads_routes import router as uploads_router
from montage_routes import router as montage_router
from reels_oauth import (
    router as oauth_router,
    validate_access_token,
    www_authenticate_header,
)
import rate_limit
import reels_session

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

app = FastAPI(title="Reels & Shorts Studio")

# Defense in depth: the API key is not accepted in query strings, but a stale
# client may still send one. Uvicorn's access log records the full path, so
# mask known secret-bearing parameters before they reach the log.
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


_MONTAGE_AGENT_ANALYSIS_RE = re.compile(r"^/montage/api/jobs/mt_[0-9a-f]{12}/analysis$")
_MONTAGE_AGENT_EDL_RE = re.compile(r"^/montage/api/jobs/mt_[0-9a-f]{12}/edl$")
_MONTAGE_MEDIA_PATH_RE = re.compile(r"^/montage/api/jobs/mt_[0-9a-f]{12}/files/")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    request.state.scoped_channel_id = None
    if (
        request.method == "OPTIONS"
        or path in ("/health", "/")
        or path.startswith(("/.well-known/", "/oauth/"))
    ):
        return await call_next(request)

    is_reels_html = (
        (path in ("/reels", "/videos") or path.startswith(("/reels/", "/videos/", "/static/templates/")))
        and not path.startswith(("/reels/api/", "/reels/files/"))
        and path.rstrip("/") != "/reels/mcp"
        and request.method in ("GET", "HEAD")
    )
    is_uploads_html = (
        path in ("/uploads", "/uploads/", "/upload", "/upload/")
        and request.method in ("GET", "HEAD")
    )
    is_montage_html = (
        path in ("/montage", "/montage/")
        and request.method in ("GET", "HEAD")
    )
    if is_reels_html or is_uploads_html or is_montage_html:
        return await call_next(request)

    auth_header = (request.headers.get("Authorization") or "").strip()
    is_bearer = auth_header.lower().startswith("bearer ")
    bearer = auth_header[7:].strip() if is_bearer else ""
    raw_auth = "" if is_bearer else auth_header
    x_api_key = (request.headers.get("X-Api-Key") or request.headers.get("x-api-key") or "").strip()

    api_key_candidates = (raw_auth, x_api_key, bearer)
    if any(
        candidate
        and secrets.compare_digest(candidate.encode("utf-8"), API_KEY.encode("utf-8"))
        for candidate in api_key_candidates
    ):
        request.state.agent_role = "mohamed"
        request.state.scoped_channel_id = None
        return await call_next(request)

    # Scoped per-channel API keys (chk_<channel_id>_...) restricted to one channel.
    for candidate in (bearer, x_api_key, raw_auth):
        if not candidate or not candidate.startswith("chk_"):
            continue
        import channels as _ch
        scoped_cid = _ch.resolve_channel_from_key(candidate)
        if scoped_cid:
            request.state.agent_role = f"channel:{scoped_cid}"
            request.state.scoped_channel_id = scoped_cid
            if (
                path in ("/uploads", "/uploads/")
                or path.startswith("/uploads/")
                or path == "/montage/api"
                or path.startswith("/montage/api/")
                or path == "/reels/api/session"
                or (path == "/reels/api/channels" and request.method != "GET")
                or path.startswith(("/reels/api/agent-tasks/keys", "/reels/api/push/", "/reels/api/migrate", "/reels/api/service/"))
                or path == "/reels/api/queue/clear"
                or path.startswith("/reels/api/settings/prompts")
            ):
                return JSONResponse(
                    {
                        "error": f"CHANNEL_FORBIDDEN: scoped '{scoped_cid}' key may not access '{path}'.",
                        "error_code": "CHANNEL_FORBIDDEN",
                    },
                    status_code=403,
                )
            if path.startswith("/reels/api/channels/"):
                parts = [p.strip().lower() for p in path[len("/reels/api/channels/"):].split("/") if p]
                target_cid = parts[0] if parts else ""
                if target_cid != scoped_cid:
                    return JSONResponse(
                        {
                            "error": f"CHANNEL_FORBIDDEN: scoped '{scoped_cid}' key may not access channel '{target_cid}'.",
                            "error_code": "CHANNEL_FORBIDDEN",
                        },
                        status_code=403,
                    )
                is_own_identity = (
                    len(parts) == 2
                    and parts[1] == "identity"
                    and request.method in ("GET", "HEAD", "PUT")
                )
                if not is_own_identity and (
                    request.method in ("PUT", "PATCH", "DELETE")
                    or any(seg in path for seg in ("/youtube/oauth/", "/youtube/token", "/keys"))
                ):
                    return JSONResponse(
                        {
                            "error": f"CHANNEL_FORBIDDEN: scoped '{scoped_cid}' key cannot modify channel settings or credentials.",
                            "error_code": "CHANNEL_FORBIDDEN",
                        },
                        status_code=403,
                    )
            if path.startswith("/channels/"):
                parts = [p.strip().lower() for p in path[len("/channels/"):].split("/") if p]
                target_cid = parts[0] if parts else ""
                is_own_identity = (
                    target_cid == scoped_cid
                    and len(parts) == 2
                    and parts[1] == "identity"
                    and request.method in ("GET", "HEAD", "PUT")
                )
                if not is_own_identity:
                    return JSONResponse(
                        {
                            "error": f"CHANNEL_FORBIDDEN: scoped '{scoped_cid}' key may not access '{path}'.",
                            "error_code": "CHANNEL_FORBIDDEN",
                        },
                        status_code=403,
                    )
            if path.startswith("/reels/files/"):
                parts = path[len("/reels/files/"):].split("/")
                target_reel = parts[0].strip() if parts else ""
                if target_reel == "handwriting":
                    job_id = parts[1].strip() if len(parts) > 1 else ""
                    if job_id:
                        import json as _json
                        import reels_routes as _rr
                        mpath = os.path.join(_rr.HANDWRITING_DIR, job_id, "meta.json")
                        job_cid = ""
                        if os.path.isfile(mpath):
                            try:
                                with open(mpath, "r", encoding="utf-8") as _mf:
                                    job_cid = str((_json.load(_mf) or {}).get("channel_id") or "").strip().lower()
                            except Exception:
                                job_cid = ""
                        if job_cid and job_cid != scoped_cid:
                            return JSONResponse(
                                {
                                    "error": f"CHANNEL_FORBIDDEN: handwriting job '{job_id}' belongs to channel '{job_cid}', not '{scoped_cid}'.",
                                    "error_code": "CHANNEL_FORBIDDEN",
                                },
                                status_code=403,
                            )
                elif target_reel:
                    import json as _json
                    import reels_routes as _rr
                    mpath = os.path.join(_rr._reel_dir(target_reel), "metadata.json")
                    reel_cid = _ch.DEFAULT_CHANNEL_ID
                    if os.path.isfile(mpath):
                        try:
                            with open(mpath, "r", encoding="utf-8") as _mf:
                                reel_cid = str((_json.load(_mf) or {}).get("channel_id") or _ch.DEFAULT_CHANNEL_ID).strip().lower()
                        except Exception:
                            reel_cid = _ch.DEFAULT_CHANNEL_ID
                    if reel_cid != scoped_cid:
                        return JSONResponse(
                            {
                                "error": f"CHANNEL_FORBIDDEN: reel '{target_reel}' belongs to channel '{reel_cid}', not '{scoped_cid}'.",
                                "error_code": "CHANNEL_FORBIDDEN",
                            },
                            status_code=403,
                        )
            return await call_next(request)

    # Scoped per-agent API keys (muse | instinct | gemini) issued by Mohamed, optionally channel-scoped.
    for candidate in (bearer, x_api_key, raw_auth):
        if not candidate:
            continue
        import agent_tasks as _at
        key_info = _at.resolve_key_info(candidate, master_key=API_KEY, keys_path=_at.DEFAULT_KEYS_PATH)
        if key_info:
            scoped_role = key_info["role"]
            request.state.agent_role = scoped_role
            request.state.scoped_channel_id = key_info.get("channel_id")
            if path.startswith("/reels/api/agent-tasks/keys"):
                return JSONResponse(
                    {
                        "error": f"ROLE_FORBIDDEN: scoped '{scoped_role}' key may not access '{path}'.",
                        "error_code": "ROLE_FORBIDDEN",
                    },
                    status_code=403,
                )
            if (
                path.startswith(("/reels/api/agent-tasks", "/reels/api/agent-chat", "/reels/api/coder-inbox"))
                or path.rstrip("/") == "/reels/mcp"
            ):
                return await call_next(request)
            if _MONTAGE_AGENT_ANALYSIS_RE.match(path) and request.method in ("GET", "HEAD"):
                return await call_next(request)
            if _MONTAGE_AGENT_EDL_RE.match(path) and request.method in ("GET", "HEAD", "PUT"):
                return await call_next(request)
            if scoped_role == "gemini" and "/tester-reviews" in path:
                return await call_next(request)
            return JSONResponse(
                {
                    "error": f"ROLE_FORBIDDEN: scoped '{scoped_role}' key may not access '{path}'.",
                    "error_code": "ROLE_FORBIDDEN",
                },
                status_code=403,
            )

    # Browser media tags use an HttpOnly signed session cookie instead of an
    # API key in the URL. The cookie is accepted only for reading protected
    # media, never for API/MCP calls.
    if (
        (
            path.startswith("/reels/files/")
            or path.startswith("/uploads/files/")
            or bool(_MONTAGE_MEDIA_PATH_RE.match(path))
        )
        and request.method in ("GET", "HEAD")
    ):
        session_cookie = request.cookies.get(reels_session.COOKIE_NAME)
        if reels_session.valid(API_KEY, session_cookie):
            return await call_next(request)

    # OAuth 2.1 bearer tokens (Gemini, Claude, etc.) are accepted only by the
    # remote MCP endpoint; all other API routes remain API-key only.
    if path.rstrip("/") == "/reels/mcp" and bearer and validate_access_token(bearer):
        return await call_next(request)

    # Rate-limit wrong credentials. Stale media cookies and requests with no
    # credentials do not count, so an expired session does not wedge the page.
    had_credential = bool(raw_auth or x_api_key or bearer)
    if had_credential and not rate_limit.allow(
        "auth-fail", rate_limit.client_ip(request), 30, 300
    ):
        return Response(
            content='{"error":{"message":"Too many failed attempts","code":429}}',
            status_code=429,
            media_type="application/json",
            headers={"Retry-After": "300"},
        )

    headers = {}
    is_mcp = path.rstrip("/") == "/reels/mcp"
    if is_mcp:
        headers["WWW-Authenticate"] = www_authenticate_header()
        content = '{"jsonrpc":"2.0","id":null,"error":{"code":-32001,"message":"Unauthorized"}}'
    else:
        content = '{"error":{"message":"Invalid API Key","code":401}}'
    return Response(
        content=content,
        status_code=401,
        media_type="application/json",
        headers=headers,
    )


@app.get("/health")
async def health():
    import chrome_overlay_renderer
    import reels_routes as _rr
    import snippet_catalog

    return {
        "status": "ok",
        "service": "reels-studio",
        "boot_id": BOOT_ID,
        "started_at": STARTED_AT,
        "capabilities_version": _rr.STUDIO_VERSION,
        "mcp_tool_count": len(_rr.MCP_TOOLS_SPEC),
        "skia_snippet_count": len(snippet_catalog.SKIA_SNIPPETS),
        "chrome_template_count": len(chrome_overlay_renderer.CHROME_TEMPLATES),
    }


@app.get("/")
async def root():
    return RedirectResponse(url="/reels")


app.include_router(oauth_router)
app.include_router(reels_router)
app.include_router(uploads_router)
app.include_router(montage_router)


@app.on_event("startup")
async def _start_bgm_autoscan():
    import asyncio
    import bgm_catalog

    async def _bgm_rescan_loop():
        while True:
            try:
                await asyncio.to_thread(bgm_catalog.sync_catalog)
            except Exception as exc:
                logging.getLogger("uvicorn.error").warning("BGM autoscan error: %s", exc)
            await asyncio.sleep(3600)

    asyncio.create_task(_bgm_rescan_loop())


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT)
