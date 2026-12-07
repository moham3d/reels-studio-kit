#!/usr/bin/env python3
"""
Standalone Reels & Shorts Studio Server (FastAPI + Uvicorn).
Run:
  python3 server.py
"""
import os
import secrets
import sys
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
from reels_oauth import (
    router as oauth_router,
    validate_access_token,
    www_authenticate_header,
)

API_KEY = os.environ.get("REELS_API_KEY", "CHANGE_ME_API_KEY")
HOST = os.environ.get("REELS_HOST", "0.0.0.0")
PORT = int(os.environ.get("REELS_PORT", "8000"))

INSECURE_API_KEYS = {"", "CHANGE_ME", "CHANGE_ME_API_KEY", "CHANGE_ME_TO_A_STRONG_KEY"}
if API_KEY in INSECURE_API_KEYS:
    print("[security] REELS_API_KEY is missing or still the placeholder; refusing to start.", file=sys.stderr)
    sys.exit(1)
if len(API_KEY) < 24:
    print("[security] REELS_API_KEY is short; use at least 24 random characters.", file=sys.stderr)

app = FastAPI(title="Reels & Shorts Studio")


@app.exception_handler(UploadTooLarge)
async def upload_too_large_handler(request: Request, exc: UploadTooLarge):
    return JSONResponse({"error": str(exc)}, status_code=413)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if (
        request.method == "OPTIONS"
        or path in ("/health", "/")
        or path.startswith(("/.well-known/", "/oauth/"))
    ):
        return await call_next(request)

    is_reels_html = (
        (path in ("/reels", "/videos") or path.startswith(("/reels/", "/videos/")))
        and not path.startswith(("/reels/api/", "/reels/files/"))
        and path.rstrip("/") != "/reels/mcp"
        and request.method in ("GET", "HEAD")
    )
    if is_reels_html:
        return await call_next(request)

    auth_header = (request.headers.get("Authorization") or "").strip()
    is_bearer = auth_header.lower().startswith("bearer ")
    bearer = auth_header[7:].strip() if is_bearer else ""
    raw_auth = "" if is_bearer else auth_header
    x_api_key = (request.headers.get("X-Api-Key") or request.headers.get("x-api-key") or "").strip()
    query_key = ""
    # The API key is accepted in a query string only for protected media URLs
    # (<img>/<video> tags cannot send headers). All API/MCP calls must use a
    # header, OAuth Bearer token, or X-Api-Key.
    if path.startswith("/reels/files/"):
        query_key = (request.query_params.get("api_key") or request.query_params.get("apiKey") or "").strip()

    api_key_candidates = (raw_auth, x_api_key, query_key, bearer)
    if any(
        candidate
        and secrets.compare_digest(candidate.encode("utf-8"), API_KEY.encode("utf-8"))
        for candidate in api_key_candidates
    ):
        return await call_next(request)

    # OAuth 2.1 bearer tokens (Gemini, Claude, etc.) are accepted only by the
    # remote MCP endpoint; all other API routes remain API-key only.
    if path.rstrip("/") == "/reels/mcp" and bearer and validate_access_token(bearer):
        return await call_next(request)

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
    return {"status": "ok", "service": "reels-studio"}


@app.get("/")
async def root():
    return RedirectResponse(url="/reels")


app.include_router(oauth_router)
app.include_router(reels_router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT)
