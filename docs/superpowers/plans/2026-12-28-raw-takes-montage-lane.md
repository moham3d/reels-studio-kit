# Raw-Takes Auto-Editor (Separate Montage Lane) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a completely separate, internal-first raw-takes montage lane (`/montage`) that ingests one or more talking-head `mp4`/`mov` takes, extracts word-level transcripts and silence intervals locally on the RTX 3060, lets agents author an editable EDL (dropping false starts, dead air, and repeated takes while preserving verbatim Egyptian Arabic text), renders a low-res approval proxy, gates final `9:16` and `16:9` renders + `SRT`/`VTT` sidecars on proxy approval, measures render time per output minute, and never publishes.

**Architecture:** Five focused Python modules (`montage_store.py`, `montage_analysis.py`, `montage_edl.py`, `montage_render.py`, `montage_routes.py`) plus a minimal `/montage` UI page (`templates/montage.html`) mounted alongside — not inside — `/reels`. Heavy media/signal extraction runs on the server (`gpu` and `render` lanes of existing `job_queue.queue`), while editorial decisions (take selection, false-start/retake drops, verbatim Egyptian Arabic verification, crop offsets) are agent-led via `agent_tasks.py` (`kind="montage"`) and REST endpoints. Media storage sits behind a `MontageStorage` protocol defaulting to `/media/data/montage/` (`148 GB` free, vs `24 GB` free on `/media/data/homelab`), so Google Drive or object hosting attaches later without touching pipeline logic.

**Tech Stack:** Python 3.11, FastAPI, existing `job_queue.py`, `agent_tasks.py`, `caption_asr.py` (`transcribe_cpp` 0.6.0 with `whisper-large-v3-turbo-F16.gguf` and native `timestamps="word"`), `caption_sync.py` (`silencedetect`, `caption_audio_score`), FFmpeg (`acrossfade`, `loudnorm`, `ass`/`subtitles`, `h264_nvenc` with `libx264` fallback), bundled Arabic fonts (`NotoNaskhArabic-Regular.ttf` / `Lalezar`), `pytest`. Zero new services, models, or purchases.

**Spec:** Coder Inbox message `ci_03e4ef52a7ef` (`data/coder_inbox.json`, `# Raw-takes auto-editor — internal MVP spec`, from `channel:unsealedtombs`, 2026-12-28). Supersedes the `/reels`-coupled single-take silence-cut draft in `docs/superpowers/plans/2026-12-25-montage-pipeline.md`.

## Decisions Answering the Spec's 3 Open Items

1. **Where analysis runs (agent vs server) — Hybrid split:**
   - **Server (zero token cost, RTX 3060):** `ffprobe` metadata, 16 kHz mono WAV extraction, `silencedetect` speech/dead-air intervals (`caption_sync.speech_segments`), local `whisper-large-v3-turbo` with `timestamps="word"` (preserving `res.words[]`, `res.tokens[]`, and `timestamp_kind` — previously discarded by `caption_asr.py:59-83`), and a lightweight analysis contact sheet / proxy.
   - **Agent (`muse` / `instinct` / `gemini` via `agent_tasks` kind `"montage"`):** reads `analysis.json` (never downloads multi-GB raw takes), drops false starts / dead air / repeated takes, verifies exact spoken Egyptian Arabic text (zero paraphrase), sets `in_sec`/`out_sec` and `9:16`/`16:9` crop centers, and writes `edl.json`.
   - **Fallback / draft seed:** server generates an initial deterministic draft `edl.json` from non-silent speech segments so the job is inspectable immediately; the agent refines it before proxy render.
