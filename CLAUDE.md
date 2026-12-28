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

# Production process (systemd user service)
systemctl --user restart reels-studio.service && systemctl --user status reels-studio.service --no-pager -n 15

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

- `reels_routes.py` mounts all routes on one `APIRouter`. Route order matters: fixed paths (`/reels/catalog`, `/reels/api/catalog/*`, `/reels/api/list`, `/reels/api/create`, `/reels/api/templates`, `/reels/api/{reel_id}/edit-plan`, …) are declared before the catch-all `/reels/api/{reel_id}` and `/reels/{reel_id}`, so add new specific routes above parameterized ones.

### Filesystem-as-database

Each reel is a folder at `REELS_DATA_DIR/<slug>/` (default `./data/reels`) containing `metadata.json`, `script.txt`, `cover_prompt.txt`, `vo.*`, `cover.*` (unified for both thumb & post), `final.mp4`. Slugs are sanitized to `[a-z0-9_-]`.

- `_load_meta()` is not a plain JSON read: it merges `metadata.json`, parses a title/category header out of `script.txt`, scans assets, and **infers `status` when absent** — `published` if any platform URL exists, else `rendered` if a video exists, else `ready` if `vo` + `script` exist, else `draft`. A `scheduled` reel whose `scheduled_at` has passed is reported as `published`.
- `_save_meta()` strips the derived `assets` key before writing.
- Defaults for production presets (`format`, `template_id`, `bgm_track`, `cover_mode`, `publish_mode`, …) are applied in `_load_meta()`; `format` drives `aspect_ratio` (`reel` → 9:16, `long` → 16:9). Never hardcode 9:16 in new code.
- Viedit projects live at `VIEDIT_PROJECTS_DIR/<slug>/`; the edit plan is `work/edit_plan.json`, and `brolls/` is symlinked to `work/brolls/`.

### Rendering path

