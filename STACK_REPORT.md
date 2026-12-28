# Reels Studio Kit — Complete Stack Report

**Repository:** `https://github.com/moham3d/reels-studio-kit`  
**Host Environment:** `ome` (Ubuntu Linux, NVIDIA GeForce RTX 3060 12 GB VRAM)  
**Primary Service:** `reels-studio.service` (systemd user unit, port `:8090`, proxied via `vram-gateway` on `:8000` / `https://co.undo.it/reels` & `https://app.digitexc.com/reels`)  
**Last Updated:** 2026-12-28 (Studio `v4.17`, 108 MCP tools)

---

## 1. High-Level Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & Agents"]
        UI["Web Studio UI (/reels, /videos, /reels/catalog, /reels/settings)"]
        REST["REST API Clients (78 routes)"]
        MCP["MCP Clients (108 tools via POST /reels/mcp + OAuth 2.1)"]
    end

    subgraph Server["Reels Studio Server (FastAPI · Python 3.11 · :8090)"]
        ROUTES["reels_routes.py + server.py"]
        AUTH["reels_oauth.py + reels_session.py + rate_limit.py"]
        QUEUE["job_queue.py (Dual-Lane: Render + Flow)"]
        REVIEW["reel_review.py (Deterministic Pre-Render Gate)"]
        FLOWJSON["flow_json_prompt.py + plate_prompt.py"]
        CATALOG["snippet_catalog.py (65 Skia Snippets + Custom Presets)"]
    end

    subgraph MediaAI["Media, AI & Transcription Backends"]
        FLOW["flow_media.py → Google Flow via Chrome CDP (:9223)"]
        WHISPER["caption_asr.py → Local CUDA whisper-large-v3-turbo (transcribe_cpp)"]
        SYNC["caption_sync.py + caption_vo.py (PCM Speech Detection)"]
        OVERLAY["overlay_renderer.py + chrome_overlay_renderer.py (EffectCraft + 12 Chrome WebGL ProRes 4444)"]
        GPU["gpu_preprocess.py (Depth Anything V2 + BiRefNet + LaMa + 2.5D Parallax + RIFE)"]
    end

    subgraph RenderEngine["Bundled Video Engine (viedit/ · Node.js 26 + TypeScript)"]
        SKIA["skia-canvas 4.0 + d3-scale/shape + roughjs + lucide"]
        FFMPEG["FFmpeg NVENC + Ken Burns + Pop Captions (lalezar)"]
    end

    subgraph Publishing["Multi-Platform Publishing"]
        PUB["publish_all.py"]
        YT["youtube_upload.py (YouTube Data API v3)"]
        META["meta_upload.py (Meta Graph API + Chrome CDP Fallback)"]
        TT["TikTok Upload (Chrome CDP :9223)"]
    end

    Clients --> AUTH --> ROUTES
    ROUTES --> QUEUE
    ROUTES --> REVIEW
    ROUTES --> FLOWJSON
    ROUTES --> CATALOG
    QUEUE --> FLOW
    ROUTES --> WHISPER
    REVIEW --> SYNC
    REVIEW --> WHISPER
    ROUTES --> OVERLAY
    QUEUE --> RenderEngine
    SKIA --> FFMPEG
    ROUTES --> PUB
    PUB --> YT
    PUB --> META
    PUB --> TT
