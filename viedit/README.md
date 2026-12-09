# Viedit

High-quality video editing and rendering pipeline from raw takes, built on **Node.js (TypeScript)**, **Remotion**, **HyperFrames**, and **MCP**.

## Features

- **Low-Token Hybrid Prep & Strict Acting Verification:** Probes raw takes, removes dead air (`silencedetect`), filters short fragments (`< 0.75s`), marks retake-cluster keepers (`*` / `isLastInCluster`), renders zoomed `[START | ZOOM | END]` contact sheets (`contactSheets`), detects safe hook placement, and enforces `verify_cuts` (`work/thumbs/verify_cuts.jpg` + `performanceConfirmed`) before saving `EditPlan` so phone/script-reading takes aren't mixed into final cuts.
- **Remotion Transitions, Camera Motion & Effects Suite:** Built-in `@remotion/transitions` (`fade`, `slide-*`, `wipe-*`, `flip-*`, `cube-*`, `clock-wipe`, `iris`, `push-cut`, plus custom `whip-blur`, `zoom-crossfade`, `flash-cut`), deterministic camera moves (`slow-zoom-in`, `punch-in`, `ken-burns`, `handheld`, `impact-shake` via `@remotion/noise`), `@remotion/effects` & `@remotion/light-leaks` (`vignette`, `filmGrain`, `lightLeak`, `scanlines`, `snow`/`rain`/`starburst`, `chromatic-aberration`, `zoom-blur`, `lens-blur`, `fisheye`, `duotone`, `thermal-vision`), and 10 color grading presets (`clean`, `warm`, `cinematic`, `crisp`, `vibrant`, `moody`, `teal-orange`, `vintage`, `bw`).
- **Aspect-Correct Snippets & Overlays:** 9:16 reels accept only `1080x1920`-native or responsive snippets; 16:9 long videos accept only `1920x1080`-native or responsive snippets. `src/snippetAspect.ts` validates from the generated `snippetAspectMap.ts`, and `render.ts` aborts on mismatched snippets or HyperFrame overlays before rendering. Motion-Copy/VFX accept `--width`/`--height` for long videos, and `hyperframe_html` must declare matching `data-width`/`data-height`.
- **Motion-Copy & HyperFrames Overlays:** Renders agent-authored HTML/CSS/GSAP scenes, 3-step stickman explainers (`render_stickman_broll`), documentary motion B-rolls (`render_motion_broll`), `vfx-js` WebGL shaders (`render_vfx_overlay`), and 10 Motion-Copy templates (`render_motion_copy_scene`: `whip-blur`, `morph-orbit`, `node-journey`, `blobs-reveal`, `glass-card`, `word-bars`, `liquid-shape`, `scramble-title`, `end-card`, `manifesto-reel`) + `extract_frame_sheet` for frame-by-frame recreation.
- **Animated RTL/LTR Captions & Creator Finishing Kit:** Bundled Arabic/Latin fonts (`Playpen Sans Arabic`, `Cairo`, `Markazi Text`), presets (`boxed`, `clean-shadow`, `word-pill`, `neon`), animations (`pop`, `slide-up`, `fade`, `karaoke-pill`, `typewriter`, `bounce`), retention `progressBar`, `brandBadge`, `ctaEndCard`, and real scannable SVG QR overlays (`qrUrl`).
- **Two-Pass Loudnorm, Auto-Ducking, SFX & ElevenLabs Audio Suite:** Two-pass `-14 LUFS` audio mastering, automatic music ducking during speech (`duckDuringSpeech`), 8 bundled WAVs in `assets/sfx/`, `@remotion/sfx`, plus ElevenLabs TTS voiceovers (`eleven_v4`), custom SFX (`eleven_text_to_sound_v3`), Music (`music_v2_5`), Voice Isolator, Scribe STT captions (`scribe_v3`), and Voice Changer (`ELEVENLABS_API_KEY`).
- **One-Shot Creator Q&A:** MCP server instructions + `list_viedit_capabilities` + checklist align on aspect ratio, transitions, camera motion, effects, Motion-Copy/B-rolls, captions, color, SFX, and finishing kit in one turn.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Full pipeline architecture, `EditPlan` schema, HyperFrames authoring rules, safe placement detection, and internals
- [CLI.md](CLI.md) — Complete `viedit` CLI command reference
- [AGENTS.md](AGENTS.md) — Agent workflow, conventions, and Windows/rendering rules

