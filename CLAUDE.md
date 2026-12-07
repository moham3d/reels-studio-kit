# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

A self-contained Shorts/Reels/long-video production and publishing stack with two runtimes:

- **Python service** — FastAPI/Uvicorn (`server.py`, `reels_routes.py`). Owns the `/reels` and `/videos` dashboard, the filesystem-backed reel store, the REST API, and a remote MCP endpoint.
- **Node/TypeScript renderer** — `viedit/` (Remotion + HyperFrames + FFmpeg). Owns `edit_plan.json` validation and the actual video render. Exposes both a CLI (`viedit/dist/cli.js`) and a stdio MCP server (`viedit/dist/mcp.js`).

The Python side never renders video itself: it shells out to `VIEDIT_CLI render <projectDir>` and copies `output/final.mp4` into the reel folder.

**`AGENT_PLAYBOOK.md` is the authoritative production manual** (presets, audio-sync protocol, edit-plan schema, publishing rules). `SKILL.md` is the condensed agent playbook. Read both before doing any content-production work. `viedit/AGENTS.md` and `viedit/CLI.md` cover the renderer.

## Commands

```bash
# Setup (venv + pip deps + viedit build + Remotion browser)
./install.sh

# Run the server (must be run from repo root; .env + relative ./data paths depend on cwd)
.venv/bin/python server.py
curl -s http://127.0.0.1:8000/health

# Production process (pm2)
pm2 restart reels-studio && pm2 logs reels-studio

# Viedit build / tests (run after editing viedit/src)
cd viedit
npm run build                 # tsc -> dist/ (dist is gitignored)
npm test                      # vitest run
npx vitest run tests/pipeline.test.ts -t "part of a test name"   # single test

# Render (use the CLI, never the MCP tool — MCP calls time out at ~3 min)
node /home/ubuntu/reels-studio-kit/viedit/dist/cli.js render <projectDir>

# AI review (REST)
curl -s -X POST -H "X-Api-Key: $REELS_API_KEY" \
  http://127.0.0.1:8000/reels/api/<reel_id>/review
```

There are no Python tests and no linter config; Python is verified via the running service and `curl`.

## Architecture

### Request layer (`server.py`)

`server.py` loads `.env` into `os.environ` with `setdefault`, then wraps everything in an HTTP auth middleware:

- Accepted credentials: `Authorization: Bearer <key>` or `X-Api-Key`, matched against `REELS_API_KEY`. The key is **not** accepted in query strings.
- Browser media tags (`<img>`/`<video>`/`<audio>`) cannot send headers, so `POST /reels/api/session` exchanges the key for an HttpOnly, HMAC-signed session cookie (`reels_session.py`). The cookie is accepted only for `GET`/`HEAD` under `/reels/files/*`, never for API/MCP calls. `DELETE /reels/api/session` clears it.
- Failed credentials are rate-limited per client IP (`rate_limit.py`, 30 per 5 minutes). Expensive REST/MCP endpoints (render, review, voiceover, publish, Copy Motion, AI provider tests) are also limited.
- OAuth 2.1 access tokens (minted by `reels_oauth.py`) are accepted **only** on `/reels/mcp`; REST API routes remain API-key only.
- Public: `/`, `/health`, `OPTIONS`, all `/.well-known/*` and `/oauth/*` routes, and GET/HEAD requests under `/reels/` or `/videos/` **except** `/reels/api/*` and `/reels/files/*`. This means `/reels/bgm/*`, `/reels/fonts/*`, `/reels/templates-assets/*` are served without a key.
- Everything else, including `/reels/mcp`, requires a credential. A 401 from `/reels/mcp` carries `WWW-Authenticate: Bearer resource_metadata="…/.well-known/oauth-protected-resource"`, which is how OAuth clients discover the authorization server.

`reels_routes.py` mounts all routes on one `APIRouter`. Route order matters: fixed paths (`/reels/api/list`, `/reels/api/create`, `/reels/api/templates`, `/reels/api/{reel_id}/edit-plan`, …) are declared before the catch-all `/reels/api/{reel_id}`, so add new specific routes above the parameterized ones.

### Filesystem-as-database

Each reel is a folder at `REELS_DATA_DIR/<slug>/` (default `./data/reels`) containing `metadata.json`, `script.txt`, `thumb_prompt.txt`, `vo.*`, `thumb.*`, `final.mp4`. Slugs are sanitized to `[a-z0-9_-]`.