```

---

## 2. Core Technology Stack

| Layer | Technology / Runtime | Details |
| :--- | :--- | :--- |
| **Backend Server** | Python `3.11.16` (`.venv`), FastAPI, Uvicorn | Entrypoint: `server.py` (mounts `reels_routes.py`, `reels_oauth.py`, `reels_session.py`) |
| **Video Render Engine** | Node.js `v26.13.0`, TypeScript `5.8.2` (`viedit/`) | Bundled CLI (`viedit`) & local MCP (`viedit/dist/mcp.js`), built with `skia-canvas` `4.0.2`, `d3-scale`, `d3-shape`, `roughjs`, `lucide-static`, `qrcode`, `zod` |
| **Encoding & Media** | FFmpeg / FFprobe (NVENC + CPU filters) | `1080×1920` (`9:16`) & `1920×1080` (`16:9`), Ken Burns `zoompan`, audio mixing (`vo_bgm.wav`), silent-frame verification |
| **AI Art & Video Generation** | Google Flow via Playwright + Chrome CDP (`127.0.0.1:9223`) | Managed by `flow_media.py` on persistent `chrome-vnc.service` (`DISPLAY=:99`); full-res CDN (`=s0`) download |
| **Local GPU ASR (Speech-to-Text)** | `transcribe_cpp` (CUDA, RTX 3060) + `whisper-large-v3-turbo-F16.gguf` | Invoked via `caption_asr.py` using `/home/mohamed/vram-gateway/.venv/bin/python` (`ffmpeg` 16 kHz f32le PCM pipe → CUDA Whisper) |
| **Motion Overlays** | EffectCraft + Isolated Headless-Chrome WebGL Lane (`overlay_renderer.py`, `chrome_overlay_renderer.py`, `chrome_lane/`) | Transparent ProRes 4444 `.mov` overlays with verified RGBA alpha (18 EffectCraft templates + 12 Chrome PixiJS v8 / Three.js / OGL GLSL / Lottie / Particle templates), decoded with full RGBA alpha in `viedit` |
| **Handwriting Lane (`v4.17`)** | `handwriting_renderer.py` (Pillow+`raqm`, `fontTools`, `numpy`, FFmpeg ProRes 4444 / `libvpx-vp9`) | Deterministic multi-language handwriting overlays (ProRes 4444 `.mov` default, optional VP9-alpha `.webm` via `-c:v libvpx-vp9`, PNG sequence) + separate preview `.mp4` & contact sheets, calibrated hand registry (`libraries/handwriting/hands/`) with `hand_tint` (`none`/`warm`/`paper`/`grey`), voice-aligned timings |
| **GPU Preprocessing Lane** | CUDA Python workers (`gpu_preprocess.py`, `gpu_workers/`) | Serialized VRAM-locked Depth Anything V2, BiRefNet RGBA cutout (for 2.5D behind-subject `fgCutoutAsset` layering), LaMa inpainting, 2.5D parallax, and RIFE/MCI interpolation |
| **Frontend UI** | Server-rendered HTML/CSS/JS (`templates/`, `static/`) | English studio UI with automatic RTL (`dir="auto"`) for Arabic scripts/titles/captions |
| **Authentication** | API Key (`X-Api-Key` / `Bearer`), Session Cookies, OAuth 2.1 | Dynamic Client Registration (`/.well-known/oauth-authorization-server`, `/oauth/register`) for remote MCP clients |
| **Process Management** | `systemd --user` (`reels-studio.service`) | Auto-restart (`Restart=always`, `RestartSec=3`), user lingering enabled |
| **Reverse Proxy / LAN** | `vram-gateway.service` (`:8000`) | Proxies `/reels*` and `/videos*` to `127.0.0.1:8090` |

---

## 3. Repository Module Map

### Root Python Modules
- **`server.py`** — FastAPI app bootstrap, CORS, static mounts, middleware, and Uvicorn runner (`:8090`).
- **`reels_routes.py` / `reels_capabilities.py` / `reels_media_routes.py` / `reels_mcp.py`** — Modularized Core REST API, capabilities & template catalog (`reels_capabilities.py`, `STUDIO_VERSION = "4.17"`), BGM/SFX/Motion/Fonts/Snippet-Catalog routes (`reels_media_routes.py`), and Streamable HTTP MCP server (`POST /reels/mcp`, 108 tools in `reels_mcp.py`).
- **`handwriting_renderer.py`** — Unified deterministic handwriting lane (`v4.17`): Pillow+`raqm` shaped Arabic/Latin/mixed ink, `fontTools` glyph-outline pen paths (body before dots/diacritics), calibrated hand asset registry (`libraries/handwriting/hands/`) with `hand_tint` (`none`/`warm`/`paper`/`grey`, `warm` default on `taaraf`), smooth entry/exit fade, voice-driven word timing + optional ASR alignment preserving verified vocalized text, transparent ProRes 4444 `.mov` (default) / VP9-alpha `.webm` / PNG frames separate from preview `.mp4` and contact sheets.
- **`motion_lane_renderer.py` / `motion_lane/`** — Full-reel deterministic HTML/CSS/SVG Playwright -> FFmpeg renderer supporting 4 built-in styles (`evidence-board`, `glass-ui`, `neon-glow`, `editorial-cutout`) plus `custom` agent-submitted templates (`data/custom_motion_templates.json` with auto-rendered PNG previews in `static/templates/motion_<id>.png`), Whisper ASR alignment (`-0.08s..-0.15s`), auto-SFX (`t_hit`-aligned), fast contact-sheet previews, and automated `ffprobe` QA.
- **`bgm_catalog.py` / `place_sting.py` / `catalog/bgm-catalog.json` / `catalog/sfx-catalog.json`** — Machine-readable BGM v2 & bundled SFX catalogues with `ffmpeg` PCM acoustic measurement (`kind: bed|sting`, `duration_s`, `level_dbfs`, `onsets_per_sec`, `brightness`, `end_level_pct`, `loopable`, sting `t_hit`/`audible_start`/`audible_end`/`suggested_volume`, bed `peak_window`/`quiet_window`), `place_sting` hit alignment (`GET|POST /reels/api/bgm/place-sting`, MCP `place_sting`, CLI `place_sting.py`), bundled SFX metadata & WAV download (`GET /reels/api/sfx`, `GET /reels/sfx/{file_name}`, MCP `list_sfx`), merge-safe directory autoscanning, `PATCH /reels/api/bgm/{file_name}` + MCP `update_bgm_metadata` / `preview_bgm_audio`, inline UI editor, strict `bgm_track` validation, and multi-track `bgm_segments[]` FFmpeg timeline mixing.
- **`reels_oauth.py` / `reels_session.py` / `rate_limit.py`** — OAuth 2.1 server (for Gemini/Claude/Hermes MCP), browser session auth, and per-route rate limiting.
- **`job_queue.py`** — Persistent dual-lane async job queue (`render` lane + `flow` lane) with CDP locking, progress tracking, and cancellation.
- **`flow_media.py`** — Google Flow automation over Chrome CDP (`:9223`) for scene images, 3s–4s scene videos, covers, posts, and backgrounds; enforces **full-bleed edge-to-edge** `UNIFIED_VISUAL_IDENTITY` (pen-and-ink + watercolor washes on aged parchment, no outer borders or tarot-card framing).
- **`flow_json_prompt.py` / `plate_prompt.py`** — Canonical Flow JSON prompt contract (**Schema A** sectioned & **Schema B** normalized `0.0–1.0` center-anchored coordinates), canvas bands (`title`, `art`, `caption`, `margin`), builder, validator, and strict Arabic cover/post gates.
- **`caption_asr.py`** — Local CUDA `whisper-large-v3-turbo` transcription (`transcribe_local_whisper`), `asr.json` caching, fuzzy word-level script alignment, and caption generation.
- **`caption_sync.py` / `caption_vo.py`** — PCM speech-segment detection and caption-to-audio alignment scoring.
- **`reel_review.py`** — Deterministic 0-token pre-render quality gate (~35+ checks) blocking broken renders with HTTP `409` and structured `reason_codes`.
- **`auto_plan.py`** — Timings scaffold & caption/plan builder (`DEFAULT_CAPTION_STYLE` with `lalezar_pop`).
- **`snippet_catalog.py` / `build_unified_catalog.py`** — 65 built-in RTL-ready Skia snippets (`9:16` & `16:9`, including `skia-live-magnifier`, `skia-before-after-wipe`, `skia-chapter-ribbon`, `skia-manuscript-quote`) + runtime custom `skia-canvas-draw` preset registry.
- **`artcraft_renderer.py` / `overlay_renderer.py` / `overlay_templates.py` / `chrome_overlay_renderer.py`** — Full 1/2/3-stage ArtCraft pipeline (`vectorcraft-cli` -> `anicraft-cli` -> `effectcraft-cli` via `POST /reels/api/artcraft/render` & MCP `craft_animated_element` + `get_artcraft_guide`) and transparent ProRes 4444 `.mov` overlay renderers: EffectCraft (custom JSX, CLI commands, or 18 templates: `lens`, `water`, `strata`, `map`, `timeline`, `number`, `radar`, `lightning`, `rain`, `snow`, `sparks`, `spotlight`, `blueprint`, `callout`, `gauge`, `progress`, `frame`, `quote`) + isolated Headless-Chrome WebGL lane (12 templates: `pixi-god-rays`, `pixi-ink-bleed`, `pixi-old-film`, `pixi-ember-burst`, `pixi-water-caustics`, `three-artifact-spin`, `three-compass-rose`, `ogl-paper-fold`, `ogl-heat-shimmer`, `ogl-ink-wipe`, `lottie-accent`, `particles-sand`).
- **`gpu_preprocess.py` / `gpu_workers/`** — Serialized CUDA workers (`depth_worker.py`, `cutout_worker.py`, `lama_worker.py`, `parallax_worker.py`, `rife_worker.py`) for 2.5D parallax clips and BiRefNet foreground cutouts (`brolls[].fgCutoutAsset` + `layer: "between-bg-and-fg"`).
- **Visual Enrichment Engine (`viedit/src/skia/transitions.ts`, `effects.ts`, `renderer.ts`, `layout.ts`, `scenes.ts`)** — 12 native dual-broll transitions (`ink-wash`, `paper-tear`, `light-leak-flash`, `whip-pan-*`, `zoom-through`, `iris-focus`, `crossfade`, `fade`), 9 per-broll `kenBurns` modes (`focusX`/`focusY`), `cameraMotion` + `cameraImpacts[]`, `backgroundFocusBlur`, canvas `blendMode`, `enterAnim`/`exitAnim` choreography, 12 `visualEffects` (cached seamless `filmGrain`, warm-sepia `vignette` with `amount`/`strength`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, real-VO `audioPulse`), 15 `colorPreset` looks + `postGrade`, RTL `progressBar` (`chapterTicks`, `glow`), `brandBadge`, `autoSfx`, and 5 curated `finishing_presets`.
- **`make_reel_thumb.py`** — Programmatic `1080×1920` Arabic cover thumbnail renderer (Cairo Black + gold-amber gradient).
- **`publish_all.py` / `youtube_upload.py` / `meta_upload.py`** — Automated publishing to YouTube, Facebook Pages, Instagram Reels, and TikTok (Graph API + `appsecret_proof` with Chrome CDP fallback).
- **`generate_bgm_library.py` / `render_template_previews.py`** — Procedural BGM track generator and template preview renderer.

### Bundled Directories
- **`viedit/`** — Node.js/TypeScript video rendering engine (`src/`, `dist/`, `assets/fonts/` including bundled `Lalezar`, `tests/`).
- **`templates/` & `static/`** — Studio web UI (`reel_detail.html`, catalog browser, settings, docs).
- **`skills/`** — Agent skill definitions (including `skills/flow-json-prompts/SKILL.md` & template JSON).
- **`data/`** — Per-reel storage (`data/reels/<slug>/` for assets/metadata/review, `data/viedit_projects/<slug>/work/` for `edit_plan.json`, `asr.json`, `brolls/`, `overlays/`).
- **`tests/`** — Python unit & integration tests (plate prompts, strict Flow JSON gates, caption sync, visual enrichment).

---

## 4. Visual Profiles, Flow JSON Contract & Caption Standards

### Strict Visual Profiles (`TEMPLATES_CATALOG`)
1. **`flow-images`** — Google Flow generated still scenes + FFmpeg Ken Burns + mandatory `transparent: true` Skia `snippets[]` in reserved negative space + Pop Captions (`lalezar` only).
2. **`flow-videos`** — Google Flow generated 3s–4s motion clips + optional `transparent: true` Skia `snippets[]` + Pop Captions (`lalezar` only).

### Unified Visual Identity (`flow_media.py`)
- **Medium:** Detailed pen-and-ink line art (fine hatching/cross-hatching) over soft watercolor washes on aged parchment (`#EADBC0`).
- **Palette:** Warm vintage sepia, cream, burnt ochre, and deep indigo shadows with a single glowing red-orange focal pop.
- **Framing:** **Full-bleed edge-to-edge composition** — no outer borders, no decorative frames, and no tarot-card styling (subtle ink callout frames allowed only around specific in-scene text/diagram highlights).

