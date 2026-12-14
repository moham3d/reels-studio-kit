# AGENTS.md — Viedit

Instructions and conventions for AI agents working on **Viedit** or using the `viedit` MCP server.

## 1. Git & Commit Policy
- **Always ask the user for confirmation before committing or pushing** any changes in `Viedit` (`git commit`, `git push`). Summarize the modified/created files first and wait for approval.

## 2. Aspect Policy (Hard)
Reels are **9:16** (`1080×1920`); long videos are **16:9** (`1920×1080`). This is enforced, not advisory:
- **Snippets:** a 9:16 render accepts only `native_resolution` `1080x1920` or responsive; a 16:9 render accepts only `1920x1080` or responsive. `snippetAspect.ts` validates `snippets[]` from the generated `snippetAspectMap.ts` and `render.ts` aborts before rendering on a mismatch.
- **HyperFrames:** `render.ts` probes every resolved overlay and aborts if a wide overlay is used in a 9:16 render (or a vertical overlay in 16:9). `hyperframe_html` scenes must declare matching `data-width`/`data-height`.
- **Procedural scenes:** pass `--width`/`--height` to `motion-copy`, `vfx-overlay`, and `motion-broll`; defaults are `1080×1920`. procedural uses the same dimensions. For long videos use `1920×1080`.
- **Catalog defaults:** the Reels Studio catalog/API defaults to `aspect=9:16`; pass `aspect=16:9` only for long-video planning.
- **Map regeneration:** `npm run build` runs `prebuild` → `scripts/generate-snippet-aspect-map.mjs`, which reads `../catalog/agent-catalog.json`. Do not hand-edit `snippetAspectMap.ts`.

## 3. Video Editing Workflow (One-Shot Creator Q&A)
When `viedit` is invoked on a video project:
1. Run `prepare_hybrid_pack` (or `prepare_project`) to inspect raw takes, speech segments (`usable`, `skipReason`, `isLastInCluster`), `[START | ZOOM | END]` `contactSheets` (zoomed upper-body mid frames to reject phone/script-reading, rehearsal, and off-camera takes — prefer `*` cluster-final takes), and `hookPlacement` (`recommendedPlacement`: `"top"` vs `"bottom-above-captions"`).
2. **Run a concise one-shot Q&A** with the creator before calling `save_edit_plan`:
   - **Mode:** edit recorded takes, create from scratch, Motion-Copy remake (`render_motion_copy_scene`), or both
   - **Aspect ratio:** `9:16` (Reels/Shorts/TikTok), `16:9` (YouTube), `4:5` (IG Feed), or `1:1`
   - **Hook / overlay position & framing:** top safe zone, bottom (above captions), center, or none — framed `boxed`, `unboxed`, or both
   - **B-roll transitions & Ken Burns (`brollTransition` / `brolls[].transition` / `brolls[].kenBurns`):** transitions (`none`, `fade`, `crossfade`, `ink-wash`, `whip-pan-left|right|up|down`, `zoom-through`, `light-leak-flash`, `paper-tear`, `iris-focus`); Ken Burns (`zoom-in`, `zoom-out`, `pan-left`, `pan-right`, `pan-up`, `pan-down`, `zoom-pan-diag`, `dramatic-push`, `none` + `kenBurnsIntensity`, `focusX`, `focusY`)
   - **Camera motion, impacts, blend modes & 2.5D depth (`cameraMotion` / `cameraImpacts` / `backgroundFocusBlur` / `blendMode` / `enterAnim` / `fgCutoutAsset`):** `cameraMotion` (`handheld`, `slow-zoom-in`, `slow-zoom-out`, `punch-in`, `impact-shake`), timed `cameraImpacts[]` (`punch`, `shake`, `flash`, `zoom-pulse`), `backgroundFocusBlur`, canvas `blendMode` (`source-over`, `screen`, `multiply`, `overlay`, `soft-light`, `lighter`, `color-burn`), `enterAnim`/`exitAnim` (`fade`, `pop-spring`, `slide-up`, `slide-down`, `slide-rtl`, `slide-ltr`, `wipe-rtl`, `stamp-slam`, `blur-in`, `none`), full RGBA alpha ProRes 4444 / WebM `mode: "overlay"` streams, and 2.5D behind-subject layering (`brolls[].fgCutoutAsset` + `layer: "between-bg-and-fg"`).
   - **Visual effects (`videoEffect` / `visualEffects`):** `vignette` (`amount`|`strength`, `radius`, `color`), cached seamless `filmGrain`, `lightLeak`, `scanlines`, `paperTexture`, `lensStreak`, `vignettePulse`, `atmosphericHaze`, `waterCaustics`, `warmHalation`, real-VO `audioPulse` (`vignette`|`glow`|`border`), `particles` (`snow`/`rain`/`starburst`/`dust`/`embers`).
   - **Skia visual elements (`65` built-in snippets + `skia-canvas-draw`):** Documentary (`skia-live-magnifier`, `skia-before-after-wipe`, `skia-chapter-ribbon`, `skia-manuscript-quote`, `skia-arabic-calligraphy`, `skia-geo-map`, `skia-route-trace`, `skia-spotlight-loupe`, `skia-date-stamp`, `skia-map-pin`, `skia-highlighter-card`, `skia-scale-compare`), Multi-Visual/PiP (`skia-split-frame`, `skia-pip-card`, `skia-sticker-pop`), Diegetic UI & hooks (`skia-chat-thread`, `skia-verdict-stamp`, `skia-alert-toast`, `skia-pointer-callout`), D3/Matter.js data-viz/physics, normalized `anchorX`/`anchorY` (clamped `y <= 0.76`), and 60+ story-icon aliases.
   - **Caption font, preset & animation:** bundled `lalezar` ONLY, `word-pill` (with optional `pillColor` brushstroke pill behind spoken word), `pop` animation, at `bottom` / `center` / `top`
   - **Color preset & postGrade:** `parchment-warm`, `cinematic-sepia`, `ancient-gold`, `indigo-mystery`, `film-print`, `clean`, `warm`, `cinematic`, `crisp`, `vibrant`, `moody`, `teal-orange`, `vintage`, `bw`, `none` + `postGrade` (`lutPath`, `shaderPath`, `paperGrain`, `chromaticAberration`, `contrast`, `saturation`, `brightness`)
   - **Audio & SFX (`autoSfx` / `sfx` / `voiceover` / `audioTrack`):** bundled SFX (`paper-turn`, `paper-rustle`, `whoosh-in`, `whoosh-out`, `pop`, `tick`, `thump`, `ding`, `swoosh-soft`, `shimmer`), `autoSfx` (`hookIn`, `hookOut`, `brollIn`, `transition`, `snippetIn`, `volume`), and ElevenLabs audio tools
   - **Retention & finishing kit:** RTL `progressBar` (`rtl`, `chapterTicks`, `glow`), `brandBadge`, `ctaEndCard`, `qrUrl`
