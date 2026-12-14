# Viedit — Comprehensive Documentation

**Viedit** is an end-to-end automated video editing and rendering pipeline built on **Node.js (TypeScript)**, **FFmpeg**, **HyperFrames**, **Remotion**, and the **Model Context Protocol (MCP)**. It turns raw talking-head takes, optional B-rolls, and scripts into vertical or landscape social reels with tight speech cuts, `-14 LUFS` normalized audio, transparent motion-graphic overlays, animated RTL/LTR captions, and sound effects.

---

## 1. End-to-End Pipeline

```text
Raw Takes (MP4/MOV) + B-rolls + script.txt
   │
   ▼  prepare_project / prepare_hybrid_pack
   ├─ ffprobe metadata + silencedetect speech segments
   ├─ work/hybrid_speech.mp3 + work/thumbs/*.jpg (360p)
   └─ detectSafeHookPlacement() → "top" | "bottom-above-captions"
   │
   ▼  One-Shot Creator Q&A (MCP / Agent)
   ├─ Hook placement, overlay framing (boxed/unboxed), vfx-js FX, captions, color, SFX
   │
 ▼ render_hyperframe_scene / / render_vfx_overlay
   └─ work/overlays/<sceneId>.webm (VP9 + alpha transparency)
   │
   ▼  save_edit_plan
   └─ work/edit_plan.json (validated by EditPlanSchema)
   │
   ▼  render_video (Remotion + local HTTP media server)
   └─ output/final.mp4 (H.264 + AAC)
```

---

## 2. Project Folder Structure

A video project directory (`projectDir`) uses this layout:

```text
my_video_project/
├── IMG_001.MP4             # Raw takes can live in root or clips/
├── clips/                  # Optional dedicated raw takes directory
├── brolls/                 # Optional B-roll videos & images
├── audio/                  # Optional project-local audio / TTS voiceovers / music (.mp3 / .wav)
├── sfx/                    # Optional project-local SFX (.wav / .mp3)
├── script_resources.txt    # Optional script / notes
├── work/
│   ├── prep.json           # Probed clip metadata & speechSegments
│   ├── hybrid_speech.mp3   # Concatenated speech-only audio for fast AI review
│   ├── thumbs/             # 360p midpoint thumbnails
│   ├── hyperframes/        # HTML/CSS/GSAP scene sources (<sceneId>/index.html)
│   ├── overlays/           # Rendered transparent VP9 WebM overlays (<sceneId>.webm)
│   ├── normalized/         # Optional -14 LUFS normalized clips
│   └── edit_plan.json      # Validated EditPlan JSON
└── output/
    └── final.mp4           # Final rendered video
```

---

## 3. EditPlan Schema Reference (`src/types.ts`)

