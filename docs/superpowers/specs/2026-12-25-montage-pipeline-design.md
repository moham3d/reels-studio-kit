# Montage Pipeline Design (Raw Video → Auto Silence Cut → Agent B-rolls & VFX)

**Date:** 2026-12-25  
**Status:** Draft (approved direction, ready for implementation planning)  
**Target repo:** `/home/mohamed/reels-studio-kit`

---

## 1. Intent & Why

Today, Reels Studio is built around **voiceover-first** production: the creator uploads `vo.wav` + `script.txt`, and an agent authors visuals from scratch.  
The **Montage Pipeline** adds a **talking-head / filmed-video-first** workflow:

1. Creator uploads a full raw filmed video (`9:16` or `16:9`).
2. As soon as the upload finishes, the server automatically detects and removes **all silence** (dead air, long pauses, retakes gaps) in the background.
3. The reel enters the normal agent production flow with a clean, silence-stripped A-roll video (`aroll_cut.mp4`), extracted audio (`vo.wav`), and post-cut word-level transcript (`asr.json`).
4. The agent adds **B-rolls, PiP/Split layouts, Skia/VFX overlays, transitions, BGM, and Pop Captions** using the existing `edit_plan.json` → `review_reel` → `render_reel` pipeline — with **creative layout freedom** because speaker framing varies per video.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **One-step raw upload:** Create/upload a raw filmed video (`mode: "montage"`) directly into a channel-scoped reel package.
- **Immediate automatic silence removal:** Uploading triggers a background job that outputs `aroll_cut.mp4`, `vo.wav`, `asr.json`, and `montage_report.json`.
- **Hybrid precision cutting:** Combine `ffmpeg silencedetect` with local Whisper word boundaries (`caption_asr.py`) so pauses are removed aggressively without clipping the first/last syllable of Arabic or English speech.
- **Configurable presets + Re-cut:** Offer `normal`, `tight`, and `custom` silence presets in the UI with a quick preview summary (`original_sec → cut_sec`, `% removed`, `segment_count`) and a **Re-cut** action.
- **Flexible A-roll + B-roll layouts:** Support `fullscreen` cutaways, `pip` (speaker-in-corner or B-roll-in-corner), `split` (top/bottom for `9:16`, left/right for `16:9`), and `overlay` graphics over the speaker — with configurable `focusX`/`focusY` crop anchors so different speaker framings always look intentional.
- **Full reuse of existing infrastructure:** Use `job_queue.py`, `caption_asr.py`, `reel_review.py`, `reels_mcp.py`, and the `viedit` render pipeline.

### Non-Goals
- Multi-cam timeline sync or NLE scrubbing editor in the browser.
- Destructive deletion of the original `raw_source.mp4` (always keep it for non-destructive re-cuts).
- Automated face-tracking cropper in v1 (manual `focusX`/`focusY` hints per reel/segment are sufficient for v1; auto-framing can be added later as an optional GPU worker).

### Anti-Goals
- Clipping words mid-syllable during silence removal.
- Hardcoding a single speaker crop or forcing every B-roll to hide the speaker completely.
- Breaking existing voiceover-first reels or changing their `edit_plan.json` contract.

---

## 3. Architecture & Approaches Considered

| Approach | Summary | Tradeoff | Decision |
|---|---|---|---|
| **A. Dedicated `/reels/montage` silo** | Separate data dir, separate queue, separate render script | Duplicates review gate, MCP tools, channel isolation, and publishing | Rejected |
| **B. Same Reel package + `source_kind: "montage"` (Chosen)** | Store `raw_source.mp4` & `aroll_cut.mp4` inside `data/reels/<slug>/`; auto-run silence cut on upload; expose A-roll info in `get_reel_brief`; extend `edit_plan.json` layout modes | Cleanly reuses channel isolation, MCP tools, review gate, queue, UI control room, and publishing | **Selected** |
| **C. Pure `ffmpeg` silence cut only** | Skip Whisper boundary refinement | Fast, but frequently clips quiet Arabic consonants/vowels at word edges | Rejected (hybrid is much cleaner) |