- `_load_meta()` is not a plain JSON read: it merges `metadata.json`, parses a title/category header out of `script.txt`, scans assets, and **infers `status` when absent** — `published` if any platform URL exists, else `rendered` if a video exists, else `ready` if `vo` + `script` exist, else `draft`. A `scheduled` reel whose `scheduled_at` has passed is reported as `published`.
- `_save_meta()` strips the derived `assets` key before writing.
- Defaults for production presets (`format`, `template_id`, `bgm_track`, `cover_mode`, `publish_mode`, …) are applied in `_load_meta()`; `format` drives `aspect_ratio` (`reel` → 9:16, `long` → 16:9). Never hardcode 9:16 in new code.
- Viedit projects live at `VIEDIT_PROJECTS_DIR/<slug>/`; the edit plan is `work/edit_plan.json`, and `brolls/` is symlinked to `work/brolls/`.

### Rendering path

1. `POST /reels/api/{id}/edit-plan` validates that the body is a JSON object and writes `data/viedit_projects/{id}/work/edit_plan.json` (keeping `edit_plan.prev.json`).
2. `POST /reels/api/{id}/render` sets `render_job.status=running`, spawns `shlex.split(VIEDIT_CLI) render <projectDir>` as a background asyncio task, then copies the output to `data/reels/{id}/final.mp4` and sets `status=rendered`.
3. `viedit` resolves aspect presets, captions, overlays, SFX, and audio mastering from the edit plan (`viedit/src/types.ts` is the Zod source of truth; `viedit/src/render.ts` does the Remotion render).

### Remote MCP

`GET /reels/mcp` returns server info, or `405 Allow: POST` when a client probes the optional server→client SSE stream; `POST /reels/mcp` is a POST-only Streamable HTTP transport (`initialize`, `ping`, `tools/list`, `tools/call`) with JSON responses, `202` for notifications, JSON-RPC batch support, protocol-version validation, and Origin checking. Tools: `get_capabilities`, `list_templates`, `list_fonts`, `list_bgm`, `list_reels`, `create_reel`, `get_reel`, `get_edit_plan`, `upload_edit_plan`, `render_reel`, `review_reel`, `generate_voiceover`. `render_reel` accepts `review: "require"|"skip"` (default `require`) and `force: true` to render despite a failed review. Tool schemas live in `MCP_TOOLS_SPEC`; dispatch in `_dispatch_mcp_tool`. The separate viedit MCP server (`node viedit/dist/mcp.js`) is stdio and covers scene/overlay authoring.

### OAuth (`reels_oauth.py`)

The consumer Gemini app (and other OAuth-only MCP clients) cannot use static API keys, so `reels_oauth.py` implements a single-user OAuth 2.1 authorization server:

- Discovery: `/.well-known/oauth-protected-resource` (RFC 9728) advertises `authorization_servers: [REELS_PUBLIC_BASE_URL]`; `/.well-known/oauth-authorization-server` and `/.well-known/openid-configuration` (RFC 8414) advertise the endpoints, `code` + `S256` PKCE, and `authorization_code`/`refresh_token` grants.
- DCR: `POST /oauth/register` (RFC 7591) issues a client id/secret. Redirect URIs are restricted to Google's `oauth-redirect*.googleusercontent.com` `/r/*` and `/a/*` callbacks, localhost, and `REELS_OAUTH_REDIRECT_ALLOWLIST`.
- Authorization: `GET/POST /oauth/authorize` renders a consent page (client name, redirect URI, scope) and asks for `REELS_OAUTH_PASSWORD`, falling back to `REELS_API_KEY`. PKCE S256 is mandatory.
- Tokens: `POST /oauth/token` issues opaque access tokens (1 h) and refresh tokens (180 d). Refresh does **not** rotate the refresh token (Google's Gemini guidance; rotating unlinks the connector). `POST /oauth/revoke` deletes either token.
- State is hashed and persisted to `REELS_OAUTH_STORE` (default `data/oauth/oauth_store.json`, mode 0600); the implementation assumes one server process.
- OAuth tokens are only usable on `/reels/mcp`; tool execution still goes through the same internal functions as the REST API.

### AI providers, Copy Motion & pre-render review

- **Providers** (`ai_providers.py`): the `/reels/settings` page manages providers and the `text`/`vision` roles. State lives in `data/ai_providers.json` (0600, gitignored); keys are never returned to the browser. Presets cover DeepSeek, Gemini, OpenAI, OpenRouter, SubQ, and custom OpenAI-compatible endpoints. Requests use `httpx` only (no SDK). Gemini uses `x-goog-api-key`; OpenAI-compatible providers use Bearer auth. JSON output is validated/retried locally.
- **Copy Motion** (`copy_motion.py`): `/reels/copy-motion` accepts an upload or a public YouTube/TikTok URL (rights confirmation required), downloads with `yt-dlp`, probes with `ffprobe`, transcribes with the host `whisper` CLI (`small`/`tiny`), runs scene detection + a contact sheet, asks the vision/text role for a reference brief, then the text role for an **original** rewrite. Jobs live in `data/copy_jobs/<id>` (0700, TTL cleanup) and are never served publicly. `POST /create` builds a draft reel + `edit_plan.json`; existing reels get `edit_plan.copy.json` and are never overwritten. Optional motion-copy overlays render in a background thread.
- **Review** (`reel_review.py`): `POST/GET /reels/api/{reel_id}/review` and MCP `review_reel` run deterministic checks (metadata, assets, plan refs, caption timing, audio/video specs, cover, publishing, copy rights) plus a tool-less LLM review. Results are saved to `data/reels/<slug>/review.json` (0600). The render gate defaults to `review: "require"`; `needs_changes` returns **409** with the modification plan, and `{force:true}` overrides. Details are in the reel detail Review panel.
- **ElevenLabs voiceover** (`audio_settings.py`): `/reels/settings` has an Audio/ElevenLabs card (key, default voice, model, language, voice list, test sample). `POST /reels/api/{reel_id}/voiceover` and MCP `generate_voiceover` run the existing `viedit elevenlabs-tts` CLI, save `data/reels/<slug>/vo.mp3`, create `work/brolls/vo.wav` with a 0.15s lead-in, and set `edit_plan.audioTrack` to `brolls/vo.wav` (`duckDuringSpeech: false`). Keys resolve from `data/audio_settings.json` (0600) → process env → root `.env` → `viedit/.env`; they are never returned.
- **AI dependencies:** `install.sh` adds `yt-dlp` to the venv. Transcription uses the host `whisper` CLI (the venv does not import it); if Whisper is missing, URL/upload analysis fails with a clear error. `ffmpeg`/`ffprobe` are required.

### Studio UI (`templates/` + `/reels/ui/*`)

The three pages are standalone HTML with a shared shell injected by `_render_page()` in `reels_routes.py`:

- `templates/ui/app.css` — tokens (warm graphite / paper / saffron), shell, primitives, docs components.
- `templates/ui/app.js` — `window.App`: key storage (`vram_gateway_api_key`), `apiFetch`, `mediaUrl`, `thumbUrl`, toasts, dialogs, confirm, formatting, nav state.
- `templates/ui/shell.html` — rail nav, login/confirm dialogs, toast stack, skip link. Injected at `<!-- @shell -->`; every page body also needs `class="shell"` so the rail and main form the layout grid.
- `templates/ui/icons.svg` + `favicon.svg` — the icon system; no emoji in the chrome.
- `GET /reels/ui/{file}` serves these publicly (registered before `/reels/{reel_id}`, `Cache-Control: max-age=300`).

Rules:
- **English UI, Arabic content.** Chrome, labels, empty states, and errors are English and LTR. Arabic titles/descriptions/scripts/prompts/hooks use `dir="auto"` and the `.content` font stack; never add Arabic interface strings.
- No inline event handlers. Use `data-action`/`data-copy` delegation or page-specific listeners; build user data with `textContent`/DOM APIs. Login/auth state goes through `App`.
- Dashboard views are linkable via `?view=reels|templates|bgm|fonts`; `/videos` switches the library to 16:9. Detail pages group actions (Save/Render/Publish/More), poll `render_job` only while running, and never overwrite unsaved form fields while polling.
- HTML pages are read per request, so template/CSS/JS edits are live. Only Python route/helper changes need `pm2 restart reels-studio`.

### Security hardening

- `.env` is auto-restricted to `0600` at startup; `credentials/` is `0700` with `0600` files; `data/` is `0700`; `data/ai_providers.json`, `data/audio_settings.json`, and `data/oauth/oauth_store.json` are `0600`. None are tracked by git.
- `server.py` refuses to start if `REELS_API_KEY` is empty or a template placeholder.
- API/MCP auth: `X-Api-Key`, `Authorization: Bearer`, or raw `Authorization`. OAuth access tokens are accepted only on `/reels/mcp`. Protected media uses the signed session cookie from `POST /reels/api/session`; the API key is never accepted in a query string.
- Rate limiting (`rate_limit.py`) is in-memory and single-process: failed auth is capped per IP, and expensive endpoints are capped per bucket. Limits reset on restart.
- Uvicorn access logs mask secret-bearing query parameters (`_RedactQuerySecrets` in `server.py`), so a stale client that sends `?api_key=` does not leak the key into pm2 logs.
- Media session cookie: `REELS_SESSION_TTL_SECONDS` (default 7 days) sets its lifetime; `REELS_COOKIE_SECURE=0|1` overrides the `Secure` flag, which otherwise defaults to off for localhost and on for public hosts. The HMAC key is derived from `REELS_API_KEY`, so rotating the API key invalidates every existing media session.
- `_save_upload_file` enforces `REELS_MAX_UPLOAD_MB` (default 500) and raises `UploadTooLarge`; `server.py` maps it to HTTP 413.
- `ai_providers.upsert_provider` refuses to change a saved provider's base URL unless the API key is re-entered, preventing stored-key redirection.
- Scan git history before publishing: `git log --all -S<secret>` must be empty for every local key/token. The current history is clean.
- Known residuals: the media session cookie is stateless and valid until expiry (sign out clears it); rate limits are per process, keyed on proxy-supplied client IP, and reset on restart; provider keys are plaintext at `0600`; OAuth DCR is open but rate-limited and redirect-restricted. Address these before multi-user or public-tenant deployment.

### Publishing

- `youtube_upload.py` — OAuth2 with `credentials/yt_token.json`, resumable upload.
- `meta_upload.py` — Facebook Page Reels/videos/photos and Instagram Reels via Graph API v21. Instagram requires staging the MP4 under `/var/www/html/uploads` so Meta can fetch it from `https://digitexc.com/uploads`.
- `publish_all.py` — unified publisher used by `POST /reels/api/{id}/publish/all`; skips platforms that already have a URL unless `force=true`; TikTok goes through Chrome CDP `127.0.0.1:9223`.
- Browser automation must attach to the existing Chrome over CDP (`127.0.0.1:9223`) and reuse tabs — never launch a new browser or close existing tabs. Logins/2FA/CAPTCHA are completed by the user over VNC.

### Content pipeline (per reel)

`script.txt` + `vo.wav` → tighten silences and add a 0.15 s lead-in (map captions to the **tightened** timeline) → Google Flow scene art + cover background via CDP → `make_reel_thumb.py` for the gold-gradient Arabic cover → Ken Burns clips → build `edit_plan.json` with `brolls[]`, `motionOverlays[]`, `hyperframes[]`, `captions[]`, `visualEffects`, `sfx[]` → render → publish → write URLs back to `metadata.json`. Full rules and the 16 motion templates / 8 Arabic fonts / SFX catalog are in `AGENT_PLAYBOOK.md` and `GET /reels/api/capabilities`.

## Conventions and gotchas

- **Viedit source changes require permission to commit.** `viedit/AGENTS.md` says to summarize changed files and wait for user approval before any commit/push in `Viedit`.
- After editing anything in `viedit/src/`, run `npm run build`; `viedit/dist/` is gitignored and is what the server/MCP actually execute.
- `VIEDIT_CLI` may be a multi-word command; it is split with `shlex.split`.
- The server process does not hot-reload (`pm2` watch is off) — restart it after editing Python.
- `.env`, `credentials/`, `data/`, `viedit/dist/`, and `viedit/node_modules/` are gitignored. Keep credentials out of commits.
- Relative paths in `.env` (`./data`, `./credentials`) resolve against the process working directory, so start the server from the repo root.
- `templates/*.html` are the dashboard/detail/docs UIs; `static/templates/*.png` are template previews; `static/bgm/` is the BGM library.
- Static single-segment GET routes under `/reels/` must be declared before `/reels/{reel_id}`, or the detail page shadows them — `/reels/docs` is declared early, and `/reels/mcp` has an early delegating stub for this reason.
- Shared UI pages use `<!-- @shell -->` plus `class="shell"` on `<body>`; a page missing either renders without navigation/styles. The shell lives in `templates/ui/shell.html`.
- OAuth consent uses `REELS_OAUTH_PASSWORD` (fallback `REELS_API_KEY`); `REELS_PUBLIC_BASE_URL` must match the public host or discovery metadata will advertise the wrong URLs. The OAuth store lives under `data/`, which is gitignored — back it up only if you care about keeping connectors linked across host rebuilds.
- AI provider keys live in `data/ai_providers.json` (0600, gitignored). Never commit, log, or return them. A blank `api_key` in a settings update preserves the existing key.
- Copy Motion jobs and reference files live in `data/copy_jobs/` (0700, TTL `REELS_COPY_TTL_DAYS`) and are never exposed publicly. URL ingestion requires a rights confirmation and never bypasses logins, cookies, or DRM.
- The render gate runs the review by default. Agents must handle `409` + `review` (apply the modification plan) or explicitly pass `force: true`; do not force without user confirmation.
- Voiceover generation replaces `vo.*` only with `force: true`; it writes `script.txt` when explicit text is passed and updates the plan `audioTrack`. It does not mix BGM; the audio protocol in `AGENT_PLAYBOOK.md` still applies for final polish.
