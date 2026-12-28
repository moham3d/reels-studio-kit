# Reels & Shorts Studio Kit (`reels-studio-kit`)

Complete, self-contained, headless-ready Shorts/Reels production & publishing stack:
- **Reels Studio Server (`server.py`, `reels_routes.py`, `reels_capabilities.py`, `reels_media_routes.py`, `reels_mcp.py`)**: `/reels` dashboard, `/reels/{reel_id}` manager, `/reels/catalog` visual snippet explorer, `/reels/docs` UI+API guide, `/reels/api/system` machine manifest, and 108-tool Streamable HTTP MCP (`/reels/mcp`, Studio v4.17) with API-key/OAuth protection.
- **Skia Visual Snippets Catalog & Agentic Drawing Engine (`snippet_catalog.py` + `viedit/src/skia/`)**: 65 built-in Skia-rendered snippets (`core`, `rve`, `skia`, `dataviz`, `stories`) covering Editorial & Documentary overlays (`skia-live-magnifier`, `skia-before-after-wipe`, `skia-chapter-ribbon`, `skia-manuscript-quote`, `skia-spotlight-loupe`, `skia-date-stamp`, `skia-map-pin`, `skia-highlighter-card`, `skia-scale-compare`), Arabic calligraphy (`skia-arabic-calligraphy`), Egypt/Nile geo maps (`skia-geo-map`), D3 charts/networks/topography/Voronoi, Matter.js physics (`skia-physics-drop`), Multi-Visual & PiP compositing (`skia-split-frame`, `skia-pip-card`, `skia-sticker-pop`), Diegetic UI & viral hooks (`skia-chat-thread`, `skia-verdict-stamp`, `skia-alert-toast`, `skia-pointer-callout`), and the declarative `skia-canvas-draw` drawing engine (14 primitives, Rough.js, 60+ Lucide/Iconify story-icon aliases, D3 curves, normalized `anchorX`/`anchorY` subject anchoring, 7 palettes, per-snippet color & sizing overrides), plus runtime custom preset registration (`POST /reels/api/catalog/custom`, MCP `register_custom_snippet`).
- **Native Transitions, Camera Language, Compositing & Chrome WebGL Overlays**: 12 native Skia dual-broll transitions (`ink-wash`, `paper-tear`, `light-leak-flash`, `whip-pan-*`, `zoom-through`, `iris-focus`, `crossfade`, `fade`), 9 per-broll `kenBurns` modes with `focusX`/`focusY`, `cameraMotion` + timed `cameraImpacts[]`, `backgroundFocusBlur`, canvas `blendMode` (`screen`, `multiply`, `overlay`, `soft-light`, `lighter`, `color-burn`), per-snippet `enterAnim`/`exitAnim` choreography, **2.5D behind-subject layering** (`fgCutoutAsset` + `layer: "between-bg-and-fg"`), 12 atmospheric/audio-reactive `visualEffects` (cached seamless `filmGrain`, warm-sepia `vignette` supporting `amount` or `strength`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, real-VO `audioPulse`, `particles`), 15 `colorPreset` looks + `postGrade`, 12 isolated Headless-Chrome ProRes 4444 RGBA overlays (`pixi-god-rays`, `pixi-ink-bleed`, `pixi-old-film`, `pixi-ember-burst`, `pixi-water-caustics`, `three-artifact-spin`, `three-compass-rose`, `ogl-paper-fold`, `ogl-heat-shimmer`, `ogl-ink-wipe`, `lottie-accent`, `particles-sand`), RTL `progressBar` with `chapterTicks`, `brandBadge`, `autoSfx`, and 5 curated **Finishing Presets** (`parchment-documentary`, `mystery-dramatic`, `ancient-sea`, `desert-epic`, `clean-minimal`).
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
1. Creates `.venv` and installs FastAPI, Uvicorn, Pillow, `fonttools`, `numpy`, and Google YouTube API packages.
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

## Templates, Unified Visual Identity & Deterministic Review

- **Strict 2-Profile Visual Templates (`GET /reels/api/templates`):**
  1. **`flow-images`**: Generate any # of scene images via Google Flow (`POST /reels/api/{reel_id}/generate-scenes`, `media_type="image"`) with prompts reserving clean negative space in the target Skia `placement` (`top`, `center`, `bottom`, `fullscreen`), animate with Ken Burns, and layer `transparent: true` Skia `snippets[]` in that exact placement.
  2. **`flow-videos`**: Generate any # of 3s–4s scene videos via Google Flow (`POST /reels/api/{reel_id}/generate-scenes`, `media_type="video"`), and optionally layer `transparent: true` Skia `snippets[]` on top if needed.