2. **Storage layout — `/media/data/montage/<job_id>/`:**
   - Keeps large raw camera takes off `/media/data/homelab` (`24 GB` free) and onto `/media/data` (`148 GB` free), configurable via `MONTAGE_STORAGE_ROOT`.
   - Layout per job: `job.json`, `raw/<take_id>.<ext>` (immutable, SHA-256 checksummed), `analysis/<take_id>.wav`, `analysis/<take_id>_asr.json`, `analysis/analysis.json`, `edl/edl.json`, `edl/history/edl_vN.json`, `proxy/proxy_9x16.mp4`, `proxy/proxy_16x9.mp4`, `output/final_9x16.mp4`, `output/final_16x9.mp4`, `output/captions.srt`, `output/captions.vtt`, `output/captions.ass`, `output/metrics.json`, `output/review.json`.
3. **How Drive / hosting attaches later — `MontageStorage` adapter interface:**
   - `montage_store.py` defines a minimal `MontageStorage` protocol (`put_stream`, `get_local_path`, `get_stream_url`, `exists`, `list_files`, `delete_prefix`) with `LocalMontageStorage` as the sole v1 backend.
   - Every file reference in `job.json` stores `{rel_path, storage_ref, sha256, bytes}` (e.g. `local://<job_id>/raw/t1.mp4`). A future `GoogleDriveStorage` or `S3Storage` adapter implements the same protocol, writes `gdrive://<file_id>` / `s3://...`, and stages remote files locally only during active GPU/FFmpeg jobs while keeping `job.json`, `analysis.json`, and `edl.json` hot on disk.

## Global Constraints

- Internal-first only: no public launch, no new auth/quotas/payments layer (uses existing server auth middleware).
- No cost cap for now; zero new external services, paid APIs, or package purchases — reuse installed RTX 3060, `transcribe_cpp`, `ffmpeg`, `job_queue`, `agent_tasks`, and `templates/ui/shell.html`.
- Never touches `/reels`, `data/reels/`, `data/channels.json`, or `publish_all.py`; this pipeline **never publishes** (no publish endpoint, no `published` status).
- Input: one or more raw single-speaker talking-head takes (`mp4`/`mov`) per job.
- Output: editable `edl.json` + rendered `9:16` (`1080x1920`) and `16:9` (`1920x1080`) MP4s + burned-in captions + `SRT` and `VTT` sidecars.
- Egyptian Arabic caption text must match spoken words verbatim (no paraphrase); if `transcribe_cpp` returns segment-level instead of word-level timestamps, record `timestamp_kind` explicitly and warn (`ASR_TIMESTAMPS_NOT_WORD_LEVEL`) instead of claiming measured word onsets.
- Approval gate: final render (`POST /montage/api/jobs/{job_id}/render`) returns `409 PROXY_APPROVAL_REQUIRED` unless `approved_edl_revision == edl_revision` (any EDL edit bumps `edl_revision` and invalidates prior approval).
- Acceptance metric: caption timing must pass `caption_sync.caption_audio_score()` (`>= 0.90` on-speech ratio within `MAX_DRIFT_SEC = 0.20s`), and `metrics.json` records `render_sec_per_output_min` separately for proxy and final renders.
- English UI / Arabic content (`dir="auto"`, no inline event handlers in `templates/montage.html`, reuse `shell.html` + `app.css` + `app.js`).

## Review Focus

1. **VFR / phone rotation metadata (`rotate` / display matrix side data) on iPhone/Android `.mov`/`.mp4` takes:** cropping before normalizing rotation/fps produces sideways or desynced cuts — Task 3 normalizes via FFmpeg autorotate + constant `fps=30` during encode and tests a rotated input take.
2. **Stale approval after EDL edit:** approving proxy v1 then editing `edl.json` to v2 must block final render with `409 PROXY_APPROVAL_REQUIRED` until v2 proxy is re-approved — pinned by test in Task 5.
3. **Word-level timestamp loss on Egyptian Arabic Whisper runs:** `caption_asr.py` currently discards `res.words`; if `transcribe_cpp` falls back to segment-level for a clip, silent linear splitting would fake sync precision — Task 2 captures `res.words` + `res.tokens` + `timestamp_kind` and emits `ASR_TIMESTAMPS_NOT_WORD_LEVEL` when not `"word"`/`"token"`.
4. **Audio clicks or cumulative A/V drift across 10+ jump cuts:** concatenating raw MP4 slices with stream copy drops keyframes and clicks on zero-crossings — Task 4 re-encodes frame-accurately with `atrim`/`trim` + `acrossfade` (`25 ms`) and asserts output duration matches sum of kept clips minus crossfades (`±0.08 s`).
5. **Caption drift after dropping an earlier take or changing `in_sec`:** captions stored in output-timeline seconds silently drift after edits — Task 3 anchors words to `(take_id, src_start, src_end)` and deterministically projects them through kept `clips[]` onto `timeline_start`/`timeline_end` every time SRT/VTT/ASS are generated.

