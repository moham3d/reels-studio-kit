"""YouTube upload — OAuth2 (one-time consent) + resumable videos.insert.

Setup (one-time):
  1. Google Cloud project -> enable YouTube Data API v3
  2. OAuth client ID (Desktop app) -> save as google_client_secret.json here
  3. python youtube.py --auth   (opens a browser URL; paste the redirect)
  -> stores yt_token.json; all later uploads are fully headless.
"""
import argparse
import json
import os
import shutil

from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CREDS_DIR = os.environ.get("YOUTUBE_SCRIPT_DIR", os.path.join(SCRIPT_DIR, "credentials"))
CLIENT_SECRET = os.path.join(CREDS_DIR, "google_client_secret.json")
TOKEN_PATH = os.path.join(CREDS_DIR, "yt_token.json")
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

API_SERVICE_NAME = "youtube"
API_VERSION = "v3"


def has_credentials() -> bool:
    return os.path.exists(TOKEN_PATH)


def get_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            raise RuntimeError(
                "No valid YouTube token. Run: python youtube.py --auth")
        with open(TOKEN_PATH, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return build(API_SERVICE_NAME, API_VERSION, credentials=creds)


def run_auth(open_browser: bool = True):
    """One-time InstalledAppFlow consent -> yt_token.json (refresh token)."""
    if not os.path.exists(CLIENT_SECRET):
        raise FileNotFoundError(f"Missing {CLIENT_SECRET} — download the "
                                "OAuth client JSON from Google Cloud first")
    flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET, SCOPES)
    if open_browser:
        creds = flow.run_local_server(port=0, open_browser=False,
                                      bind_addr="0.0.0.0",
                                      success_message="Token saved. You can close this tab.")
    else:
        creds = flow.run_console()
    with open(TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    print(f"Token saved to {TOKEN_PATH}")


def default_metadata(story: dict, duration_s: float) -> dict:
    title = (story.get("youtube", {}) or {}).get("title") \
        or story.get("title", story["story_id"])[:95]
    desc = (story.get("youtube", {}) or {}).get("description") or (
        f"{story.get('title', '')}\n\n"
        "Dark illustrated true stories from history.\n"
        "Like, share and subscribe for a new episode every week.\n\n"
        "#shorts #history #facts #truestory")
    tags = (story.get("youtube", {}) or {}).get("tags") \
        or ["history", "true story", "facts", "did you know", "shorts"]
    # Private is the default (2026-11-05): Telegram gets the watch link,
    # the operator promotes to public deliberately.
    privacy = (story.get("youtube", {}) or {}).get("privacy", "private")
    return {"title": title, "description": desc, "tags": tags,
            "privacy": privacy}


def upload_video(mp4: str, meta: dict, thumbnail: str = None) -> dict:
    """Resumable upload; returns API response (video id etc.)."""
    yt = get_service()
    body = {
        "snippet": {
            "title": meta["title"],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": "27",  # Education
        },
        "status": {
            "privacyStatus": meta["privacy"],
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(mp4, chunksize=8 * 1024 * 1024, resumable=True,
                            mimetype="video/mp4")
    req = yt.videos().insert(body=body, media_body=media,
                             part="snippet,status")
    res = None
    while res is None:
        status, res = req.next_chunk()
        if status:
            print(f"[youtube] upload {int(status.progress() * 100)}%")
    vid = res.get("id")
    url = f"https://youtube.com/watch?v={vid}" if vid else None
    print(f"[youtube] uploaded: {url or '(no video id in response)'}")

    if thumbnail and os.path.isfile(thumbnail):
        try:
            thumb_media = MediaFileUpload(thumbnail, mimetype="image/jpeg")
            yt.thumbnails().set(videoId=vid, media_body=thumb_media).execute()
            print("[youtube] thumbnail set")
        except Exception as e:
            print(f"[youtube] thumbnail skipped: {e}")
    return {"id": vid, "url": url}


def deliver_youtube(mp4: str, story: dict, duration_s: float,
                    thumbnail: str = None) -> dict:
    if not has_credentials():
        print("[youtube] skipped (no yt_token.json — run: python youtube.py --auth)")
        return {"url": None, "skipped": True}
    meta = default_metadata(story, duration_s)
    return upload_video(mp4, meta, thumbnail)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--auth", action="store_true", help="one-time OAuth consent")
    args = ap.parse_args()
    if args.auth:
        run_auth()
