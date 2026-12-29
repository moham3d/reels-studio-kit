# Reels Studio — Publisher Only (v2.0.0)

Lightweight multi-channel publishing server (**API + MCP + minimal RTL Web UI**).  
All legacy production, rendering, and montage pipelines have been archived to branch **`archive/v1-production`**.

## Key Features
- **Cover & link retention only** (`data/reels/<id>/` stores only `metadata.json` and the cover image).
- **3-mode video ingestion:** HTTP multipart upload, remote `video_url` (SSRF-guarded), or validated `local_path`.
- **Immediate cleanup:** uploaded/downloaded videos are deleted right after upload.
  - **Only exception:** scheduled Instagram reels hold a temporary `.ig_scheduled.mp4` until due, publish automatically via background loop (every 60s), and delete it immediately.
- **Platform policies:**
  - **YouTube:** Data API v3 only (upload, reschedule, delete, stats sync, comments).
  - **Facebook / Instagram:** Graph API v21.0 with automatic Chrome CDP (`:9223`) fallback.
  - **TikTok:** Chrome CDP (`:9223`) only.
- **Partial delete:** delete from specific platforms while keeping cover & remaining URLs; auto-purges when no links remain (or `force_purge=true`).
- **Channel-scoped Agent Keys (`rsk_*`):** SHA-256 hashed, granular scopes, **in-place permission editing** (`PATCH /reels/api/keys/{key_id}` to add/remove channels & scopes without rotating the secret token). YouTube OAuth management is strictly **owner-only**.

## Quick Start
```bash
.venv/bin/python server.py
# Health: http://127.0.0.1:8000/health
# Web UI: http://127.0.0.1:8000/reels
# MCP:    POST http://127.0.0.1:8000/reels/mcp
```

## Documentation
- Full REST API & MCP reference: [`docs/API_AND_MCP.md`](docs/API_AND_MCP.md)
- Interactive OpenAPI docs: `/docs` and `/redoc` (when server is running)

## Tests
```bash
.venv/bin/pytest -v tests/test_publisher_only.py
```

## Service Management
```bash
systemctl --user restart reels-studio.service
curl -s http://127.0.0.1:8000/health
```
