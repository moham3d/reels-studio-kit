#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$KIT_DIR"

echo "=== 1. Python venv & Reels Studio dependencies ==="
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install fastapi uvicorn python-multipart google-auth-oauthlib google-api-python-client playwright yt-dlp pillow fonttools numpy

mkdir -p data/reels data/viedit_projects data/copy_jobs credentials static/bgm static/templates

echo "=== 2. Building bundled Viedit (Remotion + HyperFrames + MCP) ==="
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "[ERROR] Node.js & npm are required for Viedit. Please install Node.js 20+ first."
  exit 1
fi
cd "$KIT_DIR/viedit"
npm ci
npm run build
npx remotion browser ensure || true
cd "$KIT_DIR"

if [ ! -f .env ]; then
  cp .env.template .env
  sed -i "s|^VIEDIT_CLI=.*|VIEDIT_CLI=node $KIT_DIR/viedit/dist/cli.js|" .env
  echo "[!] Created .env — edit REELS_API_KEY before exposing publicly."
fi

echo "=== 3. Checking headless system dependencies ==="
for cmd in ffmpeg ffprobe node npm; do
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "  [OK] $cmd -> $(command -v "$cmd")"
  else
    echo "  [MISSING] $cmd — install via apt (e.g. sudo apt install -y ffmpeg)"
  fi
done

if [ -x /opt/google/chrome/chrome ] || command -v google-chrome >/dev/null 2>&1; then
  echo "  [OK] Google Chrome found (used by make_reel_thumb.py & /browser)"
else
  echo "  [MISSING] Google Chrome — install google-chrome-stable for thumbnails & /browser"
fi

if command -v whisper >/dev/null 2>&1; then
  echo "  [OK] whisper found (Copy Motion transcription)"
else
  echo "  [MISSING] whisper — install openai-whisper (e.g. pipx install openai-whisper) for Copy Motion"
fi

echo ""
echo "=== Setup Complete ==="
echo "1. Edit .env and set REELS_API_KEY."
echo "2. Add Viedit MCP to your agent's mcp_config.json:"
echo "   \"viedit\": { \"command\": \"node\", \"args\": [\"$KIT_DIR/viedit/dist/mcp.js\"] }"
echo "3. Copy SKILL.md to your agent's skills directory (e.g. ~/.gemini/config/skills/reels-studio/SKILL.md)."
echo "4. (Optional) Place google_client_secret.json in credentials/ and run:"
echo "   .venv/bin/python youtube_upload.py --auth --no-browser   # or run on a machine with browser & copy yt_token.json"
echo "5. Start Reels Studio:"
echo "   .venv/bin/python server.py"
echo "6. Open /reels for Dashboard & /reels/docs for UI + API Guide; agents read AGENT_PLAYBOOK.md."