### Flow JSON Canvas Bands (`1080×1920` / `9:16`)
| Band | Pixels (`y`) | Normalized (`0.0–1.0`) | Baked Text Allowed |
| :--- | :--- | :--- | :--- |
| `title` | `0–260` | `0.000–0.135` | Yes (static headline; set `titleMode: "plate"`) |
| `art` | `260–1450` | `0.135–0.755` | **No** (visual art only) |
| `caption` | `1450–1800` | `0.755–0.938` | Yes (reserved for renderer VO captions) |
| `margin` | `1800–1920` | `0.938–1.000` | Yes (static closing CTA, e.g. `y=0.965`) |

### Strict Pop Captions
- Allowed styles: **`lalezar_pop`** (bundled `lalezar` font only, `word-pill`, `pop` animation, spoken-word highlighting) or **`none`**.

---

## 5. Deterministic Pre-Render Governance (`reel_review.py`)

Every render (`POST /reels/api/{reel_id}/render`) passes through a 0-token deterministic review gate (HTTP `409` on `needs_changes`):

- **Audio & Caption Sync Governance:**
  - `CAPTION_VO_DRIFT` — Verifies captions start on actual PCM speech energy (`caption_sync.py`).
  - `CAPTION_AHEAD_OF_VO` — Blocks render if the first caption starts `> 0.12s` ahead of actual VO speech onset.
  - `CAPTION_ASR_DRIFT` / `CAPTION_ASR_SYNC_OK` — When `work/asr.json` (from local CUDA `whisper-large-v3-turbo`) is present, verifies every caption starts within `0.45s` of its ASR-aligned spoken word (`CAPTION_ASR_MISSING` warning if not yet transcribed).
  - `AUDIO_OUT_OF_SYNC` / `BGM_NOT_IN_PLAN` / `BGM_OUT_OF_SYNC` — Ensures `vo.wav` and `vo_bgm.wav` match the latest uploaded VO and plan duration.
  - `CAPTION_TIMING_INVALID` / `CAPTION_FONT_OK` — Enforces ordered non-overlapping captions, readability floor, and strict `lalezar` font.
