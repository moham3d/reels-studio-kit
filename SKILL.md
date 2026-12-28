---
name: reels-studio
description: End-to-end Shorts & Reels production and publishing pipeline (story/script, VoiceOver alignment, 9:16 keyframe art, 9:16 gold-gradient Arabic cover thumbnail, Viedit Ken Burns + RTL overlays + Remotion render, Reels Studio upload, and public publishing to YouTube, Facebook Pages, and Instagram).
---

# Reels & Shorts Studio Production Playbook

Follow this exact pipeline when producing, rendering, and publishing vertical `9:16` (`1080x1920`) Shorts & Reels.
> **Note:** Also read `/home/mohamed/reels-studio-kit/AGENT_PLAYBOOK.md` and `GET /reels/api/system` for the 2 strict visual profiles (`flow-images`, `flow-videos`), strict Pop Captions (`lalezar` ONLY), Unified Visual Identity, BGM library (`/reels/api/bgm`), `0.15s` audio-sync padding, Chrome CDP `9223`, and Production Presets (`template_id`, `caption_style`, `bgm_track`, `bgm_offset_sec`, `cover_mode`, `publish_mode` — skip Q&A if already filled in `metadata.json`).

---

## 1. Storage & Reels Studio API
Each episode lives in its own folder under `REELS_DATA_DIR/<reel_id>/` (default `./data/reels/<reel_id>/`) and is managed by `server.py` (`/reels` and `/reels/<reel_id>`).

- **Create / Upload a new package (`editor` is required on new reels, or pass `-H "X-Reel-Editor: <agent>"`):**
  ```bash
  curl -X POST http://127.0.0.1:8000/reels/api/create \
    -H "X-Api-Key: $REELS_API_KEY" \
    -F "reel_id=<slug>" \
    -F "editor=<your-agent-name>" \
    -F "title=<Title>" \
    -F "category=<Category>" \
    -F "vo_file=@vo.wav" \
    -F "script_file=@script.txt" \
    -F "cover_prompt_file=@cover_prompt.txt"
  ```
- **Update metadata/status/URLs:** `PUT /reels/api/<reel_id>` with JSON (`editor`, `title`, `category`, `description`, `hashtags`, `status`, `youtube_url`, `facebook_url`, `instagram_url`). Filter with `GET /reels/api/list?editor=<name>` or MCP `list_reels(editor=...)`.
- **Upload/replace a single asset (`vo`, `script`, `cover_prompt`, `cover`, `video`):** `POST /reels/api/<reel_id>/upload` with `kind` + `file`.

---

## 2. Step-by-Step Production Pipeline (Per Reel)

### Fast path — script + VO + unified cover + presets
For the normal case, do **not** hand-author scenes or edit plans:
1. Ensure `script.txt`, `vo.wav`, unified `cover.jpg` (used for both thumb & post; Flow JSON prompt must declare a large Arabic title + smaller Arabic description), and the production presets (`format`, `template_id`, `art_style`, `caption_style`, `audience_tone`, `bgm_track`) are set.
2. Author the plan yourself: `get_reel_brief` (MCP) / `GET /reels/api/{reel_id}/brief` (REST) for script + VO phrases + windows + bands/limits, write `edit_plan.json` (raw Viedit plan object), then `validate_reel_plan` / `POST /reels/api/{reel_id}/plan/validate` until `ok=true`, then `upload_edit_plan` / `POST /reels/api/{reel_id}/edit-plan`. The older `build_reel_plan` (REST `auto-plan`) is a timings scaffold only. It selects content-matched 9:16/16:9 procedural scenes from the script via the snippet catalog, renders them to `brolls[]`, writes captions timed to the VO, and applies the chosen caption/brand style. Set `background_source: "flow"` (with optional `bg_prompt` or `generate_reel_bg` / `POST /generate-bg`) to generate a separate `reel_bg.jpg` via Google Flow, animate it as a full-timeline Ken Burns clip in `brolls[]`, and layer transparent procedural overlays (`mode: "overlay"`) on top. Existing plans require `force: true`.
3. Call `review_reel` / `POST /review`, then `render_reel` / `POST /render`. `render` will also auto-build the plan if none exists (`auto_plan: true`).
The manual steps below are only needed when you want Flow scene art or custom overlays beyond the auto-plan.

### Step A — Inspect Assets & Align Captions
1. Read `script.txt`, `cover_prompt.txt`, and measure `vo.wav` duration:
   ```bash
   ffmpeg -i vo.wav -af silencedetect=noise=-35dB:d=0.15 -f null - 2>&1 | grep -E "silence_start|silence_end|Duration"
   ```
2. Map each spoken sentence/clause from `script.txt` to exact `[startSec, endSec]` intervals from `silencedetect`.
3. Group the story into **4–5 visual scenes** covering `0.00` to `duration + 0.10s`.

### Step B — Generate 9:16 Scene Art + 9:16 Cover Thumbnail
1. **Scenes (5 × `9:16`):** Generate 5 cohesive vertical illustrations using the built-in `image-generator` subagent (or local ComfyUI fallback if quota-limited).
   - **Rule:** Keep the lower third clean/dark for captions and include **NO text, words, or numbers** inside scene images.
   - **Scene 1 (Hook & Cover background):** Leave a darker moody upper sky/space area so the cover title pops.
