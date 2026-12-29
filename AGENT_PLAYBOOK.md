# AGENT_PLAYBOOK.md — Reels & Shorts Production & Publishing Playbook

This is the **authoritative, end-to-end operating manual** for any AI agent working on `/home/ubuntu/reels-studio-kit`. Follow every rule and tool invocation pattern below strictly.

---

## 1. Mandatory Docs to Read First
Before starting any task, read:
1. `/home/ubuntu/reels-studio-kit/README.md`
2. `/home/ubuntu/reels-studio-kit/SKILL.md`
3. `/home/ubuntu/reels-studio-kit/viedit/AGENTS.md`
4. `/home/ubuntu/reels-studio-kit/viedit/CLI.md`

---

## 2. Environment & Service Map
- **Project Root:** `/home/ubuntu/reels-studio-kit`
- **Python Venv:** `/home/ubuntu/reels-studio-kit/.venv/bin/python`
- **Reels Studio Server:** PM2 process `reels-studio` (`http://127.0.0.1:8000/reels`, public `https://app.digitexc.com/reels`).
- **API Key & Editor Attribution:** Read `REELS_API_KEY` from `/home/ubuntu/reels-studio-kit/.env`. Pass via `X-Api-Key` header. Creating a new reel (`POST /reels/api/create` or MCP `create_reel`) **requires** `editor` (your agent/client name, max 64 chars, e.g. `claude-code`, `gemini`, `codex`, `hermes`) or the `X-Reel-Editor` HTTP header; filter with `GET /reels/api/list?editor=...` or `list_reels(editor=...)` and update via `PUT /reels/api/{reel_id}`. The key is not accepted in query strings; browsers use an HttpOnly media-session cookie (`POST /reels/api/session`) for `/reels/files/*` media tags.
- **Reels Data Directory:** `/home/ubuntu/reels-studio-kit/data/reels/{reel_id}/`
  - Contains: `metadata.json`, `script.txt`, `cover_prompt.txt`, `vo.wav`, `cover.jpg` (unified for both thumb & post), `final.mp4`.
- **Viedit Projects Directory:** `/home/ubuntu/reels-studio-kit/data/viedit_projects/{reel_id}/`
- **Viedit CLI & MCP:**
  - CLI: `node /home/ubuntu/reels-studio-kit/viedit/dist/cli.js`
  - MCP: `node /home/ubuntu/reels-studio-kit/viedit/dist/mcp.js`
- **Remote MCP image upload:** `upload_reel_cover` accepts raw base64 or `data:image/...;base64,...` URIs (JPEG/PNG/WebP, max `REELS_MAX_IMAGE_UPLOAD_MB`, default 10 MB) and saves unified `cover.<ext>` (used for both thumb & post). REST equivalent: `POST /reels/api/{reel_id}/upload` with `kind=cover`.
- **Cover Generator:** `/home/ubuntu/reels-studio-kit/make_reel_thumb.py` (renders 9:16 `1080x1920` gold-gradient Arabic hook covers `thumb.jpg`).
- **YouTube API:** `/home/ubuntu/reels-studio-kit/youtube_upload.py` using `/home/ubuntu/reels-studio-kit/credentials/yt_token.json` (`youtube.upload` + `youtube.readonly`).

---

## 3. Shared Chrome Browser (CDP) — Reuse Existing Tabs
- **CDP URL:** `http://127.0.0.1:9223` (`--remote-debugging-port=9223`)
- **Binary:** `/opt/google/chrome/chrome`
- **Profile Dir:** `/home/ubuntu/chrome-automation` (Xvfb display `:99`)
- **Strict Rule:** NEVER launch a new headless browser or close existing tabs. Always attach via Playwright:
  ```python
  browser = await p.chromium.connect_over_cdp("http://127.0.0.1:9223")
  page = next((x for x in browser.contexts[0].pages if TARGET_DOMAIN in x.url), None)
  ```
- Keep these tabs open and logged in:
  - Google Flow (`flow.google.com`)
  - YouTube Studio (`studio.youtube.com/channel/UCCOlY0iaVRZL1-FSpCHgEag`, `@taaraf_eg`)
  - Facebook Page (`https://www.facebook.com/taaraf.eg/`)

---

## 4. Mandatory Pre-Production Q&A (Skip Only When Presets Are Filled)
1. **Check `GET /reels/api/{reel_id}` (or `GET /reels/api/system`) first!**
   - **Format & Derived Orientation (Single Source of Truth):**
     - `format` is `"reel"` (default if empty/missing) or `"long"`. Filter pipelines with `GET /reels/api/list?format=reel` or `?format=long`.
     - **NEVER** hardcode `9:16`. Always derive orientation and unified cover aspect ratio from `format`:
       - `format == "reel"` → Video `9:16` (`1080x1920`), Unified Cover `9:16` (`cover.jpg`).
       - `format == "long"` → Video `16:9` (`1920x1080`), Unified Cover `16:9` (`cover.jpg`).
   - **Art Style (`art_style` — Visual Direction for Google Flow):**
     - Fetch `art_styles` from `GET /reels/api/system` (`dramatic-period`, `cinematic-realistic`, `ink-sketch`, `vintage-painting`, `stylized-3d`, `minimal-editorial`).
     - Always inject the matching `art_style` suffix + derived orientation (`Vertical 9:16` vs `Landscape 16:9`) + `no text, no watermark` into **every** Google Flow scene prompt so all scenes share one cohesive visual identity!
   - **Caption Style (`caption_style`) & Tone (`audience_tone`):**
     - `caption_style`: **STRICT Pop Captions ONLY** — `lalezar_pop` (default) or `none` (bundled `lalezar` ONLY, highlighting spoken words).
     - `audience_tone`: `curious-documentary`, `dramatic-story`, or `fast-punchy`.
   - If the user already filled the Production Presets in `metadata.json` (`format`, `template_id`, `art_style`, `caption_style`, `audience_tone`, `bgm_track`, `bgm_offset_sec`, `cover_mode`, `hook_line1`, `hook_line2`, `publish_mode`, `publish_platforms`, `scheduled_at`, `cover_prompt`), **do NOT ask repetitive questions** — execute directly with those presets.