- **Strict Pop Captions (bundled `lalezar` ONLY):** Both profiles restrict captions to `lalezar_pop` (or `none`) with `word-pill` + `pop` and real-time **spoken-word highlighting**.
- **Unified Visual Identity (`flow_media.py`):** All Flow image & video generations enforce **hand-cut documentary paper collage** on aged newsprint and archival map surfaces: black-and-white halftone photograph cutouts with rough scissor-cut edges and offset accent strokes, torn paper edges, masking tape fragments, typewriter caption strips, rubber stamp marks, red string and brass pins; desaturated archival palette of tan, ink black, and halftone gray with **ONE hot red signal accent** and restrained mustard yellow secondary; matte, flat even documentary lighting with soft cutout drop shadows, visible print grain and paper fiber, no dark vignettes, black overlays, or outer borders.
- **Google Flow Scenes, Unified Cover & Background:** `POST /reels/api/{reel_id}/generate-scenes` (resolves `media_type` and `duration_sec` per scene, persists `scenes[]` metadata, and skips Flow when a plate + overlay already exist) now uses **one-shot bulk image generation (`flow_bulk_matcher.py` + `flow_media.generate_flow_images_bulk`)**: `2+` image scenes are auto-chunked into batches of up to **24 images per prompt**, rewritten with unique-lead top keys (`scene_id`, `filename_hint`, `subject_anchor`), submitted one-shot over CDP `9223`, and saved in exact sequence by reading each tile's DOM `<img>` `alt` metadata (`T0_DOM_ALT`) — bypassing Flow's AI-summarized `…`-truncated download filenames. Fallbacks: IDF keyword + `…`-prefix matcher + 1-to-1 elimination, then single-image `generate_flow_image()` only for missing scenes. Flow Images (`REELS_FLOW_IMAGES_URL`, default `https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357`) and Flow Videos (`REELS_FLOW_VIDEOS_URL`, default `https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7`) route to dedicated isolated Chrome tabs with pre-submit project verification. CLI: `.venv/bin/python flow_bulk_matcher.py prepare|match|download-cdp`. `POST /reels/api/{reel_id}/regenerate-scene`, `/generate-cover` (generates unified `cover.jpg` for both thumb & post; requires Flow JSON with a large Arabic title + smaller Arabic description), and `/generate-bg` drive Google Flow over Chrome CDP (`127.0.0.1:9223`). `PUT /reels/api/{reel_id}` versions prompts (`prompt_version`, `prompt_dirty`), and `generate-cover` rejects stale or dirty prompts with `409`.
- **Full 3-Stage ArtCraft Pipeline (`artcraft_renderer.py`, `vectorcraft-cli` -> `anicraft-cli` -> `effectcraft-cli`):** `POST /reels/api/artcraft/render` (MCP `craft_animated_element`) runs 1-, 2-, or 3-stage headless vector-to-animation pipelines for standalone Lottie/SVG/WebP/APNG/PNG/sprite-sheet assets (`data/artcraft/<job_id>/`) or reel-scoped RGBA ProRes 4444 / VP9 WebM overlays (with automatic alpha verification and optional 5-frame `qa_sheet.png`). Use `GET /reels/api/artcraft/guide` (MCP `get_artcraft_guide`) for syntax rules and live CLI command schema discovery. `render_overlay` also supports `engine="artcraft"`.
- **Full-Reel Motion Lane (`motion_lane_renderer.py`, `motion_lane/`):** Deterministic Playwright HTML/CSS/SVG full-reel renderer with 4 built-in styles (`evidence-board`, `glass-ui`, `neon-glow`, `editorial-cutout`) plus `custom` agent-submitted templates (`GET|POST /reels/api/motion/templates`, MCP `register_custom_motion_template` with auto-rendered Playwright PNG previews). Reuses existing VO, Whisper ASR word alignment (`-0.08s..-0.15s` visual-leads-voice), `bgm_track`/`bgm_segments`, bundled SFX auto-mapped via measured `t_hit`, lock, and publishing. Endpoints: `GET /reels/api/motion/styles`, `GET|POST /reels/api/{reel_id}/motion-plan`, `POST /reels/api/{reel_id}/motion-preview` (MCP: `list_motion_styles`, `save_motion_plan`, `preview_motion_stills`).
- **Unified Deterministic Handwriting Lane (`handwriting_renderer.py`, v4.17):** Reusable handwriting overlay & preview renderer for all channels (second approved style). Exact Pillow+`raqm` shaped ink (Arabic ligatures, tashkeel, همزة الوصل) + `fontTools` glyph-outline pen paths (body before dots/diacritics, RTL/LTR mixed multi-line wrap) + voice-driven per-word timing + calibrated hand cutout registry (`libraries/handwriting/hands/<slug>/`) with smooth entry/exit fade and `hand_tint` (`none` | `warm` | `paper` | `grey`; `warm` default on `taaraf`). Keeps transparent overlay outputs (ProRes 4444 `.mov` default with native alpha, optional VP9-alpha `.webm` decoded via `-c:v libvpx-vp9`, PNG sequence) separate from composited `.mp4` previews and contact sheets. REST: `GET /reels/api/handwriting/guide`, `GET|POST /reels/api/handwriting/hands`, `POST /reels/api/handwriting/validate`, `POST /reels/api/handwriting/preview`, `POST /reels/api/handwriting/render`, `GET /reels/files/handwriting/{job_id}/{file_name}`. MCP: `get_handwriting_guide`, `list_handwriting_hands`, `upload_handwriting_hand`, `validate_handwriting_spec`, `preview_handwriting`, `render_handwriting`.
- **Machine-Readable BGM Library v2, `place_sting`, Bundled SFX & Multi-Segment Mixing (`bgm_catalog.py`, `catalog/bgm-catalog.json`, `catalog/sfx-catalog.json`):** `GET /reels/api/bgm` (MCP `list_bgm`) returns `how_measured`, `rules`, and per-track acoustic metrics (`kind: bed|sting`, `duration_s`, `level_dbfs`, `onsets_per_sec`, `brightness`, `end_level_pct`, `loopable`, `character`, `mood`, `notes`, `tags`, `licence`, `attribution`, plus measured `t_hit`/`audible_start`/`audible_end`/`suggested_volume` on stings and `peak_window`/`quiet_window` on beds). `GET|POST /reels/api/bgm/place-sting` (MCP `place_sting`, CLI `place_sting.py`) computes exact `bgm_segments[]` entries so a sting's `t_hit` lands on `reveal_sec`. `GET /reels/api/sfx` (MCP `list_sfx`) and `GET /reels/sfx/{file_name}` expose the 10 measured bundled SFX WAVs. Directory autoscanning (`static/bgm/`) preserves human-authored fields on merge. `PATCH /reels/api/bgm/{file_name}` (MCP `update_bgm_metadata`) and the `/reels` BGM Library inline editor update track metadata; `preview_bgm_audio` (MCP) streams a base64 MP3 sample for MCP-only listening. Write endpoints enforce `kind="bed"` for `bgm_track` and support `bgm_segments[]` (`[{track, start_sec, end_sec, offset_sec?, fade_in_sec?, fade_out_sec?, volume?}]`) to mix multiple beds and timed stings into `vo_bgm.wav`.
- **Local Motion Overlays (`overlay_renderer.py`, EffectCraft CLI & `chrome_overlay_renderer.py` Chrome WebGL Lane):** `POST /reels/api/{reel_id}/overlays/render` (MCP `render_overlay`) renders transparent ProRes 4444 (`.mov` with verified RGBA alpha, decoded with full RGBA transparency in `viedit` when `mode: "overlay"`) from EffectCraft `jsx`/CLI/templates (`lens`, `water`, `strata`, `map`, `timeline`, `number`) OR 12 isolated Headless-Chrome WebGL/PixiJS/Three.js/OGL/Lottie templates (`pixi-god-rays`, `pixi-ink-bleed`, `pixi-old-film`, `pixi-ember-burst`, `pixi-water-caustics`, `three-artifact-spin`, `three-compass-rose`, `ogl-paper-fold`, `ogl-heat-shimmer`, `ogl-ink-wipe`, `lottie-accent`, `particles-sand`). Combine with `blendMode` and `layer: "between-bg-and-fg"` for cinematic depth.
- **Multi-Lane Queue, Live Render Progress & Cancellation:** `job_queue.py` runs separate `render`, `flow`, and `publish` FIFO queues (`GET /reels/api/queue`, `POST /reels/api/queue/{job_id}/cancel`, `POST /reels/api/queue/clear`). Viedit streams `0–100%` stage/frame/ETA progress (`VIEDIT_PROGRESS` JSON lines) into `render_job` and the live Studio UI bars, while `publish_all.py` supports individual (`/publish/youtube|facebook|instagram|tiktok`) and all-platform (`/publish/all`) async uploads with Graph API `appsecret_proof` and Chrome CDP `9223` fallback.
- **Agent-authored plans (primary path):** `GET /reels/api/{reel_id}/brief` -> author `edit_plan.json` -> `POST /reels/api/{reel_id}/plan/validate` (validates without saving or rendering; returns `failures[]` with `hint` plus non-blocking `pending_assets[]`) -> `POST /reels/api/{reel_id}/edit-plan`. MCP equivalents: `get_reel_brief`, `validate_reel_plan`, `upload_edit_plan`. Saves archive the previous plan to `work/plans/plan_vN.json`. **Scaffold fallback:** `POST /reels/api/{reel_id}/auto-plan` (MCP `build_reel_plan`) turns `script.txt` + `vo.*` + presets into a complete edit plan with <= 5s shots, reusing existing background plates across shots, rendering local EffectCraft ProRes 4444 overlays (`overlays/{scene_id}.mov`), VO-synced captions, and `snippets: []` (zero text cards). `/render` builds it automatically when no plan exists (`auto_plan: true`).
- **Aspect-correct snippet staging & card rejection:** Catalog search/recipes default to `aspect=9:16` (reels); pass `aspect=16:9` for long videos. `POST /edit-plan`/MCP `upload_edit_plan` reject opposite-aspect snippets (`WIDE_SNIPPET_IN_VERTICAL` / `VERTICAL_SNIPPET_IN_WIDE`), text-rect cards over visual assets (`CARD_OVER_VISUAL_ASSET`), and invalid scene overlays (`OVERLAY_MISSING`, `OVERLAY_TEMPLATE_INVALID`, `OVERLAY_DURATION_MISMATCH`) with HTTP 409.
- **Pre-render review (0 tokens):** `POST /reels/api/{reel_id}/review` (or MCP `review_reel`) runs free deterministic checks (`REVIEW_VERSION = 10`) returning structured `reason_codes` (`INVALID_TEMPLATE_PROFILE`, `INVALID_CAPTION_FONT`, `INVALID_CAPTION_PRESET`, `NON_TRANSPARENT_SNIPPET`, `INVALID_VIDEO_DURATION`, `AUDIO_OUT_OF_SYNC`, `BGM_NOT_IN_PLAN`, `BGM_FILE_MISSING`, `BGM_OUT_OF_SYNC`, `MISSING_HYPERFRAMES`, `MISSING_BROLLS`, `VISUAL_GAP_TOO_LONG` for VO speech-span gaps > 7s, `WIDE_SNIPPET_IN_VERTICAL`, `VERTICAL_SNIPPET_IN_WIDE`, `WIDE_HYPERFRAME_IN_VERTICAL`, `VERTICAL_HYPERFRAME_IN_WIDE`, `BROLL_ASPECT_MISMATCH`, `UNUSED_SCENE_ASSETS`, `STILL_DURATION_TOO_LONG`, `TEXT_ONLY_VISUALS` when text-rect card coverage > 15%, `OVERLAY_MISSING`, `OVERLAY_ALPHA_MISSING`, `OVERLAY_DURATION_MISMATCH`, advisory Visual Beat Budget checks `VISUAL_BEAT_BACK_TO_BACK_REPEAT`, `VISUAL_BEAT_TIGHT_SPACING`, `VISUAL_BEAT_BUDGET_OK`, plus `metadata`, `assets`, `captions`, `video`, `cover`, `publishing`). Rendering defaults to `review: "require"`; `needs_changes` returns HTTP 409 with `reason_codes`. An explicit `style_override` in `edit_plan.json` logs intentional visual overrides without bypassing audio/BGM/aspect checks.