## File Structure

- Create: `montage_store.py` — `MontageStorage` protocol, `LocalMontageStorage` implementation, job/take metadata persistence under `MONTAGE_STORAGE_ROOT` (default `/media/data/montage`), SHA-256 checksums, EDL revision archiving.
- Modify: `caption_asr.py` — preserve `res.words`, `res.tokens`, and `res.timestamp_kind` from `transcribe_cpp` when `timestamps="word"` is passed (additive default keeps existing callers unchanged).
- Create: `montage_analysis.py` — `ffprobe` metadata probe (including rotation), 16 kHz mono WAV extraction, `caption_sync.speech_segments` dead-air detection, local Whisper word-level ASR, merged `analysis.json`, initial deterministic draft EDL builder.
- Create: `montage_edl.py` — EDL schema validation, source-to-timeline word projection, verbatim text/word sync check via `caption_sync.caption_audio_score`, `SRT` / `VTT` / RTL-safe `ASS` caption generators.
- Create: `montage_render.py` — FFmpeg filtergraph builder for multi-take frame-accurate concat, `25 ms` audio crossfades, `loudnorm=I=-14:TP=-1.5:LRA=11`, per-aspect (`9:16` / `16:9`) scale/crop, `ass` burn-in, `h264_nvenc` / `libx264` fallback, low-res proxy & final renders, `metrics.json` timing recorder.
- Modify: `agent_tasks.py` — add `"montage"` to `VALID_KINDS`.
- Create: `montage_routes.py` — `/montage` HTML route and `/montage/api/...` REST endpoints (create job, upload takes, trigger analysis, get analysis, get/put EDL, create agent montage task, render proxy, approve proxy, render final, record human review, stream outputs/sidecars, delete job). No publish route.
- Modify: `server.py` — mount `montage_routes.router` (keeping `/montage` behind existing auth middleware).
- Create: `templates/montage.html` — minimal internal UI (upload multiple takes, inspect status/analysis, edit/approve proxy, view `9:16` & `16:9` finals + SRT/VTT downloads, human pass/fail review).
- Modify: `templates/ui/shell.html` — add one `Montage` rail link (`href="/montage"`).
- Test: `tests/test_montage_store.py`, `tests/test_montage_analysis.py`, `tests/test_montage_edl.py`, `tests/test_montage_render.py`, `tests/test_montage_routes.py`.

---

### Task 1: Pluggable Storage & Job State (`montage_store.py`)

**Files:**
- Create: `montage_store.py`
- Test: `tests/test_montage_store.py`