3. When `cuts[]` exist, call `verify_cuts` and visually inspect `work/thumbs/verify_cuts.jpg` (`[START | ZOOM | END]` per chosen cut) to confirm every selected cut is an **on-camera acting take** (not holding a phone or reading a script/notes), set `performanceConfirmed: true` on each cut (or `cutsVerified: true` on the plan), render transparent HyperFrames scenes (`data-fps`, `data-duration`, `data-composition-id`, `window.__timelines`), save `work/edit_plan.json` via `save_edit_plan`, and render `output/final.mp4` via `render_video`.

## 4. Repository Layout
- `src/mcp.ts` — MCP stdio server (`list_viedit_capabilities`, `prepare_project`, `prepare_hybrid_pack`, `extract_frame_sheet`, `index_brolls`, `render_hyperframe_scene`, `render_vfx_overlay`, `render_motion_broll`, `render_motion_copy_scene`, `verify_cuts`, `save_edit_plan`, `elevenlabs_list_voices`, `elevenlabs_generate_voiceover`, `elevenlabs_generate_sfx`, `elevenlabs_generate_music`, `elevenlabs_isolate_voice`, `elevenlabs_transcribe_audio`, `elevenlabs_change_voice`, `render_video`)
- `src/cli.ts` — Commander CLI (`viedit`)
- `src/elevenlabs.ts` — ElevenLabs audio suite (`@elevenlabs/elevenlabs-js` + `.env` loader): TTS voiceover (`eleven_v4`), SFX (`eleven_text_to_sound_v3`), Music (`music_v2_5`), Voice Isolator, Scribe STT (`scribe_v3` → `CaptionSegment[]`), Voice Changer, and voice search
- `src/project.ts` — Clip probing, silence detection, audio normalization, hybrid pack generation, EditPlan validation
- `src/hyperframes.ts` — HyperFrames HTML scaffolding & VP9 alpha WebM rendering (`work/overlays/<sceneId>.webm`)
- `src/motionCopy.ts` — Motion-Copy / `system-project` templates & deterministic GSAP/SVG move cookbook
- `src/render.ts` — Remotion bundler/renderer, local HTTP media server, font/SFX (`@remotion/sfx` + local) resolution, and the snippet/HyperFrame aspect guard
- `src/snippetAspect.ts` — Output-aspect resolution + `snippets[]` validation against the generated native-aspect map
- `src/remotion/snippets/snippetAspectMap.ts` — Generated `id -> vertical|wide|responsive` map (do not hand-edit; regenerate via `scripts/generate-snippet-aspect-map.mjs`)
- `scripts/generate-snippet-aspect-map.mjs` — Reads `../catalog/agent-catalog.json` and writes the aspect map (`prebuild` / `prepare`)
- `src/ffmpeg.ts` — `ffmpeg-static` / `ffprobe-static` resolution, `probeMedia`, `extractFrameSheet`, `runBinary`
- `src/types.ts` — Zod schemas for `EditPlan`, `SnippetSceneSchema` (`snippets[]`), transitions, camera motion, Remotion effects, `CaptionStyle`, finishing kit, `SfxEvent`, `AutoSfx`, `AudioTrack`
- `src/skia/` — Skia + FFmpeg NVENC renderer (`renderer.ts` with full RGBA alpha overlay decoding, `transitions.ts` with 12 native dual-broll transitions + camera impacts, `still.ts`, `scenes.ts` with blend modes + choreography + `between-bg-and-fg`, `snippets.ts` + `snippetsV2.ts` with 65 built-in visual elements, `drawEngine.ts` with `skia-canvas-draw`, story-icon aliases, and subject anchoring, `effects.ts` with 12 atmospheric/audio-reactive effects, `layout.ts` with per-broll Ken Burns + RTL progressBar + brandBadge, `brandKit.ts`, `supportedSnippets.ts`)
- `assets/fonts/` — Bundled `PlaypenSansArabic[wght].ttf`, `cairo-arabic.woff2`, `MarkaziText[wght].ttf`
- `assets/sfx/` — Bundled `whoosh-in.wav`, `whoosh-out.wav`, `pop.wav`, `shimmer.wav`, `tick.wav`, `thump.wav`, `ding.wav`, `swoosh-soft.wav`
- `assets/vendor/opuscar/` — MIT-licensed `lib.js` (deterministic math/springs) and `crt.js` (WebGL2 CRT/VHS post pass) from `lemomo-ai/lemo-opuscar`

