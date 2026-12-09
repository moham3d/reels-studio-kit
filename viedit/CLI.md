# CLI.md — Viedit CLI Reference

`viedit` is the command-line interface defined in `src/cli.ts` (`dist/cli.js`).

## Invocation

```bash
npx viedit <command> [options]
# or directly via Node:
node dist/cli.js <command> [options]
```

## Commands

## Aspect policy (hard)

Reels are **9:16** (`1080×1920`); long videos are **16:9** (`1920×1080`). The renderer enforces it:

- A 9:16 render accepts only snippets whose `native_resolution` is `1080x1920` or responsive; a 16:9 render accepts only `1920x1080` or responsive. `render` aborts before rendering on a mismatch.
- HyperFrame overlay `.webm`/`.mp4` files are probed; a wide overlay in a 9:16 render (or a vertical overlay in 16:9) aborts.
- Pass `--width 1920 --height 1080` to `motion-copy`, `vfx-overlay`, `stickman-broll`, or `motion-broll` when rendering for a long video. Defaults are `1080×1920`.
- `hyperframe` HTML must declare `data-width` / `data-height` matching the target canvas; the API's `hyperframe_html` engine validates this.
- `npm run build` regenerates `src/remotion/snippets/snippetAspectMap.ts` from `../catalog/agent-catalog.json` via `prebuild` before `tsc`.

### `prepare <projectDir>`
Probe raw clips, detect speech segments, and optionally normalize audio.

- `--normalize` — Normalize clip audio to `-14 LUFS` (default: `false`)

```bash
npx viedit prepare "./my-video" --normalize
```

### `prepare-hybrid <projectDir>`
Pack speech-only `work/hybrid_speech.mp3` and 360p midpoint thumbnails for low-token AI planning.

```bash
npx viedit prepare-hybrid "./my-video"
```

### `index-brolls <brollsDir>`
Inspect available B-roll videos and images in a directory.

```bash
npx viedit index-brolls "./my-video/brolls"
```

### `hyperframe <projectDir> <sceneId>`
Scaffold or render a HyperFrames HTML/CSS/GSAP overlay scene into `work/overlays/<sceneId>.webm` (VP9 with alpha).

- `--html <path>` — Path to custom HTML file for the scene
- `--scaffold-only` — Only write the starter HTML without rendering (default: `false`)

The HTML composition element must declare `data-width` / `data-height` matching the target canvas (`1080×1920` for reels, `1920×1080` for long videos). The API's `hyperframe_html` engine rejects a mismatch with HTTP 400.

```bash
npx viedit hyperframe "./my-video" intro_hook --html "./intro.html"
npx viedit hyperframe "./my-video" intro_hook --scaffold-only
```

### `stickman-broll <projectDir> <sceneId>`
Generate and render a 3-step transparent animated stickman explainer B-roll overlay into `work/overlays/<sceneId>.webm`.

- `--title <title>` — Header badge title (required)
- `--beats <items>` — Comma-separated labels, up to 3 (required)
- `--icons <items>` — Comma-separated icons (`bottle,shredder,pot,shorts,chart,check,alert,spark`)
- `--placement <pos>` — `top` or `bottom-above-captions` (default: `top`)
- `--duration <sec>` — Duration in seconds (default: `4.5`)
- `--width <px>` — Output width in pixels (default: `1080`)
- `--height <px>` — Output height in pixels (default: `1920`)

```bash
npx viedit stickman-broll "./my-video" stickman_broll --title "How It Works" --beats "Step 1,Step 2,Step 3" --icons "bottle,pot,shorts"
```

### `vfx-overlay <projectDir> <sceneId>`
Generate and render a transparent `vfx-js` WebGL shader visual overlay (`boxed` or `unboxed`) into `work/overlays/<sceneId>.webm`.