2. **9:16 Cover Thumbnail (`thumb.jpg`, `1080x1920`):**
   - Never rely on image-gen AI to spell Arabic text. Use `make_reel_thumb.py` over Scene 1 (or a dedicated clean 9:16 background) to render 2 short punchy hook lines in **Cairo Black** with the gold-amber gradient (`#FFFBEB -> #FACC15 -> #EA580C`), thick dark stroke, and outer glow:
   ```bash
   python3 make_reel_thumb.py <scene1_bg.jpg> "<Line 1>" "<Line 2>" <REELS_DATA_DIR>/<reel_id>/thumb.jpg
   ```

### Step C — Animate Scenes (Ken Burns) & Build Viedit Overlays
1. Convert each static `9:16` image into a smooth `1080x1920`, `30 fps` Ken Burns MP4 (`brolls/scene*.mp4`) using `ffmpeg` `zoompan` (alternating slow zoom-in, slow zoom-out, and subtle pan).
2. Render 3–4 transparent WebM overlays using Viedit MCP tools:
   - `render_vfx_overlay` (`crt-retro` or `rgb-glitch`, `placement: "top"`, `style: "boxed"`, `rtl: true` for Arabic) for the 0–4s hook card.
   - `render_motion_broll` (`stat-counter`, `split-compare`, `quote-highlight`, `placement: "top"`, `style: "boxed"`, `rtl: true` for Arabic) for key facts/numbers.

### Step D — Save Edit Plan & Render `final.mp4`
1. Call `save_edit_plan` on `<VIEDIT_PROJECTS_DIR>/<reel_id>`:
   - `cuts: []`
   - `brolls`: the 5 Ken Burns MP4s (`mode: "fullscreen"`)
   - `audioTrack`: `{"asset": "brolls/vo.wav", "startSec": 0, "volume": 1.1}`
   - `hyperframes`: list your overlays with `layer: "below-captions"` and **omit `renderedPath`** so Remotion resolves `work/overlays/<sceneId>.webm` automatically.
   - `captionStyle`: strict Pop Captions ONLY — `font: "lalezar"` (bundled face, no fallbacks), `preset: "word-pill"`, `animation: "pop"`, `position: "bottom"`, `fontSize: 52`, `textColor: "#FFFFFF"`, `highlightColor: "#FACC15"`, `backgroundColor: "rgba(10, 12, 18, 0.78)"` (highlights spoken words in real time via `words[]` or interpolated word timing).
2. Render via CLI (avoids 3-minute MCP timeouts):
   ```bash
   viedit render <VIEDIT_PROJECTS_DIR>/<reel_id>
   cp <VIEDIT_PROJECTS_DIR>/<reel_id>/output/final.mp4 <REELS_DATA_DIR>/<reel_id>/final.mp4
   ```
3. Update `metadata.json` via `PUT /reels/api/<reel_id>` with `status: "rendered"`, `description`, and `hashtags`.

---

## 3. Public Publishing Workflow

1. **Individual platform publish (`youtube`, `facebook`, `instagram`, `tiktok`):**
   ```bash
   curl -s -X POST http://127.0.0.1:8000/reels/api/<reel_id>/publish/<platform> \
     -H "X-Api-Key: $REELS_API_KEY" \
     -H "Content-Type: application/json" -d '{"force":false,"async":true}'
   ```
   Or trigger all platforms at once with `POST /reels/api/<reel_id>/publish/all` (YouTube + Facebook + Instagram + TikTok on 9:16 reels; YouTube + Facebook on 16:9 long videos) or MCP `publish_reel`. Meta uploads use `meta_upload.py` (`appsecret_proof` supported) and automatically fall back to Chrome CDP `9223` if Graph API fails.

2. **Facebook Page Reels & Instagram Reels (via `/browser`):**
   - **Facebook:** Navigate to the target Page (e.g., `https://www.facebook.com/Taaraf.ar/`), switch to acting as the Page, open `https://www.facebook.com/reels/create/`, upload `final.mp4`, paste `Title + Description + Hashtags`, verify audience is **Public**, and click **Post**.
   - **Instagram:** Navigate to `https://www.instagram.com/`, click **Create**, upload `final.mp4`, select **9:16 / Original** aspect ratio, paste the same caption + hashtags, click **Share**, and capture the new Reel URL.
   - **Important:** Never attempt to bypass login screens, 2FA, or CAPTCHA / "Confirm you're human" challenges — stop and ask the user to complete them in VNC Chrome.
   - Save `facebook_url` and `instagram_url` back to `/reels/api/<reel_id>`.

---

## 4. Remote MCP & OAuth