**Interfaces:**
- Produces:
  - `MontageStorage` (`Protocol`: `put_bytes`, `put_file`, `get_local_path`, `get_stream_url`, `exists`, `list_files`, `delete_prefix`)
  - `LocalMontageStorage(root_dir: str)`
  - `DEFAULT_MONTAGE_ROOT = os.environ.get("MONTAGE_STORAGE_ROOT", "/media/data/montage")`
  - `ALLOWED_RAW_EXTS = (".mp4", ".mov")`
  - `create_job(title: str, *, channel_id: str | None = None, storage: MontageStorage | None = None) -> dict`
  - `load_job(job_id: str, *, storage: MontageStorage | None = None) -> dict`
  - `save_job(job_id: str, doc: dict, *, storage: MontageStorage | None = None) -> dict`
  - `add_take(job_id: str, filename: str, src_path_or_bytes: str | bytes, *, storage: MontageStorage | None = None) -> dict`
  - `save_edl_version(job_id: str, edl: dict, *, storage: MontageStorage | None = None) -> dict` (writes `edl/edl.json`, archives prior to `edl/history/edl_vN.json`, bumps `edl_revision`, clears `approved_edl_revision` whenever content changes)
  - `approve_proxy(job_id: str, *, reviewer: str, notes: str = "", storage: MontageStorage | None = None) -> dict` (requires `proxy_edl_revision == edl_revision` and existing proxy files)
  - `record_human_review(job_id: str, *, publish_ready: bool, reviewer: str, notes: str = "", storage: MontageStorage | None = None) -> dict`

- [ ] **Step 1: Write failing tests in `tests/test_montage_store.py`**
  - `test_create_job_and_add_multiple_takes_checksummed`: creates job in `tmp_path`, adds `take1.mp4` and `take2.mov`, asserts `storage_ref` starts with `local://`, SHA-256 matches, non-`mp4`/`mov` extension raises `ValueError("UNSUPPORTED_RAW_FORMAT")`.
  - `test_edl_revision_bumps_and_invalidates_approval`: saves EDL v1, records proxy at rev 1, approves rev 1, saves EDL v2, asserts `edl_revision == 2`, `approved_edl_revision is None`, and `edl/history/edl_v1.json` exists verbatim.
  - `test_path_traversal_rejected`: passing `../evil.mp4` or invalid `job_id` raises `ValueError`.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_montage_store.py -v`**
  - Expected: FAIL (`ModuleNotFoundError: No module named 'montage_store'`).
- [ ] **Step 3: Implement `montage_store.py`**
  - Use atomic `tmp` + `os.replace` writes, `0600` JSON permissions, thread lock per process, `job_id` matching `mt_<12 hex>`. Reject any `storage_ref`/filename escaping `root_dir` via `os.path.realpath`.
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_montage_store.py -v`**
  - Expected: PASS (3/3).
- [ ] **Step 5: Commit**
  - `git add montage_store.py tests/test_montage_store.py && git commit -m "feat(montage): add pluggable MontageStorage and job/EDL state store"`

---

### Task 2: Word-Level `transcribe_cpp` Capture (`caption_asr.py`) + Take Analysis (`montage_analysis.py`)

**Files:**
- Modify: `caption_asr.py:34-85,111-215`
- Create: `montage_analysis.py`
- Test: `tests/test_montage_analysis.py`

**Interfaces:**
- Consumes: `montage_store.load_job`, `montage_store.save_job`, `caption_sync.speech_segments`, `caption_asr.transcribe_local_whisper`
- Produces:
  - `caption_asr.transcribe_local_whisper(..., timestamps: str = "auto") -> dict` — now includes `timestamp_kind`, native `words[]` (`text`, `start`, `end`, `seg_index`, `confidence` averaged from member `tokens[]` probabilities), and `tokens[]` whenever `transcribe_cpp` populates them.
  - `montage_analysis.probe_take(video_path: str) -> dict` (duration, width, height, rotation_deg, fps, has_audio, sample_rate, codec)
  - `montage_analysis.extract_analysis_wav(video_path: str, out_wav: str) -> str` (16 kHz mono PCM)
  - `montage_analysis.analyze_job(job_id: str, *, language: str = "ar", storage=None, job_id_queue: str | None = None, asr_fn=None) -> dict` — writes `analysis/<take_id>_asr.json` + merged `analysis/analysis.json`, emits `ASR_TIMESTAMPS_NOT_WORD_LEVEL` in `warnings[]` if `timestamp_kind not in ("word", "token")`, creates an initial draft `edl.json` from non-silent speech intervals only if no EDL exists yet.

