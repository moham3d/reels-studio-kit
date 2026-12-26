# Montage Pipeline Implementation Plan

> **For implementers:** Execute steps sequentially with verification after each phase. Follow the approved spec at [2026-12-25-montage-pipeline-design.md](file:///home/mohamed/reels-studio-kit/docs/superpowers/specs/2026-12-25-montage-pipeline-design.md).

**Goal:** Enable uploading a raw filmed video (`9:16` or `16:9`), automatically removing all silence immediately on upload using hybrid `ffmpeg silencedetect` + Whisper word boundaries, and handing the cut A-roll + aligned transcript to the agent to add B-rolls (`fullscreen`, `pip`, `split`, `overlay`), VFX, BGM, and captions.

**Architecture:** Reuse the existing reel package directory (`data/reels/<slug>/`), `job_queue.py`, `caption_asr.py`, `reel_review.py`, `reels_mcp.py`, and `viedit` render pipeline.

---

### Phase 1 — Core Silence-Cut Module (`montage_pipeline.py`)
1. Create `montage_pipeline.py` with:
   - `PRESETS` dict (`normal`, `tight`, `relaxed`, `custom`).
   - `probe_video(path)` using `ffprobe` → duration, width, height, fps, aspect (`reel` / `long`).
   - `detect_silence_ffmpeg(path, noise_db, min_silence_sec)` → list of silence windows.
   - `build_keep_segments(duration, silences, words, pad_before, pad_after, min_clip_sec=0.15)` → merged keep EDL protecting Whisper word boundaries.
   - `remap_asr_words(words, keep_segments)` → post-cut `asr.json` word timestamps aligned to `aroll_cut.mp4`.
   - `render_cut_video(raw_path, keep_segments, out_video_path, out_wav_path, target_w, target_h, fps=30)` with frame-accurate re-encode + short audio crossfade to prevent clicks.
   - `run_montage_cut(reel_dir, preset=..., **overrides)` → orchestrates full pipeline, writes `aroll_cut.mp4`, `vo.wav`, `asr.json`, `script.txt` (if empty/auto), and `montage_report.json`.
2. **Test:** Add `tests/test_montage_pipeline.py` using synthetic `ffmpeg lavfi` video with alternating speech tones and silent gaps; assert silent gaps are removed, kept segments stay in order, and `remap_asr_words` stays monotonic within `[0, cut_duration]`.

### Phase 2 — Queue & Backend API (`reels_routes.py` + `job_queue.py`)
1. Add `montage_cut` job type to `job_queue.py` (runs on the `gpu`/`render` lane with progress updates).
2. Add endpoints in `reels_routes.py`:
   - `POST /reels/api/montage/create`: accept `channel_id`, `title`, `preset`, `format` (auto-detected if blank), `video_file` → save `raw_source.mp4`, create `metadata.json` (`source_kind: "montage"`, `montage.status: "cutting"`), enqueue `montage_cut`.
   - `POST /reels/api/{reel_id}/montage/recut`: validate `raw_source.mp4` exists, update preset/params, enqueue non-destructive re-cut.
   - `GET /reels/api/{reel_id}/montage/report`: return `montage_report.json`.
3. Update `_load_meta` to expose `source_kind` and `montage` summary object when present.
4. **Verify:** Run FastAPI `TestClient` tests for upload → queued status → completed report → recut.

### Phase 3 — A-Roll Layout Extensions (`viedit` + `reel_review.py`)
1. Extend Remotion / Viedit compositor to support:
   - Optional top-level `aRoll` track (`asset`, `focusX`, `focusY`, `defaultLayout`).
   - `brolls[]` layout modes: `fullscreen`, `overlay`, `pip` (`pipTarget`, `pipCorner`, `pipScale`), and `split` (`splitDirection`, `splitRatio`, `speakerSide`) plus per-segment `speakerFocusX`/`speakerFocusY`.
2. Update `reel_review.py`:
   - Allow `aroll_cut.mp4` as continuous base track without `STILL_DURATION_TOO_LONG`.
   - Add `MONTAGE_NOT_READY`, `MONTAGE_AUDIO_DESYNC`, and layout bounds validation for `pip` / `split`.
3. **Test:** Render a short 10s sample combining `aroll_cut.mp4` with one `fullscreen` B-roll, one `pip` segment, and one `split` segment; confirm audio stays continuous and frame dimensions match `1080x1920` / `1920x1080`.

### Phase 4 — Agent & MCP Integration (`reels_mcp.py` + `reels_capabilities.py`)
1. Update `get_reel_brief` to include `source_kind`, `montage` stats, `aRoll` metadata, and layout guidance (`fullscreen` / `pip` / `split` / `overlay` + speaker framing).
2. Add MCP tool `recut_montage`.
3. Document the montage workflow and layout fields in `reels_capabilities.py`.
4. **Verify:** Confirm `get_reel_brief` returns valid JSON for both voiceover reels and montage reels.

### Phase 5 — Studio UI (`reels.html`, `uploads.html`, `reel_detail.html`)
1. Add **"Montage (Raw Video)"** option in the New Reel drawer (`reels.html`) and a quick shortcut in `uploads.html` (channel + preset + video dropzone).
2. Add **Montage Cut Panel** on `reel_detail.html` (visible when `source_kind === "montage"`):
   - Shows `Original → Cut`, `% Removed`, `Segments Kept`, live cutting progress.
   - Embedded preview of `aroll_cut.mp4`.
   - Silence preset selector (`normal` / `tight` / `relaxed` / `custom`) + `focusX`/`focusY` inputs + **Re-cut** button.
3. **Verify:** End-to-end manual test: upload raw test clip → auto-cut finishes → preview plays without silences → re-cut with `tight` preset reduces duration further → agent brief reflects new timings.

---

### Verification Checklist
- [ ] Unit tests pass (`pytest tests/test_montage_pipeline.py`).
- [ ] Existing voiceover-first reel tests remain green.
- [ ] Synthetic talking-head clip cuts silence cleanly with zero clipped words.
- [ ] PiP, Split, Fullscreen cutaway, and Overlay layouts render cleanly with continuous audio.
- [ ] `review_reel` blocks un-cut montage reels (`MONTAGE_NOT_READY`) and passes ready ones.