2. **If presets are missing**, ask the user and wait for confirmation before generating visuals, rendering, or publishing/scheduling:
   - **Reel ID:** Which `reel_id` to produce (`GET /reels/api/list`).
   - **Strict 2-Profile Visual Templates & Unified Visual Identity (`GET /reels/api/templates`):**
     - `flow-images` — Generate any # of Flow images (`POST /reels/api/{reel_id}/generate-scenes`, `media_type="image"`) with prompts reserving clean negative space in each scene's Skia `placement` (`top`, `center`, `bottom`, `fullscreen`), animate with Ken Burns, layer `transparent: true` Skia `snippets[]` on top in that exact placement, and use Pop Captions (`lalezar_pop`).
     - `flow-videos` — Generate any # of 3s–4s Flow videos (`POST /reels/api/{reel_id}/generate-scenes`, `media_type="video"`), use Pop Captions (`lalezar_pop`), and optionally layer `transparent: true` Skia `snippets[]` on top if needed.
     - **Unified Visual Identity (auto-enforced in `flow_media.py`):** Pen-and-ink line art with fine hatching/cross-hatching over soft watercolor washes on aged parchment; sepia/cream/burnt ochre/deep indigo shadows with a single vibrant pop of glowing red-orange on the focal subject; ornate Art Nouveau & cartography border with compass roses, flourishes, and retro aviation altimeter dials; plus swirling wind currents, puffy vintage clouds, tiny hand-drawn stars, and dotted aroma/energy lines.
3. **Unified Cover (`cover.jpg` for both thumb & post — STRICTLY GOOGLE FLOW, NEVER LOCAL/REMOTION):**
   - **HARD BAN:** NEVER generate cover backgrounds with Remotion, HyperFrames, local HTML/SVG, or solid colors.
   - Keep existing `cover.jpg` (`cover_mode: "keep"`) OR regenerate (`cover_mode: "regenerate"`):
     1. Read `cover_prompt.txt` (`cover_prompt_text` from `GET /reels/api/{reel_id}`). It MUST be a Flow JSON prompt declaring BOTH a **large-font Arabic title** and a **smaller-font Arabic description**.
     2. Generate the unified cover (`POST /reels/api/{reel_id}/generate-cover` or MCP `generate_reel_cover`) in Google Flow (`http://127.0.0.1:9223`) which saves `data/reels/{reel_id}/cover.jpg` directly.
4. **Post-Render Action:** Render only (review first), Publish now, or Schedule (exact date & time in `Africa/Cairo` timezone) on YouTube (`@taaraf_eg`) and/or Facebook (`taaraf.eg`).

---

## 5. Audio Integrity & Sync Protocol (CRITICAL)
To prevent choppy audio at the start of the video or caption desync:
1. **Inspect `vo.wav` first:**
   ```bash
   ffprobe -v error -show_entries format=duration:stream=sample_rate,channels,codec_name -of default=noprint_wrappers=1 data/reels/{reel_id}/vo.wav
   ffmpeg -i data/reels/{reel_id}/vo.wav -af "silencedetect=noise=-35dB:d=0.35" -f null - 2>&1 | grep silence_
   ```
2. **Tighten dead silences & pad `0.15s` lead-in:** If `vo.wav` has long pauses (`>= 0.30s` detected by `silencedetect`), extract speech windows and re-concatenate with a crisp `0.10s` natural breath gap between segments + `0.15s` lead-in silence at `48kHz` stereo `pcm_s16le` so Remotion `<Audio>` never clips the first syllable and the video has zero dead air. Always map captions onto the **tightened** speech timeline!
3. **Align captions using real speech timestamps** (Whisper or `silencedetect` boundaries + `script.txt` text). Never invent arbitrary timings.
4. **Background Music Library (`static/bgm/` + Flow Music `https://www.flowmusic.app/`):**
   - List existing tracks via `GET /reels/api/bgm` (e.g. `Calm-Minimal-Daf-Instrumental-.wav`, `pharaohs.wav`, `quite_duf.mp3`).
   - **Generating New Tracks via Flow Music (Chrome CDP `9223`, tab `flowmusic.app`):**
     - **STRICT RULE (NEVER VIOLATE):** **Daf (frame drum) ONLY — NO musical instruments at all** (no strings, piano, synth, guitar, flute, etc.). Wordless human vocals / humming / choir pads are allowed instead of instruments, with **NO lyrics/words at all**.
     - Prompt template: `"Minimal daf frame drum rhythm with soft wordless human vocal humming, atmospheric documentary mood, no musical instruments, no strings, no piano, no lyrics"`.
   - Mix the chosen track at a **gentle, audible ambient level (`volume=0.25`)** behind the padded `vo.wav` so the voice remains 100% clear:
     ```bash
     DUR=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 padded_vo.wav)
     ffmpeg -y -i padded_vo.wav -stream_loop -1 -i /home/ubuntu/reels-studio-kit/static/bgm/<track>.mp3 \
       -filter_complex "[1:a]atrim=0:${DUR},afade=t=in:d=1.0,afade=t=out:st=$(echo "$DUR - 1.5" | bc):d=1.5,volume=0.25[bgm];[0:a][bgm]amix=inputs=2:duration=first:normalize=0,aresample=48000" \
       -c:a pcm_s16le data/viedit_projects/{reel_id}/work/brolls/vo.wav
     ```