- [ ] **Step 1: Write failing tests in `tests/test_montage_analysis.py`**
  - `test_transcribe_snippet_forwards_timestamps_and_extracts_native_words`: asserts `caption_asr._TRANSCRIBE_SNIPPET` passes `timestamps` and extracts `res.words` + `res.timestamp_kind`.
  - `test_analyze_job_merges_takes_silences_and_warns_non_word_timestamps`: generates two synthetic `lavfi` MP4 clips (tone + 1.0s silence + tone) with a stub `asr_fn` returning `timestamp_kind="segment"`, asserts `analysis.json` contains both takes, silence windows match `>= 0.8s`, `warnings[]` includes `ASR_TIMESTAMPS_NOT_WORD_LEVEL`, and initial draft `edl.json` skips dead-air gaps.
  - `test_probe_take_reads_rotation_metadata`: writes a synthetic MP4 with `-display_rotation 90` (or `rotate=90` side data/tag) and asserts `probe_take` reports non-zero rotation.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_montage_analysis.py -v`**
  - Expected: FAIL.
- [ ] **Step 3: Patch `caption_asr.py` (additive `timestamps="auto"` param + keep `res.words`, `res.tokens`, `res.timestamp_kind`) and implement `montage_analysis.py`**
  - Verify `transcribe_cpp` runs cleanly with `timestamps="word"` on a short Egyptian Arabic WAV sample using `.venv-gpu/bin/python` (do not swallow backend failures).
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_montage_analysis.py tests/test_caption_sync.py tests/test_caption_vo.py -v`**
  - Expected: PASS (existing caption tests unchanged).
- [ ] **Step 5: Commit**
  - `git add caption_asr.py montage_analysis.py tests/test_montage_analysis.py && git commit -m "feat(montage): preserve native word timestamps and add multi-take analysis pipeline"`

---

### Task 3: Editable EDL Schema, Source-to-Timeline Projection, SRT/VTT/ASS & Sync Gate (`montage_edl.py`)

**Files:**
- Create: `montage_edl.py`
- Test: `tests/test_montage_edl.py`

**Interfaces:**
- Consumes: `caption_sync.caption_audio_score`, `caption_sync.MAX_DRIFT_SEC`, `caption_sync.MIN_ON_SPEECH_RATIO`
- Produces:
  - `validate_edl(edl: dict, takes_by_id: dict[str, dict]) -> dict` — validates `edl_version == 1`, `clips[]` (`clip_id`, `take_id` exists, `0 <= in_sec < out_sec <= take.duration_sec`, optional `crop_9_16` / `crop_16_9` normalized `[0..1]`), `dropped[]` (`reason` in `false_start|dead_air|repeated_take|manual`), `aspect_outputs` subset of `("9:16", "16:9")`, `audio` (`normalize_lufs`, `true_peak_db`, `crossfade_ms` in `0..100`), `captions[]` source-anchored `{word, take_id, src_start, src_end, verified_text?, confidence}`. Raises `EdlValidationError(field, message)`.
  - `project_captions(edl: dict) -> list[dict]` — deterministically maps each word anchored inside a kept clip onto output timeline seconds (`timeline_start`, `timeline_end`), accounting for cumulative `crossfade_ms` overlap! Words in dropped ranges are excluded automatically. Never modifies `verified_text` or paraphrases.
  - `group_caption_lines(projected_words: list[dict], *, max_chars: int = 38) -> list[dict]`
  - `export_srt(lines: list[dict]) -> str` / `export_vtt(lines: list[dict]) -> str` / `export_ass(lines: list[dict], *, width: int, height: int, font_family: str = "Noto Naskh Arabic", font_size: int | None = None, highlight_hex: str = "#FACC15") -> str` (with RTL bidi markers & ASS `&HBBGGRR&` color conversion + word-highlight `\k`/`\c` tags).
  - `evaluate_caption_sync(projected_words: list[dict], rendered_audio_path: str) -> dict` — wraps `caption_sync.caption_audio_score` and returns `on_speech_ratio`, `max_drift_sec`, `passed` (`on_speech_ratio >= 0.90` within `0.20s` tolerance).

