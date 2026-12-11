# Reels & Shorts Studio Kit (`reels-studio-kit`)

Complete, self-contained, headless-ready Shorts/Reels production & publishing stack:
- **Reels Studio Server (`server.py` + `reels_routes.py`)**: `/reels` dashboard, `/reels/{reel_id}` manager, `/reels/catalog` visual snippet explorer, `/reels/docs` UI+API guide, and `/reels/api/system` machine manifest with API-key protection.
- **Skia Visual Snippets Catalog & Agentic Drawing Engine (`snippet_catalog.py` + `viedit/src/skia/`)**: 40 built-in Skia-rendered snippets (`core`, `rve`, `skia`, `dataviz`, `stories`) including the declarative `skia-canvas-draw` drawing engine (14 primitives, Rough.js, Lucide icons, D3 curves, 7 palettes, per-snippet color overrides) plus runtime custom preset registration (`POST /reels/api/catalog/custom`, MCP `register_custom_snippet` with auto PNG previews). Also supports Stickman-Studio (`libraries/stickman_studio/`), Motion-Copy, and WebGL VFX via `POST /reels/api/{reel_id}/scenes/render`.
- **Agent Playbook (`AGENT_PLAYBOOK.md` & `SKILL.md`)**: Authoritative instructions so any new agent reproduces the exact pipeline, audio sync, and Chrome CDP `9223` workflow.

## Headless Machine Prerequisites (Ubuntu / Debian)
```bash
sudo apt update && sudo apt install -y python3-venv python3-pip ffmpeg nodejs npm
# Install Google Chrome (for make_reel_thumb.py & /browser publishing)
wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
sudo apt install -y ./google-chrome-stable_current_amd64.deb
```

*(Optional for Facebook/Instagram `/browser` publishing on a headless server: install `xvfb` + `x11vnc` so you can log in once over VNC, then keep Chrome running with `chrome://inspect/#remote-debugging` enabled.)*

## One-Command Install
```bash
tar -xzf reels-studio-kit.tar.gz
cd reels-studio-kit
chmod +x install.sh
./install.sh
```

`install.sh` automatically:
1. Creates `.venv` and installs FastAPI, Uvicorn, and Google YouTube API packages.
2. Runs `npm ci && npm run build && npx remotion browser ensure` inside `viedit/`.
3. Creates `.env` with `VIEDIT_CLI` wired to `node <dir>/viedit/dist/cli.js`.

## Register `viedit` MCP & `SKILL.md`
1. Add to your agent's MCP config:
   ```json
   {
     "mcpServers": {
       "viedit": {
         "command": "node",
         "args": ["/path/to/reels-studio-kit/viedit/dist/mcp.js"]
       }
     }
   }
   ```
2. Copy `SKILL.md` to your agent's skills folder (e.g., `~/.gemini/config/skills/reels-studio/SKILL.md`).

## Templates, Flow Cover/Post & Deterministic Review

- **Brand Themes (`GET /reels/api/templates`):** `paper-3d-motion` (Parchment `#EADBC0` 2.5D cutout/card stage + 40 Skia snippets / `skia-canvas-draw` + `tarot-parchment` cover) and `flow-cinematic` (Google Flow `brolls[]` + Ken Burns/Veo + responsive Skia snippets), plus 6 **caption templates** and 6 **cover/post prompt templates**.
- **Google Flow Cover, Post & Background Buttons:** From the reel detail page (or `POST /reels/api/{reel_id}/generate-cover`, `/generate-post`, and `/generate-bg`), generate `thumb.jpg`, `post.jpg`, and `reel_bg.jpg` directly via Google Flow over Chrome CDP (`127.0.0.1:9223`).
- **Multi-Lane Queue, Live Render Progress & Cancellation:** `job_queue.py` runs separate `render`, `flow`, and `publish` FIFO queues (`GET /reels/api/queue`, `POST /reels/api/queue/{job_id}/cancel`, `POST /reels/api/queue/clear`). Viedit streams `0–100%` stage/frame/ETA progress (`VIEDIT_PROGRESS` JSON lines) into `render_job` and the live Studio UI bars, while `publish_all.py` supports individual (`/publish/youtube|facebook|instagram|tiktok`) and all-platform (`/publish/all`) async uploads with Graph API `appsecret_proof` and Chrome CDP `9223` fallback.
- **Auto-plan (simple pipeline):** `POST /reels/api/{reel_id}/auto-plan` (MCP `build_reel_plan`) turns `script.txt` + `vo.*` + presets into a complete edit plan: content-matched Stickman scenes chosen through the snippet catalog, full-timeline `brolls[]`, VO-synced captions, and the chosen caption/brand style. Setting `background_source: "flow"` (or passing it to `auto-plan` / `build_reel_plan`) generates/uses a separate `reel_bg.jpg`, turns it into a full-timeline Ken Burns clip (`brolls/reel_bg.mp4`), and renders transparent Stickman overlays (`mode: "overlay"`) on top. `/render` builds it automatically when no plan exists (`auto_plan: true`), so no manual scene drawing or plan authoring is required.
- **Aspect-correct snippet staging:** Catalog search/recipes default to `aspect=9:16` (reels); pass `aspect=16:9` for long videos. 9:16 reels only render `1080x1920`-native or responsive snippets fullscreen, and 16:9 long videos only render `1920x1080`-native or responsive snippets. `POST /edit-plan`/MCP `upload_edit_plan` reject mismatches before saving; the renderer and deterministic review reject `WIDE_SNIPPET_IN_VERTICAL` / `VERTICAL_SNIPPET_IN_WIDE`, check HyperFrame dimensions, and warn on cover-cropped B-rolls.
- **Pre-render review (0 tokens):** `POST /reels/api/{reel_id}/review` (or MCP `review_reel`) runs free deterministic checks returning structured `reason_codes` (`AUDIO_OUT_OF_SYNC`, `BGM_NOT_IN_PLAN`, `BGM_FILE_MISSING`, `BGM_OUT_OF_SYNC`, `MISSING_HYPERFRAMES`, `MISSING_BROLLS`, `VISUAL_GAP_TOO_LONG` for VO speech-span gaps > 7s, `WIDE_SNIPPET_IN_VERTICAL`, `VERTICAL_SNIPPET_IN_WIDE`, `WIDE_HYPERFRAME_IN_VERTICAL`, `VERTICAL_HYPERFRAME_IN_WIDE`, `BROLL_ASPECT_MISMATCH`, `UNUSED_SCENE_ASSETS`, `TEXT_ONLY_VISUALS`, plus `metadata`, `assets`, `captions`, `video`, `cover`, `publishing`). Rendering defaults to `review: "require"`; `needs_changes` returns HTTP 409 with `reason_codes`. An explicit `style_override` in `edit_plan.json` logs intentional visual overrides without bypassing audio/BGM/aspect checks.