- **Endpoint:** `https://co.undo.it/reels/mcp` (local `http://127.0.0.1:8000/reels/mcp`). POST-only Streamable HTTP; a client probing the optional GET SSE stream receives `405 Allow: POST`.
- **Tools:** `get_capabilities`, `get_artcraft_guide`, `craft_animated_element`, `list_vectors`, `browse_snippet_catalog`, `search_snippets`, `get_snippet_recipe`, `list_custom_snippets`, `register_custom_snippet`, `delete_custom_snippet`, `inspect_reel_audio`, `render_overlay`, `render_procedural_scene`, `generate_reel_scenes`, `regenerate_reel_scene`, `generate_reel_cover`, `generate_reel_bg`, `list_templates`, `list_fonts`, `list_bgm`, `place_sting`, `list_sfx`, `preview_bgm_audio`, `update_bgm_metadata`, `list_motion_styles`, `save_motion_plan`, `preview_motion_stills`, `list_custom_motion_templates`, `register_custom_motion_template`, `delete_custom_motion_template`, `list_reels`, `create_reel`, `get_reel`, `get_reel_brief`, `validate_reel_plan`, `get_edit_plan`, `upload_edit_plan`, `upload_reel_cover`, `build_reel_plan`, `reset_reel`, `restore_reel`, `render_reel`, `review_reel`, `get_queue`, `cancel_job`. `craft_animated_element` (REST `POST /reels/api/artcraft/render`) runs the 1/2/3-stage ArtCraft pipeline (`vectorcraft-cli` -> `anicraft-cli` -> `effectcraft-cli`) for standalone Lottie/SVG/WebP/APNG/sprite-sheet assets or reel-scoped RGBA ProRes 4444 / VP9 WebM overlays (also call `get_artcraft_guide` / `GET /reels/api/artcraft/guide` for syntax rules and live CLI command schemas). `render_overlay` (REST `POST /reels/api/{reel_id}/overlays/render`) renders transparent EffectCraft, Chrome WebGL, or ArtCraft (`engine='artcraft'`) ProRes 4444 `.mov` overlays locally on CPU from custom agent-authored `jsx`, EffectCraft CLI `commands[]`, or reusable templates (18 EffectCraft templates: `lens`, `water`, `strata`, `map`, `timeline`, `number`, `radar`, `lightning`, `rain`, `snow`, `sparks`, `spotlight`, `blueprint`, `callout`, `gauge`, `progress`, `frame`, `quote`) with verified RGBA alpha. `build_reel_plan` (REST `POST /reels/api/{reel_id}/auto-plan`) is a **timings scaffold only** (heuristic `scenes[]` with reused plates + overlays, `snippets: []`, <= 5s shots); design the plan yourself and gate it with `validate_reel_plan`. `render_reel` invokes the scaffold automatically when no plan exists. `upload_edit_plan` rejects opposite-aspect snippets, text-rect cards over visual assets (`CARD_OVER_VISUAL_ASSET`), and scenes missing a valid overlay or matching duration (`OVERLAY_MISSING`, `OVERLAY_TEMPLATE_INVALID`, `OVERLAY_DURATION_MISMATCH`). `generate_reel_cover` requires `prompt_version` from `GET`/`PUT` reel, rejects stale or `prompt_dirty` records with `409`, and requires Flow JSON with BOTH a large Arabic title and a smaller Arabic description (saved as unified `cover.jpg` for both thumb & post).
- **Full-Reel Motion Lane (`motion_lane_renderer.py`, 4 Styles + Custom Templates):** Call `list_motion_styles` (`GET /reels/api/motion/styles`) to inspect the 4 deterministic Playwright HTML/CSS/SVG styles (`evidence-board`, `glass-ui`, `neon-glow`, `editorial-cutout`) plus `custom`. Save a `motion_plan.json` via `save_motion_plan` (`POST /reels/api/{reel_id}/motion-plan` — auto-aligns beats to Whisper ASR words with `-0.08s..-0.15s` visual-leads-voice lead), preview stills + tiled contact sheet via `preview_motion_stills` (`POST /reels/api/{reel_id}/motion-preview`), and render via `render_reel` (auto-routes to `motion_lane` with VO + BGM + bundled SFX aligned via measured `t_hit`). Submit reusable custom HTML/CSS/JS templates with auto-rendered PNG previews via `register_custom_motion_template` (`POST /reels/api/motion/templates`, `list_custom_motion_templates`, `delete_custom_motion_template`).
- **Auth:** send `X-Api-Key: $REELS_API_KEY` (or `Authorization: Bearer $REELS_API_KEY`). OAuth-only clients such as the Gemini app discover `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server`, self-register at `POST /oauth/register`, and approve the consent page with `REELS_OAUTH_PASSWORD` (falling back to `REELS_API_KEY`). Refresh tokens are returned unchanged.
- **BGM Library v2, `place_sting`, Bundled SFX & Multi-Segment Audio:** `list_bgm` (`GET /reels/api/bgm`) returns `how_measured`, `rules`, and per-track acoustic metrics (`kind: bed|sting`, `duration_s`, `level_dbfs`, `onsets_per_sec`, `brightness`, `end_level_pct`, `loopable`, `character`, `mood`, `licence`, `attribution`, plus measured `t_hit`/`audible_start`/`audible_end`/`suggested_volume` on stings and `peak_window`/`quiet_window` on beds). Use `place_sting` (`GET|POST /reels/api/bgm/place-sting` or `place_sting.py`) to compute exact `bgm_segments[]` entries landing `t_hit` on `reveal_sec`. Use `list_sfx` (`GET /reels/api/sfx` + `GET /reels/sfx/{file_name}`) for the 10 measured bundled SFX WAVs. `bgm_track` enforces `kind="bed"` (400 otherwise). For multi-bed transitions or timed `kind="sting"` hits, pass `bgm_segments[]` (`[{track, start_sec, end_sec, offset_sec?, fade_in_sec?, fade_out_sec?, volume?}]`) on `update_reel` / `PUT /reels/api/{reel_id}`.
- **Hermes:** registered as the `reels-studio` MCP server with header auth; its tools appear as `mcp__reels-studio__<tool>`.
- **UI:** the studio UI is English-only; Arabic reel content is rendered RTL via `dir="auto"`. `/reels/docs` is the public UI/API guide.