## Security

- **No secrets in the repo:** `.env`, `credentials/`, `data/`, provider stores, and OAuth stores are gitignored and never tracked. `git` history was scanned for the actual local key/token values — no hits.
- **File permissions:** `.env` is kept at `0600` (the server auto-restricts it on start); `credentials/` is `0700` with `0600` files; `data/` is `0700`; OAuth stores are `0600`.
- **Auth boundary:** `/reels/api/*` and `/reels/files/*` require `REELS_API_KEY` via `X-Api-Key`, `Authorization: Bearer`, or a raw `Authorization` value. OAuth 2.1 Bearer tokens are accepted **only** on `/reels/mcp`. The API key is never accepted in a query string; browser media tags instead use an HttpOnly signed session cookie from `POST /reels/api/session` (`GET /reels/api/session` returns `405 Allow: POST, DELETE`), which authorizes only `GET /reels/files/*`.
- **Media session:** the signed cookie lives for `REELS_SESSION_TTL_SECONDS` (default 7 days) and is `Secure` on public hosts (override with `REELS_COOKIE_SECURE=0|1`). Its HMAC key derives from `REELS_API_KEY`, so rotating the key invalidates existing sessions.
- **Rate limits:** failed auth attempts are capped per IP (30 per 5 minutes), and expensive endpoints (render, review, cover/post generation, publish, MCP render/review tools) have process-local in-memory limits.
- **Fail closed:** the server refuses to start if `REELS_API_KEY` is empty or still the template placeholder.
- **Uploads:** a single asset is capped by `REELS_MAX_UPLOAD_MB` (default 500).
- **Residual risks to consider:** the media session cookie is stateless and valid until expiry (sign out clears it); rate limits are per process and keyed on the client IP supplied by the reverse proxy, so they reset on restart and assume a trusted proxy.

