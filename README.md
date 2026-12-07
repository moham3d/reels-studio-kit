# Reels & Shorts Studio Kit (`reels-studio-kit`)

Complete, self-contained, headless-ready Shorts/Reels production & publishing stack:
- **Reels Studio Server (`server.py` + `reels_routes.py`)**: `/reels` dashboard, `/reels/{reel_id}` manager, `/reels/docs` UI+API guide, and `/reels/api/system` machine manifest with API-key protection.
- **9 Visual Templates + BGM Library**: Visual template previews (`static/templates/`, `/reels/api/templates`), background music library (`static/bgm/`, `/reels/api/bgm`), and Production Presets (`template_id`, `bgm_track`, `bgm_offset_sec`, `cover_mode`, `publish_mode`) for one-command agent execution.
- **Agent Playbook (`AGENT_PLAYBOOK.md` & `SKILL.md`)**: Authoritative instructions so any new agent reproduces the exact pipeline, audio sync, and Chrome CDP `9223` workflow.

## Headless Machine Prerequisites (Ubuntu / Debian)
```bash
sudo apt update && sudo apt install -y python3-venv python3-pip ffmpeg nodejs npm
# Install Google Chrome (for make_reel_thumb.py & /browser publishing)
wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
sudo apt install -y ./google-chrome-stable_current_amd64.deb
```

*(Optional for Facebook/Instagram `/browser` publishing on a headless server: install `xvfb` + `x11vnc` so you can log in once over VNC, then keep Chrome running with `chrome://inspect/#remote-debugging` enabled.)*

## One-Command Install
```bash
tar -xzf reels-studio-kit.tar.gz
cd reels-studio-kit
chmod +x install.sh
./install.sh
```

`install.sh` automatically:
1. Creates `.venv` and installs FastAPI, Uvicorn, and Google YouTube API packages.
2. Runs `npm ci && npm run build && npx remotion browser ensure` inside `viedit/`.
3. Creates `.env` with `VIEDIT_CLI` wired to `node <dir>/viedit/dist/cli.js`.

## Register `viedit` MCP & `SKILL.md`
1. Add to your agent's MCP config:
   ```json
   {
     "mcpServers": {
       "viedit": {
         "command": "node",
         "args": ["/path/to/reels-studio-kit/viedit/dist/mcp.js"]
       }
     }
   }
   ```
2. Copy `SKILL.md` to your agent's skills folder (e.g., `~/.gemini/config/skills/reels-studio/SKILL.md`).

## AI settings, Copy Motion & pre-render review

- **AI settings:** `/reels/settings` manages DeepSeek/Gemini/OpenAI-compatible providers and the `text`/`vision` roles. Keys live server-side in `data/ai_providers.json` (0600) and are never returned to the browser.
- **Copy Motion:** `/reels/copy-motion` accepts an uploaded video or a public YouTube/TikTok URL (rights confirmation required), transcribes with Whisper, extracts structure/pacing/motion, rewrites the idea into an original script, and creates a draft reel + `edit_plan.json`. URL downloads use `yt-dlp` (installed by `install.sh`); the upload path is the reliable fallback.
- **ElevenLabs voiceover:** `/reels/settings` has an Audio/ElevenLabs card (key, default voice, model, language, voice list, test sample). The reel detail page and Copy Motion draft can generate a voiceover from the saved script. It uses the existing viedit TTS CLI, saves `vo.mp3` + `work/brolls/vo.wav` (0.15s lead-in), and updates the edit plan's `audioTrack`. Keys can come from the settings store or `ELEVENLABS_API_KEY` in `.env`.
- **Pre-render review:** `POST /reels/api/{reel_id}/review` (or MCP `review_reel`) reads the reel folder and returns `ok` or a structured `needs_changes` verdict + modification plan. Rendering defaults to `review: "require"`; a `needs_changes` verdict returns HTTP 409 with the plan. `{force: true}` overrides. The reel detail Review panel shows the checks and modifications.

## Security

- **No secrets in the repo:** `.env`, `credentials/`, `data/`, provider stores, and OAuth stores are gitignored and never tracked. `git` history was scanned for the actual local key/token values — no hits.
- **File permissions:** `.env` is kept at `0600` (the server auto-restricts it on start); `credentials/` is `0700` with `0600` files; `data/` is `0700`; provider/audio/OAuth stores are `0600`.
- **Auth boundary:** `/reels/api/*` and `/reels/files/*` require `REELS_API_KEY` via `X-Api-Key`, `Authorization: Bearer`, or a raw `Authorization` value. OAuth 2.1 Bearer tokens are accepted **only** on `/reels/mcp`. The API key is never accepted in a query string; browser media tags instead use an HttpOnly signed session cookie from `POST /reels/api/session`, which authorizes only `GET /reels/files/*`.
- **Media session:** the signed cookie lives for `REELS_SESSION_TTL_SECONDS` (default 7 days) and is `Secure` on public hosts (override with `REELS_COOKIE_SECURE=0|1`). Its HMAC key derives from `REELS_API_KEY`, so rotating the key invalidates existing sessions.
- **Rate limits:** failed auth attempts are capped per IP (30 per 5 minutes), and expensive endpoints (render, review, voiceover, publish, Copy Motion, AI provider tests, MCP AI/render tools) have process-local in-memory limits.
- **Fail closed:** the server refuses to start if `REELS_API_KEY` is empty or still the template placeholder.
- **Uploads:** a single asset is capped by `REELS_MAX_UPLOAD_MB` (default 500).
- **Provider settings:** changing a saved AI provider's base URL requires re-entering its API key, so a stored key cannot be redirected to another host. Provider/Audio keys are stored server-side (`data/ai_providers.json`, `data/audio_settings.json`, `0600`) and never returned to the browser.
- **Residual risks to consider:** the media session cookie is stateless and valid until expiry (sign out clears it); rate limits are per process and keyed on the client IP supplied by the reverse proxy, so they reset on restart and assume a trusted proxy; provider keys are plaintext at `0600` (same trust boundary as `.env`).

## Remote `reels-studio` MCP
The running server exposes a POST-only Streamable HTTP MCP endpoint at `https://app.digitexc.com/reels/mcp` (local: `http://127.0.0.1:8000/reels/mcp`). Authenticate with `X-Api-Key: $REELS_API_KEY` or an OAuth 2.1 token (Gemini discovers `/.well-known/oauth-protected-resource` automatically). Tools cover capabilities, templates, fonts, BGM, reels, `create_reel`, edit plans, and render; binary media still uploads through `POST /reels/api/{reel_id}/upload`.

```json
{
  "mcpServers": {
    "reels-studio": {
      "url": "https://app.digitexc.com/reels/mcp",
      "headers": { "X-Api-Key": "YOUR_REELS_API_KEY" }
    }
  }
}
```

## Run
```bash
nano .env   # set REELS_API_KEY
.venv/bin/python server.py
```
Open `http://<server-ip>:8000/reels`.