`work/edit_plan.json` is validated with Zod (`EditPlanSchema`):

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `width` | `number` | `1080` | Output width in pixels |
| `height` | `number` | `1920` | Output height in pixels |
| `fps` | `number` | `30` | Output frame rate |
| `backgroundColor` | `string` | `"#000000"` | Root CSS background (hex or gradient for create-from-scratch mode) |
| `colorPreset` | 15 presets (`parchment-warm`, `cinematic-sepia`, `ancient-gold`, `indigo-mystery`, `film-print`, `clean`, `warm`, `cinematic`, `crisp`, `vibrant`, `moody`, `teal-orange`, `vintage`, `bw`, `none`) | `"none"` | FFmpeg color grading preset combined with `postGrade` & `videoEffect` |
| `brollTransition` | `{ type, durationSec }` | *(optional)* | Default native Skia transition between consecutive b-rolls (`ink-wash`, `paper-tear`, `light-leak-flash`, `crossfade`, `fade`, `whip-pan-left\|right\|up\|down`, `zoom-through`, `iris-focus`) |
| `cameraMotion` | `"none" \| "handheld" \| "slow-zoom-in" \| "slow-zoom-out" \| "punch-in" \| "impact-shake"` | `"none"` | Global camera motion (overridable per b-roll) |
| `cameraImpacts` | `CameraImpact[]` | `[]` | Timed `{ atSec, type: "punch"\|"shake"\|"flash"\|"zoom-pulse", intensity, durationSec }` |
| `backgroundFocusBlur` | `boolean \| { enabled, maxBlurPx }` | *(optional)* | Gently blurs background b-roll while foreground snippets are active |
| `postGrade` | `PostGradeConfig` | *(optional)* | FFmpeg `libplacebo`/CPU grade (`lutPath`, `shaderPath`, `paperGrain`, `chromaticAberration`, `contrast`, `saturation`, `brightness`) |
| `progressBar` | `ProgressBarConfig` | *(optional)* | Reading progress bar (`position`, `color`, `trackColor`, `heightPx`, `rtl`, `chapterTicks[]`, `glow`) |
| `brandBadge` | `BrandBadgeConfig` | *(optional)* | Subtle ink-seal watermark pill (`text`, `subtext`, `position`, `accentColor`) |
| `normalizeAudio` | `boolean` | `true` | Two-pass `-14 LUFS` audio normalization with true-peak limiter |
| `cuts` | `TakeCut[]` | `[]` | Ordered timeline cuts (optional when `brolls` or `hyperframes` are supplied) |
| `brolls` | `BrollOverlay[]` | `[]` | B-roll video/image overlays |
| `hyperframes` | `HyperframeOverlay[]` | `[]` | Transparent HyperFrames overlay scenes |
| `captions` | `CaptionSegment[]` | `[]` | Timeline captions (supports `rtl` and `words[]`) |
| `captionStyle` | `CaptionStyle` | *(optional)* | Font, animation, position, size, colors |
| `sfx` | `SfxEvent[]` | `[]` | Manual SFX events (`asset`, `atSec`, `volume`) |
| `autoSfx` | `AutoSfx` | *(optional)* | Automatic SFX on hook in/out and B-roll in |
| `voiceover` | `VoiceoverTrack` | *(optional)* | Optional spoken voiceover track (`asset`, `startSec`, `volume`, `durationSec`) |
| `audioTrack` | `AudioTrack` | *(optional)* | Optional background music bed (`asset`, `startSec`, `volume`, `duckDuringSpeech`, `duckVolume`) |
| `qrUrl` | `string` (URI) | *(optional)* | Optional QR reference URL |

### `cuts` Item (`TakeCutSchema`)
- `clip`: Filename or path (e.g. `"IMG_2341.MP4"`)
- `startSec`, `endSec`: Source clip timestamps in seconds
- `volume`: `0..2` (default `1`)
- `speed`: `0.25..4` (default `1`)

### `brolls` Item (`BrollOverlaySchema`)
- `asset`: Filename or path in `brolls/`, `work/overlays/`, or project root
- `startSec`, `endSec`: Timeline timestamps
- `mode`: `"fullscreen" | "pip" | "overlay"` (default `"fullscreen"`; `mode: "overlay"` decodes `.mov`/`.webm` with full RGBA alpha!)
- `opacity`: `0..1` (default `1`)
- `kenBurns`: `"none" | "zoom-in" | "zoom-out" | "pan-left" | "pan-right" | "pan-up" | "pan-down" | "zoom-pan-diag" | "dramatic-push"` (plus `kenBurnsIntensity`, `focusX`, `focusY`)
- `transition`: `{ type, durationSec }` per-shot transition override
- `blendMode`: `"source-over" | "screen" | "multiply" | "overlay" | "soft-light" | "lighter" | "color-burn"`
- `layer`: `"background" | "between-bg-and-fg" | "below-captions" | "above-captions"` (for `mode: "overlay"`)
- `fgCutoutAsset`: Optional BiRefNet transparent RGBA PNG cutout drawn in front of `between-bg-and-fg` layers (with optional `fgParallaxScale`, default `1.04`)
- `cameraMotion`: Optional per-shot camera motion override

### `hyperframes` Item (`HyperframeOverlaySchema`)
- `sceneId`: Scene identifier (matches `work/hyperframes/<sceneId>/` and `work/overlays/<sceneId>.webm`)
- `htmlPath`: Optional path to custom HTML source
- `renderedPath`: Optional path to pre-rendered overlay
- `startSec`, `endSec`: Timeline timestamps
- `layer`: `"below-captions" | "above"` (default `"below-captions"`)