---

## 4. Data Model & File Layout (Per Montage Reel)

Inside `data/reels/<reel_id>/`:

```text
data/reels/<reel_id>/
  metadata.json          # Adds source_kind: "montage", montage: { ... }
  raw_source.mp4         # Original untouched upload (never overwritten)
  aroll_cut.mp4          # Silence-removed, normalized CFR video (1080x1920 or 1920x1080, 30fps)
  vo.wav                 # Extracted clean audio from aroll_cut.mp4 (sync source for ASR & BGM)
  asr.json               # Word-level timestamps aligned to aroll_cut.mp4 / vo.wav
  montage_report.json    # Keep/cut EDL segments, durations, silence threshold, preset used
  script.txt             # Auto-generated from post-cut ASR transcript (editable)
  edit_plan.json         # Agent-authored plan with A-roll + B-roll/PiP/Split/Overlay tracks
  final.mp4              # Rendered output
```

`metadata.json` additions:
```json
{
  "source_kind": "montage",
  "montage": {
    "status": "cutting | ready | error",
    "preset": "normal",
    "noise_db": -35,
    "min_silence_sec": 0.35,
    "pad_before_sec": 0.08,
    "pad_after_sec": 0.12,
    "speaker_focus_x": 0.5,
    "speaker_focus_y": 0.38,
    "original_duration_sec": 214.6,
    "cut_duration_sec": 138.2,
    "removed_pct": 35.6,
    "segments_kept": 41,
    "last_job_id": "..."
  }
}
```

### Silence Cutting Presets

| Preset | `noise_db` | `min_silence_sec` | `pad_before_sec` | `pad_after_sec` | Use case |
|---|---|---|---|---|---|
| `normal` | `-35` | `0.35` | `0.08` | `0.12` | Natural talking-head rhythm |
| `tight` | `-32` | `0.22` | `0.05` | `0.08` | Fast-paced Reels/Shorts |
| `relaxed` | `-38` | `0.55` | `0.12` | `0.16` | Storytelling / reflective tone |
| `custom` | user-set | user-set | user-set | user-set | Fine-tuned re-cut |

---

## 5. Processing Pipeline (`montage_pipeline.py`)

1. **Probe & Normalize Metadata:** `ffprobe` detects duration, resolution, aspect ratio (`9:16` → `reel`, `16:9` → `long`), FPS, and audio streams.
2. **Pass 1 — Energy Silence Detection:** Run `ffmpeg -af silencedetect=noise={noise_db}dB:d={min_silence_sec}` to extract candidate silence windows.
3. **Pass 2 — Word-Boundary Safety Net:** Run local Whisper (`caption_asr.transcribe_local_whisper`) on `raw_source.mp4` audio. Expand/merge any speech interval that intersects a detected word timestamp (using `pad_before_sec` / `pad_after_sec`) so syllables are never clipped.
4. **Build EDL (`keep_segments[]`):** Merge overlapping/near-adjacent keep windows (`gap < min_silence_sec`) and enforce a small minimum clip duration (`>= 0.15s`) to avoid micro-glitches.
5. **Render `aroll_cut.mp4` + `vo.wav`:** Use `ffmpeg` `trim`/`atrim` + `concat` filter graph (or segmented stream concat with frame-accurate re-encode at `30fps`, `yuv420p`, `libx264 -crf 18`, `loudnorm` / `aac 48kHz`). Add optional `0.03s` audio crossfade at cut seams to eliminate clicks.
6. **Post-Cut ASR & Script Sync:** Remap Whisper word timestamps onto the new timeline (and optionally re-run fast alignment) to write `asr.json` and draft `script.txt` on the exact cut timeline.
7. **Write Report & Mark Ready:** Save `montage_report.json`, update `metadata.json` (`montage.status = "ready"`, `status = "ready"`), and surface a ready state in the UI and MCP.

---

## 6. Flexible A-Roll & B-Roll Layout Contract (`edit_plan.json`)