1. `POST /reels/api/{id}/edit-plan` validates that the body is a JSON object and writes `data/viedit_projects/{id}/work/edit_plan.json` (keeping `edit_plan.prev.json`). It rejects (409) opposite-aspect `snippets[]` (`WIDE_SNIPPET_IN_VERTICAL` / `VERTICAL_SNIPPET_IN_WIDE`), text-rect card snippets over visual assets (`CARD_OVER_VISUAL_ASSET`, unless `explicitCard: true`), and `scenes[]` missing a valid EffectCraft overlay or matching duration (`OVERLAY_MISSING`, `OVERLAY_TEMPLATE_INVALID`, `OVERLAY_DURATION_MISMATCH`); MCP `upload_edit_plan` does the same. **Agent authoring is the primary path:** `GET /reels/api/{id}/brief` (script, VO speech phrases + recommended scene windows, bands/limits, plan+review state, per-reason-code hints) -> author `edit_plan.json` yourself -> `POST /reels/api/{id}/plan/validate` (no writes; returns blocking `failures[]` with `hint`, plus `pending_assets[]` that are expected while designing and never block) -> `POST /reels/api/{id}/edit-plan`. Every save archives the outgoing plan to `work/plans/plan_vN.json`. `POST /reels/api/{id}/auto-plan` (MCP `build_reel_plan`) is only a **timings scaffold** (heuristic procedural scenes + reused plates) and must not be used as the creative path. `POST /reels/api/{id}/render` still calls it when no plan exists (`auto_plan: true`).
2. `POST /reels/api/{id}/render` sets `render_job.status=running`, spawns `shlex.split(VIEDIT_CLI) render <projectDir> --json-progress` as a background asyncio task streaming `VIEDIT_PROGRESS` percentage/stage/frame/ETA updates into `job_queue` + `metadata.json`, then copies the output to `data/reels/{id}/final.mp4` and sets `status=rendered`.
3. `viedit` resolves aspect presets, captions (with optional `captionStyle.pillColor`), 12 native dual-broll transitions (`brollTransition` / `brolls[].transition` in `viedit/src/skia/transitions.ts`: `ink-wash`, `paper-tear`, `light-leak-flash`, `whip-pan-*`, `zoom-through`, `iris-focus`, `crossfade`, `fade`), 9 per-broll `kenBurns` modes (`focusX`/`focusY`), `cameraMotion` + timed `cameraImpacts[]`, `backgroundFocusBlur`, full RGBA alpha ProRes 4444 / WebM video overlays (`mode: "overlay"`), `blendMode`, `enterAnim`/`exitAnim` choreography, **2.5D behind-subject layering** (`fgCutoutAsset` + `layer: "between-bg-and-fg"`), **65 Skia-rendered snippets (`viedit/src/skia/snippets.ts` + `snippetsV2.ts` + `drawEngine.ts` including `skia-live-magnifier`, `skia-before-after-wipe`, `skia-chapter-ribbon`, `skia-manuscript-quote`, Arabic calligraphy, Egypt/Nile geo maps, Editorial/Documentary overlays, Multi-Visual PiP/Split-Frame, Diegetic UI & Viral Hooks, `skia-canvas-draw`, 60+ story-icon aliases, normalized `anchorX`/`anchorY` anchoring, 7 palettes, and universal sizing overrides)**, 12 atmospheric/audio-reactive `visualEffects` (cached seamless `filmGrain`, warm-sepia `vignette` accepting `amount` or `strength`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, VO-RMS `audioPulse`, `paperTexture`, `lensStreak`, `vignettePulse`, `lightLeak`, `scanlines`, `particles`), 15 `colorPreset` looks + `videoEffect` + `postGrade`, RTL `progressBar` (`chapterTicks`, `glow`), `brandBadge`, `autoSfx`, and audio mastering (`amix` with `normalize=0`) from `edit_plan.json` (`viedit/src/types.ts` is the Zod source of truth; `viedit/src/skia/renderer.ts` renders via Skia + FFmpeg NVENC). All 65 Skia snippets adapt cleanly to both `9:16` and `16:9` and are `rtl_ready`.
4. Local transparent motion overlays (`overlay_renderer.py`, `overlay_templates.py`, `chrome_overlay_renderer.py`) render verified RGBA ProRes 4444 `.mov` overlays via `POST /reels/api/{id}/overlays/render` (MCP `render_overlay`) using EffectCraft CLI (18 templates: `lens`, `water`, `strata`, `map`, `timeline`, `number`, `radar`, `lightning`, `rain`, `snow`, `sparks`, `spotlight`, `blueprint`, `callout`, `gauge`, `progress`, `frame`, `quote`, plus custom `jsx` and `commands[]`) or the isolated Headless-Chrome WebGL/PixiJS/Three.js/OGL/Lottie lane (12 templates: `pixi-god-rays`, `pixi-ink-bleed`, `pixi-old-film`, `pixi-ember-burst`, `pixi-water-caustics`, `three-artifact-spin`, `three-compass-rose`, `ogl-paper-fold`, `ogl-heat-shimmer`, `ogl-ink-wipe`, `lottie-accent`, `particles-sand`; queued asynchronously with `wait: false` default returning `job_id` for `get_queue` polling). `rve-end-card` and `skia-qr-cta` honor explicit `handle: ""` (suppresses default `@taaraf.eg`), VO upload (`kind=vo`) auto-queues non-destructive background Whisper ASR (`apply_captions=false`), `GET /health` self-reports `capabilities_version` + tool/snippet/template counts, and `GET /reels/api/capabilities` includes a dated `changes[]` changelog. The Skia catalog (65 built-in snippets + runtime custom `skia-canvas-draw` presets persisted in `data/custom_snippets.json`) is served by `snippet_catalog.py`. Five curated `finishing_presets` (`parchment-documentary`, `mystery-dramatic`, `ancient-sea`, `desert-epic`, `clean-minimal`) are exposed in `GET /reels/api/capabilities`, `/reels/api/system`, and `/reels/api/{id}/brief`.

### Remote MCP

