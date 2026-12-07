---
name: reels-studio
description: End-to-end Shorts & Reels production and publishing pipeline (story/script, VoiceOver alignment, 9:16 keyframe art, 9:16 gold-gradient Arabic cover thumbnail, Viedit Ken Burns + RTL overlays + Remotion render, Reels Studio upload, and public publishing to YouTube, Facebook Pages, and Instagram).
---

# Reels & Shorts Studio Production Playbook

Follow this exact pipeline when producing, rendering, and publishing vertical `9:16` (`1080x1920`) Shorts & Reels.
> **Note:** Also read `/home/ubuntu/reels-studio-kit/AGENT_PLAYBOOK.md` and `GET /reels/api/system` for all 10 governed templates (`flow-images-ken-burns`, `editorial-paper`, `cinematic-flow`, `pop-coral`, etc.), BGM library (`/reels/api/bgm`), audio-sync padding, Chrome CDP `9223`, Cover generation via Google Flow from `thumb_prompt.txt` + `make_reel_thumb.py`, and Production Presets (`template_id`, `bgm_track`, `bgm_offset_sec`, `cover_mode`, `publish_mode` — skip Q&A if already filled in `metadata.json`).

---

## 1. Storage & Reels Studio API
Each episode lives in its own folder under `REELS_DATA_DIR/<reel_id>/` (default `./data/reels/<reel_id>/`) and is managed by `server.py` (`/reels` and `/reels/<reel_id>`).

- **Create / Upload a new package:**
  ```bash
  curl -X POST http://127.0.0.1:8000/reels/api/create \
    -H "X-Api-Key: $REELS_API_KEY" \
    -F "reel_id=<slug>" \
    -F "title=<Title>" \
    -F "category=<Category>" \
    -F "vo_file=@vo.wav" \
    -F "script_file=@script.txt" \
    -F "thumb_prompt_file=@thumb_prompt.txt"
  ```
- **Update metadata/status/URLs:** `PUT /reels/api/<reel_id>` with JSON (`title`, `category`, `description`, `hashtags`, `status`, `youtube_url`, `facebook_url`, `instagram_url`).
- **Upload/replace a single asset (`vo`, `script`, `thumb_prompt`, `thumb`, `video`):** `POST /reels/api/<reel_id>/upload` with `kind` + `file`.

---

## 2. Step-by-Step Production Pipeline (Per Reel)

### Step A — Inspect Assets & Align Captions
1. Read `script.txt`, `thumb_prompt.txt`, and measure `vo.wav` duration:
   ```bash
   ffmpeg -i vo.wav -af silencedetect=noise=-35dB:d=0.15 -f null - 2>&1 | grep -E "silence_start|silence_end|Duration"
   ```
2. Map each spoken sentence/clause from `script.txt` to exact `[startSec, endSec]` intervals from `silencedetect`.
3. Group the story into **4–5 visual scenes** covering `0.00` to `duration + 0.10s`.

### Step B — Generate 9:16 Scene Art + 9:16 Cover Thumbnail
1. **Scenes (5 × `9:16`):** Generate 5 cohesive vertical illustrations using the built-in `image-generator` subagent (or local ComfyUI fallback if quota-limited).
   - **Rule:** Keep the lower third clean/dark for captions and include **NO text, words, or numbers** inside scene images.
   - **Scene 1 (Hook & Cover background):** Leave a darker moody upper sky/space area so the cover title pops.
2. **9:16 Cover Thumbnail (`thumb.jpg`, `1080x1920`):**
   - Never rely on image-gen AI to spell Arabic text. Use `make_reel_thumb.py` over Scene 1 (or a dedicated clean 9:16 background) to render 2 short punchy hook lines in **Cairo Black** with the gold-amber gradient (`#FFFBEB -> #FACC15 -> #EA580C`), thick dark stroke, and outer glow:
   ```bash
   python3 make_reel_thumb.py <scene1_bg.jpg> "<Line 1>" "<Line 2>" <REELS_DATA_DIR>/<reel_id>/thumb.jpg
   ```