### `snippets` Item (`SnippetSceneSchema`)
- `snippetId`: One of **65 Skia-supported snippet IDs** (`src/skia/supportedSnippets.ts`), covering Documentary (`skia-live-magnifier`, `skia-before-after-wipe`, `skia-chapter-ribbon`, `skia-manuscript-quote`, `skia-arabic-calligraphy`, `skia-geo-map`, `skia-route-trace`, `skia-spotlight-loupe`, `skia-date-stamp`, `skia-map-pin`, `skia-highlighter-card`, `skia-scale-compare`), Multi-Visual/PiP (`skia-split-frame`, `skia-pip-card`, `skia-sticker-pop`), Diegetic UI & hooks (`skia-chat-thread`, `skia-verdict-stamp`, `skia-alert-toast`, `skia-pointer-callout`), D3/Matter.js data-viz/physics, and `skia-canvas-draw`.
- `startSec`, `endSec`: Timeline timestamps
- `layer`: `"background" | "between-bg-and-fg" | "below-captions" | "above-captions"` (default `"below-captions"`)
- `placement`: `"top" | "center" | "bottom" | "fullscreen"` (default `"center"`)
- `blendMode`: `"source-over" | "screen" | "multiply" | "overlay" | "soft-light" | "lighter" | "color-burn"`
- `enterAnim` / `exitAnim`: `"fade" | "pop-spring" | "slide-up" | "slide-down" | "slide-rtl" | "slide-ltr" | "wipe-rtl" | "stamp-slam" | "blur-in" | "none"` (+ `enterSec`, `exitSec`, `opacity`)
- `anchorX`, `anchorY`: Optional normalized (`0..1`) subject anchor coordinates, auto-clamped above the caption lift zone (`y <= 0.76`) for magnifiers, spotlights, pins, pointer callouts, PiP cards, stickers, and verdict stamps.
- `stageMode`: `"auto" | "parchment-card" | "cutout-floating" | "dark-card" | "fullscreen"`
- `palette`, `font`, `stageKicker`, `stageTitle`, `stageSubtitle`, `props` (secondary image props `image`, `beforeImage`, `afterImage`, `stickerImage` are automatically preloaded in `renderer.ts` and `still.ts`; `skia-live-magnifier` also receives `activeBgImage`).
- `visualEffects`: Supports `vignette` (`amount` or `strength`, `radius`, `color`), cached seamless `filmGrain`, `scanlines`, `lightLeak`, `paperTexture`, `lensStreak`, `vignettePulse`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, real-VO `audioPulse` (`vignette`|`glow`|`border`), and `particles: "none" | "snow" | "rain" | "starburst" | "dust" | "embers"`.
- **Aspect rule:** All 65 Skia snippets are responsive and adapt cleanly to both `9:16` (`1080x1920`) and `16:9` (`1920x1080`) with full RTL/LTR support.

### `captionStyle` (`CaptionStyleSchema`)
- `font`: `"playpen" | "cairo" | "markazi" | "system"` (default `"playpen"`)
- `animation`: `"pop" | "slide-up" | "fade" | "none"` (default `"pop"`)
- `position`: `"bottom" | "center" | "top"` (default `"bottom"`)
- `fontSize`: `number` (default `54`)
- `highlightColor`: CSS color for active word (default `"#FACC15"`)
- `backgroundColor`: CSS background for caption pill (default `"rgba(10, 12, 18, 0.72)"`)

### `autoSfx` & `sfx`
Bundled SFX names in `assets/sfx/`: `whoosh-in`, `whoosh-out`, `pop`, `shimmer` (or pass a project-relative/absolute `.wav`/`.mp3` path).
```json
"autoSfx": {
  "hookIn": "whoosh-in",
  "hookOut": "whoosh-out",
  "brollIn": "pop",
  "volume": 0.35
}
```

---