- **Visual & Layout Governance:**
  - `FLOW_PROMPT_NOT_JSON` / `FLOW_JSON_INVALID` / `FLOW_JSON_INVALID_BOX` / `COVER_TEXT_MISSING` — Validates Flow JSON prompts and Arabic cover/post headlines.
  - `TEXT_OUT_OF_BAND` / `TEXT_WIDTH_OK` / `TITLE_DOUBLE_PRINT` — Prevents overlays or text from colliding with reserved bands or exceeding `940px` line width.
  - `WIDE_SNIPPET_IN_VERTICAL` / `VERTICAL_SNIPPET_IN_WIDE` / `BROLL_ASPECT_MISMATCH` — Enforces strict `9:16` vs `16:9` aspect hygiene.
  - `VIDEO_CONTENT_OK` — Samples encoded frames of `final.mp4` to catch blank/black renders.
  - `VISUAL_CONTINUITY_OK` / `VISUAL_BEAT_BUDGET_OK` / `TEXT_ONLY_VISUALS_OK` — Prevents long visual gaps (`> 7s`), back-to-back duplicate snippets, and excessive text-card coverage (`> 15%`).

---

## 6. REST API Inventory (78 Routes)

### Core Reels & Assets
- `GET /reels/api/list` (`?format=`, `?status=`, `?editor=`) · `POST /reels/api/create` (requires `editor` or `X-Reel-Editor` header on new reels) · `GET /reels/api/{reel_id}` · `PUT /reels/api/{reel_id}` (accepts `editor`) · `DELETE /reels/api/{reel_id}`
- `GET /reels/api/{reel_id}/files` · `GET /reels/files/{reel_id}/{file_name}` · `POST /reels/api/{reel_id}/upload`
- `POST /reels/api/{reel_id}/reset` · `GET /reels/api/{reel_id}/resets` · `POST /reels/api/{reel_id}/restore/{reset_id}`

