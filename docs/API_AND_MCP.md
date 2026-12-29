# Reels Studio Publisher v2.0 — API & MCP Reference

> **Mode:** `publisher_only` (`capabilities_version: "2.0.0-publisher"`)  
> All production, rendering, and montage pipelines live on the archived branch **`archive/v1-production`**.  
> The server retains **only**: cover image, platform URLs, and clean `metadata.json`.

---

## 1. Authentication

Pass your key on every API or MCP request using any of:
- `Authorization: Bearer <KEY>`
- `X-Api-Key: <KEY>`

| Credential Type | Prefix | Access |
|---|---|---|
| **Master Key** (`REELS_API_KEY` in `.env`) | *(env secret)* | Full access to all channels, scopes, and owner-only endpoints |
| **Scoped Agent Key** | `rsk_` | Restricted to allowed `channels` list and assigned `scopes` only (SHA-256 hashed in `data/api_keys.json`) |
| **MCP OAuth 2.1 Bearer** | *(issued via `/oauth/token`)* | Accepted only on `POST /reels/mcp` (owner role) |
| **Browser Media Cookie** | `reels_session` | Accepted only on `GET/HEAD /reels/files/*` for cover images |

> **Owner-only (`__owner__`) routes** return `403 OWNER_KEY_REQUIRED` for any `rsk_*` agent key:
> - `/reels/api/keys` and `/reels/api/keys/*`
> - `/reels/api/channels/{channel_id}/youtube/oauth/*`
> - `DELETE /reels/api/channels/{channel_id}/youtube/token`
> - `/reels/api/session`
> - `/reels/api/push/*`

---

## 2. Platform Policy

| Platform | Transport | Native Schedule | Reschedule | Delete |
|---|---|---|---|---|
| **YouTube** | Official Data API v3 **only** | Yes (`publishAt`) | Yes (API) | Yes (API) |
| **Facebook** | Graph API v21.0 + **Chrome CDP (`:9223`) fallback** | Yes (`scheduled_publish_time`) | Yes (API) | Yes (API + CDP fallback) |
| **Instagram** | Graph API v21.0 + **Chrome CDP (`:9223`) fallback** | Local temp queue *(see below)* | Yes (while queued locally) | Yes (API + CDP fallback) |
| **TikTok** | **Chrome CDP (`:9223`) only** | No | Manual in Studio | Yes (CDP) |

**Temporary video handling:**
- Uploaded/downloaded videos are **deleted immediately** after upload finishes.
- **Exception:** When `instagram` is **scheduled** with `scheduled_at`, the video is stored temporarily at `data/reels/<reel_id>/.ig_scheduled.mp4`. A background loop checks every 60 seconds, publishes it when due, and deletes the file immediately.

---

## 3. Agent Key Scopes (`rsk_*`)

| Group | Scope | Allows |
|---|---|---|
| **Channels** | `channels:read` | List/get channels, verify YT token, sync YT stats |
| | `channels:identity:write` | Update channel identity |
| | `channels:settings:write` | Create/update/delete channel settings & `enabled_platforms` |
| **Reels** | `reels:read` | List/get reels and cover images |
| | `reels:create` | Upload/create a reel record |
| | `reels:edit` | Edit reel metadata |
| | `reels:delete` | Full reel deletion/purge |
| | `reels:assets:upload` | Upload/replace cover or temporary video |
| **Publish** | `publish:youtube` | Publish to YouTube |
| | `publish:facebook` | Publish to Facebook |
| | `publish:instagram` | Publish to Instagram |
| | `publish:tiktok` | Publish to TikTok |
| | `publish:schedule` | Schedule and reschedule reels |
| | `publish:delete` | Delete a reel from specific platforms |
| | `publish:comments` | List/create social items & comments |
| **Other** | `mcp:access` | Call `POST /reels/mcp` |
| | `queue:manage` | Manage scheduled publish tasks |

> Note: `channels:oauth:manage` is **removed** from agent keys and strictly reserved for the master key.

---

## 4. REST API Endpoints

### Health & Capabilities (public / authenticated)
- `GET /health` *(public)* — returns `{"status":"ok","mode":"publisher_only","capabilities_version":"2.0.0-publisher","mcp_tool_count":9}`
- `GET /reels/api/capabilities` — returns platform policies, ingestion modes, and version info

### Reels
- `GET /reels/api/list?channel_id=&status=` (`reels:read`) — list reels scoped to the key's allowed channels
- `GET /reels/api/{reel_id}` (`reels:read`) — get a single reel's metadata, cover URL, and platform URLs
- `POST /reels/api/upload` (`reels:create`) — upload & publish via **3 ingestion modes**:
  1. **Multipart form upload** (`video` + optional `cover`)
  2. **Remote URL** (`video_url` + optional `cover_url`, SSRF-guarded against private/loopback IPs)
  3. **Local server path** (`local_path` + optional `cover_local_path`, blocks `.env`, `credentials/`, `/etc`, etc.)
- `POST /reels/api/{reel_id}/cover` (`reels:assets:upload`) — upload/replace cover image (multipart `cover`)
- `POST /reels/api/{reel_id}/reschedule` (`publish:schedule`) — reschedule platforms to a future ISO-8601 `scheduled_at`
- `POST /reels/api/{reel_id}/delete` or `DELETE /reels/api/{reel_id}` (`reels:delete` / `publish:delete`) — partial delete by `platforms`; purges cover & record automatically if no URLs remain (or when `force_purge: true`)
- `GET /reels/files/{reel_id}/{cover_file}` (`reels:read` or browser media cookie) — serves retained cover images only