- `--title <title>` — Headline text (required)
- `--kicker <text>` — Optional eyebrow label
- `--subtitle <text>` — Optional subtitle text
- `--icon <name>` — Icon name (`bottle,shredder,pot,shorts,chart,check,alert,spark`, default: `spark`)
- `--effect <preset>` — `rgb-glitch`, `holo-pixel`, or `crt-retro` (default: `rgb-glitch`)
- `--style <framing>` — `boxed` or `unboxed` (default: `unboxed`)
- `--placement <pos>` — `top` or `bottom-above-captions` (default: `top`)
- `--duration <sec>` — Duration in seconds (default: `3.5`)
- `--width <px>` — Output width in pixels (default: `1080`; use `1920` for long videos)
- `--height <px>` — Output height in pixels (default: `1920`; use `1080` for long videos)

```bash
npx viedit vfx-overlay "./my-video" vfx_hook --title "Key Insight" --effect "holo-pixel" --style "unboxed" --icon "spark"
npx viedit vfx-overlay "./long-video" vfx_wide --title "Key Insight" --width 1920 --height 1080
```

### `motion-broll <projectDir> <sceneId>`
Generate and render documentary motion B-roll or scratch-film scenes (`stat-counter`, `split-compare`, `quote-highlight`) into `work/overlays/<sceneId>.webm`.

- `--kind <kind>` — `stat-counter`, `split-compare`, or `quote-highlight` (required)
- `--title <title>` — Primary headline or stat label (required)
- `--style <framing>` — `boxed` or `unboxed` (default: `boxed`)
- `--placement <pos>` — `top`, `center`, or `bottom-above-captions` (default: `top`)
- `--duration <sec>` — Duration in seconds (default: `4.0`)
- `--width <px>` — Output width in pixels (default: `1080`)
- `--height <px>` — Output height in pixels (default: `1920`)
- `--source <tag>` — Optional source chip (for `stat-counter` / `quote-highlight`)
- `--value <num>`, `--prefix <text>`, `--suffix <text>` — Number formatting for `stat-counter`
- `--left-label`, `--left-value`, `--right-label`, `--right-value` — Panels for `split-compare`
- `--quote <text>`, `--highlight <text>` — Quote & swept phrase for `quote-highlight`

```bash
npx viedit motion-broll "./my-video" stat_90 --kind stat-counter --title "Minimum Cotton" --value 90 --suffix "%" --source "Study"
```

### `motion-copy <projectDir> <sceneId>`
Generate and render high-craft Motion-Copy / `system-project` scenes (`whip-blur`, `morph-orbit`, `node-journey`, `blobs-reveal`, `glass-card`, `word-bars`, `liquid-shape`, `scramble-title`, `end-card`, `manifesto-reel`) into `work/overlays/<sceneId>.webm`.

- `--preset <preset>` — Motion-Copy preset (required)
- `--title <title>` — Main headline or brand title (required)
- `--subtitle <text>` — Optional subtitle
- `--kicker <text>` — Optional eyebrow label
- `--items <items>` — Comma-separated steps/words
- `--url <url>` — URL or handle for `end-card`
- `--metric <text>` — Metric text for `glass-card`
- `--progress <pct>` — Progress percentage (0–100) for `glass-card`
- `--solid` — Solid background instead of transparent overlay (default: `false`)
- `--placement <pos>` — `top`, `center`, or `bottom-above-captions` (default: `center`)
- `--duration <sec>` — Duration in seconds (default: `4.0`)
- `--width <px>` — Output width in pixels (default: `1080`; use `1920` for long videos)
- `--height <px>` — Output height in pixels (default: `1920`; use `1080` for long videos)
- `--accent <hex>` — Accent color
- `--bg <hex>` — Background color (when `--solid`)
- `--ink <hex>` — Ink/text color (useful for parchment/light backgrounds)

```bash
npx viedit motion-copy "./my-video" hero_whip --preset whip-blur --title "فكرة بتتحرك" --subtitle "بنظام واضح"
npx viedit motion-copy "./my-video" stat_card --preset glass-card --title "نسبة العدوى" --metric "٧٢٪" --ink "#1F1812" --accent "#8B3A2B"
npx viedit motion-copy "./my-video" full_manifesto --preset manifesto-reel --title "يلا نبدأ" --items "ابدأ بالهيكل,اعمل إيقاع,ادّي معنى" --solid --duration 9
npx viedit motion-copy "./long-video" wide_title --preset whip-blur --title "Long-form title" --width 1920 --height 1080
```