### Audio, ASR Transcription & Planning
- `GET /reels/api/{reel_id}/audio-timing` — PCM silence/speech windows
- `POST /reels/api/{reel_id}/transcribe` — Local CUDA `whisper-large-v3-turbo` transcription + script caption alignment (`apply_captions`)
- `GET /reels/api/{reel_id}/brief` · `GET /reels/api/{reel_id}/edit-plan` · `POST /reels/api/{reel_id}/edit-plan`
- `POST /reels/api/{reel_id}/plan/validate` · `POST /reels/api/{reel_id}/preview` · `POST /reels/api/{reel_id}/auto-plan`

### Flow Media & Flow JSON Prompts
- `GET /reels/api/flow-json/guide` · `POST /reels/api/flow-json/build` · `POST /reels/api/flow-json/validate`
- `POST /reels/api/{reel_id}/generate-scenes` · `POST /reels/api/{reel_id}/regenerate-scene` · `POST /reels/api/{reel_id}/scenes/{scene_id}/image`
- `POST /reels/api/{reel_id}/generate-cover` · `POST /reels/api/{reel_id}/generate-post` · `POST /reels/api/{reel_id}/generate-bg`
- `POST /reels/api/{reel_id}/overlays/render`

### Unified Deterministic Handwriting Lane (`v4.17`)
- `GET /reels/api/handwriting/guide` · `GET /reels/api/handwriting/hands` · `POST /reels/api/handwriting/hands`
- `POST /reels/api/handwriting/validate` · `POST /reels/api/handwriting/preview` · `POST /reels/api/handwriting/render`
- `GET /reels/files/handwriting/{job_id}/{file_name}`