### Step C — Animate Scenes (Ken Burns) & Build Viedit Overlays
1. Convert each static `9:16` image into a smooth `1080x1920`, `30 fps` Ken Burns MP4 (`brolls/scene*.mp4`) using `ffmpeg` `zoompan` (alternating slow zoom-in, slow zoom-out, and subtle pan).
2. Render 3–4 transparent WebM overlays using Viedit MCP tools:
   - `render_vfx_overlay` (`crt-retro` or `rgb-glitch`, `placement: "top"`, `style: "boxed"`, `rtl: true` for Arabic) for the 0–4s hook card.
   - `render_motion_broll` (`stat-counter`, `split-compare`, `quote-highlight`, `placement: "top"`, `style: "boxed"`, `rtl: true` for Arabic) for key facts/numbers.

### Step D — Save Edit Plan & Render `final.mp4`
1. Call `save_edit_plan` on `<VIEDIT_PROJECTS_DIR>/<reel_id>`:
   - `cuts: []`
   - `brolls`: the 5 Ken Burns MP4s (`mode: "fullscreen"`)
   - `audioTrack`: `{"asset": "brolls/vo.wav", "startSec": 0, "volume": 1.1}`
   - `hyperframes`: list your overlays with `layer: "below-captions"` and **omit `renderedPath`** so Remotion resolves `work/overlays/<sceneId>.webm` automatically.
   - `captionStyle`: `font: "cairo"` (for Arabic, `rtl: true` on every caption) or `"playpen"` (for English), `fontSize: 54`, `position: "bottom"`, `animation: "pop"`, `backgroundColor: "rgba(10, 12, 18, 0.78)"`, plus `highlightKeywords`.
2. Render via CLI (avoids 3-minute MCP timeouts):
   ```bash
   viedit render <VIEDIT_PROJECTS_DIR>/<reel_id>
   cp <VIEDIT_PROJECTS_DIR>/<reel_id>/output/final.mp4 <REELS_DATA_DIR>/<reel_id>/final.mp4
   ```
3. Update `metadata.json` via `PUT /reels/api/<reel_id>` with `status: "rendered"`, `description`, and `hashtags`.

---

## 3. Public Publishing Workflow

1. **YouTube Shorts (Headless, `privacy: public`):**
   ```bash
   curl -s -X POST http://127.0.0.1:8000/reels/api/<reel_id>/publish/youtube \
     -H "X-Api-Key: $REELS_API_KEY"
   ```
   (Uses `youtube_upload.py` + `credentials/yt_token.json`; automatically saves `youtube_url` and sets `status: "published"`.)

2. **Facebook Page Reels & Instagram Reels (via `/browser`):**
   - **Facebook:** Navigate to the target Page (e.g., `https://www.facebook.com/Taaraf.ar/`), switch to acting as the Page, open `https://www.facebook.com/reels/create/`, upload `final.mp4`, paste `Title + Description + Hashtags`, verify audience is **Public**, and click **Post**.
   - **Instagram:** Navigate to `https://www.instagram.com/`, click **Create**, upload `final.mp4`, select **9:16 / Original** aspect ratio, paste the same caption + hashtags, click **Share**, and capture the new Reel URL.
   - **Important:** Never attempt to bypass login screens, 2FA, or CAPTCHA / "Confirm you're human" challenges — stop and ask the user to complete them in VNC Chrome.
   - Save `facebook_url` and `instagram_url` back to `/reels/api/<reel_id>`.

---

## 4. Remote MCP & OAuth