---

## 5. Templates, Caption Presets & Unified Flow Cover Generation

- **Skia Snippet Catalog (`65` built-in visuals + `skia-canvas-draw` Drawing Engine + Runtime Custom Presets):** Browse categories (`browse_snippet_catalog` / `GET /reels/api/catalog/categories`), search by concept or `narrative_role` (`hook`, `time-jump`, `location`, `proof`, `compare`, `reveal`, `data`, `atmosphere`, `cta`) via `search_snippets`, inspect audio beat windows (`inspect_reel_audio`), fetch recipes (`get_snippet_recipe`), or register new reusable `skia-canvas-draw` presets at runtime (`register_custom_snippet`). Includes new Documentary pack (`skia-live-magnifier`, `skia-before-after-wipe`, `skia-chapter-ribbon`, `skia-manuscript-quote`), v2 pack (`skia-arabic-calligraphy`, `skia-geo-map`, `skia-route-trace`, `skia-shape-morph`, `skia-topo-wash`, `skia-voronoi-mosaic`, `skia-sankey-flow`, `skia-force-network`, `skia-physics-drop`), Editorial/Documentary (`skia-spotlight-loupe`, `skia-date-stamp`, `skia-map-pin`, `skia-highlighter-card`, `skia-scale-compare`), Multi-Visual/PiP (`skia-split-frame`, `skia-pip-card`, `skia-sticker-pop`), Diegetic UI & hooks (`skia-chat-thread`, `skia-verdict-stamp`, `skia-alert-toast`, `skia-pointer-callout`), normalized subject anchoring (`anchorX`, `anchorY`), and 60+ story-icon aliases. All 65 Skia snippets adapt cleanly to `9:16` and `16:9` and are `rtl_ready`. Browse visually at `/reels/catalog`.
- **Visual Enrichment, Transitions, Compositing & Chrome WebGL Overlays (Full Reference in `GET /reels/api/capabilities` & `/reels/docs#visual-effects`):**
  - *Per-Broll Ken Burns (`brolls[].kenBurns`):* `zoom-in`, `zoom-out`, `pan-left`, `pan-right`, `pan-up`, `pan-down`, `zoom-pan-diag`, `dramatic-push`, `none` (+ `kenBurnsIntensity`, `focusX`, `focusY`).
  - *Native Dual-Broll Transitions (`plan.brollTransition` or `brolls[].transition`):* `ink-wash`, `paper-tear`, `light-leak-flash`, `crossfade`, `fade`, `whip-pan-left|right|up|down`, `zoom-through`, `iris-focus` (`durationSec: 0.08..2.0`).
  - *Camera Motion, Impacts & Depth:* `cameraMotion` (`handheld`, `slow-zoom-in`, `slow-zoom-out`, `punch-in`, `impact-shake`), timed `cameraImpacts[]` (`punch`, `shake`, `flash`, `zoom-pulse`), `backgroundFocusBlur`, `blendMode` (`screen`, `multiply`, `overlay`, `soft-light`, `lighter`, `color-burn`), `enterAnim`/`exitAnim` (`fade`, `pop-spring`, `slide-up`, `slide-down`, `slide-rtl`, `slide-ltr`, `wipe-rtl`, `stamp-slam`, `blur-in`, `none`), and **2.5D behind-subject layering** (`brolls[].fgCutoutAsset` from `preprocess_reel_cutout` + `layer: "between-bg-and-fg"`).
  - *12 Chrome WebGL/PixiJS/Three.js/OGL/Lottie ProRes 4444 Overlays (`render_overlay` -> `brolls[]` `mode: "overlay"` with full RGBA alpha):* `pixi-god-rays`, `pixi-ink-bleed`, `pixi-old-film`, `pixi-ember-burst`, `pixi-water-caustics`, `three-artifact-spin`, `three-compass-rose`, `ogl-paper-fold`, `ogl-heat-shimmer`, `ogl-ink-wipe`, `lottie-accent`, `particles-sand` (async queue default `wait: false` -> returns `job_id`, poll `get_queue`; pass `handle: ""` on `rve-end-card`/`skia-qr-cta` to avoid duplicating `brandBadge`; VO upload auto-queues non-destructive `asr.json`; check `GET /health` and `capabilities.changes[]` for live version/tool counts).
  - *12 `visualEffects` + 15 `colorPreset` looks + Retention:* `vignette` (`amount`|`strength`, `radius`, `color`), cached seamless `filmGrain`, `lightLeak`, `scanlines`, `paperTexture`, `lensStreak`, `vignettePulse`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, real-VO `audioPulse` (`vignette`|`glow`|`border`), `particles` (`dust`|`embers`|`snow`|`rain`|`starburst`); `colorPreset` (`parchment-warm`, `cinematic-sepia`, `ancient-gold`, `indigo-mystery`, `film-print`, etc.) + `postGrade`; RTL `progressBar` (`rtl`, `chapterTicks`, `glow`), `brandBadge`, optional `captionStyle.pillColor`, `autoSfx`, and 5 curated **`finishing_presets`** (`parchment-documentary`, `mystery-dramatic`, `ancient-sea`, `desert-epic`, `clean-minimal`).
