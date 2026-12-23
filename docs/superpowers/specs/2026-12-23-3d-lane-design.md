# 3D Creations Lane Design Spec

**Date:** 2026-12-23
**Status:** Approved

## Intent & Why

Reels Studio already has `motion_lane` (HTML/CSS/SVG), `chrome_lane` (WebGL/Three.js/PixiJS/OGL/Lottie alpha overlays), `flow` (Google Flow images/videos), and EffectCraft overlays. With `sculta` MCP and Blender 5.3.1 now available locally on an RTX 3060 (12 GB), we want a unified **3D Creations Lane** that turns parametric/architectural/documentary 3D assets into fast Three.js renders by default and hero Blender renders when a shot merits it—styled in the studio's documentary paper-collage identity.

## Goals

- **Dual Output:** Produce both fullscreen 3D scene clips (`H.264 .mp4`, `yuv420p`) for `brolls[]` and transparent 3D overlays (`ProRes 4444 yuva444p10le .mov`) with verified RGBA alpha (`overlay_renderer.verify_overlay_alpha()`).
- **60 fps Default:** All 3D lane outputs default to `60 fps`, with resolution derived from reel format (`9:16` = `1080x1920`, `16:9` = `1920x1080`).
- **Manifest-Backed Asset Library:** Store reusable assets under `libraries/models/<slug>/` containing:
  - `manifest.json` (`slug`, `name`, `tags`, `dimensions`, `palette`, `default_style`, `license`, `files`, `created_at`)
  - `<slug>.glb` (required for fast Three.js and portable import)
  - optional `<slug>.sculta` / `<slug>.py` source
  - optional `<slug>.blend`
  - optional `preview.png`
  Keep full backwards compatibility with flat `libraries/models/*.glb` (e.g., `brass_astrolabe.glb`).
- **Two-Tier Render Split:**
  1. **Default Fast Path:** Sculta -> `.glb` -> `chrome_lane` Three.js (no GPU VRAM lock).
  2. **Hero Path:** Sculta -> `.glb`/`.blend` -> Blender 5.3.1 headless (`EEVEE` default, `CYCLES` CUDA/OptiX opt-in), queued on the existing `gpu` lane in `job_queue.py` (`acquire_gpu_vram_lock()`).
- **Shared Visual Identity (`paper-collage-3d`):**
  - Palette: aged newsprint/tan `#E8DEC8`, ink-black `#1A1816`, halftone gray `#8E8A82`, hot red `#D93829` (primary accent), mustard yellow `#D49E2A` (secondary accent).
  - Lighting & finish: matte flat documentary lighting, subtle ink-edge outline (solidified inverted hull / fresnel edge in Three.js), zero dark vignettes or photoreal specular glare.
- **Named Camera Presets:** `turntable`, `orbit`, `push-in`, `cutaway-reveal`.
- **Fail Loudly:** Hero Blender renders raise structured error codes (`BLENDER_NOT_FOUND`, `BLENDER_VRAM_OOM`, `BLENDER_TIMEOUT`, `BLENDER_RENDER_FAILED`, `MODEL_NOT_FOUND`, `INVALID_3D_SPEC`) with no silent fallback.
- **Focused API & MCP Surface:**
  - REST under `/reels/api/3d/*`:
    - `GET /reels/api/3d/assets`
    - `POST /reels/api/3d/assets`
    - `POST /reels/api/3d/validate`
    - `POST /reels/api/3d/render` (supports `engine: "three" | "blender"`, queued on `gpu` lane for Blender)
  - MCP tools: `list_3d_assets`, `register_3d_asset`, `validate_3d_spec`, `render_3d_scene`.

## Non-Goals

- Standalone `3d_lane` UI tab (v1 is API/MCP + `chrome_lane`/`gpu` queue integration).
- Full-reel episode replacement (v1 produces per-scene MP4 clips and alpha `.mov` overlays).
- Silent fallback from Blender to Three.js on failure.
- Photorealistic HDRI/volumetric cinematic shaders as default.

## Approaches Considered

1. **Manifest-backed `libraries/models/<slug>/` + reuse `chrome_lane` (fast) + new `blender_3d_renderer.py` on existing `gpu` lane (hero)** — *Selected.* Minimal friction with existing `job_queue.py` (`gpu_vram_lock`) and `chrome_overlay_renderer.py`, backwards compatible with flat `.glb` files.
2. **New 5th `3d` lane in `job_queue.py`** — Rejected; adds redundant queue plumbing since Blender still needs `gpu_vram_lock`.
3. **Standalone CLI scripts only** — Rejected; agents need REST/MCP tools to discover assets, validate specs, and queue renders.
4. **Full standalone `3d_lane` UI** — Deferred; out of scope for v1.

## Architecture & Left to Builder

- `blender_3d_renderer.py` handles binary discovery (`REELS_BLENDER_BIN`, `PATH`, `~/.local/bin/blender`, `~/.local/opt/blender/*/blender`), asset registry, spec validation, FFmpeg encoding (`H.264 .mp4` / `ProRes 4444 .mov`), alpha verification, and subprocess timeout/error classification.
- `blender_workers/render_scene.py` executes inside Blender 5.3.1 `--background --python`.
- `chrome_overlay_renderer.py` extends `resolve_local_model()` to check `libraries/models/<slug>/<slug>.glb` as well as flat `libraries/models/<slug>.glb`.
- `chrome_lane/src/templates/three.ts` (or existing Three.js template) supports the `paper-collage-3d` style mode with flat matte shading and inverted-hull ink outlines.
- Smoke test asset: `libraries/models/archival_obelisk/` authored via `sculta` MCP and rendered end-to-end through both `chrome_lane` and Blender `EEVEE` at 60 fps.