### Channels
- `GET /reels/api/channels` (`channels:read`) — list accessible channels with `publish_keys` and `youtube_auth` status
- `POST /reels/api/channels` (`channels:settings:write`) — create a channel
- `GET /reels/api/channels/{channel_id}` (`channels:read`) — get channel details
- `PATCH /reels/api/channels/{channel_id}` (`channels:settings:write`) — update `enabled_platforms`, `handles`, `display_name`, etc.
- `DELETE /reels/api/channels/{channel_id}` (`channels:settings:write`) — delete a channel
- `GET /reels/api/channels/{channel_id}/youtube/verify` (`channels:read`) — verify/refresh YouTube OAuth token
- `POST /reels/api/channels/{channel_id}/youtube/sync-stats` (`channels:read`) — sync YouTube views/likes/comments
- `POST /reels/api/channels/{channel_id}/youtube/oauth/start` (**`__owner__`**) — generate Google Cloud OAuth consent URL (default redirect: `http://localhost:8765/`)
- `POST /reels/api/channels/{channel_id}/youtube/oauth/complete` (**`__owner__`**) — exchange redirect URL / code and save `yt_token.json`
- `DELETE /reels/api/channels/{channel_id}/youtube/token` (**`__owner__`**) — disconnect/remove YouTube token

### Agent Keys (Owner-only)
- `GET /reels/api/keys` (**`__owner__`**) — list issued keys and available `scope_groups`
- `POST /reels/api/keys` (**`__owner__`**) — issue a new `rsk_*` key (plaintext returned once)
- `PATCH /reels/api/keys/{key_id}` (**`__owner__`**) — update `name`, `channels`, `add_channels`, `remove_channels`, `scopes`, `add_scopes`, `remove_scopes`, or `expires_at` **without rotating the secret token**
- `POST /reels/api/keys/{key_id}/revoke` (**`__owner__`**) — revoke a key
- `DELETE /reels/api/keys/{key_id}` (**`__owner__`**) — delete a key record

### Social / Comments
- `GET /reels/api/{reel_id}/social-items` (`publish:comments`)
- `POST /reels/api/{reel_id}/social-items` (`publish:comments`)

### `curl` Examples

**Upload via URL & schedule natively:**
```bash
curl -X POST http://127.0.0.1:8000/reels/api/upload \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "channel_id": "taaraf",
    "title": "عنوان الريل",
    "description": "وصف مختصر",
    "hashtags": ["#shorts", "#تاريخ"],
    "platforms": ["youtube", "facebook"],
    "scheduled_at": "2026-12-30T18:00:00Z",
    "video_url": "https://example.com/reel.mp4",
    "cover_url": "https://example.com/cover.jpg"
  }'
```

**Upload via Multipart Form:**
```bash
curl -X POST http://127.0.0.1:8000/reels/api/upload \
  -H "Authorization: Bearer $KEY" \
  -F "channel_id=taaraf" \
  -F "title=عنوان الريل" \
  -F 'platforms=["youtube","facebook","instagram"]' \
  -F "video=@/path/to/video.mp4" \
  -F "cover=@/path/to/cover.jpg"
```

**Reschedule:**
```bash
curl -X POST http://127.0.0.1:8000/reels/api/my_reel_id/reschedule \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"scheduled_at": "2026-12-31T20:00:00Z", "platforms": ["youtube", "facebook"]}'
```

**Partial delete (YouTube only, keep cover + other platform links):**
```bash
curl -X POST http://127.0.0.1:8000/reels/api/my_reel_id/delete \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"platforms": ["youtube"], "force_purge": false}'
```

**Add/remove channels on an existing agent key (owner-only, same token):**
```bash
curl -X PATCH http://127.0.0.1:8000/reels/api/keys/rk_a08f7044dc1f \
  -H "Authorization: Bearer $REELS_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"add_channels": ["doodle_twist"], "remove_channels": ["unsealedtombs"]}'
```

---

## 5. MCP Server (`POST /reels/mcp`)

Protocol: JSON-RPC 2.0 (`protocolVersion: "2024-11-05"`). Requires `mcp:access` scope (or owner key / OAuth 2.1 bearer token).

### Available Tools (9)

| Tool | Required Scope | Description |
|---|---|---|
| `list_channels` | `channels:read` | List channels accessible to the key |
| `get_channel` | `channels:read` | Get channel details & platform readiness |
| `list_reels` | `reels:read` | List reels (covers & platform URLs) |
| `get_reel` | `reels:read` | Get a single reel record |
| `upload_reel` | `publish:<platform>` | Upload via `video_url` or `local_path` (auto-deletes temp video) |
| `reschedule_reel` | `publish:schedule` | Reschedule a reel to a new future ISO-8601 timestamp |
| `delete_reel` | `publish:delete` / `reels:delete` | Partial platform delete or full purge |
| `sync_channel_youtube_stats` | `channels:read` | Sync YouTube views/likes/comments |
| `list_social_items` | `publish:comments` | List comments/social drafts for a reel |

### MCP JSON-RPC Examples

**List tools:**
```bash
curl -X POST http://127.0.0.1:8000/reels/mcp \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

**Call `upload_reel`:**
```bash
curl -X POST http://127.0.0.1:8000/reels/mcp \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "upload_reel",
      "arguments": {
        "channel_id": "taaraf",
        "title": "عنوان الريل",
        "platforms": ["youtube", "facebook"],
        "video_url": "https://example.com/reel.mp4",
        "cover_url": "https://example.com/cover.jpg"
      }
    }
  }'
```

**Call `delete_reel` (partial):**
```bash
curl -X POST http://127.0.0.1:8000/reels/mcp \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {
      "name": "delete_reel",
      "arguments": {
        "reel_id": "my_reel_id",
        "platforms": ["youtube"]
      }
    }
  }'
```