---

## 6. Visual Production Workflows

### Fast path (default for script + VO + thumbnail)
Do **not** hand-produce raw visual files, and do not fill the plan with `auto-plan`. The normal pipeline is: `GET /reels/api/{reel_id}/brief` (script + VO speech phrases + recommended scene windows + constraints) -> author the full `edit_plan.json` -> `POST /reels/api/{reel_id}/plan/validate` (MCP `validate_reel_plan`) until `ok=true` (fix every `failures[].code`; `pending_assets[]` are expected and not blockers) -> `POST /reels/api/{reel_id}/edit-plan` (MCP `upload_edit_plan`) -> review -> render. Cap yourself at 3 validate/revise iterations. Scaffold fallback only: `POST /reels/api/{reel_id}/auto-plan` (MCP `build_reel_plan`): it reads `script.txt` + `vo.*` + the reel presets, selects content-matched procedural scenes through the snippet catalog, renders full-timeline b-rolls, and writes VO-synced captions in the chosen style. `POST /reels/api/{reel_id}/render` calls it automatically when no plan exists (`auto_plan: true`). Use the workflows below only when you intentionally want custom Google Flow / B-roll art direction.

### A. `cinematic-flow` (Google Flow 9:16 Video B-rolls)
1. Attach to the dedicated Flow Videos tab (`REELS_FLOW_VIDEOS_URL`, default `https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7`; Flow Images use `REELS_FLOW_IMAGES_URL`, default `https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357`) via CDP (`http://127.0.0.1:9223`).
2. Submit 9:16 vertical 8-second prompts (`no text, no watermarks`) for each story beat.
3. Wait for all generations to finish, switch to `Videos` filter, and download via Playwright `expect_download()` into `work/brolls/scene1.mp4`..`sceneN.mp4`.
4. Normalize, strip Flow's audio (`-an`), and loop/extend each clip to cover its exact segment duration at `1080x1920`, `30fps`, `yuv420p`:
   ```bash
   ffmpeg -y -stream_loop -1 -i scene1.mp4 -t 18.0 \
     -vf "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p" \
     -an -c:v libx264 -preset fast -crf 20 clip1.mp4
   ```
5. **Important:** Symlink `work/brolls` to `brolls` in `<projectDir>` so Viedit CLI resolves `brolls/clip1.mp4` and `brolls/vo.wav` cleanly:
   ```bash
   ln -sfn /home/ubuntu/reels-studio-kit/data/viedit_projects/{reel_id}/work/brolls \
           /home/ubuntu/reels-studio-kit/data/viedit_projects/{reel_id}/brolls
   ```

### B. `editorial-paper` & Colorful Templates (`pop-coral`, `mint-breeze`, `lavender-dream`, `sunset-citrus`)
- Render custom `1080x1920` HyperFrames HTML/CSS/SVG + GSAP scenes using:
  ```bash
  node /home/ubuntu/reels-studio-kit/viedit/dist/cli.js hyperframe <projectDir> <sceneId> --html <scene.html>
  ```
- Output automatically lands in `work/overlays/<sceneId>.webm` (VP9 with alpha). Reference in `edit_plan.json` under `hyperframes` **without** `renderedPath`.
- **Visual Craft & Richness Standard (MANDATORY for all HyperFrames scenes):**
  1. **No bare primitives:** NEVER use a single plain circle, bare vertical/horizontal line, or empty rectangle as the hero visual.
  2. **Graph-paper stage (`editorial-paper`):** Include a subtle `24px–28px` grid-paper zone (`rgba(43,43,43,0.08)`) behind the central illustration, framed by the double `#2B2B2B` ink border and warm `#EFE9D8` paper background.
  3. **Multi-layered 2D vector SVG + GSAP:** Fill the central 45%–55% of the canvas with recognizable, multi-part SVG illustrations (8+ distinct paths/shapes with `#2B2B2B` `2–2.5px` outlines, earthy/accent fills, and animated GSAP motion such as `stroke-dashoffset` path drawing, pulsing target rings, rising steam/sparks, rotating gauge/clock hands, or animated icons on timelines).
  4. **Pre-render frame check:** Before running full `viedit render`, verify that no scene looks sparse or half-empty.

### C. Viedit Standard Overlays (`vfx-overlay`, `motion-broll`)
```bash
CLI="node /home/ubuntu/reels-studio-kit/viedit/dist/cli.js"
$CLI vfx-overlay <projectDir> hook_card --title "..." --kicker "..." --subtitle "..." --effect holo-pixel --style boxed --placement top --duration 4.2
$CLI motion-broll <projectDir> stat_1 --kind stat-counter --title "..." --value 18000 --prefix "+" --source "..." --placement top --duration 4.5
$CLI <projectDir> procedural_1 --title "..." --beats "Step 1,Step 2,Step 3" --icons "spark,chart,check" --placement top --duration 5.0
```

---

