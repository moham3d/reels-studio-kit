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
