#!/usr/bin/env python3
"""
Standalone Reels & Shorts Studio Server (FastAPI + Uvicorn).
Run:
  python3 server.py
"""
import os
import sys
from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse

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

os.environ.setdefault("YOUTUBE_PYTHON", sys.executable)

from reels_routes import router as reels_router

API_KEY = os.environ.get("REELS_API_KEY", "CHANGE_ME_API_KEY")
HOST = os.environ.get("REELS_HOST", "0.0.0.0")
PORT = int(os.environ.get("REELS_PORT", "8000"))

app = FastAPI(title="Reels & Shorts Studio")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if request.method == "OPTIONS" or path in ("/health", "/"):
        return await call_next(request)

    is_reels_html = (
        (path in ("/reels", "/videos") or path.startswith(("/reels/", "/videos/")))
        and not path.startswith(("/reels/api/", "/reels/files/"))
        and request.method in ("GET", "HEAD")
    )
    if is_reels_html:
        return await call_next(request)

    auth_header = request.headers.get("Authorization", "")
    token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else auth_header.strip()
    x_api_key = (request.headers.get("X-Api-Key") or request.headers.get("x-api-key") or "").strip()
    query_key = (request.query_params.get("api_key") or request.query_params.get("apiKey") or "").strip()
    provided = token or x_api_key or query_key

    if not provided or provided != API_KEY:
        return Response(
            content='{"error":{"message":"Invalid API Key","code":401}}',
            status_code=401,
            media_type="application/json",
        )
    return await call_next(request)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "reels-studio"}


@app.get("/")
async def root():
    return RedirectResponse(url="/reels")


app.include_router(reels_router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT)