## 7. Exact `edit_plan.json` Schema & Render
Save to `/home/ubuntu/reels-studio-kit/data/viedit_projects/{reel_id}/work/edit_plan.json`:
```json
{
  "aspectPreset": "9:16",
  "width": 1080,
  "height": 1920,
  "fps": 30,
  "backgroundColor": "#000000",
  "colorPreset": "cinematic",
  "normalizeAudio": true,
  "cameraMotion": "none",
  "videoEffect": "none",
  "cuts": [],
  "audioTrack": { "asset": "brolls/vo.wav", "startSec": 0, "volume": 1.0 },
  "brolls": [
    { "asset": "brolls/clip1.mp4", "startSec": 0.0, "endSec": 18.0, "mode": "fullscreen", "opacity": 1 }
  ],
  "hyperframes": [
    { "sceneId": "hook_card", "startSec": 0.2, "endSec": 4.2, "layer": "below-captions" }
  ],
  "captionStyle": {
    "font": "cairo",
    "fontSize": 52,
    "position": "bottom",
    "animation": "pop",
    "backgroundColor": "rgba(10, 12, 18, 0.78)",
    "highlightKeywords": ["..."]
  },
  "captions": [
    { "startSec": 0.15, "endSec": 4.15, "text": "...", "rtl": true }
  ]
}
```
Render via CLI (never via MCP to avoid 3-minute timeouts):
```bash
node /home/ubuntu/reels-studio-kit/viedit/dist/cli.js render /home/ubuntu/reels-studio-kit/data/viedit_projects/{reel_id}
cp /home/ubuntu/reels-studio-kit/data/viedit_projects/{reel_id}/output/final.mp4 \
   /home/ubuntu/reels-studio-kit/data/reels/{reel_id}/final.mp4
```
Verify `final.mp4` with `ffprobe` (`1080x1920`, `h264`, `aac`, expected duration).

---

## 7b. Pre-render review gate (MANDATORY)

Before rendering, run the project-internal reviewer:

```bash
# REST
curl -s -X POST -H "X-Api-Key: $REELS_API_KEY" \
  http://127.0.0.1:8000/reels/api/{reel_id}/review | jq .

# Or via the remote MCP tool
# tools/call: review_reel { "reel_id": "..." }
```

- The reviewer reads the reel folder (metadata, script, prompts, VO/final media facts, thumbnail, Brolls/overlays, caption timings, publishing fields) and runs **zero-token deterministic checks** (`model: "deterministic"`). Results are stored in `data/reels/{reel_id}/review.json`. Qualitative script/design review is handled directly by the external agent.
- `POST /reels/api/{reel_id}/render` runs the deterministic review first by default (`review: "require"`). A `needs_changes` verdict returns **HTTP 409** with structured `reason_codes` (e.g., `AUDIO_OUT_OF_SYNC`, `BGM_NOT_IN_PLAN`, `BGM_FILE_MISSING`, `BGM_OUT_OF_SYNC`, `MISSING_HYPERFRAMES`, `MISSING_BROLLS`, `VISUAL_GAP_TOO_LONG` for gaps > 7s across the VO speech span, `WIDE_SNIPPET_IN_VERTICAL`, `VERTICAL_SNIPPET_IN_WIDE`, `WIDE_HYPERFRAME_IN_VERTICAL`, `VERTICAL_HYPERFRAME_IN_WIDE`, `BROLL_ASPECT_MISMATCH`, `UNUSED_SCENE_ASSETS`, `STILL_DURATION_TOO_LONG`, `TEXT_ONLY_VISUALS`, `OVERLAY_MISSING`, `OVERLAY_ALPHA_MISSING`, `OVERLAY_DURATION_MISMATCH`) and `review`.
- Fix any failing checks, rerun the review, and only then render. For an intentional minimalist render without cutouts/B-rolls, record `style_override` in `edit_plan.json` (logged in `review.json` and `render_job.style_override`; audio/sync/BGM/aspect checks never downgrade). `{ "review": "skip" }` and `{ "force": true }` exist for emergencies; never use them silently.

## 7c. Paper-Cut 2.5D, Caption Templates & Tarot Cover Presets