- [ ] **Step 1: Write failing tests in `tests/test_montage_edl.py`**
  - `test_validate_edl_rejects_out_of_bounds_and_unknown_take`: asserts `EdlValidationError` names `clips[0].out_sec` / `clips[0].take_id`.
  - `test_project_captions_remaps_across_dropped_take_and_crossfade`: two clips with a dropped middle gap and `25 ms` crossfade; asserts words in dropped range vanish and clip-2 word starts shift cleanly by exact `clip1_dur - 0.025`.
  - `test_verbatim_arabic_text_and_srt_vtt_ass_export`: verifies Egyptian Arabic string (`"ازيكم عاملين ايه النهاردة"`) stays byte-identical (no paraphrase), `SRT` uses `,` ms separator, `VTT` starts with `WEBVTT` and uses `.` ms separator, `ASS` contains `PlayResX`/`PlayResY` and valid BGR highlight color.
  - `test_evaluate_caption_sync_passes_aligned_and_fails_shifted`: synthetic WAV with speech bursts; aligned words pass (`>= 0.90`), words shifted `+0.80s` into silence fail (`passed is False`).
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_montage_edl.py -v`**
  - Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `montage_edl.py`**
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_montage_edl.py -v`**
  - Expected: PASS (4/4).
- [ ] **Step 5: Commit**
  - `git add montage_edl.py tests/test_montage_edl.py && git commit -m "feat(montage): add editable EDL validation, timeline word projection, and SRT/VTT/ASS export"`

---

### Task 4: Proxy & Dual-Aspect Final Renderer + Metrics (`montage_render.py`)

**Files:**
- Create: `montage_render.py`
- Test: `tests/test_montage_render.py`

**Interfaces:**
- Consumes: `montage_store`, `montage_edl`, `montage_analysis.probe_take`
- Produces:
  - `render_montage(job_id: str, *, mode: Literal["proxy", "final"], storage=None, on_progress=None) -> dict`
    - `mode="proxy"`: renders `proxy/proxy_9x16.mp4` (`540x960`) and/or `proxy/proxy_16x9.mp4` (`960x540`) matching `edl["aspect_outputs"]`, burned-in captions + subtle corner `PROXY rev N` label, sets `proxy_edl_revision = edl_revision`.
    - `mode="final"`: renders `output/final_9x16.mp4` (`1080x1920`) and/or `output/final_16x9.mp4` (`1920x1080`), writes `output/captions.srt`, `output/captions.vtt`, `output/captions.ass`, runs `evaluate_caption_sync` against the rendered mixed audio, writes `output/metrics.json` with `render_sec_per_output_min`, `encode_sec`, `output_duration_sec`, `input_duration_sec`, `dead_air_removed_sec`, `caption_sync`, `timestamp_kind`, `encoder` (`h264_nvenc` or `libx264`).
    - FFmpeg graph normalizes autorotate + `fps=30` + `setsar=1`, applies per-clip `crop_9_16` / `crop_16_9` cover-crop, chains `acrossfade` (`crossfade_ms / 1000.0`, minimum `0.005`), and finishes with `loudnorm=I=-14:TP=-1.5:LRA=11`.
    - **Uses `subprocess.run` with list args (no shell interpolation)** and escapes ASS path for FFmpeg filter syntax.