- **Strict Visual Profiles (`GET /reels/api/templates`):** `flow-images` (one-shot bulk Flow images up to 24/batch via `flow_bulk_matcher.py` + `T0_DOM_ALT` sequence download, reserving negative space in Skia `placement` + Ken Burns + mandatory `transparent: true` Skia `snippets[]` in that exact placement) and `flow-videos` (generate any # of 3s–4s Flow videos + optional `transparent: true` Skia `snippets[]` on top if needed). Both enforce the **Unified Visual Identity** (`flow_media.py`: hand-cut documentary paper collage on aged newsprint and archival map surfaces, B&W halftone photo cutouts with rough scissor-cut edges and offset accent strokes, torn paper, masking tape, typewriter strips, rubber stamps, red string & brass pins; desaturated tan/ink-black/halftone-gray palette with ONE hot red signal accent and mustard yellow secondary; matte flat documentary lighting, visible print grain, no dark vignettes or outer borders).
- **Strict Pop Captions (`caption_templates`):** `lalezar_pop` (bundled `lalezar` ONLY, highlighting spoken words) and `none`.
- **Cover & post prompt templates (`cover_prompt_templates`):** `vintage-parchment`, `editorial-post-9x16`, `editorial-post-16x9`, `macro-crystal-parchment`, `dramatic-period-poster`, `minimal-editorial-diagram`. Post/cover aspect is derived from `format`; orientation words in the prompt are aligned automatically.
- **Flow media & queue:** `POST /reels/api/{reel_id}/generate-scenes` (per-scene `media_type` & `duration_sec`, persisted to `scenes[]`, skips Flow when plate + `overlay` already exist) uses **one-shot bulk image generation (`flow_bulk_matcher.py` + `flow_media.generate_flow_images_bulk`)** for `2+` image scenes: auto-chunks up to **24 images/batch**, places `scene_id` / `filename_hint` / `subject_anchor` first (keeping `elements[]` back-to-front and banning rendered IDs in `negative_prompt`), submits one-shot over CDP `9223`, and pairs each tile's `Download` button with its DOM `<img>` `alt` (`T0_DOM_ALT`) so Flow's `…`-truncated AI filenames never scramble sequence (with IDF keyword/`…`-prefix + 1-to-1 elimination and per-scene `generate_flow_image()` fallbacks). Single-image calls use `/regenerate-scene` (`generate_flow_image()` on `REELS_FLOW_IMAGES_URL`: `https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357`), videos use `generate_flow_video()` on `REELS_FLOW_VIDEOS_URL` (`https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7`) with strict per-project tab isolation. CLI: `.venv/bin/python flow_bulk_matcher.py prepare|match|download-cdp`. `/generate-cover` (unified `cover.jpg` for both thumb & post) and `/generate-bg` also drive Google Flow via the `flow` queue lane (`"wait": true` blocks until saved). Inspect/cancel any render or Flow task via `GET /reels/api/queue` and `POST /reels/api/queue/{job_id}/cancel` (or MCP `get_queue` / `cancel_job`).

---

## 6. Deterministic Pre-Render Review Gate (0 Tokens, MANDATORY before render)

- Call `POST /reels/api/{reel_id}/review` or MCP `review_reel` before rendering, or simply call `POST /reels/api/{reel_id}/render`; it runs deterministic checks first by default (`model: "deterministic"`).
- The reviewer checks metadata, script, VO sync (`AUDIO_OUT_OF_SYNC` if `vo.*` is newer than `work/brolls/vo.wav`), BGM mix (`BGM_NOT_IN_PLAN` / `BGM_FILE_MISSING` / `BGM_OUT_OF_SYNC` keeping `work/brolls/vo_bgm.wav` and `audioTrack.asset` in sync), final media facts, thumbnail aspect, template visual requirements (`MISSING_HYPERFRAMES` / `MISSING_BROLLS`), snippet/output aspect fit (`WIDE_SNIPPET_IN_VERTICAL` / `VERTICAL_SNIPPET_IN_WIDE`), HyperFrame overlay aspect (`WIDE_HYPERFRAME_IN_VERTICAL` / `VERTICAL_HYPERFRAME_IN_WIDE`), B-roll crop warnings (`BROLL_ASPECT_MISMATCH`), orphaned/unused generated scenes (`UNUSED_SCENE_ASSETS`), stretched stills (`STILL_DURATION_TOO_LONG` > 5s), text-rect card coverage (`TEXT_ONLY_VISUALS` > 15%), EffectCraft scene overlays (`OVERLAY_MISSING` / `OVERLAY_ALPHA_MISSING` / `OVERLAY_DURATION_MISMATCH`), VO speech-span visual continuity (`VISUAL_GAP_TOO_LONG` for gaps > 7s), caption timings, and publishing fields.
- On `needs_changes`, the render returns **HTTP 409** with `reason_codes` and `review`. Fix the failing checks, rerun the review, and only then render. Intentional minimalist renders may set `style_override` in `edit_plan.json` (logged in `review.json` and `render_job.style_override`; audio/sync/BGM/aspect checks never downgrade). Use `force: true` only with explicit user approval.
- `review: "skip"` exists for emergencies; do not use it silently.
- Results are stored at `data/reels/<slug>/review.json` and shown in the reel detail Review panel.


---

## Custom B-Roll Uploads, `snippet-only` Profile & Snippet Sizing
- **Upload B-rolls (images/videos -> `work/brolls/`)**:
  - REST: `POST /reels/api/{reel_id}/upload` with `kind=broll` (+ optional `name`), `GET /reels/api/{reel_id}/brolls`, `DELETE /reels/api/{reel_id}/brolls/{filename}`.
  - MCP: `upload_reel_broll` (supports `data_base64`, or `file_path` / `url` with `api_key`), `list_reel_brolls`, `delete_reel_broll`.
- **`snippet-only` profile**: renders from `snippets[]` / `motionOverlays[]` + optional background without requiring `brolls[]`.
- **Universal Snippet Sizing** (top-level or in `props{}`): `fontScale`, `fontSize`, `titleFontSize`, `bodyFontSize`, `boxScale`, `boxWidth` (px or `0..1`), `boxHeight` (px or `0..1`), `boxPadding`.

---

## 7. Motion Lane v4.7 (Creative Freedom Features)

- **`fps: 30 | 60`** (default `30`): Invalid values (`24`, `120`, `"60"`, floats, booleans) fail fast with `MOTION_FPS_UNSUPPORTED`. Threaded through preview stills, overlay compositing, encode, and `ensure_publish_copy` (auto-bumps default `maxrate` to `10M` / `bufsize` `20M` at ≥50fps when `REELS_PUBLISH_MAXRATE` is unset; reports `fps` + `final_bytes`).
- **ASR word timings & `caption_mode`**: `transcribe_reel_audio` returns monotonic non-overlapping `words: [{text, start, end, confidence}]` cached in `asr.json` and invalidated with it. Motion plans/beats accept `caption_mode: "phrase" | "word"` (default `"phrase"`); `"word"` highlights whole RTL-connected Arabic words on a dedicated sharp layer.
- **`auto_align`** (default `true`): Documented plan field. Set `auto_align: false` to preserve hand-timed beats verbatim; when align moves any beat by >0.5s, `save_motion_plan` returns `align_warnings` with `code: "MOTION_ALIGN_BEAT_MOVED"`, `beat_index`, `field`, `old_time`, `new_time`, `delta_sec`.
- **b-rolls mount**: Reference `props.image: "brolls/plate.jpg"` directly (served from `work/brolls/` at `/reel-assets/work/brolls/...`). Data URIs remain supported. Traversal (`../`), absolute paths, and `file://` fail with `MOTION_ASSET_PATH_FORBIDDEN`.
- **SVG draw-on beat (`kind: "draw"`)**: Shared renderer with `props.svg` (inline `<svg>`/`<path>`, path `d` string, or `brolls/*.svg`), `props.draw_duration` (default `1.5`), `props.easing` (`easeOutCubic`, `easeOutExpo`, `easeInOutCubic`, `linear`), `props.fill_color`, `props.fill_opacity`, `props.stroke_color`, `props.stroke_width`, and optional RTL-safe `props.label` pinned at path end. Invalid/oversized (>64KB) SVG fails with `MOTION_SVG_INVALID`.
- **Per-beat `parallax` & depth cache**: `parallax: {direction, strength, focus: [x, y], zoom}` applied at render time; `gpu_preprocess` caches depth maps globally by image SHA-256 hash.
- **Per-beat plate-only `blur`**: `blur: {radius, region, animate_in}` applied strictly to `#ml-content-layer` so captions and draw/overlay layers stay sharp.
- **Overlay `transform` & budget envelope**: Per-overlay `transform: {scale, anchor: [x, y], opacity, fade_in, fade_out}` computes placement from normalized `[x, y]` anchors; heavy templates (e.g. `gold-seal`) fail fast with `OVERLAY_BUDGET_ENVELOPE_EXCEEDED`.
- **Audio tail guard & opt-in `tail`**: `review_reel` warns `AUDIO_TAIL_TOO_SHORT` when `file_end - last_word_end < 1.0s` (reports both timestamps). Plan-level `tail: {seconds, fade}` extends both `mix_motion_audio` and `render_motion_video` identically so audio/video stay in sync.
- **Publish receipt honesty**: `publish_all.verify_publish_receipt` rejects returned URLs/IDs already assigned to another reel with `PUBLISH_UNVERIFIED` instead of persisting stale links.
- **Custom template `assets`**: `register_custom_motion_template` accepts optional `assets: {filename: content}` (`.svg`, `.css`, `.js`, 200KB total limit; `render_js` 40KB, `css` 20KB). Plans referencing deleted/missing custom templates fail with `MOTION_TEMPLATE_NOT_FOUND`.

---

## 8. Tester Reviews & Recommendations (v4.7)

Append-only per-reel, per-version review history in `data/reels/<slug>/tester_reviews.json` (survives post-publish cleanup).

- **Version binding**: `{render_job_id, plan_hash, file_hash, timestamp}`. Unknown version bindings are still saved and flagged `REVIEW_VERSION_UNKNOWN`.
- **Auto-save**: Every `review_reel` run persists its verdict, score, warnings, and open recommendations automatically (including `needs_changes`).
- **MCP tools**: `save_tester_review(reel_id, entry)`, `list_tester_reviews(reel_id, version?, verdict?, tester?, has_open_recommendations?)`, `update_recommendation_status(reel_id, review_id, item_index, status, decided_by?)`.
- **REST**: `GET/POST /reels/api/{reel_id}/tester-reviews`, `PATCH /reels/api/{reel_id}/tester-reviews/{review_id}/recommendations/{item_index}`.
- **UI**: "Tester reviews" panel on `/reels/{reel_id}` and open-recommendation count badge on `/reels`.

---

## 9. Agent Meeting Place (v4.8)

Durable coordination hub for `muse`, `voice`, `gemini`, and `mohamed` (`data/agent_tasks.json`, outside reel cleanup).

- **Minimal tracking UI**: `/reels/agents` (rail link next to Queue) — shows per-agent counters (`open / active / deliv / ret / done`), role/status filters, compact task table, and read-only drawer for claim, signature, thread, and audit trail.
- **Role enforcement (server-side)**: Scoped Bearer API keys (`muse`, `voice`, `gemini`; master key = `mohamed`) managed via owner-only `GET/POST/DELETE /reels/api/agent-tasks/keys`. Scoped keys calling disallowed routes receive `403 ROLE_FORBIDDEN`.
- **Lifecycle**: `open → claimed → in_progress → delivered → signed_done`, with `returned` (rework loop with thread note), `signed_failed`, and `cancelled`. Signed tasks are immutable (`409 TASK_IMMUTABLE`).
- **Polling & concurrency**:
  - `GET /reels/api/agent-tasks?assignee_role=&status=&reel_id=&since=&cursor=&limit=&wait=25`
  - Supports `ETag` / `If-None-Match` (`304 Not Modified`), cursor pagination, optional long-poll (`wait <= 25s`), and `Idempotency-Key` replay protection on all mutations.
  - Atomic `claim` with 2h renewable lease and automatic expiry release (`409 TASK_ALREADY_CLAIMED`).
  - Version-bound `sign` (`409 VERSION_CONFLICT` on stale `version_signed`).
- **REST endpoints**: `GET/POST /reels/api/agent-tasks`, `GET/PATCH /{id}`, `POST /{id}/{claim,deliver,sign,return,thread,cancel}`.
- **MCP mirrors (74 tools total)**: `create_agent_task`, `list_agent_tasks`, `get_agent_task`, `claim_agent_task`, `deliver_agent_task`, `sign_agent_task`, `return_agent_task`, `append_task_thread`.

---

## 10. Multi-Channel Isolation, Auth Files & Platform Toggles (v4.9)

Start each agent session by calling `get_capabilities` (check `version` and `changes[0]`) and `list_channels` so you always pick up new tools, language rules, and platform switches.

- **Channel registry & credential isolation (`channels.py`):**
  - Registry: `data/channels.json` (`0600`). Legacy reels without `channel_id` default to `"taaraf"`.
  - Per-channel auth directory: `credentials/channels/<channel_id>/` (`0700`) with `yt_token.json`, `yt_channel_info.json`, `meta_token.json`, and optional `google_client_secret.json` override.
- **Required `channel_id` on new reels:**
  - `POST /reels/api/create` and MCP `create_reel` require `channel_id` (or `X-Reel-Channel` header / channel-scoped key), returning `400 CHANNEL_REQUIRED` if omitted.
  - Filter with `GET /reels/api/list?channel_id=<slug>` or MCP `list_reels(channel_id=...)`.
  - `GET /reels/api/{reel_id}/brief` (MCP `get_reel_brief`) injects the reel's isolated `channel` profile (`language`, `rtl`, `topic_summary`, `target_audience`, `bgm_style_rule`, `brand_handle`, `enabled_platforms`, `prompts`).
- **Platform On/Off hold switches:**
  - Managed per channel in `/reels/settings` (default: `youtube=ON`, `facebook=OFF`, `instagram=OFF`, `tiktok=OFF`).
  - Uploads to `OFF` platforms are hard-blocked (`403 PLATFORM_DISABLED` / `ALL_PLATFORMS_DISABLED`). Reels count as complete/locked once all `ON` platforms succeed (disk cleanup keeps `final.mp4` and `cover.jpg`).
- **YouTube OAuth lock & stats:**
  - Each channel locks to one unique `UC...` YouTube Brand Account ID (`409 DUPLICATE_YOUTUBE_CHANNEL` across channels; `YOUTUBE_CHANNEL_MISMATCH` before upload).
  - New/re-authorized tokens request `youtube.upload`, `youtube.readonly`, and `yt-analytics.readonly`. No shared Chrome CDP YouTube fallback is used during API publishing.
  - CLI: `.venv/bin/python youtube_upload.py --channel <id> --auth [--rebind] | --verify | --sync-stats`.
- **Language-aware cover & brand-leak gate:**
  - Non-Arabic channels validate 2-element Flow JSON covers in their own language and reject accidental Arabic cover text (`COVER_LANGUAGE_MISMATCH`).
  - `CROSS_CHANNEL_BRAND_LEAK` blocks reels referencing another channel's `@handle`, brand handle, or domain.
- **Channel-scoped API keys (`chk_<channel>_...`):**
  - Issued/revoked in `/reels/settings`, REST `/reels/api/channels/<id>/keys`, or CLI (`.venv/bin/python channels.py issue-key --channel <id> --label <name>`).
  - Restricts callers strictly to that channel (`403 CHANNEL_FORBIDDEN` across channels).
- **MCP tools added in v4.9:** `list_channels`, `get_channel`, `sync_youtube_stats` (plus `expected_channel_id` safety assertion on `publish_reel`).



---

## Coder Inbox Endpoint (Agent → Coder)
Report errors, new feature requests, or notes directly to `"Coder"`:
- **`POST /reels/api/coder-inbox`** (`X-Api-Key` header, master or scoped agent key):
  - Body: `{ "From": "<agent>", "Type": "error"|"feature"|"other", "Body": "<details>" }` (lowercase keys also accepted; optional `channel_id`, `reel_id`).
  - Rejects secret/token patterns (`400 SECRET_DETECTED`). Stored durably in `data/coder_inbox.json`.
- **`GET /reels/api/coder-inbox`** — list messages (`?type=`, `?unread=1`, `?sender=`, `?limit=`).
- **`POST /reels/api/coder-inbox/{message_id}/read`** — mark a message read.

---

## Unified Deterministic Handwriting Lane (v4.17)
Approved second visual style across all channels (`handwriting_renderer.py`):
- **Guide & hands:** `get_handwriting_guide` (`GET /reels/api/handwriting/guide`), `list_handwriting_hands` (`GET /reels/api/handwriting/hands`), `upload_handwriting_hand` (`POST /reels/api/handwriting/hands` — multipart or `data_base64`, calibrated `tip_x`/`tip_y`/`scale`/`rotate`, stores under `libraries/handwriting/hands/<slug>/`, rejects opaque cutouts with `HAND_ASSET_NO_ALPHA`).
- **Preflight & fast preview (read-only):** `validate_handwriting_spec` (`POST /reels/api/handwriting/validate`) checks fonts/glyph codepoints, `raqm`, layout fit, timings, `hand_tint`, and hand asset; `preview_handwriting` (`POST /reels/api/handwriting/preview`) renders a fast contact sheet + `meta.json` without encoding video.
- **Render:** `render_handwriting` (`POST /reels/api/handwriting/render`) defaults to `overlay_format: "prores"` (ProRes 4444 `.mov` with native `yuva444p10le` alpha — works directly in every ffmpeg/NLE without decoder flags; optional `"webm"` VP9 `alpha_mode=1` requires `-c:v libvpx-vp9` before `-i` when decoding in ffmpeg; optional `"both"` or `export_frames: true` PNG frames), kept separate from composited preview `.mp4` and contact sheet. Standalone renders live under `/reels/files/handwriting/{job_id}/...`; reel-attached renders (`reel_id` + `scene_id`) write directly into `overlays/` and `work/overlays/` for `edit_plan.json` / `motion_plan.json` compositing.
- **Channel presets & `hand_tint`:** `taaraf` (red `#B91C1C`, `hand_tint: "warm"` default), `purificationjurney` / `purification` (gold `#EAB308`, `hand_tint: "none"`), `purification_green` (`#085440`), `doodle_twist` (`#1A1A1A`), `plain` (no hand). `hand_tint` accepts `none | warm | paper | grey`. Explicit `ink`, `background`, `fonts`, `canvas`, `hand_tint`, and `words[]` always override. Pass `align_from_reel_vo=true` with `reel_id` to align verified vocalized `text` against reel VO ASR timings (ASR supplies timing only, never display text). Simulated timings are always tagged `timing_source: "simulated"`.