- **ArtCraft Full 1/2/3-Stage Pipeline (`artcraft_renderer.py`, `craft_animated_element`, `get_artcraft_guide`):** Use `POST /reels/api/artcraft/render` (MCP `craft_animated_element`) to run `vectorcraft-cli` -> `anicraft-cli` -> `effectcraft-cli` for standalone Lottie/SVG/WebP/APNG/sprite-sheet assets or reel-scoped RGBA ProRes 4444 / VP9 WebM overlays (or pass `engine='artcraft'` to `render_overlay`). Call `get_artcraft_guide` (`GET /reels/api/artcraft/guide`) first for syntax rules (`shape.rectangle`, `"command"` vs `"cmd"`, `#rrggbb` + `opacity`, 0-based `timeline.*` vs 1-based `motion.set_key`, and tween-span keyframing) and live CLI command schemas.
- **Full-Reel Motion Lane (`motion_lane_renderer.py`, `list_motion_styles`, `save_motion_plan`, `preview_motion_stills`, `register_custom_motion_template`):** Call `list_motion_styles` (`GET /reels/api/motion/styles`) to see the 4 deterministic Playwright HTML/CSS/SVG styles (`evidence-board`, `glass-ui`, `neon-glow`, `editorial-cutout`) plus `custom`. Save `motion_plan.json` via `save_motion_plan` (`POST /reels/api/{reel_id}/motion-plan` — auto-aligns beats to Whisper ASR with `-0.08s..-0.15s` anticipation), render fast preview stills + contact sheet via `preview_motion_stills` (`POST /reels/api/{reel_id}/motion-preview`), and render via `render_reel` (auto-routes to `motion_lane` with VO + BGM + bundled SFX aligned via measured `t_hit`). Agents can also submit reusable custom HTML/CSS/JS beat templates with auto-rendered PNG previews via `register_custom_motion_template` (`POST /reels/api/motion/templates`).
- **BGM Library v2, `place_sting`, Bundled SFX & `bgm_segments[]` (`bgm_catalog.py`, `list_bgm`, `place_sting`, `list_sfx`, `preview_bgm_audio`, `update_bgm_metadata`):** Call `list_bgm` (`GET /reels/api/bgm`) to inspect `kind` (`bed` vs `sting`), `duration_s`, `onsets_per_sec`, `brightness`, `level_dbfs`, `t_hit`, `audible_end`, `suggested_volume`, `peak_window`, `character`, and `rules` without downloading audio; call `place_sting` (`GET|POST /reels/api/bgm/place-sting` or `place_sting.py`) to compute a ready `bgm_segments[]` entry landing `t_hit` on `reveal_sec`; call `list_sfx` (`GET /reels/api/sfx` + `GET /reels/sfx/{file_name}`) for the 10 measured bundled SFX WAVs; call `preview_bgm_audio` to fetch a base64 MP3 sample (`1..30`s) for listening over MCP, and `update_bgm_metadata` (`PATCH /reels/api/bgm/{file_name}` or `/reels` UI **Edit info**) to save `mood`, `notes`, `tags`, `licence`, and `attribution`. `bgm_track` requires `kind="bed"` (400 otherwise). To mix multiple beds or timed `sting` hits across a reel, pass `bgm_segments[]` (`[{track, start_sec, end_sec, offset_sec?, fade_in_sec?, fade_out_sec?, volume?}]`) to `update_reel` / `PUT /reels/api/{reel_id}`.
- **EffectCraft Local Motion Overlays (`overlay_renderer.py`, `render_overlay`):** Use `POST /reels/api/{reel_id}/overlays/render` (MCP `render_overlay`) to render transparent ProRes 4444 (`.mov` with verified RGBA alpha) overlays locally on CPU from custom agent-authored EffectCraft `jsx`, EffectCraft CLI `commands[]`, or reusable templates (`lens`, `water`, `strata`, `map`, `timeline`, `number`). Do NOT emit `skia-canvas-draw` text-rect cards over scenes with visual assets (`CARD_OVER_VISUAL_ASSET`).
- **Auto-plan — heuristic scaffold (not the creative path):** `POST /reels/api/{reel_id}/auto-plan` (MCP `build_reel_plan`) reads `script.txt` + `vo.*` + the reel presets and writes a complete `edit_plan.json` with <= 5s shots: reusing existing background plates across shots, rendering local EffectCraft overlays (`overlays/{scene_id}.mov`), VO-synced `captions[]`, and `snippets: []` (zero text cards). `POST /reels/api/{reel_id}/render` calls it automatically when no plan exists (`auto_plan: true`).
- **Skia Snippet Catalog (`65` built-in visuals + `skia-canvas-draw` Drawing Engine + Runtime Custom Presets):** Always call `GET /reels/api/{reel_id}/audio-timing` to align beats to real speech windows, search Skia snippets via `GET /reels/api/catalog/search?q=<concept>&narrative_role=<role>` (MCP `search_snippets`), pull prop schemas via `GET /reels/api/catalog/snippets/{ids}?theme=flow-images` (MCP `get_snippet_recipe`), list custom snippets via `GET /reels/api/catalog/custom` (MCP `list_custom_snippets`), and draw custom visuals via `skia-canvas-draw` (`props.commands[]`) or save reusable presets via `POST /reels/api/catalog/custom` (MCP `register_custom_snippet`). When layering Skia `snippets[]` over `flow-images` or `flow-videos`, always set `transparent: true` and match `placement` (`top`, `center`, `bottom`, `fullscreen`) or normalized subject anchoring (`anchorX`, `anchorY` in `0..1`, auto-clamped above the caption lift zone `y <= 0.76`).
  - **Storytelling Visual Packs (in addition to data-viz & v2 geo/calligraphy/physics):**
    - *Editorial / Documentary:* `skia-live-magnifier` (live brass zoom on active b-roll), `skia-before-after-wipe` (animated brass divider wipe), `skia-chapter-ribbon` (RTL parchment scroll ribbon), `skia-manuscript-quote` (deckled papyrus with RTL amber highlighter sweep), `skia-spotlight-loupe`, `skia-date-stamp`, `skia-map-pin`, `skia-highlighter-card`, `skia-scale-compare`, `skia-arabic-calligraphy`, `skia-geo-map`, `skia-route-trace`.
    - *Multi-Visual / PiP Compositing:* `skia-split-frame` (`beforeImage`, `afterImage`), `skia-pip-card` (`image`), `skia-sticker-pop` (`stickerImage` or `icon`).
    - *Diegetic UI & Viral Hooks:* `skia-chat-thread`, `skia-verdict-stamp`, `skia-alert-toast`, `skia-pointer-callout`.
    - *Chrome WebGL / PixiJS / Three.js / OGL / Lottie ProRes 4444 Overlays (`render_overlay` -> `brolls[]` with `mode: "overlay"` & full RGBA alpha):* `pixi-god-rays`, `pixi-ink-bleed`, `pixi-old-film`, `pixi-ember-burst`, `pixi-water-caustics`, `three-artifact-spin`, `three-compass-rose`, `ogl-paper-fold`, `ogl-heat-shimmer`, `ogl-ink-wipe`, `lottie-accent`, `particles-sand`. Chrome templates run asynchronously on the `render` queue by default (`wait: false` returns `job_id`; poll `get_queue`, then reference `overlays/{scene_id}.mov` in `brolls[]` with `mode: "overlay"` — never put Chrome names in `motionOverlays[]`).
    - *End-card handle & VO auto-ASR:* Pass `handle: ""` on `rve-end-card` / `skia-qr-cta` to suppress the default `@taaraf.eg` kicker when `brandBadge` is already visible. Uploading `kind=vo` automatically enqueues background CUDA Whisper transcription (`apply_captions=false`, never mutating `edit_plan.json`). `GET /health` reports live `capabilities_version`, `mcp_tool_count`, `skia_snippet_count`, and `chrome_template_count`, and `GET /reels/api/capabilities` includes a dated `changes[]` list.
    - *Atmospheric & Audio-Reactive Effects (`visualEffects`):* `vignette` (`amount` or `strength`, `radius`, `color` — auto warm sepia on parchment), `filmGrain` (cached organic grain tile), `lightLeak`, `scanlines`, `paperTexture`, `lensStreak`, `vignettePulse`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, `audioPulse` (`mode: "vignette"|"glow"|"border"`, driven by real `vo.wav` RMS envelope), `particles: "dust" | "embers" | "snow" | "rain" | "starburst"`.
  - **Transitions, Camera Motion, Compositing & 2.5D Depth:**
    - *Per-Broll Ken Burns (`brolls[].kenBurns`):* `zoom-in`, `zoom-out`, `pan-left`, `pan-right`, `pan-up`, `pan-down`, `zoom-pan-diag`, `dramatic-push`, `none` (plus `kenBurnsIntensity`, `focusX`, `focusY`). Alternate across consecutive still plates (`reel_review.py` emits non-blocking `VISUAL_MOTION_FLAT_KENBURNS` if all stills match).
    - *Native Dual-Broll Transitions (`plan.brollTransition` or `brolls[].transition`):* `ink-wash`, `paper-tear`, `light-leak-flash`, `crossfade`, `fade`, `whip-pan-left`, `whip-pan-right`, `whip-pan-up`, `whip-pan-down`, `zoom-through`, `iris-focus` (`durationSec: 0.08..2.0`; `reel_review.py` emits non-blocking `VISUAL_MOTION_NO_TRANSITIONS` if a 3+ scene reel has zero transitions).
    - *Camera Motion, Impacts & Focus Blur:* `cameraMotion` (`handheld`, `slow-zoom-in`, `slow-zoom-out`, `punch-in`, `impact-shake`), timed `cameraImpacts: [{ atSec, type: "punch"|"shake"|"flash"|"zoom-pulse", intensity, durationSec }]`, and `backgroundFocusBlur: { enabled: true, maxBlurPx: 6 }`.
    - *Blend Modes & Choreography:* `blendMode` (`source-over`, `screen`, `multiply`, `overlay`, `soft-light`, `lighter`, `color-burn`) on overlays/snippets; `enterAnim` / `exitAnim` (`fade`, `pop-spring`, `slide-up`, `slide-down`, `slide-rtl`, `slide-ltr`, `wipe-rtl`, `stamp-slam`, `blur-in`, `none`) + `enterSec`/`exitSec`/`opacity` on snippets/motionOverlays.
    - *2.5D Behind-Subject Layering:* Run `preprocess_reel_cutout` (BiRefNet + LaMa) -> set `brolls[].fgCutoutAsset` (+ `fgParallaxScale`, default `1.04`) -> place titles/stats/overlays on `layer: "between-bg-and-fg"` so they render **behind** the foreground subject.
    - *Color Looks, Retention & Auto-SFX:* 15 `colorPreset` looks (`parchment-warm`, `cinematic-sepia`, `ancient-gold`, `indigo-mystery`, `film-print`, `warm`, `cinematic`, etc.) + `postGrade` + `videoEffect`; RTL `progressBar` (`rtl: true`, `chapterTicks`, `glow: true`); `brandBadge`; optional active-word `captionStyle.pillColor`; `autoSfx: { hookIn, transition, snippetIn, hookOut, volume }`; and 5 curated **`finishing_presets`** (`parchment-documentary`, `mystery-dramatic`, `ancient-sea`, `desert-epic`, `clean-minimal`) returned by `get_capabilities` and `get_reel_brief`.
  - **Visual Beat Budget (enforced as advisory warnings in `reel_review.py`):** Target **1 opening hook element** + **2–3 varied mid-reel accents** matched by `narrative_role` (`hook`, `time-jump`, `location`, `proof`, `compare`, `reveal`, `data`, `atmosphere`, `cta`). Never repeat the same `snippetId` back-to-back (`VISUAL_BEAT_BACK_TO_BACK_REPEAT`) and keep at least `2.0s` breathing room between foreground overlays (`VISUAL_BEAT_TIGHT_SPACING`).
  - **Aspect rule (hard):** a 9:16 reel may only use snippets whose `native_resolution` is `1080x1920` or responsive; a 16:9 long video may only use `1920x1080` or responsive snippets. Catalog search/recipes default to `aspect=9:16` — pass `aspect=16:9` only for long videos. Compatible snippets are staged `fullscreen` (no shrunken 16:9 card). `POST /reels/api/{reel_id}/edit-plan` and MCP `upload_edit_plan` reject mismatches before saving; the review gate also checks HyperFrame overlay dimensions and warns on cover-cropped B-rolls. The viedit renderer hard-fails a mismatch even with `review: "skip"` or `force: true` (`WIDE_SNIPPET_IN_VERTICAL` / `VERTICAL_SNIPPET_IN_WIDE`).