## 4. Transparent HyperFrames Overlays (`src/hyperframes.ts`)

HyperFrames scenes are rendered via `node_modules/hyperframes/bin/hyperframes.mjs` using `--format webm` (VP9 with alpha channel) into `work/overlays/<sceneId>.webm`.

### Aspect Policy (`src/snippetAspect.ts` + `snippetAspectMap.ts`)
- `snippetAspectMap.ts` is generated from `../catalog/agent-catalog.json` by `scripts/generate-snippet-aspect-map.mjs` (`prebuild`/`prepare`). Each snippet is `vertical` (1080x1920), `wide` (1920x1080), `responsive`, or `unknown`.
- `renderProject()` resolves the output aspect from `width`/`height` (then `aspectPreset`, defaulting to vertical), validates every `snippets[]` entry, and aborts with `Aspect-ratio mismatch in edit_plan.json snippets` before rendering.
- After resolving HyperFrame overlays, `renderProject()` probes each file with `probeMedia()`; a wide overlay in a 9:16 render (or a vertical overlay in 16:9) aborts with `Aspect-ratio mismatch in HyperFrame overlays`.
- `SnippetStageAdapter.tsx` stages vertical/responsive snippets fullscreen in 9:16 and wide/responsive snippets fullscreen in 16:9; it never scales a compatible snippet into a 16:9 card.
- Motion-Copy, VFX, procedural-broll, and Motion-broll CLI commands accept `--width`/`--height`; `hyperframe_html` must declare matching `data-width`/`data-height` (validated server-side).

### Authoring Rules for Determinism & Transparency
1. **Transparent canvas:** Set `html, body { background: transparent; }` so the talking-head video shows underneath.
2. **Explicit duration, dimensions & composition ID:** HyperFrames requires:
   - `data-fps="30"` and `data-duration="<sec>"` on `<body>`
   - `data-composition-id="<sceneId>"`, `data-width="<px>"`, `data-height="<px>"`, and `data-duration="<sec>"` on the root wrapper
   - `data-width`/`data-height` must match the target canvas: `1080×1920` for reels, `1920×1080` for long videos
   - Register GSAP timeline on `window.__timelines["<sceneId>"] = tl`
3. **Motion blur (optional):** Add `data-motion-blur="on" data-motion-blur-shutter="220"` on the root element (and `data-motion-blur="off"` on elements that rotate/scale in 3D).
4. **Offline Arabic fonts & local `vfx-js`:** `scaffoldHyperframeScene()` copies `cairo-arabic.woff2` into `<sceneDir>/assets/fonts/` and `@vfx-js/core` ESM modules into `<sceneDir>/assets/vendor/vfx-core/`. Use `./assets/vendor/vfx-core/index.js` with GSAP-driven uniforms (`uTime`, `uGlitch` / `uPixel`) and `vfx.update(target)` inside `tl` `onUpdate` so WebGL shaders render deterministically offline.
5. **Safe placement:** Use `hookPlacement.recommendedPlacement` from `prepare_hybrid_pack`:
   - `"bottom-above-captions"` (`bottom: 400px`) when the speaker's face is in the upper third.
   - `"top"` (`top: 160px`, or `56px–90px` for `vfx-js` overlays) when the upper third is clear.

---

## 5. Automatic Safe Hook Placement (`detectSafeHookPlacement`)

Implemented in `src/ffmpeg.ts` and called by `prepareHybridPack()` in `src/project.ts`:
- Extracts a single `108×192` `rgb24` frame from the first clip at `speechSegments[0].startSec` (or midpoint) via `ffmpeg-static`.
- Evaluates skin-tone + horizontal edge density in the center 60% width across:
  - **Top band** (`6%–28%` height)
  - **Lower-third band above captions** (`60%–78%` height)
- Returns `{ recommendedPlacement: "top" | "bottom-above-captions", topSubjectScore, bottomSubjectScore }`.

---

## 6. MCP Server Tools (`src/mcp.ts`)