## Direct Install from GitHub URL (Any AI Agent)

**Prerequisites:** Node.js `>= 22.0.0` and Git

You can connect **Viedit** as an MCP server directly from its GitHub repository URL without manually cloning it.

### Option A — Zero-Clone `npx` MCP Config (Antigravity / Cursor / Windsurf / Claude Desktop)

**macOS / Linux:**

```json
{
  "mcpServers": {
    "viedit": {
      "command": "npx",
      "args": ["-y", "-p", "git+https://github.com/moham3d/viedit.git", "viedit-mcp"]
    }
  }
}
```

**Windows:**

```json
{
  "mcpServers": {
    "viedit": {
      "command": "cmd",
      "args": ["/c", "npx", "-y", "-p", "git+https://github.com/moham3d/viedit.git", "viedit-mcp"]
    }
  }
}
```

*(First run compiles TypeScript, installs dependencies including `ffmpeg-static`/`ffprobe-static`, and downloads Remotion's `chrome-headless-shell` into the package's `.remotion` cache so your video folders stay clean.)*

**Claude Code (one-liner):**

```bash
# macOS / Linux
claude mcp add viedit -- npx -y -p git+https://github.com/moham3d/viedit.git viedit-mcp

# Windows
claude mcp add viedit -- cmd /c npx -y -p git+https://github.com/moham3d/viedit.git viedit-mcp
```

### Option B — Global Install from GitHub URL

Install once globally so `viedit-mcp` and `viedit` are available everywhere without `npx` cold starts:

```bash
npm install -g git+https://github.com/moham3d/viedit.git
```

Then point any MCP client to `viedit-mcp`:

```json
{
  "mcpServers": {
    "viedit": {
      "command": "viedit-mcp"
    }
  }
}
```

On Windows, if your IDE cannot find `viedit-mcp` on `PATH`, use `"command": "cmd"` with `"args": ["/c", "viedit-mcp"]`.

### Option C — Local Clone (Development & Offline Use)

```bash
git clone https://github.com/moham3d/viedit.git
cd viedit
npm install
```

`npm install` automatically:
1. Installs all dependencies (including bundled `ffmpeg-static` and `ffprobe-static`).
2. Compiles TypeScript into `dist/` (via `prepare`).
3. Downloads Remotion's `chrome-headless-shell` once into `viedit/.remotion` (via `postinstall`) so it never clutters your video project folders.

*(Optional)* Run tests:
```bash
npm test
```

Add `viedit` to your `mcp_config.json` (replace the path with your cloned folder):

```json
{
  "mcpServers": {
    "viedit": {
      "command": "node",
      "args": ["/absolute/path/to/viedit/dist/mcp.js"]
    }
  }
}
```

On Windows, if `node` is not on your IDE's `PATH`, use `"C:\\Program Files\\nodejs\\node.exe"`.

## CLI Usage

```bash
npx viedit prepare <projectDir>
npx viedit prepare-hybrid <projectDir>
npx viedit hyperframe <projectDir> <sceneId> --html <scene.html>
npx viedit stickman-broll <projectDir> <sceneId> --title "How It Works" --beats "Step 1,Step 2,Step 3"
npx viedit vfx-overlay <projectDir> <sceneId> --title "Key Insight" --effect holo-pixel --style unboxed
npx viedit motion-copy <projectDir> <sceneId> --preset whip-blur --title "فكرة بتتحرك" --ink "#1F1812"
npx viedit motion-copy <longVideoDir> <sceneId> --preset whip-blur --title "Wide title" --width 1920 --height 1080
npx viedit render <projectDir>
npm run studio
```