## Security

- **No secrets in the repo:** `.env`, `credentials/`, `data/`, provider stores, and OAuth stores are gitignored and never tracked. `git` history was scanned for the actual local key/token values — no hits.
- **File permissions:** `.env` is kept at `0600` (the server auto-restricts it on start); `credentials/` is `0700` with `0600` files; `data/` is `0700`; OAuth stores are `0600`.
- **Auth boundary:** `/reels/api/*` and `/reels/files/*` require `REELS_API_KEY` via `X-Api-Key`, `Authorization: Bearer`, or a raw `Authorization` value. OAuth 2.1 Bearer tokens are accepted **only** on `/reels/mcp`. The API key is never accepted in a query string; browser media tags instead use an HttpOnly signed session cookie from `POST /reels/api/session`, which authorizes only `GET /reels/files/*`.
- **Media session:** the signed cookie lives for `REELS_SESSION_TTL_SECONDS` (default 7 days) and is `Secure` on public hosts (override with `REELS_COOKIE_SECURE=0|1`). Its HMAC key derives from `REELS_API_KEY`, so rotating the key invalidates existing sessions.
- **Rate limits:** failed auth attempts are capped per IP (30 per 5 minutes), and expensive endpoints (render, review, cover/post generation, publish, MCP render/review tools) have process-local in-memory limits.
- **Fail closed:** the server refuses to start if `REELS_API_KEY` is empty or still the template placeholder.
- **Uploads:** a single asset is capped by `REELS_MAX_UPLOAD_MB` (default 500).
- **Residual risks to consider:** the media session cookie is stateless and valid until expiry (sign out clears it); rate limits are per process and keyed on the client IP supplied by the reverse proxy, so they reset on restart and assume a trusted proxy.

## Remote `reels-studio` MCP
The running server exposes a POST-only Streamable HTTP MCP endpoint at `https://app.digitexc.com/reels/mcp` (local: `http://127.0.0.1:8000/reels/mcp`). Authenticate with `X-Api-Key: $REELS_API_KEY` or an OAuth 2.1 token (Gemini discovers `/.well-known/oauth-protected-resource` automatically). Tools cover capabilities, templates, fonts, BGM, reels, `create_reel`, edit plans, and render; `build_reel_plan` turns script + VO + presets into a complete plan. Binary media still uploads through `POST /reels/api/{reel_id}/upload`, while `upload_reel_thumb`/`upload_reel_post` accept base64/data-URI JPEG/PNG/WebP (max `REELS_MAX_IMAGE_UPLOAD_MB`, default 10 MB) for OAuth-only MCP clients. Aspect-aware tools: `search_snippets`/`get_snippet_recipe` default to `aspect=9:16`, `upload_edit_plan` rejects opposite-aspect snippets, `render_procedural_scene` derives dimensions from the reel format, and `get_capabilities` returns `visual_aspect_policy`.

```json
{
  "mcpServers": {
    "reels-studio": {
      "url": "https://app.digitexc.com/reels/mcp",
      "headers": { "X-Api-Key": "YOUR_REELS_API_KEY" }
    }
  }
}
```

## Run
```bash
nano .env   # set REELS_API_KEY
.venv/bin/python server.py
```
Open `http://<server-ip>:8000/reels`.