- [ ] **Step 1: Write failing tests in `tests/test_montage_render.py`**
  - `test_render_proxy_and_final_dual_aspect_with_metrics_and_sidecars`: synthesizes 2 multi-tone MP4 takes (one rotated `90°`, one `1280x720`), creates valid EDL with 3 kept clips + 1 dropped false start + Egyptian Arabic words, runs `mode="proxy"` then `mode="final"`; asserts via `ffprobe`:
    - `proxy_9x16.mp4` is `540x960`, `final_9x16.mp4` is `1080x1920`, `final_16x9.mp4` is `1920x1080`, all `30 fps`, `yuv420p`, with audio stream.
    - Output duration matches `sum(clip_dur) - crossfade*(n-1)` within `±0.08 s`.
    - `captions.srt` and `captions.vtt` exist and preserve verbatim Arabic text.
    - `metrics.json` includes positive `render_sec_per_output_min` and `caption_sync.passed` is checked.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_montage_render.py -v`**
  - Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `montage_render.py`**
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_montage_render.py -v`**
  - Expected: PASS.
- [ ] **Step 5: Commit**
  - `git add montage_render.py tests/test_montage_render.py && git commit -m "feat(montage): add FFmpeg proxy and dual-aspect 9:16/16:9 final renderer with metrics"`

---

### Task 5: Agent Task Kind (`"montage"`), Separate REST API (`montage_routes.py`), Approval Gate & Server Mount

**Files:**
- Modify: `agent_tasks.py:33`
- Create: `montage_routes.py`
- Modify: `server.py` (include `montage_routes.router`)
- Test: `tests/test_montage_routes.py`

**Interfaces:**
- Consumes: `montage_store`, `montage_analysis`, `montage_edl`, `montage_render`, `job_queue.queue`, `agent_tasks.create_task`
- Produces REST endpoints (all strictly under `/montage` — **no publish route**):
  - `GET /montage` — HTML page (`templates/montage.html`)
  - `GET /montage/api/jobs` — list jobs
  - `POST /montage/api/jobs` — create job (`title`, optional `channel_id`, optional `language`)
  - `GET /montage/api/jobs/{job_id}` — job state + takes + metrics + review + file URLs
  - `POST /montage/api/jobs/{job_id}/takes` — multipart upload (one or more `.mp4`/`.mov` files, streamed in chunks)
  - `POST /montage/api/jobs/{job_id}/analyze` — enqueue `montage_analyze` on `gpu` lane
  - `GET /montage/api/jobs/{job_id}/analysis` — return `analysis.json`
  - `POST /montage/api/jobs/{job_id}/request-agent-specs` — create `agent_tasks` entry with `kind="montage"` pointing the assignee (`muse` | `instinct` | `gemini`) to `GET /montage/api/jobs/{job_id}/analysis` and `PUT /montage/api/jobs/{job_id}/edl`
  - `GET /montage/api/jobs/{job_id}/edl` / `PUT /montage/api/jobs/{job_id}/edl` — read/update EDL (validates strictly, bumps `edl_revision`, clears approval; `422` names offending field)
  - `POST /montage/api/jobs/{job_id}/proxy` — enqueue low-res proxy render on `render` lane
  - `POST /montage/api/jobs/{job_id}/approve` — approve current `edl_revision` (requires `proxy_edl_revision == edl_revision`, else `409 PROXY_STALE_OR_MISSING`)
  - `POST /montage/api/jobs/{job_id}/render` — enqueue final `9:16` + `16:9` render on `render` lane (**`409 PROXY_APPROVAL_REQUIRED`** if `approved_edl_revision != edl_revision`)
  - `POST /montage/api/jobs/{job_id}/review` — human pass/fail (`publish_ready`, `notes`)
  - `GET /montage/api/jobs/{job_id}/files/{rel_path:path}` — serve proxies/finals/sidecars/raw safely (no path traversal)
  - `DELETE /montage/api/jobs/{job_id}` — remove job folder