### Review, Rendering, Queue & Publishing
- `GET /reels/api/{reel_id}/review` · `POST /reels/api/{reel_id}/review`
- `POST /reels/api/{reel_id}/render` · `POST /reels/api/{reel_id}/render-all`
- `GET /reels/api/queue` · `POST /reels/api/queue/clear` · `POST /reels/api/queue/{job_id}/cancel` · `DELETE /reels/api/queue/{job_id}`
- `POST /reels/api/{reel_id}/publish/{platform}` · `POST /reels/api/{reel_id}/publish/all`

### Catalog, Library, Settings & System
- `GET /reels/api/capabilities` · `GET /reels/api/system` · `GET /reels/api/templates`
- `GET /reels/api/catalog/categories` · `GET /reels/api/catalog/search` · `GET /reels/api/catalog/snippets/{snippet_ids}`
- `GET /reels/api/catalog/custom` · `POST /reels/api/catalog/custom` · `DELETE /reels/api/catalog/custom/{snippet_id}`
- `GET /reels/api/bgm` · `POST /reels/api/bgm/upload` · `DELETE /reels/api/bgm/{file_name}`
- `GET /reels/api/fonts` · `POST /reels/api/fonts/upload` · `DELETE /reels/api/fonts/{file_name}`
- `GET /reels/api/settings/prompts` · `POST /reels/api/settings/prompts` · `GET/POST/DELETE /reels/api/session`