### `frame-sheet <videoPath> <outPath>`
Extract a timestamped contact sheet grid from a reference reel or rendered video (`--start`, `--step`, `--cols`, `--rows`, `--width`).

```bash
npx viedit frame-sheet "./ref.mp4" "./work/thumbs/ref_sheet.jpg" --start 0 --step 0.2 --cols 4 --rows 4
```

### `capabilities`
Print all available Remotion transitions, camera motions, Remotion video/visual effects, color presets, caption styles, SFX presets, and Motion-Copy moves.

```bash
npx viedit capabilities
```

### `verify-cuts <projectDir> <planJsonPath>`
Extract zoomed `[START | ZOOM | END]` verification frames into `work/thumbs/verify_cuts.jpg` and check cuts for short fragments, off-camera framing, and earlier multi-take cluster overlaps.

```bash
npx viedit verify-cuts "./my-video" "./plan.json"
```

### `apply-plan <projectDir> <planJsonPath>`
Validate, strictly verify acting cuts, and save an `EditPlan` JSON file into `work/edit_plan.json`.

- `--skip-verify` — Bypass strict cut verification (default: `false`)

```bash
npx viedit apply-plan "./my-video" "./plan.json"
```

### `render <projectDir>`
Render the final video using Remotion + 1,081+ modular `snippets[]` (`SnippetStageAdapter.tsx`) + HyperFrames overlays + captions + SFX.

- `--out <path>` — Custom output MP4 path (default: `<projectDir>/output/final.mp4`)

Aspect guard: the renderer aborts before rendering when `snippets[]` or HyperFrame overlays are authored for the opposite aspect. 9:16 renders accept `1080x1920`-native/responsive snippets; 16:9 renders accept `1920x1080`-native/responsive snippets.

```bash
npx viedit render "./my-video"
npx viedit render "./my-video" --out "./my-video/output/cut_v2.mp4"
```

### `elevenlabs-voices`
List available ElevenLabs voices (`--search`, `--category`, `--limit`, `--project`).

```bash
npx viedit elevenlabs-voices --category premade
```

### `elevenlabs-tts <projectDir>`
Generate ElevenLabs TTS voiceover MP3 into `<projectDir>/audio/` (defaults to `eleven_v4` and George `JBFqnCBsd6RMkjVDRZzb`).

```bash
npx viedit elevenlabs-tts "./my-video" --text "مرحبا بكم في هذا الفيديو" --lang ar --name voiceover.mp3
```

### `elevenlabs-sfx <projectDir>`
Generate a custom sound effect MP3 into `<projectDir>/sfx/` (defaults to `eleven_text_to_sound_v3`).

```bash
npx viedit elevenlabs-sfx "./my-video" --text "Crisp cinematic whoosh impact" --duration 1.2 --name whoosh_hit.mp3
```

### `elevenlabs-music <projectDir>`
Generate background music MP3 into `<projectDir>/audio/` (defaults to `music_v2_5`, instrumental).

```bash
npx viedit elevenlabs-music "./my-video" --prompt "Modern upbeat lo-fi tech beat" --length-ms 30000 --name bg_beat.mp3
```

### `elevenlabs-isolate <projectDir> <inputPath>`
Remove background noise and isolate clean speech via ElevenLabs Voice Isolator (with optional `--apply-to-video`).

```bash
npx viedit elevenlabs-isolate "./my-video" "take1.mp4" --apply-to-video
```

### `elevenlabs-stt <projectDir> <inputPath>`
Transcribe audio or video via ElevenLabs Scribe (`scribe_v3`) into word-timed `CaptionSegment[]` JSON.

```bash
npx viedit elevenlabs-stt "./my-video" "work/hybrid_speech.mp3" --lang ar
```

### `elevenlabs-voice-change <projectDir> <inputPath>`
Transform speaker voice in audio or video via ElevenLabs Voice Changer (`eleven_multilingual_sts_v2`).

```bash
npx viedit elevenlabs-voice-change "./my-video" "audio/voiceover.mp3" --voice JBFqnCBsd6RMkjVDRZzb
```

### `mcp`
Start the Viedit MCP stdio server.

```bash
npx viedit mcp
```