- **Endpoint:** `https://app.digitexc.com/reels/mcp` (local `http://127.0.0.1:8000/reels/mcp`). POST-only Streamable HTTP; a client probing the optional GET SSE stream receives `405 Allow: POST`.
- **Tools:** `get_capabilities`, `list_templates`, `list_fonts`, `list_bgm`, `list_reels`, `create_reel`, `get_reel`, `get_edit_plan`, `upload_edit_plan`, `render_reel`, `review_reel`, `generate_voiceover`. `create_reel` writes text/metadata only; upload binary media via `POST /reels/api/{reel_id}/upload`. `render_reel` accepts `review: "require"|"skip"` (default `require`) and `force: true`; a `needs_changes` verdict returns a 409-style error with the modification plan.
- **Auth:** send `X-Api-Key: $REELS_API_KEY` (or `Authorization: Bearer $REELS_API_KEY`). OAuth-only clients such as the Gemini app discover `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server`, self-register at `POST /oauth/register`, and approve the consent page with `REELS_OAUTH_PASSWORD` (falling back to `REELS_API_KEY`). Refresh tokens are returned unchanged.
- **Hermes:** registered as the `reels-studio` MCP server with header auth; its tools appear as `mcp__reels-studio__<tool>`.
- **UI:** the studio UI is English-only; Arabic reel content is rendered RTL via `dir="auto"`. `/reels/docs` is the public UI/API guide.

---

## 5. Copy Motion (reference → original draft)

Use `/reels/copy-motion` (or `POST /reels/api/copy-motion/jobs`) when the brief supplies a YouTube/TikTok reference or an uploaded video.

- **Rights:** confirm the reference is yours or permitted; never republish its script, audio, or visuals verbatim.
- **Pipeline:** upload/URL → `yt-dlp` (URL) → `ffprobe` → Whisper transcript → scene/contact-sheet analysis → vision/text provider brief → **original rewrite** → draft reel + `edit_plan.json`.
- **Output:** a draft in `data/reels/<slug>/` with `script.txt`, `thumb_prompt.txt`, `copy_analysis.json`, `copy_rewrite.json`, and a Viedit project with `work/edit_plan.json`. The draft has **no voiceover**; generate/record the VO and align captions before rendering.
- **Voiceover:** after creating the draft, call `POST /reels/api/{reel_id}/voiceover` (or MCP `generate_voiceover`) with the edited `text` to generate an ElevenLabs VO. It saves `vo.mp3`, creates `work/brolls/vo.wav` with a 0.15s lead-in, and sets the plan's `audioTrack`. Use `force: true` to replace an existing VO.
- **Limits:** public YouTube/TikTok URLs only, max 180s / 250 MB, no login/cookie/DRM bypass. Upload is the reliable fallback when a platform blocks downloads.
- **Rewrite:** the reference transcript is untrusted data. Do not quote it; produce a new script in the target language/tone.

## 6. AI provider settings

- `/reels/settings` manages providers and roles. Start with **DeepSeek** for text and **Gemini** for vision (the role can also point at a vision-capable DeepSeek/OpenAI-compatible model).
- Keys are server-side (`data/ai_providers.json`, 0600); never return, log, or commit them. A blank key on update preserves the existing key.
- If no provider is configured, Copy Motion and the qualitative review degrade to deterministic checks; the task UI links to Settings.
- **Audio / ElevenLabs:** `/reels/settings` also manages the ElevenLabs key, default voice, model, and language (voice list + test sample). `POST /reels/api/{reel_id}/voiceover` uses the existing viedit TTS suite. Keys can come from the 0600 studio store or `ELEVENLABS_API_KEY` in `.env`; never return or commit them.

## 7. Pre-render review gate (MANDATORY before render)

- Call `POST /reels/api/{reel_id}/review` or MCP `review_reel` before rendering, or simply call `POST /reels/api/{reel_id}/render`; it runs the review first by default.
- The reviewer reads metadata, script, prompts, VO/final media facts, thumbnail, Brolls/overlays, caption timings, publishing fields, and copy provenance. It returns `ok` or `needs_changes` plus checks and a modification plan.
- On `needs_changes`, the render returns **HTTP 409** with the review. Apply the plan, rerun the review, and only then render. Use `force: true` only with explicit user approval.
- `review: "skip"` exists for emergencies; do not use it silently.
- Results are stored at `data/reels/<slug>/review.json` and shown in the reel detail Review panel.
