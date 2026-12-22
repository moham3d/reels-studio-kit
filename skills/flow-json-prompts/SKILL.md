# Flow JSON prompts

Use JSON instead of prose when a plate needs **baked Arabic typography** or
**precise placement of components**. Prose is still fine for a single centred
subject with no text.

**This file is a pointer, not the source.** The canonical text is
`flow_json_prompt.py::GUIDE`, served verbatim by:

- MCP tool `get_flow_json_prompt_guide`
- `GET /reels/api/flow-json/guide`
- `GET /reels/api/capabilities` → `flow_json_prompts`

Read it from those, or `import flow_json_prompt; print(flow_json_prompt.GUIDE)`.
Never copy the guide into another file — that is how it rots into four
divergent versions.

## Why JSON beats prose here

A prose brief containing *"no text, no letters, no words anywhere"* **overrides**
a later request for Arabic inside the same prompt. The model obeys the
prohibition and silently drops the typography. Observed twice on the same brief
before it was diagnosed: the prose plate measured *fewer* ink edges in the
headline zone than a plate with no text requested at all.

In JSON, typography is its own declared field carrying the exact string, and
`negative_prompt` bans specific defects instead of banning lettering outright.
Measured result: 2.1× the edge energy in the headline zone versus the clean
plate — i.e. glyphs actually rendered.

## The two schemas

- **A — sectioned**: `task, aspect_ratio, style, framing_and_border,
  scene_and_subjects, typography_and_layout, negative_prompt`
- **B — coordinates**: `task, aspect_ratio, coordinate_system, elements[],
  negative_prompt`

Schema B is the one to reach for when placement matters.

## The single easiest mistake

`box` is **centre + size**, not top-left + size:

```json
{"x": 0.5, "y": 0.5, "width": 0.96, "height": 0.98}
```

is a frame *centred* on the canvas covering 96% × 98%. From a pixel rect
`(x0,y0,x1,y1)` on 1080×1920:

```
cx = (x0+x1)/2/1080    cy = (y0+y1)/2/1920
w  = (x1-x0)/1080      h  = (y1-y0)/1920
```

## Bands (fractions of height, 9:16)

| zone           | pixels    | fraction      | text allowed |
|----------------|-----------|---------------|--------------|
| title          | 0–260     | 0.000–0.135   | yes          |
| art            | 260–1450  | 0.135–0.755   | no           |
| caption        | 1450–1800 | 0.755–0.938   | yes          |
| bottom margin  | 1800–1920 | 0.938–1.000   | no (frame)   |

A baked text box must lie **entirely** inside `title` or `caption`.

## Rules

1. One element, one job. Never describe the same subject in two elements.
2. A text element must carry real `text`. Empty text plus ornamental styling is
   exactly how a blank scroll banner is produced.
3. If you want typography, do **not** add a blanket "no text" instruction. Ban
   specific defects in `negative_prompt` ("empty scroll banner",
   "text overlapping border", "misplaced text").
4. Bake only **static** text: the reel headline (title band) and the closing CTA
   (caption band on a shot with no VO caption, or the bottom margin). Never bake
   timed per-phrase captions — text in a JPEG cannot be re-timed or corrected.
5. The renderer **always** draws the plan title and there is no title-suppression
   field yet, so baking the headline double-prints it. Until that guard exists:
   bake only the CTA in the bottom margin band (0.9375–1.0), or ship that reel
   with an empty plan title. Known gap, not a preference.
6. Arabic degrades with length and numerals. Short strings are reliable; long
   headlines fail **silently** by dropping out entirely. Always verify by eye —
   never infer "text is present" from a file size or a successful job status.
7. Order elements back-to-front: border → sky → ground → subjects → text last.
8. No scrims, vignettes or gradient bars in the plate. The renderer owns those,
   and a baked one will double up.
9. Copy strings **exactly** from `script.txt` / metadata. No paraphrase, no added
   punctuation.

## Validate before spending a generation

```
MCP:  validate_flow_json_prompt(prompt)
API:  POST /reels/api/flow-json/validate   {"prompt": {...}}
Build: POST /reels/api/flow-json/build     {schema, title, cta, subject}
```

Rejections name the defect:

- `FLOW_JSON_INVALID_BOX` — a box outside 0–1, or width/height ≤ 0
- `FLOW_JSON_TEXT_OUT_OF_BAND` — text box not fully inside title/caption
- `FLOW_JSON_TYPOGRAPHY_EMPTY` — a text element with an empty string
- `FLOW_JSON_MISSING_COORDINATE_SYSTEM` — schema B without `coordinate_system`
- `PLATE_TYPOGRAPHY_OK` — the pass code for in-band declared typography

## Template

`flow_json_plate_template.json` in this directory (with `{{placeholders}}`).

## Bulk generation (up to 24 images per prompt) & exact sequence downloads

Google Flow strips `scene_id` / `filename_hint` from downloaded `.jpg` filenames
and instead uses an AI-generated summary truncated with `…` + an 8-char hex hash
(e.g. `Aerial_photograph_of_desert_sink…_91a9a6e7.jpg`). However, Flow **does**
preserve the leading prompt JSON inside each tile's DOM `<img>` `alt` attribute.

`reels-studio-kit` handles this automatically in `flow_media.generate_flow_scenes()`
via `flow_bulk_matcher.py`:

1. **Unique-lead reorder (`prepare_bulk_prompts`):** auto-chunks `2+` image
   scenes into batches of up to `24` (e.g. `27 -> 24 + 3`), puts `scene_id`,
   `filename_hint`, and `subject_anchor` at the top of each JSON object, keeps
   `elements[]` back-to-front (Rule 7), moves shared boilerplate (`task`,
   `aspect_ratio`, `coordinate_system`, `style`, `negative_prompt`) to the end,
   and appends `"scene id or filename hint rendered in image"` to `negative_prompt`.
2. **One-shot submit & DOM `alt` download (`generate_flow_images_bulk`):**
   submits each batch one-shot to Flow over CDP `9223`, waits for all new tiles,
   pairs each tile's `Download` button with its longest DOM `alt` (`T0_DOM_ALT`),
   and saves directly to `scenes/<scene_id>.jpg` in exact sequence.
3. **Fallbacks:** if `alt` lacks an ID, uses `flow_bulk_matcher.match_bulk_downloads()`
   (IDF keyword weighting + `…`-truncation prefix matching + 1-to-1 elimination),
   then falls back to sequential `generate_flow_image()` only for any missing scene.

Standalone CLI:

```bash
.venv/bin/python flow_bulk_matcher.py prepare --input prompts.json --out-dir out/ --batch-size 24
.venv/bin/python flow_bulk_matcher.py download-cdp --manifest out/manifest.json --out-dir sorted/ --name-mode hint
.venv/bin/python flow_bulk_matcher.py match --manifest out/manifest.json --downloads ~/Downloads/flow/ --out-dir sorted/ --apply
```