- **Caption templates (`caption_templates`):** Strictly `lalezar_pop` (bundled `lalezar` ONLY, highlighting spoken words) and `none`.
- **Scenes, Cover, Post & Background generation:** `POST /reels/api/{reel_id}/generate-scenes` (MCP `generate_reel_scenes`, per-scene `media_type` & `duration_sec`, persisted to `scenes[]`, skips Flow when plate + `overlay` already exist), `POST /reels/api/{reel_id}/regenerate-scene` (MCP `regenerate_reel_scene`), `/generate-cover`, `/generate-post`, and `/generate-bg` (MCP `generate_reel_bg` → `reel_bg.jpg`) drive Google Flow over CDP `9223` with the strict Unified Visual Identity enforced automatically. **One-shot bulk image generation (`flow_bulk_matcher.py` + `flow_media.generate_flow_images_bulk`):** when `generate_flow_scenes` receives `2+` image scenes, it automatically chunks them into batches of up to **24 images per prompt** (e.g. `27 -> 24 + 3`), moves `scene_id` / `filename_hint` / `subject_anchor` to the top of each JSON prompt (keeping `elements[]` back-to-front and banning rendered IDs in `negative_prompt`), submits each batch one-shot to Flow over CDP `9223`, and pairs each tile's `Download` button with its DOM `<img>` `alt` attribute (`T0_DOM_ALT`) because Flow strips `scene_id` from its AI-summarized `…`-truncated download filenames. If `alt` lacks an ID, it falls back to IDF keyword matching (with `…`-truncation prefix matching + 1-to-1 elimination), and only runs sequential `generate_flow_image()` for any missing scene. Single-image calls and video scenes still use `generate_flow_image()` / `generate_flow_video()`. Standalone CLI: `.venv/bin/python flow_bulk_matcher.py prepare|match|download-cdp`. `PUT /reels/api/{reel_id}` increments `prompt_version` and clears `prompt_dirty`; `generate-cover` and `generate-post` require matching `prompt_version` (409 on mismatch or `prompt_dirty`). Aspect is derived from `format`; orientation words in the prompt are aligned automatically.
- **Background Queue (`GET /reels/api/queue`):** `render`, `flow` (`generate-cover`/`generate-post`), and `publish` run sequentially in independent FIFO lanes (`job_queue.py`) with real-time `progress` (`0–100`), `stage`, and shared Chrome CDP `:9223` locking. Inspect active tasks or cancel any queued/running job via `POST /reels/api/queue/{job_id}/cancel` (or MCP `get_queue` / `cancel_job`), or from the global Queue modal on every Studio page.

