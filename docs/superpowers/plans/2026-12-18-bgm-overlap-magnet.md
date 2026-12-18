# BGM Overlap, Auto-Sense/Auto-Fix, Context Menus & Magnet Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable same-kind overlapping `bgm_segments` in both backend validation and the Audio Studio DAW UI, with sub-row stacking, Auto-Sense & Auto-Fix (Crossfade / Trim / Push), right-click context menus, and a Magnet sticky-snap toggle.

**Architecture:** FFmpeg in `reels_routes.py` (`_sync_vo_to_viedit`) already mixes overlapping `bgm_segments` via `amix`. We lift the hard same-kind overlap rejection in `bgm_catalog.py` and `control-room.js`, pack overlapping clips into stacked sub-rows per lane, render overlap bands + Auto-Fix controls, add a floating singleton context menu, and wire `ui.magnet` into `snapTime()` with a visual snap guide line and ripple close-gap action.

**Tech Stack:** Python 3 / pytest (`bgm_catalog.py`, `tests/`), vanilla JS (`templates/ui/control-room.js`), CSS (`templates/ui/studio.css`), systemd (`reels-studio.service`).

**Spec:** `docs/superpowers/specs/2026-12-18-bgm-overlap-magnet-design.md`

## Global Constraints
- Keep `fade_in_sec + fade_out_sec <= segment duration` invariant enforced on both backend and UI.
- Preserve existing `undo/redo` stack (`pushAudioUndo()`) for all new mutating UI actions.
- Keep existing `Snap` dropdown modes (`smart`, `0.1`, `0.25`, `off`) working.
- Do not change FFmpeg mixing logic in `reels_routes.py`.

## Review Focus
- Crossfade auto-fix when overlap exceeds a clip's remaining duration: clamp `fade_in_sec` / `fade_out_sec` cleanly so `fade_in_sec + fade_out_sec <= segDur`.
- Stacked lane heights: update both the track header lane height AND the canvas lane height so VO/Beds/Stings/SFX/Captions headers stay aligned.
- Context menu clipping near right/bottom viewport edge: clamp `left`/`top` inside `window.innerWidth` / `window.innerHeight`.
- Magnet mode off vs on: when `ui.magnet` is `false`, dragging ignores neighboring clip edges (uses only explicit grid mode or free if `snap === "off"`).
- Locked reel state: context menu mutating actions are disabled/hidden when `locked()` is `true`.

---

### Task 1: Allow same-kind overlapping `bgm_segments` in backend validation & tests

**Files:**
- Modify: `bgm_catalog.py:55-62`, `bgm_catalog.py:560-576`
- Modify: `tests/test_report_fixes_2026_12_16.py:50-78`
- Modify: `tests/test_bgm_catalog.py` (add overlapping-beds test)

**Interfaces:**
- Produces: `bgm_catalog.validate_bgm_segments(value: Any) -> List[Dict[str, Any]]` accepting overlapping same-kind segments (still rejecting invalid tracks, negative/inverted windows, duration overflows, and fades exceeding segment duration).

- [ ] **Step 1: Update `tests/test_report_fixes_2026_12_16.py` and add overlap test in `tests/test_bgm_catalog.py`**
  - Verify overlapping beds (e.g., `0..5s` and `4..8s`) are accepted and normalized cleanly.
  - Verify fade longer than segment is still rejected.
- [ ] **Step 2: Run pytest on both files to verify failure before changing `bgm_catalog.py`**
  - Run: `.venv/bin/pytest tests/test_report_fixes_2026_12_16.py::TestReportFixes::test_f04_bgm_segments_reject_same_kind_overlap_and_fade_exceeding_segment tests/test_bgm_catalog.py -v`
- [ ] **Step 3: Remove the same-kind overlap rejection loop in `bgm_catalog.py` and update the doc note at line 59**
- [ ] **Step 4: Re-run pytest to verify all BGM catalog and report fix tests pass**

---

### Task 2: UI overlap sensing, sub-row stacking, and Auto-Fix (Crossfade / Trim / Push)

**Files:**
- Modify: `templates/ui/control-room.js`
- Modify: `templates/ui/studio.css`

**Interfaces:**
- Produces:
  - `detectOverlaps(segments) -> Array<{kind, prevIdx, curIdx, start_sec, end_sec, overlap_sec}>`
  - `packLaneRows(items) -> {rows: Map<segIdx, number>, rowCount: number}`
  - `autoFixOverlap(pair, mode)` (`"crossfade" | "trim" | "push"`)
  - `autoFixAllOverlaps(mode)`
- Consumes: `normSegments`, `trackByName`, `pushAudioUndo`, `renderAll`, `toast`.

- [ ] **Step 1: Update `validateSegments()` to record same-kind overlaps in `warnings` (instead of `errors`) and return `overlaps` array from `detectOverlaps()`**
- [ ] **Step 2: Implement `packLaneRows()`, `autoFixOverlap()`, and `autoFixAllOverlaps()` with fade-clamping**
- [ ] **Step 3: Update `buildAudioStudio()` lane rendering to:**
  - Compute `bedPack` and `stingPack`, dynamically sizing both header height and lane height (`Math.max(1, rowCount) * rowHeight`).
  - Position each clip with `top` and `height` inside its assigned sub-row.
  - Render subtle overlap highlight bands on the lane and an overlap toolbar button (`Auto-Fix Overlaps (N)`) when `v.overlaps.length > 0`.
- [ ] **Step 4: Add CSS styles for `.cr-clip-overlap-band`, `.cr-daw-snap-guide`, `.cr-daw-magnet`, and `.cr-ctx-menu` in `studio.css`**

---

### Task 3: Right-click context menus & Magnet toggle (with snap guide & ripple close-gap)

**Files:**
- Modify: `templates/ui/control-room.js`

**Interfaces:**
- Consumes: `addNewSegmentAt(kind, startSec)`, `splitSegmentAtPlayhead(idx)`, `duplicateSegment(idx)`, `deleteSegment(idx, rippleCloseGap)`, `snapSegmentToPrev(idx)`, `autoFixOverlap`, `autoFixAllOverlaps`.
- Produces: `showContextMenu(clientX, clientY, items)`, `hideContextMenu()`, `ui.magnet` (default `true`, persisted in `localStorage` under `cr_daw_magnet`), visual snap guide line during drag.

- [ ] **Step 1: Add `magnet: true` (loaded from `localStorage`) to `S.audioUI` and add Magnet toggle button in DAW toolbar**
- [ ] **Step 2: Enhance `snapTime(sec, ignoreSegIdx)` to return snapped time and optional snap target metadata (`lastSnapTarget`), and draw a vertical `.cr-daw-snap-guide` line on the canvas while dragging when snapped**
- [ ] **Step 3: Implement singleton `showContextMenu` / `hideContextMenu` (dismiss on click outside, Escape, scroll, resize; viewport-clamped)**
- [ ] **Step 4: Wire `contextmenu` handlers on `bedLane`, `stingLane` (empty area), and each `.cr-clip` element**
- [ ] **Step 5: Verify JS syntax with `node --check templates/ui/control-room.js`**

---

### Task 4: Test, restart `reels-studio.service`, and push

- [ ] **Step 1: Run `pytest` for BGM/report tests and `node --check templates/ui/control-room.js`**
- [ ] **Step 2: Restart `reels-studio.service` (`systemctl --user restart reels-studio.service`) and check `/health` & service status**
- [ ] **Step 3: Commit all changes cleanly and `git push` to origin**