---

## 7. MCP Tools Inventory (108 Tools via `POST /reels/mcp`, `v4.17`)

| Category | Tools |
| :--- | :--- |
| **System & Libraries** | `get_capabilities`, `list_templates`, `list_fonts`, `list_bgm` |
| **Handwriting Lane (`v4.17`)** | `get_handwriting_guide`, `list_handwriting_hands`, `upload_handwriting_hand`, `validate_handwriting_spec`, `preview_handwriting`, `render_handwriting` |
| **3D Creations Lane (`v4.14`)** | `get_3d_guide`, `list_3d_assets`, `register_3d_asset`, `validate_3d_spec`, `build_sculta_model`, `render_3d_scene` |
| **Flow JSON Prompts** | `get_flow_json_prompt_guide`, `build_flow_json_prompt`, `validate_flow_json_prompt` |
| **Snippet Catalog** | `browse_snippet_catalog`, `search_snippets`, `get_snippet_recipe`, `list_custom_snippets`, `register_custom_snippet`, `delete_custom_snippet` |
| **Audio & CUDA Whisper** | `inspect_reel_audio`, `transcribe_reel_audio` |
| **Media & Overlays** | `generate_reel_cover`, `generate_reel_scenes`, `regenerate_reel_scene`, `generate_reel_bg`, `render_overlay`, `upload_reel_cover` |
| **Reels & Plans** | `list_reels`, `create_reel`, `get_reel`, `get_reel_brief`, `get_edit_plan`, `upload_edit_plan`, `validate_reel_plan`, `preview_reel_plan`, `build_reel_plan`, `build_reel_scaffold` |
| **Review, Render & Publish** | `review_reel`, `render_reel`, `publish_reel`, `get_queue`, `cancel_job` |
| **Reset & Recovery** | `reset_reel`, `restore_reel`, `list_reset_files`, `read_reset_file` |

---

## 8. Environment Configuration & Operations

### Key Environment Variables (`.env` / `.env.template`)
- **Server & Paths:** `REELS_HOST`, `REELS_PORT` (`8090`), `REELS_API_KEY`, `REELS_PUBLIC_BASE_URL`, `REELS_DATA_DIR`, `VIEDIT_PROJECTS_DIR`, `VIEDIT_CLI`, `REELS_UPLOADS_BASE`, `YOUTUBE_SCRIPT_DIR`
- **Google Flow CDP:** `REELS_CDP_URL` (default `http://127.0.0.1:9223`), `REELS_FLOW_IMAGES_URL` (default `https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357`), `REELS_FLOW_VIDEOS_URL` (default `https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7`)
- **Local CUDA Whisper (`caption_asr.py`):**
  - `REELS_WHISPER_PYTHON` (default `/home/mohamed/vram-gateway/.venv/bin/python`)
  - `REELS_WHISPER_MODEL` (default `/media/data/models/whisper-large-v3-turbo-gguf/whisper-large-v3-turbo-F16.gguf`)
  - `REELS_WHISPER_BACKEND` (default `cuda`)

### Operational Commands
```bash
# Restart & inspect server
systemctl --user restart reels-studio.service
systemctl --user status reels-studio.service --no-pager

# Follow live logs
journalctl --user -u reels-studio.service -f

# Rebuild bundled viedit TypeScript engine
cd /home/mohamed/reels-studio-kit/viedit && npm run build

# Run local CUDA Whisper transcription via REST
curl -X POST http://127.0.0.1:8000/reels/api/<reel_id>/transcribe \
  -H "X-Api-Key: $REELS_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"language": "ar", "apply_captions": true}'
```