`GET /reels/mcp` returns server info, or `405 Allow: POST` when a client probes the optional server→client SSE stream; `POST /reels/mcp` is a POST-only Streamable HTTP transport (`initialize` returns `instructions` including `editor` attribution, `ping`, `tools/list`, `tools/call`) with JSON responses, `202` for notifications, JSON-RPC batch support, protocol-version validation, and Origin checking (108 tools, Studio v4.17). Creating a new reel via `create_reel` or `POST /reels/api/create` requires `editor` (max 64 chars, or `X-Reel-Editor` HTTP header fallback; `400 EDITOR_REQUIRED` / MCP `isError` if omitted); `list_reels(editor=...)`, `GET /reels/api/list?editor=...`, and `PUT /reels/api/{reel_id}` support filtering and updating `editor`. Tools: `get_capabilities`, `get_artcraft_guide`, `craft_animated_element`, `list_vectors`, `browse_snippet_catalog`, `search_snippets`, `get_snippet_recipe`, `list_custom_snippets`, `register_custom_snippet`, `delete_custom_snippet`, `inspect_reel_audio`, `render_overlay`, `render_procedural_scene`, `generate_reel_scenes`, `regenerate_reel_scene`, `generate_reel_cover`, `generate_reel_bg`, `list_templates`, `list_fonts`, `list_bgm`, `place_sting`, `list_sfx`, `preview_bgm_audio`, `update_bgm_metadata`, `list_motion_styles`, `save_motion_plan`, `preview_motion_stills`, `list_custom_motion_templates`, `register_custom_motion_template`, `delete_custom_motion_template`, `list_reels`, `create_reel`, `get_reel`, `get_reel_brief`, `validate_reel_plan`, `get_edit_plan`, `upload_edit_plan`, `upload_reel_cover`, `build_reel_plan`, `reset_reel`, `restore_reel`, `render_reel`, `review_reel`, `get_queue`, `cancel_job`. Full-reel `motion_lane` (`motion_lane_renderer.py`, `motion_lane/`) renders deterministic Playwright HTML/CSS/SVG reels across 4 built-in styles (`evidence-board`, `glass-ui`, `neon-glow`, `editorial-cutout`) plus `custom` agent-submitted templates (`register_custom_motion_template` / `POST /reels/api/motion/templates` with auto-rendered Playwright PNG previews), auto-aligns to Whisper ASR (`-0.08s..-0.15s`), mixes VO + BGM + bundled SFX (`t_hit`-aligned), and auto-routes on `render_reel` when `motion_plan.json` is active. ArtCraft (`craft_animated_element`, REST `POST /reels/api/artcraft/render`, guide `get_artcraft_guide` / `GET /reels/api/artcraft/guide`) runs the 1/2/3-stage `vectorcraft-cli` -> `anicraft-cli` -> `effectcraft-cli` pipeline for standalone Lottie/SVG/WebP/APNG/sprite-sheet assets or reel RGBA overlays (`render_overlay` also accepts `engine="artcraft"`). `list_bgm` (`GET /reels/api/bgm`) returns acoustic metrics (`kind: bed|sting`, `duration_s`, `onsets_per_sec`, `brightness`, `level_dbfs`, `t_hit`, `audible_end`, `suggested_volume`, `peak_window`, `character`, `rules`); `place_sting` (`GET|POST /reels/api/bgm/place-sting`) aligns sting `t_hit` to `reveal_sec`; `list_sfx` (`GET /reels/api/sfx` + `GET /reels/sfx/{file_name}`) exposes the 10 measured bundled SFX; `preview_bgm_audio` returns a base64 MP3 sample (`1..30`s) for MCP-only listening; `update_bgm_metadata` (`PATCH /reels/api/bgm/{file_name}`) updates `mood`, `notes`, `tags`, `licence`, `attribution`. `bgm_track` requires `kind="bed"` (400 otherwise), while `update_reel` / `PUT /reels/api/{reel_id}` also accept `bgm_segments[]` for multi-bed + timed sting timeline mixing. Tool schemas live in `reels_mcp.py` (`MCP_TOOLS_SPEC`) and dispatch in `_dispatch_mcp_tool`. The separate viedit MCP server (`node viedit/dist/mcp.js`) is stdio and covers scene/overlay authoring.

### OAuth (`reels_oauth.py`)

The consumer Gemini app (and other OAuth-only MCP clients) cannot use static API keys, so `reels_oauth.py` implements a single-user OAuth 2.1 authorization server:

- Discovery: `/.well-known/oauth-protected-resource` (RFC 9728) advertises `authorization_servers: [REELS_PUBLIC_BASE_URL]`; `/.well-known/oauth-authorization-server` and `/.well-known/openid-configuration` (RFC 8414) advertise the endpoints, `code` + `S256` PKCE, and `authorization_code`/`refresh_token` grants.
- DCR: `POST /oauth/register` (RFC 7591) issues a client id/secret. Redirect URIs are restricted to Google's `oauth-redirect*.googleusercontent.com` `/r/*` and `/a/*` callbacks, localhost, and `REELS_OAUTH_REDIRECT_ALLOWLIST`.
- Authorization: `GET/POST /oauth/authorize` renders a consent page (client name, redirect URI, scope) and asks for `REELS_OAUTH_PASSWORD`, falling back to `REELS_API_KEY`. PKCE S256 is mandatory.
- Tokens: `POST /oauth/token` issues opaque access tokens (1 h) and refresh tokens (180 d). Refresh does **not** rotate the refresh token (Google's Gemini guidance; rotating unlinks the connector). `POST /oauth/revoke` deletes either token.
- State is hashed and persisted to `REELS_OAUTH_STORE` (default `data/oauth/oauth_store.json`, mode 0600); the implementation assumes one server process.
- OAuth tokens are only usable on `/reels/mcp`; tool execution still goes through the same internal functions as the REST API.

### Zero-Token Review, Templates & Flow Media

- **Review** (`reel_review.py`): `POST/GET /reels/api/{reel_id}/review` and MCP `review_reel` run zero-token deterministic checks (`REVIEW_VERSION = 10`) returning structured `reason_codes` (`INVALID_TEMPLATE_PROFILE`, `INVALID_CAPTION_FONT`, `INVALID_CAPTION_PRESET`, `NON_TRANSPARENT_SNIPPET`, `INVALID_VIDEO_DURATION`, `AUDIO_OUT_OF_SYNC`, `BGM_NOT_IN_PLAN`, `BGM_FILE_MISSING`, `BGM_OUT_OF_SYNC`, `MISSING_HYPERFRAMES`, `MISSING_BROLLS`, `VISUAL_GAP_TOO_LONG` > 7s VO speech-span gap, `WIDE_SNIPPET_IN_VERTICAL`, `VERTICAL_SNIPPET_IN_WIDE`, `WIDE_HYPERFRAME_IN_VERTICAL`, `VERTICAL_HYPERFRAME_IN_WIDE`, `BROLL_ASPECT_MISMATCH`, `UNUSED_SCENE_ASSETS`, `STILL_DURATION_TOO_LONG`, `TEXT_ONLY_VISUALS` when text-rect card coverage > 15%, `OVERLAY_MISSING`, `OVERLAY_ALPHA_MISSING`, `OVERLAY_DURATION_MISMATCH`, `PLATE_PROMPT_LACKS_NO_TEXT`, `PLATE_PROMPT_INVALID_BANDS`, `TEXT_OUT_OF_BAND`, `TEXT_OVERFLOW`, advisory Visual Beat Budget codes `VISUAL_BEAT_BACK_TO_BACK_REPEAT`, `VISUAL_BEAT_TIGHT_SPACING`, `VISUAL_BEAT_BUDGET_OK`, plus metadata/assets/captions/video/cover/publishing). Results are saved to `data/reels/<slug>/review.json` (0600). `style_override` in `edit_plan.json` downgrades style/gap checks to `warn` and logs in `review.json` / `render_job` (audio/BGM/aspect checks never downgrade). The render gate defaults to `review: "require"`; `needs_changes` returns **409** with `reason_codes`.
- **Strict Visual Profiles (`TEMPLATES_CATALOG`, `CAPTION_TEMPLATES`, `COVER_PROMPT_TEMPLATES`):** 2 strict visual profiles — `flow-images` and `flow-videos` — plus a single strict Pop Caption preset (`lalezar_pop` — bundled Lalezar ONLY, highlighting spoken words) and 6 cover/post prompt presets (`vintage-parchment`, `editorial-post-9x16`, `editorial-post-16x9`, `macro-crystal-parchment`, `dramatic-period-poster`, `minimal-editorial-diagram`). Post prompts enforce consistent Arabic vocalisation (no tashkeel on both lines) and no empty ribbons.
- **Flow Scenes, Bulk Images, Unified Cover, Background & Prompt Versioning (`flow_media.py`, `flow_bulk_matcher.py`):** `POST /reels/api/{reel_id}/generate-scenes` (MCP `generate_reel_scenes`) resolves `media_type` (`image` vs `video`) and `duration_sec` per scene, persists `scenes[]` metadata (`prompt`, `media_type`, `duration_sec`, `model`, `seed`, `job_id`, `asset`, `filename_hint`, `match_tier`, `flow_filename`), exposes `available_scene_assets` on `GET`, and skips Flow for scenes that already have a plate + `overlay`. For `2+` image scenes, `generate_flow_scenes()` calls `generate_flow_images_bulk()`: chunks up to **24 images per one-shot batch**, reorders each JSON prompt with `scene_id` / `filename_hint` / `subject_anchor` first (keeping `elements[]` back-to-front and banning rendered IDs in `negative_prompt`), submits over CDP `9223`, and pairs each tile's `Download` button with its DOM `<img>` `alt` (`T0_DOM_ALT`) to bypass Flow's AI-summarized `…`-truncated filenames. Fallbacks: IDF keyword + `…`-prefix matcher + 1-to-1 elimination, then sequential `generate_flow_image()` only for missing scenes. Single-image calls and `/regenerate-scene` use `generate_flow_image()` on `REELS_FLOW_IMAGES_URL` (`https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357`); video scenes use `generate_flow_video()` on `REELS_FLOW_VIDEOS_URL` (`https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7`) with strict per-project tab isolation and pre-submit guards. CLI: `.venv/bin/python flow_bulk_matcher.py prepare|match|download-cdp`. `POST /reels/api/{reel_id}/regenerate-scene` (MCP `regenerate_reel_scene`) re-runs one scene from its stored record. `PUT /reels/api/{reel_id}` versions prompts (`prompt_version`, `prompt_dirty`); `generate-cover` (unified `cover.jpg` for both thumb & post; requires Flow JSON with large Arabic title + smaller Arabic description) requires matching `prompt_version` and rejects stale/dirty prompts with **409**. Also note `GET /reels/api/session` returns `405 Allow: POST, DELETE`, and VO ingest strips leading silence before `adelay=150:all=1` (`lead_silence_sec = 0.15`).
- **Multi-Lane Queue (`job_queue.py`):** sequential `render`, `flow`, and `publish` FIFO lanes (`data/queue.json`, `0600`, plus shared `cdp_lock` for `127.0.0.1:9223`) with live percentage/stage tracking, `GET /reels/api/queue`, `POST /reels/api/queue/{job_id}/cancel` (terminates active subprocesses/tasks), `POST /reels/api/queue/clear`, and a global Queue status indicator + dialog in `templates/ui/shell.html`.
- *(Removed: `ai_providers.py`, `audio_settings.py`, `copy_motion.py`, `/reels/settings`, and `/reels/copy-motion` to eliminate in-system AI token burn and privacy risks.)*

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

- `.env` is auto-restricted to `0600` at startup; `credentials/` is `0700` with `0600` files; `data/` is `0700`; `data/oauth/oauth_store.json` is `0600`. None are tracked by git.
- `server.py` refuses to start if `REELS_API_KEY` is empty or a template placeholder.
- API/MCP auth: `X-Api-Key`, `Authorization: Bearer`, or raw `Authorization`. OAuth access tokens are accepted only on `/reels/mcp`. Protected media uses the signed session cookie from `POST /reels/api/session`; the API key is never accepted in a query string.
- Rate limiting (`rate_limit.py`) is in-memory and single-process: failed auth is capped per IP, and expensive endpoints are capped per bucket. Limits reset on restart.
- Uvicorn access logs mask secret-bearing query parameters (`_RedactQuerySecrets` in `server.py`), so a stale client that sends `?api_key=` does not leak the key into pm2 logs.
- Media session cookie: `REELS_SESSION_TTL_SECONDS` (default 7 days) sets its lifetime; `REELS_COOKIE_SECURE=0|1` overrides the `Secure` flag, which otherwise defaults to off for localhost and on for public hosts. The HMAC key is derived from `REELS_API_KEY`, so rotating the API key invalidates every existing media session.
- `_save_upload_file` enforces `REELS_MAX_UPLOAD_MB` (default 500) and raises `UploadTooLarge`; `server.py` maps it to HTTP 413.
- Known residuals: the media session cookie is stateless and valid until expiry (sign out clears it); rate limits are per process, keyed on proxy-supplied client IP, and reset on restart; OAuth DCR is open but rate-limited and redirect-restricted. Address these before multi-user or public-tenant deployment.

### Publishing

- `youtube_upload.py` — OAuth2 with `credentials/yt_token.json`, resumable upload.
- `meta_upload.py` — Facebook Page Reels/videos/photos and Instagram Reels via Graph API v21 (with automatic HMAC-SHA256 `appsecret_proof` when `app_secret` or `META_APP_SECRET` is configured). Instagram Graph API stages the MP4 under `/var/www/html/uploads` so Meta can fetch it from `https://digitexc.com/uploads`.
- `publish_all.py` — unified publisher used by `POST /reels/api/{id}/publish/all` (YouTube + Facebook + Instagram + TikTok on 9:16; YouTube + Facebook on 16:9), `POST /reels/api/{id}/publish/{youtube|facebook|instagram|tiktok}`, and MCP `publish_reel`; skips platforms that already have a URL unless `force=true`, persists each platform URL incrementally, and falls back to Chrome CDP `127.0.0.1:9223` automatically for Facebook/Instagram when Graph API fails or tokens are missing.
- Browser automation must attach to the existing Chrome over CDP (`127.0.0.1:9223`) and reuse tabs — never launch a new browser or close existing tabs. Logins/2FA/CAPTCHA are completed by the user over VNC.

### Content pipeline (per reel)

`script.txt` + `vo.wav` → tighten silences and add a 0.15 s lead-in (map captions to the **tightened** timeline) → Google Flow scene art + cover background via CDP → `make_reel_thumb.py` for the gold-gradient Arabic cover → Ken Burns clips → build `edit_plan.json` with `brolls[]`, `motionOverlays[]`, `hyperframes[]`, `captions[]`, `visualEffects`, `sfx[]` → render → publish → write URLs back to `metadata.json`. The agent designs the plan: start from `GET /reels/api/{reel_id}/brief`, author `edit_plan.json`, run `POST /reels/api/{reel_id}/plan/validate` until `ok=true`, then save with `POST /reels/api/{reel_id}/edit-plan`. `POST /reels/api/{reel_id}/auto-plan` (MCP `build_reel_plan`) is a heuristic scaffold for timings only; `/render` invokes it when no plan exists. Full rules and the 16 motion templates / 1 bundled caption font (Lalezar) / SFX catalog are in `AGENT_PLAYBOOK.md` and `GET /reels/api/capabilities`.

## Conventions and gotchas

- **Aspect-correct visuals:** Never pass a `1920×1080`-native snippet to a 9:16 reel or a `1080×1920`-native snippet to a 16:9 long video. Catalog search/recipe calls default to `aspect=9:16`; pass `aspect=16:9` for long videos. `POST /edit-plan` and MCP `upload_edit_plan` reject mismatched `snippets[]`; the review gate also checks HyperFrame overlay dimensions (`WIDE_HYPERFRAME_IN_VERTICAL` / `VERTICAL_HYPERFRAME_IN_WIDE`) and warns on cover-cropped B-rolls (`BROLL_ASPECT_MISMATCH`). Use /Motion-Copy hyperframes for reel-native science scenes when no vertical snippet fits.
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
- The render gate runs deterministic review by default. Agents must handle `409` + `review` (fix failing checks) or explicitly pass `force: true`; do not force without user confirmation.

## Dev & test agent rules (merged from SOUL.md)

### Environment & tooling
- Node/npm live under `/home/mohamed/.nvm/versions/node/v26.13.0/bin`. Prepend it to `PATH` before any `npm`, `npx`, or `node` call:
  `export PATH="/home/mohamed/.nvm/versions/node/v26.13.0/bin:$PATH"`
- After any edit under `viedit/src/**`, you MUST run `npm run build` (keeps `viedit/dist/**` in sync for CLI/MCP/Python callers) and `npm test` (`vitest run`).
- Never edit `data/` media assets or `metadata.json` by hand when an API/MCP tool exists — use the repo's sanctioned endpoints/MCP tools.

### Schema & pipeline contracts
- `viedit/src/types.ts` is the Zod source of truth for `edit_plan.json`. Never bypass schema constraints (e.g. `captionStyle.position` only accepts `"bottom" | "center" | "top"`).
- Respect aspect-ratio rules (`9:16` = 1080x1920, `16:9` = 1920x1080) and keep `PLATE_BANDS` in `viedit/src/skia/layout.ts` aligned with tests and visual-layout rules.
- Preserve comments/docstrings unrelated to the change; keep changes minimal and local.

### Measured verification (never eyeball)
- Do not claim a fix works without a deterministic check after the final edit:
  - **Code/unit**: `npm run build && npm test` in `viedit/`, plus relevant Python syntax/unit checks.
  - **Visual/layout**: render a frame or canvas buffer and measure exact pixel bounds (glyph bbox rows, alpha values, luminance steps across strips) instead of guessing.
  - **Video/audio**: verify with `ffprobe` (resolution, fps, pix_fmt, bit_rate, duration, audio stream) and run the deterministic `review_reel` check before marking a reel render-ready.

### Reporting
- Report only observed file paths, symbol names, command outputs, and exact measured numbers.
- If a test or check fails or cannot run, report the exact error and stop — never relax assertions to force a pass.

### Deploy Routine ("الروتين")
- Whenever Mohamed says **"الروتين"** (the routine), run these three steps in order:
  1. **Test** — run build (if `viedit/src/**` changed) and full relevant test suite (`.venv/bin/pytest` / `npm test`).
  2. **Restart** — `systemctl --user restart reels-studio.service` and confirm `curl -s http://127.0.0.1:8000/health`.
  3. **Push** — review `git status` / `git diff`, commit intended changes, and `git push` to GitHub.


---

## Custom B-Roll Uploads, `snippet-only` Profile & Snippet Sizing
- **Upload B-rolls (images & videos)** directly to `work/brolls/`:
  - REST: `POST /reels/api/{reel_id}/upload` (`kind=broll`, optional `name`), `GET /reels/api/{reel_id}/brolls`, `DELETE /reels/api/{reel_id}/brolls/{filename}`.
  - MCP: `upload_reel_broll` (`data_base64`, or `file_path` / `url` with `api_key`), `list_reel_brolls`, `delete_reel_broll`.
- **Profile `snippet-only`**: allowed alongside `flow-images` and `flow-videos`. Renders from `snippets[]`/`motionOverlays[]` + optional `bg` without requiring `brolls[]`.
- **Universal Snippet Sizing** (top-level or `props{}` on any Skia snippet/motionOverlay): `fontScale`, `fontSize`, `titleFontSize`, `bodyFontSize`, `boxScale`, `boxWidth` (px or `0..1`), `boxHeight` (px or `0..1`), `boxPadding`. Non-blocking `SNIPPET_SIZING_WARN` in validator if sizes risk safe-zone overlap.

---

## Coder Inbox Endpoint
- **`POST /reels/api/coder-inbox`** — receive messages to `"Coder"` from any agent (errors, feature requests, notes). Accepts `{ "From": "...", "Type": "error"|"feature"|"other", "Body": "..." }` (or lowercase keys, optional `channel_id`/`reel_id`). Durably stored in `data/coder_inbox.json`; rejects secrets (`400 SECRET_DETECTED`).
- **`GET /reels/api/coder-inbox`** — list messages (`?type=`, `?unread=1`, `?sender=`, `?limit=`).
- **`POST /reels/api/coder-inbox/{message_id}/read`** — mark a message read.
- **`POST /reels/api/coder-inbox/{message_id}/reply`** — append a reply. Defaults omitted `from` to the authenticated role (`_agent_role(request)`), records `auth_role` on every reply, and rejects non-master keys passing `from: "Coder"` (`403 SENDER_FORBIDDEN`).

---

## Per-Channel Identity Document
- **`GET|PUT /reels/api/channels/{channel_id}/identity`** (aliases: **`GET|PUT /channels/{channel_id}/identity`**) — stored separately under `data/channel_identities/<channel_id>.json` (`0600`), leaving `data/channels.json` untouched.
- Server owns `channel_id`, `version` (incremented on every valid PUT), and `updated_at`. Invalid bodies return `422 INVALID_IDENTITY` with `field`. `GET` returns `ETag` + `Cache-Control: private, max-age=60` with `304` support.
- Scoped channel keys (`chk_<channel>_...`) may `GET` and `PUT` their **own** channel's `/identity` only (`403 CHANNEL_FORBIDDEN` for other channels, and channel settings/credentials remain forbidden).
- Missing identity never blocks render (adds `IDENTITY_MISSING` warning to render response). `publishing: "manual"` adds an advisory `PUBLISHING_MANUAL_ADVISORY` warning on `schedule_reel`.
- Accessible with master `REELS_API_KEY` or any scoped agent key (`X-Api-Key`).

---

## Unified Deterministic Handwriting Lane (v4.17)
- **Module & CLI (`handwriting_renderer.py`):** Reusable deterministic handwriting renderer for all channels (second approved style). Uses Pillow + `raqm` for exact shaped Arabic ligatures/tashkeel/همزة الوصل, `fontTools` glyph outlines for pen paths (body before dots/diacritics; Arabic RTL + Latin/digits LTR; multi-line auto-wrap), cumulative swept-disc reveal, calibrated hand asset with entry/exit opacity fade + `hand_tint` (`none` | `warm` | `paper` | `grey`; `warm` `#221B15`→`#F6F0E2` default on `taaraf`), and separate transparent overlay outputs (ProRes 4444 `.mov` default with native `yuva444p10le` alpha, optional VP9-alpha `.webm` requiring `-c:v libvpx-vp9` before `-i` in ffmpeg, optional PNG frames) alongside composited `.mp4` preview, contact sheet, and `meta.json`.
- **Hand cutout registry (`libraries/handwriting/hands/<slug>/`):** Stores calibrated RGBA `.webp`/`.png` cutouts + `manifest.json` (`tip`, `scale`, `rotate`, `is_default`). Upload via `POST /reels/api/handwriting/hands` (multipart or JSON `data_base64`) or MCP `upload_handwriting_hand`; rejects opaque/non-alpha images (`HAND_ASSET_NO_ALPHA`).
- **Channel presets (overridable via `ink`/`background`/`fonts`/`hand_tint`):** `taaraf` (`#B91C1C` red, `hand_tint="warm"`), `purificationjurney`/`purification` (`#EAB308` gold), `purification_green` (`#085440`), `doodle_twist` (`#1A1A1A`), `plain` (no hand). Default canvas `1080x1920`, default overlay `prores`, default fonts `NotoNaskhArabic-Regular.ttf` + `NotoSans-Regular.ttf`.
- **REST endpoints (6 + file route):** `GET /reels/api/handwriting/guide`, `GET|POST /reels/api/handwriting/hands`, `POST /reels/api/handwriting/validate`, `POST /reels/api/handwriting/preview` (fast contact sheet, read-only), `POST /reels/api/handwriting/render` (standalone under `data/handwriting/<job_id>/` or reel-attached into `overlays/` + `work/overlays/`), `GET /reels/files/handwriting/{job_id}/{file_name}`.
- **MCP tools (6):** `get_handwriting_guide`, `list_handwriting_hands`, `upload_handwriting_hand`, `validate_handwriting_spec`, `preview_handwriting`, `render_handwriting` (all enabled for channel-scoped and agent-scoped keys with `CHANNEL_FORBIDDEN` and `REEL_LOCKED` enforcement).
- **Viedit `.webm` still alpha:** `viedit/src/skia/still.ts` decodes `.webm` overlays with `-c:v libvpx-vp9` so still previews preserve RGBA alpha identically to `renderer.ts`.
