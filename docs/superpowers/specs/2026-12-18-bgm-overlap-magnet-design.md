# BGM Overlap, Auto-Sense/Auto-Fix, Context Menus & Magnet Mode

**Date:** 2026-12-18  
**Repo:** `/home/mohamed/reels-studio-kit`  
**Status:** Draft (awaiting approval)

## Intent & Why
When overlapping two BGM beds (e.g., `Heartbeat-Pulse-.mp3` `0.00..30.00s` and `Great-Pyramid-Mystery-.mp3` `26.90..55.38s`), validation blocks saving with an `Overlapping bed bgm_segments` error even though FFmpeg's mixer in `reels_routes.py` (`_sync_vo_to_viedit`) already mixes overlapping tracks cleanly with `amix`. Users need effortless overlapping/crossfading, right-click track actions, and sticky Magnet editing in the Audio DAW timeline.

## Goals
1. **Allow same-kind audio overlaps** (bed-over-bed and sting-over-sting) in both backend validation (`bgm_catalog.py`) and UI validation (`control-room.js`).
2. **Visual sub-row stacking** in the `bed` and `sting` lanes so overlapping clips never hide behind each other and remain individually draggable/trimmable.
3. **Auto-Sense & Auto-Fix overlaps:**
   - Detect same-kind overlaps in real time and show an info/warning badge with the exact overlap window (e.g., `3.1s`).
   - Offer one-click **Auto-Fix** actions:
     - **Crossfade (default):** set `prev.fade_out_sec` and `cur.fade_in_sec` to the overlap duration (clamped to valid segment duration bounds).
     - **Trim to Meet:** set `prev.end_sec = cur.start_sec` (butt-join, zero overlap).
     - **Push After:** shift `cur.start_sec` to `prev.end_sec`, preserving duration.
   - Include a toolbar **Auto-Fix Overlaps** button when any overlap is detected.
4. **Right-click context menus** (`contextmenu`) on:
   - **Empty lane area** (`bed` / `sting`): *Add Bed Here*, *Add Sting Here* (at right-clicked timestamp), *Auto-Fix Overlaps*.
   - **Clip** (`bed` / `sting`): *Add Track After*, *Split at Playhead*, *Duplicate*, *Crossfade Overlap* / *Trim Overlap* (when overlapping), *Snap to Previous*, *Remove* (plus *Remove & Close Gap* when Magnet is on).
5. **Magnet toggle** in the DAW toolbar:
   - Turns magnetic edge snapping ON/OFF (`ui.magnet`, default `true`), snapping dragged/trimmed clips to neighboring clip edges, playhead, speech phrase boundaries, caption cues, and `0s`.
   - When dragging a clip edge close to another clip edge, visually highlight the snapped boundary line.
   - Right-click *Remove & Close Gap* / optional ripple behavior pulls following clips left to keep tracks sticky.

## Non-Goals
- Changing FFmpeg mixing logic in `reels_routes.py` (`_sync_vo_to_viedit` already uses `amix=inputs=1+valid_count:duration=first:dropout_transition=0:normalize=0`).
- Redesigning the visual/video B-roll timeline or adding multi-track audio buses beyond `bed` / `sting` sub-rows.

## Constraints
- Existing tests explicitly asserting overlap rejection must be updated to reflect the new contract:
  - `tests/test_bgm_catalog.py` (line ~77)
  - `tests/test_report_fixes_2026_12_16.py` (line ~51)
- Keep client-side fade-in/out invariants intact (`fade_in_sec + fade_out_sec <= segment duration`).
- Keep `control-room.js` undo/redo working for all new actions (Auto-Fix, Split, Duplicate, Remove, Add).
- Do not break existing `Snap` dropdown modes (`off`, `0.1`, `smart`, etc.).

## Approaches Considered
1. **Allow real overlaps + Auto-Sense & Auto-Crossfade (Picked)**
   - Lift hard overlap rejection in `bgm_catalog.py` and `control-room.js`, stack overlapping clips in sub-rows, auto-sense overlap windows, and provide Auto-Fix (Crossfade / Trim / Push) + context menus + Magnet toggle.
   - *Trade-off:* True crossfades/layering work end-to-end; updates existing strict overlap-rejection tests.
2. **Keep backend strict, UI auto-trims/pushes clips apart**
   - Leave `bgm_catalog.py` and tests untouched; UI prevents saving overlaps by auto-trimming or pushing clips.
   - *Trade-off:* Zero backend/test breakage, but impossible to layer or crossfade two beds at once.

## Key Implementation Details (Left to Builder)
- **Overlap packing:** Greedy interval coloring per lane (`bed` / `sting`) assigning each clip a `rowIndex` and total `rowCount`, dynamically adjusting lane height (`minHeight` stays current height when `rowCount === 1`).
- **Auto-Crossfade clamping:** If overlap `ov = prev.end_sec - cur.start_sec` exceeds half a clip's length or `fade_in + fade_out > seg_dur`, clamp gracefully so the segment remains valid.
- **Context menu:** Single floating DOM menu appended to `document.body`, dismissed on click outside, `Escape`, scroll, or resize; viewport-clamped so it never clips off-screen.
- **Persistence:** `ui.magnet` stored in `S.audioUI` (and optionally `localStorage`).