| Tool | Purpose |
| :--- | :--- |
| `list_viedit_capabilities` | List all Remotion transitions, effects, camera moves, caption styles, SFX presets, and Motion-Copy recipes |
| `prepare_project` | Probe raw takes, detect speech segments, optionally normalize audio to `-14 LUFS`, return `creatorQuestions` |
| `prepare_hybrid_pack` | Create `work/hybrid_speech.mp3`, 360p thumbnails, zoomed `[START \| ZOOM \| END]` `contactSheets` with cluster markers (`*`), `hookPlacement`, and `creatorQuestions` |
| `extract_frame_sheet` | Extract a timestamped `cols × rows` contact sheet grid from a reference reel or render |
| `index_brolls` | List and probe B-roll videos and images in a directory |
| `render_hyperframe_scene` | Write optional HTML/CSS/GSAP and render `work/overlays/<sceneId>.webm`; HTML must declare `data-width`/`data-height` matching the target canvas |
| | Generate and render a animated explainer B-roll into `work/overlays/<sceneId>.webm` |
| `render_vfx_overlay` | Generate and render a transparent `vfx-js` WebGL shader visual overlay; accepts width/height (default `1080×1920`) |
| `render_motion_broll` | Generate and render documentary motion B-rolls (`stat-counter`, `split-compare`, `quote-highlight`) into `work/overlays/<sceneId>.webm` |
| `render_motion_copy_scene` | Generate and render Motion-Copy scenes; accepts width/height (default `1080×1920`, use `1920×1080` for long videos) |
| `verify_cuts` | Render `work/thumbs/verify_cuts.jpg` (`[START \| ZOOM \| END]` per cut) and check duration, subject visibility, and retake clusters |
| `save_edit_plan` | Validate, enforce strict cut verification (`performanceConfirmed` / `cutsVerified`) when raw clips exist, and save `EditPlan` JSON to `work/edit_plan.json` |
| `elevenlabs_list_voices` | List available ElevenLabs voices (`premade`, `cloned`, or search) |
| `elevenlabs_generate_voiceover` | Generate TTS voiceover (`eleven_v4`) into `audio/<name>.mp3` |
| `elevenlabs_generate_sfx` | Generate custom sound effects (`eleven_text_to_sound_v3`) into `sfx/<name>.mp3` |
| `elevenlabs_generate_music` | Generate instrumental/vocal music (`music_v2_5`) into `audio/<name>.mp3` |
| `elevenlabs_isolate_voice` | Isolate speech and remove background noise from audio/video clips |
| `elevenlabs_transcribe_audio` | Transcribe audio/video via Scribe (`scribe_v3`) into word-timed `captions[]` |
| `elevenlabs_change_voice` | Transform speaker voice in audio/video via Voice Changer (`speechToSpeech`) |
| `render_video` | Render `output/final.mp4` using Remotion (`TransitionSeries`, effects, camera motion, captions, finishing kit) + transparent WebM overlays + SFX. Aborts before rendering on opposite-aspect snippets or HyperFrame overlays. |

---

## 7. Bundled Assets & Internals

- **Fonts (`assets/fonts/`):** `PlaypenSansArabic[wght].ttf`, `cairo-arabic.woff2`, `MarkaziText[wght].ttf` (with OFL licenses).
- **SFX (`assets/sfx/`):** `whoosh-in.wav`, `whoosh-out.wav`, `pop.wav`, `shimmer.wav`.
- **Remotion Browser (`.remotion/`):** Installed once inside `Viedit` via `postinstall` (`remotion browser ensure && tsc`) and resolved by `resolveBrowserExecutable()` in `src/render.ts` so video project folders stay clean.
- **Local HTTP Media Server (`src/render.ts`):** Serves clips, B-rolls, WebM overlays, SFX, and `@font-face` fonts on `127.0.0.1:<ephemeral-port>` with `Access-Control-Allow-Origin: *` and HTTP `Range` (`206 Partial Content`) support.

---

## 8. Development & Testing

```bash
npm install        # Installs deps, downloads Remotion browser into .remotion/, compiles dist/
npm run build      # Compile TypeScript (tsc)
npm test           # Run Vitest unit tests
npm run studio     # Open Remotion Studio
```