- [ ] **Step 1: Write failing tests in `tests/test_montage_routes.py`**
  - `test_final_render_blocked_without_proxy_approval_and_after_edl_edit`: upload synthetic take → PUT EDL v1 → `POST /render` returns `409 PROXY_APPROVAL_REQUIRED` → render proxy v1 → `POST /approve` succeeds → edit EDL to v2 → `POST /render` returns `409 PROXY_APPROVAL_REQUIRED` again!
  - `test_request_agent_specs_creates_montage_task`: asserts `agent_tasks` accepts `kind="montage"` and returns the task ID.
  - `test_no_publish_endpoint_exists`: `POST /montage/api/jobs/{id}/publish` returns `404`/`405`.
  - `test_files_route_blocks_traversal`: `GET /montage/api/jobs/{id}/files/../../etc/passwd` returns `400`/`403`/`404`.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_montage_routes.py -v`**
  - Expected: FAIL.
- [ ] **Step 3: Add `"montage"` to `agent_tasks.VALID_KINDS`, implement `montage_routes.py`, mount in `server.py`**
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_montage_routes.py tests/test_agent_tasks.py -v`**
  - Expected: PASS.
- [ ] **Step 5: Commit**
  - `git add agent_tasks.py montage_routes.py server.py tests/test_montage_routes.py && git commit -m "feat(montage): add separate /montage REST API, agent task kind, and proxy approval gate"`

---

### Task 6: Minimal Internal UI (`templates/montage.html` + Shell Link)

**Files:**
- Create: `templates/montage.html`
- Modify: `templates/ui/shell.html` (one `Montage` rail link)
- Test: `tests/test_montage_routes.py` (add `GET /montage` HTML smoke check confirming `@shell` injected and `class="shell"` present)

- [ ] **Step 1: Add smoke test asserting `GET /montage` returns `200`, contains `class="shell"`, has no inline `onclick=`/`onchange=`, and links `/montage/api/jobs`**
- [ ] **Step 2: Run test to verify RED**
- [ ] **Step 3: Build `templates/montage.html`** reusing `app.css`/`app.js`/`shell.html` (English UI chrome, `dir="auto"` on Arabic titles/transcripts/captions): job creator + multi-take dropzone, Analyze button, Request Agent Specs button, EDL JSON viewer/editor (with save & revision badge), Proxy preview player + Approve button, Final `9:16` / `16:9` players + `SRT`/`VTT`/`metrics.json` download links, Human pass/fail review form. No publish button. Add `Montage` nav link in `templates/ui/shell.html`.
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_montage_routes.py tests/test_studio_ui_redesign.py -v`**
  - Expected: PASS.
- [ ] **Step 5: Commit**
  - `git add templates/montage.html templates/ui/shell.html tests/test_montage_routes.py && git commit -m "feat(montage): add internal /montage Studio UI page"`

---

### Task 7: Real 3-Recording Acceptance Run & Routine Deploy

**Files:**
- Verification only (no production code unless a defect surfaces during the 3 real takes)

- [ ] **Step 1: Run full routine** — Test (`.venv/bin/pytest`), Restart (`systemctl --user restart reels-studio.service && curl -s http://127.0.0.1:8000/health`), Push (`git push origin main`).
- [ ] **Step 2: Execute acceptance test on 3 of Mohamed's own raw recordings:**
  - Verify `timestamp_kind` from live `transcribe_cpp` (`whisper-large-v3-turbo-F16.gguf`) on Egyptian Arabic speech.
  - Have the agent (`muse`/`instinct`) produce/refine `edl.json` from `analysis.json` (drop false starts, dead air, repeated takes; verify verbatim Egyptian Arabic text).
  - Render proxy → Mohamed reviews & approves → render final `9:16` + `16:9` + `SRT`/`VTT`.
  - Confirm for each of the 3 recordings:
    - All usable takes kept and dead air removed.
    - `caption_sync.caption_audio_score()` `>= 0.90` within `0.20s` drift.
    - `render_sec_per_output_min` recorded in `metrics.json`.
    - Human pass/fail recorded via `POST /montage/api/jobs/{job_id}/review`.
- [ ] **Step 3: Reply to `ci_03e4ef52a7ef` with commit SHA, live measurements across the 3 recordings, and any follow-ups.**