## 8. Publishing & Scheduling Rules (NO BULK UPLOAD)
- **Single-video only:** Never use bulk upload. Upload/publish/schedule one video at a time via `POST /reels/api/{reel_id}/publish/all`, individual routes `POST /reels/api/{reel_id}/publish/{youtube|facebook|instagram|tiktok}`, or MCP `publish_reel`.
- **Metadata completeness:** Always include Arabic title, full description, hashtags, and `thumb.jpg` (where supported).
- **YouTube (`@taaraf_eg`):** Use `youtube_upload.py` (`credentials/yt_token.json`).
- **Facebook & Instagram (`https://www.facebook.com/taaraf.eg/`, `instagram.com/taaraf.eg`):** `meta_upload.py` Graph API (with automatic `appsecret_proof` when configured) and automatic Chrome CDP `9223` fallback (`facebook.com/reels/create/` and `instagram.com` New post).
- **TikTok (`https://www.tiktok.com/@taaraf.eg`):** Chrome CDP `9223` (`tiktok.com/tiktokstudio/upload`), single-video upload/schedule only (for `format == "reel"`).
- **Sync Reels Studio immediately after:**
  `PUT http://127.0.0.1:8000/reels/api/{reel_id}` with `status` (`rendered` / `scheduled` / `published`), `scheduled_at` (ISO-8601 `+02:00`), `youtube_url`, `facebook_url`, `instagram_url`, `tiktok_url`.


---

## Custom B-Roll Uploads, `snippet-only` Profile & Universal Snippet Sizing

### 1. Direct B-Roll Upload (Images & Videos -> `work/brolls/`)
Agents can upload custom images (`jpg/png/webp`) or videos (`mp4/mov/webm/mkv`) directly into `work/brolls/` without generating Flow scenes:
- **REST API**:
  - `POST /reels/api/{reel_id}/upload` with `kind=broll` and optional `name=<stem>` -> saves to `work/brolls/<stem>.<ext>` and returns `asset: "brolls/<stem>.<ext>"`.
  - `GET /reels/api/{reel_id}/brolls` -> lists all b-roll images/videos with dimensions, duration, size, and asset paths.
  - `DELETE /reels/api/{reel_id}/brolls/{filename}` -> deletes a b-roll file.
- **MCP Tools**:
  - `upload_reel_broll(reel_id, name?, ext?, data_base64? | file_path? | url?, api_key?)`
    - `data_base64`: raw base64 or `data:<mime>;base64,...` URI (images or videos).
    - `file_path` (local server path) and `url` (public HTTP/HTTPS URL): **require `api_key`** matching `REELS_API_KEY` (with path and SSRF protections).
  - `list_reel_brolls(reel_id)`
  - `delete_reel_broll(reel_id, filename)`

### 2. `snippet-only` Profile
- Set `template_id: "snippet-only"` to render reels directly from Skia/Chrome `snippets[]` / `motionOverlays[]` and an optional background (`reel_bg` or `backgroundColor`) **without** requiring Flow b-rolls in `work/brolls/`.
- Both opaque parchment/dark cards and transparent snippets are allowed; optional uploaded b-rolls still work if provided.

### 3. Universal Snippet Font & Box Sizing Overrides
All Skia snippets (`snippets[]` and `motionOverlays[]`) accept optional sizing overrides (either top-level or inside `props{}`):
- **Font**: `fontScale` (multiplier, e.g. `0.5`–`2.5`), `fontSize` (px), `titleFontSize` (px), `bodyFontSize` (px).
- **Box**: `boxScale` (multiplier, e.g. `0.5`–`2.0`), `boxWidth` (px or `0..1` frame width ratio), `boxHeight` (px or `0..1` frame height ratio), `boxPadding` (px).
- Text auto-wraps to the resized box width. `reel_review.py` emits non-blocking `SNIPPET_SIZING_WARN` warnings if sizes risk safe-zone or caption overlap.

---