## 5. Windows & Rendering Rules
- **No `spawn EINVAL`:** `hyperframes` is invoked via `process.execPath` + `node_modules/hyperframes/bin/hyperframes.mjs`. Any `.cmd`/`.bat` binary in `runBinary` uses `shell: true`.
- **Bundled FFmpeg on `PATH`:** `runBinary` prepends `ffmpeg-static` and `ffprobe-static` directories to `PATH` so HyperFrames and child tools always find `ffmpeg` / `ffprobe`.
- **Transparent overlays:** HyperFrames renders to `--format webm` (VP9 with alpha) and `Composition.tsx` passes `transparent` on `<OffthreadVideo>`.
- **Local media server + CORS:** `startLocalMediaServer` in `src/render.ts` serves clips, overlays, SFX, and `@font-face` fonts over `http://127.0.0.1` with `Access-Control-Allow-Origin: *` and HTTP `Range` support.
- **Shared Remotion browser:** `resolveBrowserExecutable()` resolves `chrome-headless-shell` from `Viedit/.remotion` (installed via `postinstall`) so project folders stay clean.
- **Bundled `vfx-js` shaders:** `@vfx-js/core` is installed locally and copied by `scaffoldHyperframeScene` into `<sceneDir>/assets/vendor/vfx-core/` so `buildVfxOverlayHtml` runs offline with deterministic GSAP uniforms (`uTime`, `uGlitch`, `uPixel`).
- **Build & test:** Run `npm run build` (regenerates `snippetAspectMap.ts` via `prebuild`, then `tsc`) after editing `src/` and `npm test` (`vitest run`) to verify. Reload the `viedit` MCP server if `dist/mcp.js` changed.


---

## Universal Snippet Font & Box Sizing (`snippets[]` & `motionOverlays[]`)
Every Skia snippet and motion overlay accepts optional sizing overrides either top-level or inside `props`:
- `fontScale` (0.25..4), `fontSize` (px), `titleFontSize` (px), `bodyFontSize` (px)
- `boxScale` (0.25..3), `boxWidth` (px or 0..1 ratio of frame width), `boxHeight` (px or 0..1 ratio of frame height), `boxPadding` (px)
Text automatically wraps to the resolved box width.