## Remote `reels-studio` MCP
The running server exposes a POST-only Streamable HTTP MCP endpoint at `https://co.undo.it/reels/mcp` (local: `http://127.0.0.1:8090/reels/mcp`, 108 tools, Studio v4.17). Authenticate with `X-Api-Key: $REELS_API_KEY` or an OAuth 2.1 token (Gemini discovers `/.well-known/oauth-protected-resource` automatically). **Editor attribution:** every new reel requires `editor` (max 64 chars, e.g. `claude-code`, `gemini`, `codex`, `hermes`) on `create_reel` / `POST /reels/api/create` — or set the `X-Reel-Editor` HTTP header once in your client config — and you can filter with `list_reels(editor=...)` / `GET /reels/api/list?editor=...`. Tools cover capabilities, Motion Lane (`list_motion_styles`, `save_motion_plan`, `preview_motion_stills`, `list_custom_motion_templates`, `register_custom_motion_template`, `delete_custom_motion_template`), ArtCraft (`craft_animated_element`, `get_artcraft_guide`, `list_vectors`), templates, fonts, BGM & SFX (`list_bgm`, `place_sting`, `list_sfx`, `preview_bgm_audio`, `update_bgm_metadata`, plus `bgm_segments[]` on `update_reel`), reels, `create_reel`, edit plans, `generate_reel_scenes`, `regenerate_reel_scene`, `generate_reel_cover`, `render_overlay`, `list_custom_snippets`, `register_custom_snippet`, `delete_custom_snippet`, and render; `get_reel_brief` returns the full design context, `validate_reel_plan` gates a candidate plan without saving, and `build_reel_plan` is a timings scaffold. Binary media still uploads through `POST /reels/api/{reel_id}/upload`, while `upload_reel_cover` accepts base64/data-URI JPEG/PNG/WebP (max `REELS_MAX_IMAGE_UPLOAD_MB`, default 10 MB) for OAuth-only MCP clients. Aspect-aware tools: `search_snippets`/`get_snippet_recipe` default to `aspect=9:16`, `upload_edit_plan` rejects opposite-aspect snippets, `render_procedural_scene` derives dimensions from the reel format, and `get_capabilities` returns `visual_aspect_policy` and `unified_visual_identity`.

```json
{
  "mcpServers": {
    "reels-studio": {
      "url": "https://app.digitexc.com/reels/mcp",
      "headers": {
        "X-Api-Key": "YOUR_REELS_API_KEY",
        "X-Reel-Editor": "your-agent-name"
      }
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

## Coder Inbox Endpoint
Agents can send bug reports, feature requests, and notes directly to `"Coder"`:
- **`POST /reels/api/coder-inbox`** — JSON body `{ "From": "<agent>", "Type": "error"|"feature"|"other", "Body": "<message>" }` (lowercase `from`/`type`/`body` also accepted; optional `channel_id`, `reel_id`). Secret/token patterns are rejected (`400 SECRET_DETECTED`). Stored durably in `data/coder_inbox.json`.
- **`GET /reels/api/coder-inbox`** — list messages (optional `?type=error|feature|other`, `?unread=1`, `?sender=<name>`, `?limit=50`).
- **`POST /reels/api/coder-inbox/{message_id}/read`** — mark a message as read.
- Auth: requires `X-Api-Key` (master key or any scoped agent key).