To give agents full creative freedom across varying speaker framings:

- Top-level optional `aRoll` block:
  ```json
  "aRoll": {
    "asset": "brolls/aroll_cut.mp4",
    "focusX": 0.5,
    "focusY": 0.38,
    "defaultLayout": "speaker-full"
  }
  ```
- Each item in `brolls[]` gains optional layout metadata when `source_kind == "montage"`:
  - `mode: "fullscreen"` — B-roll fills the screen; A-roll audio continues underneath.
  - `mode: "overlay"` — Transparent Skia/WebGL/EffectCraft asset composited over the speaker.
  - `mode: "pip"` — Picture-in-picture:
    - `pipTarget: "broll" | "speaker"` (either B-roll floats over speaker, or speaker shrinks to corner over fullscreen B-roll)
    - `pipCorner: "top-left" | "top-right" | "bottom-left" | "bottom-right"`
    - `pipScale: 0.28..0.48`
  - `mode: "split"` — Split screen:
    - `splitDirection: "vertical"` (top/bottom, default for `9:16`) or `"horizontal"` (left/right, default for `16:9`)
    - `splitRatio: 0.35..0.65`
    - `speakerSide: "top" | "bottom" | "left" | "right"`
  - `speakerFocusX` / `speakerFocusY` (per-segment override for moving/reframing the speaker).

---

## 7. API, MCP & UI Integration

### REST Endpoints
- `POST /reels/api/montage/create` — multipart upload (`channel_id`, `title`, `preset`, `format`, `video_file`) → creates reel package, saves `raw_source.mp4`, enqueues `montage_cut` job immediately, returns `{ reel_id, job_id, status }`.
- `POST /reels/api/{reel_id}/montage/recut` — JSON body (`preset`, `noise_db`, `min_silence_sec`, `pad_before_sec`, `pad_after_sec`, `speaker_focus_x`, `speaker_focus_y`) → non-destructive re-cut from `raw_source.mp4`.
- `GET /reels/api/{reel_id}/montage/report` — returns `montage_report.json` (`original_duration_sec`, `cut_duration_sec`, `removed_pct`, `keep_segments[]`).

### MCP Tools
- `get_reel_brief` includes `source_kind: "montage"`, `montage` summary, `aRoll` metadata, and layout hints (`fullscreen`, `pip`, `split`, `overlay`) plus speaker framing coordinates.
- New tool: `recut_montage(reel_id, preset=..., noise_db=..., min_silence_sec=..., pad_before_sec=..., pad_after_sec=...)`.

### UI Changes
- **Create drawer** (`reels.html`) & **Upload Studio** (`uploads.html`): add a **"Montage (Raw Video)"** tab/button allowing channel selection, silence preset selector, and drag-and-drop video upload.
- **Reel Detail page** (`reel_detail.html`): show a **Montage Cut Panel** with side-by-side durations (`Original` vs `Cut`, `% Removed`, `Segments kept`), interactive `aroll_cut.mp4` preview, silence preset selector, **Re-cut** button, and speaker framing hint (`focusX`/`focusY`).

---

## 8. Deterministic Review Gate Updates (`reel_review.py`)

- When `source_kind == "montage"`:
  - Allow `aroll_cut.mp4` to cover the base timeline without triggering `STILL_DURATION_TOO_LONG`.
  - Add `MONTAGE_NOT_READY` (blocks render if `montage.status != "ready"` or `aroll_cut.mp4` is missing).
  - Add `MONTAGE_AUDIO_DESYNC` (checks `vo.wav` duration matches `aroll_cut.mp4` within `0.15s`).
  - Validate `pip` / `split` parameters (`pipScale`, `splitRatio`, `speakerSide`) when present.

---

## 9. Left to the Builder
- Exact ffmpeg filter chunking strategy for very long videos (>15 min) so memory stays bounded.
- Exact UI CSS polish for the Montage Cut Panel inside `reel_detail.html`.
- Unit test fixtures using synthetic generated tone+silence MP4s (via `ffmpeg -f lavfi`).