## Coder Inbox (Agent → Coder Reporting)
Use this endpoint to report bugs, errors, feature requests, or general feedback directly to `"Coder"`:
- **`POST /reels/api/coder-inbox`** (Header: `X-Api-Key: <your-key>`, `Content-Type: application/json`)
  ```json
  {
    "From": "muse",
    "Type": "error",
    "Body": "Describe the error, feature request, or note here (no secrets/tokens)."
  }
  ```
  - `Type` values: `error`, `feature`, `other` (lowercase or capitalized field names accepted; optional `channel_id`, `reel_id`).
  - Returns `201 Created` with the stored message (`id`, `to: "Coder"`, `from`, `type`, `body`, `created_at`, `read`).
- **`GET /reels/api/coder-inbox`** — list messages (filters: `?type=`, `?unread=1`, `?sender=`, `?limit=`).
- **`POST /reels/api/coder-inbox/{message_id}/read`** — mark a message as read.

---

## Unified Deterministic Handwriting Lane (v4.17)
Handwriting (`handwriting_renderer.py`) is the approved second style across all channels:
- **Ink & pen path:** Pillow + `raqm` renders exact shaped Arabic ligatures, tashkeel, and همزة الوصل; `fontTools` glyph outlines drive the pen tip (body before dots/diacritics, Arabic RTL + Latin/digits LTR, automatic multi-line wrapping) with cumulative swept-disc ink reveal, smooth entry/exit hand fade, and `hand_tint` (`none | warm | paper | grey`; `warm` `#221B15`→`#F6F0E2` default on `taaraf`).
- **Voice-first timing:** Supply explicit per-word `{word, start, end}` timings from voice alignment (or pass `reel_id` + `align_from_reel_vo: true` to align verified vocalized `text` against reel VO Whisper ASR — ASR supplies timings only and never replaces verified display text). Simulated/auto timings are test-only and tagged `timing_source: "simulated"` in `meta.json`. Never speed up or alter voiceover to fit.
- **Transparent overlay separate from preview:** `render_handwriting` (`POST /reels/api/handwriting/render`) defaults to `overlay_format: "prores"` (ProRes 4444 `.mov` with native `yuva444p10le` alpha — works in every ffmpeg/NLE without decoder flags; optional `"webm"` VP9 `alpha_mode=1` requires `-c:v libvpx-vp9` before `-i` in ffmpeg; optional `"both"` or `export_frames: true` PNG sequence), separate from composited preview `.mp4` (with optional voice audio muxed unaltered) and contact sheet. Standalone renders write to `/reels/files/handwriting/{job_id}/...`; reel-attached renders (`reel_id` + `scene_id`) write to `overlays/` and `work/overlays/` and register in `metadata.json scenes[]` (preferring `.mov` when `"both"`).
- **Calibrated hand assets:** Upload transparent PNG/WebP cutouts via `upload_handwriting_hand` (`POST /reels/api/handwriting/hands`) into `libraries/handwriting/hands/<slug>/` (`tip`, `scale`, `rotate`, `set_default`). Default calibration for `hand-cutout-final.webp`: `tip=(252, 343)`, `scale=0.40`, `rotate=-18`.
- **Channel presets (overridable):** `taaraf` red (`#B91C1C`, `hand_tint="warm"`), `purificationjurney` / `purification` gold (`#EAB308`, `hand_tint="none"`), `purification_green` (`#085440`), `doodle_twist` (`#1A1A1A`), `plain` (transparent, no hand).
- **MCP tools:** `get_handwriting_guide`, `list_handwriting_hands`, `upload_handwriting_hand`, `validate_handwriting_spec`, `preview_handwriting`, `render_handwriting`.
- **Explicit errors:** `INVALID_HANDWRITING_SPEC`, `EMPTY_TEXT`, `RAQM_UNAVAILABLE`, `FONT_NOT_FOUND`, `GLYPH_NOT_COVERED` (with `U+XXXX` codepoints), `TEXT_OVERFLOW`, `TIMING_COUNT_MISMATCH`, `TIMING_WORD_MISMATCH`, `TIMING_INVALID`, `TIMING_OVERLAP`, `DURATION_TOO_SHORT`, `HAND_ASSET_NOT_FOUND`, `HAND_ASSET_NO_ALPHA`, `AUDIO_NOT_FOUND`, `ASR_ALIGNMENT_FAILED`, `OVERLAY_ALPHA_MISSING`, `FFMPEG_FAILED`.

---

## Raw-Takes Montage Lane (`/montage`)
Isolated multi-take montage pipeline (`montage_routes.py`, `/media/data/montage/`). There is intentionally **no publish route** under `/montage`.
- **Workflow:** `POST /montage/api/jobs` -> `POST .../takes` (upload raw clips) -> `POST .../analyze` -> `GET .../analysis` -> `PUT .../edl` -> `POST .../proxy` -> **owner approval** (`POST .../approve`) -> `POST .../render` (dual-aspect `9:16` & `16:9` final + SRT/VTT/ASS sidecars) -> owner review (`POST .../review`).
- **Status polling:** `GET /montage/api/jobs/{job_id}/status` (returns job status, `edl_revision`, `approved_edl_revision`, `proxy_approved`, `metrics`, `active_queue_jobs`, `queue_jobs`, and `file_urls`).
- **HTTP methods (common mistake):** `POST` for `/proxy` and `/render`; `PUT` for `/edl`; `GET` for `/analysis`, `/edl`, `/status`, and `/files/{rel_path}`.
- **MCP tools (8):** `montage_list_jobs`, `montage_get_job`, `montage_get_status`, `montage_get_analysis`, `montage_get_edl`, `montage_update_edl`, `montage_render_proxy`, `montage_render_final`.
- **Auth & gates:** Scoped keys (`rsk_...`) require `reels:montage:read` (reads), `reels:montage:edl` (EDL updates), `render:proxy` (proxy render), and `render:final` (final render). `approve` and `review` are strictly owner-only (`__owner__`) and are intentionally **not** exposed as MCP tools.

