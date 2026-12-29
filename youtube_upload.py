"""Multi-channel YouTube upload, OAuth2 (one-time consent), UC... lock & stats sync.

Per-channel layout:
  credentials/channels/<channel_id>/yt_token.json             (0600)
  credentials/channels/<channel_id>/yt_channel_info.json      (0600)
  credentials/channels/<channel_id>/google_client_secret.json (optional override)

Shared fallback client secret:
  credentials/google_client_secret.json

Legacy compatibility:
  credentials/yt_token.json is used as a fallback ONLY for channel_id == 'taaraf'
  if credentials/channels/taaraf/yt_token.json does not exist yet.

CLI:
  python3 youtube_upload.py --channel taaraf --auth [--rebind]
  python3 youtube_upload.py --channel taaraf --verify
  python3 youtube_upload.py --channel taaraf --sync-stats
"""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

import channels

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CREDS_DIR = os.environ.get("YOUTUBE_SCRIPT_DIR", os.path.join(SCRIPT_DIR, "credentials"))
CLIENT_SECRET = os.path.join(CREDS_DIR, "google_client_secret.json")
TOKEN_PATH = os.path.join(CREDS_DIR, "yt_token.json")

UPLOAD_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
COMMENTS_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
FULL_SCOPES = UPLOAD_SCOPES + [ANALYTICS_SCOPE, COMMENTS_SCOPE]
SCOPES = FULL_SCOPES

API_SERVICE_NAME = "youtube"
API_VERSION = "v3"
DEFAULT_REDIRECT_URI = "http://localhost:8765/"
PENDING_TTL_SEC = 900

_PENDING_LOCK = threading.Lock()
_PENDING_OAUTH: Dict[str, Dict[str, Any]] = {}

_YT_VIDEO_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?.*?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)


def _chmod_0600(path: str) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _write_text_0600(path: str, text: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    _chmod_0600(tmp)
    os.replace(tmp, path)
    _chmod_0600(path)


def _normalize_cid(channel_id: Optional[str]) -> str:
    raw = str(channel_id or "").strip() or channels.DEFAULT_CHANNEL_ID
    return channels.sanitize_channel_id(raw)


def channel_creds_dir(channel_id: Optional[str] = None, *, create: bool = False) -> str:
    cid = _normalize_cid(channel_id)
    d = os.path.join(CREDS_DIR, "channels", cid)
    if create:
        os.makedirs(os.path.join(CREDS_DIR, "channels"), exist_ok=True)
        try:
            os.chmod(os.path.join(CREDS_DIR, "channels"), 0o700)
        except OSError:
            pass
        os.makedirs(d, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    return d


def client_secret_path(channel_id: Optional[str] = None) -> str:
    cid = _normalize_cid(channel_id)
    override = os.path.join(channel_creds_dir(cid), "google_client_secret.json")
    if os.path.isfile(override):
        return override
    return CLIENT_SECRET


def token_path(channel_id: Optional[str] = None, *, for_write: bool = False) -> str:
    cid = _normalize_cid(channel_id)
    per_ch = os.path.join(channel_creds_dir(cid, create=for_write), "yt_token.json")
    if for_write or os.path.isfile(per_ch):
        return per_ch
    # Legacy fallback strictly for 'taaraf' only — never expose Taaraf's token to another channel.
    if cid == channels.DEFAULT_CHANNEL_ID and os.path.isfile(TOKEN_PATH):
        return TOKEN_PATH
    return per_ch


def channel_info_path(channel_id: Optional[str] = None, *, for_write: bool = False) -> str:
    cid = _normalize_cid(channel_id)
    return os.path.join(channel_creds_dir(cid, create=for_write), "yt_channel_info.json")


def has_credentials(channel_id: Optional[str] = None) -> bool:
    cid = _normalize_cid(channel_id)
    return os.path.isfile(token_path(cid))


def get_token_scopes(channel_id: Optional[str] = None) -> List[str]:
    cid = _normalize_cid(channel_id)
    tp = token_path(cid)
    if not os.path.isfile(tp):
        return []
    try:
        data = json.load(open(tp, "r", encoding="utf-8"))
        scopes = data.get("scopes")
        if isinstance(scopes, list):
            return [str(s) for s in scopes if s]
        if isinstance(scopes, str):
            return [s for s in scopes.split() if s]
    except Exception:
        pass
    return []


def has_analytics_scope(channel_id: Optional[str] = None) -> bool:
    return ANALYTICS_SCOPE in get_token_scopes(channel_id)


def has_comments_scope(channel_id: Optional[str] = None) -> bool:
    return COMMENTS_SCOPE in get_token_scopes(channel_id)


def get_cached_channel_info(channel_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    cid = _normalize_cid(channel_id)
    p = channel_info_path(cid)
    if not os.path.isfile(p):
        return None
    try:
        data = json.load(open(p, "r", encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def get_auth_status(channel_id: Optional[str] = None) -> Dict[str, Any]:
    cid = _normalize_cid(channel_id)
    tp = token_path(cid)
    connected = os.path.isfile(tp)
    scopes = get_token_scopes(cid) if connected else []
    cached = get_cached_channel_info(cid) or {}
    expected_uc = ""
    try:
        ch = channels.get_channel(cid)
        expected_uc = str((ch.get("youtube_defaults") or {}).get("expected_youtube_channel_id") or "").strip()
    except channels.ChannelError:
        pass
    return {
        "connected": connected,
        "token_file": os.path.relpath(tp, SCRIPT_DIR) if tp.startswith(SCRIPT_DIR) else tp,
        "has_client_secret": os.path.isfile(client_secret_path(cid)),
        "uses_custom_client_secret": os.path.isfile(os.path.join(channel_creds_dir(cid), "google_client_secret.json")),
        "scopes": scopes,
        "has_analytics_scope": ANALYTICS_SCOPE in scopes,
        "has_comments_scope": COMMENTS_SCOPE in scopes,
        "youtube_channel_id": expected_uc or str(cached.get("id") or ""),
        "expected_youtube_channel_id": expected_uc,
        "youtube_title": str(cached.get("title") or ""),
        "youtube_handle": str(cached.get("custom_url") or ""),
        "subscriber_count": cached.get("subscriber_count"),
        "view_count": cached.get("view_count"),
        "video_count": cached.get("video_count"),
        "verified_at": str(cached.get("verified_at") or ""),
    }


def load_credentials(channel_id: Optional[str] = None) -> Credentials:
    """Load and refresh per-channel YouTube OAuth credentials without overriding stored scopes."""
    cid = _normalize_cid(channel_id)
    tp = token_path(cid)
    if not os.path.isfile(tp):
        raise RuntimeError(
            f"No YouTube token for channel '{cid}'. Authorize it in Settings or run: "
            f"python3 youtube_upload.py --channel {cid} --auth"
        )
    # Pass scopes=None so existing migrated tokens (2 scopes) refresh cleanly without invalid_scope.
    creds = Credentials.from_authorized_user_file(tp, scopes=None)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _write_text_0600(token_path(cid, for_write=True), creds.to_json())
        else:
            raise RuntimeError(
                f"YouTube token for channel '{cid}' is invalid or missing refresh_token. "
                f"Re-authorize in Settings or run: python3 youtube_upload.py --channel {cid} --auth"
            )
    return creds


def get_service(channel_id: Optional[str] = None):
    creds = load_credentials(channel_id)
    return build(API_SERVICE_NAME, API_VERSION, credentials=creds)


def get_analytics_service(channel_id: Optional[str] = None):
    cid = _normalize_cid(channel_id)
    if not has_analytics_scope(cid):
        raise RuntimeError(
            f"Channel '{cid}' token lacks yt-analytics.readonly scope. Re-authorize in Settings to enable analytics."
        )
    creds = load_credentials(cid)
    return build("youtubeAnalytics", "v2", credentials=creds)


def fetch_authenticated_channel_info(yt_or_creds: Any) -> Dict[str, Any]:
    """Query channels.list(part='snippet,statistics', mine=True) for the bound Brand Account."""
    yt = (
        yt_or_creds
        if hasattr(yt_or_creds, "channels")
        else build(API_SERVICE_NAME, API_VERSION, credentials=yt_or_creds)
    )
    res = yt.channels().list(part="snippet,statistics", mine=True).execute()
    items = res.get("items") or []
    if not items:
        raise RuntimeError("Google account returned no YouTube channels for this OAuth token.")
    item = items[0]
    snip = item.get("snippet") or {}
    stats = item.get("statistics") or {}
    return {
        "id": str(item.get("id") or "").strip(),
        "title": str(snip.get("title") or "").strip(),
        "custom_url": str(snip.get("customUrl") or "").strip(),
        "subscriber_count": int(stats.get("subscriberCount") or 0) if stats.get("subscriberCount") is not None else None,
        "view_count": int(stats.get("viewCount") or 0) if stats.get("viewCount") is not None else None,
        "video_count": int(stats.get("videoCount") or 0) if stats.get("videoCount") is not None else None,
    }


def _cleanup_expired_pending_locked() -> None:
    now = time.monotonic()
    stale = [k for k, v in _PENDING_OAUTH.items() if now - float(v.get("created_at", 0)) > PENDING_TTL_SEC]
    for k in stale:
        _PENDING_OAUTH.pop(k, None)


def start_oauth_flow(
    channel_id: Optional[str] = None,
    *,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    allow_rebind: bool = False,
) -> Dict[str, Any]:
    cid = _normalize_cid(channel_id)
    channels.get_channel(cid)
    cs_path = client_secret_path(cid)
    if not os.path.isfile(cs_path):
        raise FileNotFoundError(
            f"Missing OAuth client JSON ({cs_path}). Place google_client_secret.json in credentials/ first."
        )
    flow = InstalledAppFlow.from_client_secrets_file(cs_path, FULL_SCOPES, redirect_uri=redirect_uri)
    auth_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="false",
    )
    with _PENDING_LOCK:
        _cleanup_expired_pending_locked()
        _PENDING_OAUTH[cid] = {
            "state": state,
            "redirect_uri": redirect_uri,
            "code_verifier": getattr(flow, "code_verifier", None),
            "allow_rebind": bool(allow_rebind),
            "client_secret_path": cs_path,
            "created_at": time.monotonic(),
        }
    return {
        "channel_id": cid,
        "auth_url": auth_url,
        "state": state,
        "redirect_uri": redirect_uri,
        "scopes": list(FULL_SCOPES),
        "expires_in_sec": PENDING_TTL_SEC,
    }


def _extract_code_and_state(redirect_url_or_code: str) -> Tuple[str, Optional[str]]:
    raw = str(redirect_url_or_code or "").strip()
    if not raw:
        raise ValueError("Paste the full localhost redirect URL or authorization code.")
    if raw.startswith("http://") or raw.startswith("https://") or ("code=" in raw and "?" in raw):
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
        if qs.get("error"):
            raise RuntimeError(f"OAuth consent error: {qs['error'][0]}")
        codes = qs.get("code") or []
        if not codes:
            raise ValueError("Redirect URL does not contain a 'code=' query parameter.")
        states = qs.get("state") or []
        return codes[0].strip(), (states[0].strip() if states else None)
    return raw, None


def complete_oauth_flow(
    channel_id: str,
    redirect_url_or_code: str,
    *,
    state: Optional[str] = None,
    allow_rebind: bool = False,
) -> Dict[str, Any]:
    cid = _normalize_cid(channel_id)
    channels.get_channel(cid)
    code, url_state = _extract_code_and_state(redirect_url_or_code)
    provided_state = state or url_state

    with _PENDING_LOCK:
        _cleanup_expired_pending_locked()
        pending = _PENDING_OAUTH.get(cid)
    if not pending:
        raise RuntimeError(
            f"No pending OAuth session for channel '{cid}' (expired or not started). Click 'Authorize YouTube' first."
        )
    if provided_state and pending.get("state") and provided_state != pending["state"]:
        raise RuntimeError("OAuth state mismatch. Start a fresh authorization attempt and try again.")

    cs_path = pending.get("client_secret_path") or client_secret_path(cid)
    flow = InstalledAppFlow.from_client_secrets_file(
        cs_path, FULL_SCOPES, redirect_uri=pending.get("redirect_uri") or DEFAULT_REDIRECT_URI
    )
    if pending.get("code_verifier"):
        flow.code_verifier = pending["code_verifier"]
    flow.fetch_token(code=code)
    creds = flow.credentials

    yt_info = fetch_authenticated_channel_info(creds)
    yt_info["scopes"] = list(creds.scopes or FULL_SCOPES)
    effective_rebind = bool(allow_rebind or pending.get("allow_rebind"))
    # Enforce UC... uniqueness and lock BEFORE persisting yt_token.json.
    channels.lock_youtube_channel_id(cid, yt_info["id"], yt_info=yt_info, allow_rebind=effective_rebind)
    _write_text_0600(token_path(cid, for_write=True), creds.to_json())

    with _PENDING_LOCK:
        _PENDING_OAUTH.pop(cid, None)

    return {
        "status": "connected",
        "channel_id": cid,
        "youtube": yt_info,
        "auth": get_auth_status(cid),
    }


def verify_channel_token(channel_id: Optional[str] = None, *, lock_if_empty: bool = False) -> Dict[str, Any]:
    cid = _normalize_cid(channel_id)
    ch = channels.get_channel(cid)
    yt = get_service(cid)
    info = fetch_authenticated_channel_info(yt)
    info["scopes"] = get_token_scopes(cid)
    expected_uc = str((ch.get("youtube_defaults") or {}).get("expected_youtube_channel_id") or "").strip()
    channels.assert_youtube_channel_unique(cid, info["id"])
    if expected_uc and expected_uc != info["id"]:
        raise channels.ChannelError(
            "YOUTUBE_CHANNEL_MISMATCH",
            f"Studio channel '{cid}' is locked to YouTube channel '{expected_uc}', "
            f"but token belongs to '{info['id']}' ({info['title']}).",
            status_code=409,
            extra={"expected": expected_uc, "actual": info["id"]},
        )
    if lock_if_empty or expected_uc:
        channels.lock_youtube_channel_id(cid, info["id"], yt_info=info, allow_rebind=False)
    else:
        info["channel_id"] = cid
        info["verified_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _write_text_0600(channel_info_path(cid, for_write=True), json.dumps(info, ensure_ascii=False, indent=2))
    return {"status": "ok", "channel_id": cid, "youtube": info, "auth": get_auth_status(cid)}


def disconnect_channel_token(channel_id: Optional[str] = None) -> Dict[str, Any]:
    cid = _normalize_cid(channel_id)
    removed = []
    for p in (
        os.path.join(channel_creds_dir(cid), "yt_token.json"),
        os.path.join(channel_creds_dir(cid), "yt_channel_info.json"),
    ):
        if os.path.isfile(p):
            os.remove(p)
            removed.append(os.path.basename(p))
    return {"status": "disconnected", "channel_id": cid, "removed": removed}


def run_auth(channel_id: str = channels.DEFAULT_CHANNEL_ID, open_browser: bool = True, allow_rebind: bool = False):
    """One-time CLI InstalledAppFlow consent -> credentials/channels/<channel_id>/yt_token.json."""
    cid = _normalize_cid(channel_id)
    cs_path = client_secret_path(cid)
    if not os.path.exists(cs_path):
        raise FileNotFoundError(
            f"Missing {cs_path} — download the OAuth client JSON from Google Cloud first"
        )
    flow = InstalledAppFlow.from_client_secrets_file(cs_path, FULL_SCOPES)
    if open_browser:
        creds = flow.run_local_server(
            port=0,
            open_browser=False,
            bind_addr="0.0.0.0",
            access_type="offline",
            prompt="consent",
            include_granted_scopes="false",
            success_message=f"YouTube token verified for channel '{cid}'. You can close this tab.",
        )
    else:
        creds = flow.run_console()
    yt_info = fetch_authenticated_channel_info(creds)
    yt_info["scopes"] = list(creds.scopes or FULL_SCOPES)
    channels.lock_youtube_channel_id(cid, yt_info["id"], yt_info=yt_info, allow_rebind=allow_rebind)
    tp = token_path(cid, for_write=True)
    _write_text_0600(tp, creds.to_json())
    print(f"Token saved to {tp} (locked to {yt_info['id']} — {yt_info['title']})")


def default_metadata(story: dict, duration_s: float) -> dict:
    title = (story.get("youtube", {}) or {}).get("title") or story.get("title", story["story_id"])[:95]
    desc = (story.get("youtube", {}) or {}).get("description") or (
        f"{story.get('title', '')}\n\n"
        "Like, share and subscribe for more.\n\n"
        "#shorts"
    )
    tags = (story.get("youtube", {}) or {}).get("tags") or ["shorts"]
    privacy = (story.get("youtube", {}) or {}).get("privacy", "private")
    return {"title": title, "description": desc, "tags": tags, "privacy": privacy}


def upload_video(
    mp4: str,
    meta: dict,
    thumbnail: str = None,
    channel_id: str = channels.DEFAULT_CHANNEL_ID,
    publish_at: Optional[str] = None,
) -> dict:
    """Resumable upload bound strictly to channel_id's verified YouTube Brand Account."""
    cid = _normalize_cid(channel_id)
    ch = channels.get_channel(cid)
    yd = ch.get("youtube_defaults") or {}

    yt = get_service(cid)

    # Pre-upload identity lock: verify the token actually owns this Studio channel's UC... ID.
    info = fetch_authenticated_channel_info(yt)
    channels.assert_youtube_channel_unique(cid, info["id"])
    expected_uc = str(yd.get("expected_youtube_channel_id") or "").strip()
    if expected_uc and expected_uc != info["id"]:
        raise RuntimeError(
            f"YOUTUBE_CHANNEL_MISMATCH: Studio channel '{cid}' is locked to '{expected_uc}', "
            f"but its token belongs to '{info['id']}' ({info['title']}). Refusing upload."
        )
    if not expected_uc:
        channels.lock_youtube_channel_id(cid, info["id"], yt_info={**info, "scopes": get_token_scopes(cid)})

    category_id = str(meta.get("category_id") or yd.get("category_id") or "27").strip() or "27"
    privacy = str(meta.get("privacy") or yd.get("privacy") or "public").strip().lower() or "public"
    made_for_kids = bool(meta.get("made_for_kids") if "made_for_kids" in meta else yd.get("made_for_kids", False))
    default_lang = str(meta.get("default_language") or yd.get("default_language") or ch.get("language") or "").strip()

    snippet: Dict[str, Any] = {
        "title": meta["title"],
        "description": meta["description"],
        "tags": meta.get("tags") or yd.get("default_tags") or [],
        "categoryId": category_id,
    }
    if default_lang:
        snippet["defaultLanguage"] = default_lang
        snippet["defaultAudioLanguage"] = default_lang

    effective_publish_at = str(publish_at or meta.get("publish_at") or "").strip() or None
    status_body: Dict[str, Any] = {
        "privacyStatus": "private" if effective_publish_at else privacy,
        "selfDeclaredMadeForKids": made_for_kids,
    }
    if effective_publish_at:
        status_body["publishAt"] = effective_publish_at

    body = {
        "snippet": snippet,
        "status": status_body,
    }
    media = MediaFileUpload(mp4, chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(body=body, media_body=media, part="snippet,status")
    res = None
    while res is None:
        status, res = req.next_chunk()
        if status:
            print(f"[youtube:{cid}] upload {int(status.progress() * 100)}%")
    vid = res.get("id")
    url = f"https://youtube.com/watch?v={vid}" if vid else None
    action_word = f"scheduled ({effective_publish_at})" if effective_publish_at else "uploaded"
    print(f"[youtube:{cid}] {action_word}: {url or '(no video id in response)'}")

    if thumbnail and os.path.isfile(thumbnail):
        try:
            thumb_media = MediaFileUpload(thumbnail, mimetype="image/jpeg")
            yt.thumbnails().set(videoId=vid, media_body=thumb_media).execute()
            print(f"[youtube:{cid}] thumbnail set")
        except Exception as e:
            print(f"[youtube:{cid}] thumbnail skipped: {e}")
    out = {"id": vid, "url": url, "channel_id": cid, "youtube_channel_id": info["id"]}
    if effective_publish_at:
        out["scheduled_at"] = effective_publish_at
        out["status"] = "scheduled"
    return out


def extract_youtube_video_id(url: str) -> Optional[str]:
    m = _YT_VIDEO_ID_RE.search(str(url or ""))
    return m.group(1) if m else None


def post_youtube_comment(
    video_id: str,
    text: str,
    channel_id: str = channels.DEFAULT_CHANNEL_ID,
    *,
    service: Any = None,
) -> Dict[str, Any]:
    """Post a top-level YouTube comment via Data API v3, verify by read-back, and return PIN_MANUAL_REQUIRED."""
    cid = _normalize_cid(channel_id)
    vid = str(video_id or "").strip()
    cleaned_text = str(text or "").strip()
    if not vid:
        raise channels.ChannelError("NOT_PUBLISHED", "Missing YouTube video_id.", status_code=409)
    if not cleaned_text or len(cleaned_text) > 10000:
        raise channels.ChannelError(
            "INVALID_TEXT",
            "Comment text must be non-empty and at most 10000 characters.",
            status_code=400,
        )

    if service is None and not has_comments_scope(cid):
        raise channels.ChannelError(
            "YOUTUBE_SCOPE_MISSING",
            (
                f"Channel '{cid}' YouTube token lacks '{COMMENTS_SCOPE}'. "
                f"Re-authorize in Settings or run: python3 youtube_upload.py --channel {cid} --auth"
            ),
            status_code=403,
            extra={"required_scope": COMMENTS_SCOPE, "channel_id": cid},
        )

    yt = service if service is not None else get_service(cid)
    info = fetch_authenticated_channel_info(yt)
    channels.assert_youtube_channel_unique(cid, info["id"])
    ch = channels.get_channel(cid)
    expected_uc = str((ch.get("youtube_defaults") or {}).get("expected_youtube_channel_id") or "").strip()
    if expected_uc and expected_uc != info["id"]:
        raise channels.ChannelError(
            "YOUTUBE_CHANNEL_MISMATCH",
            (
                f"Studio channel '{cid}' is locked to YouTube channel '{expected_uc}', "
                f"but token belongs to '{info['id']}' ({info['title']}). Refusing to post comment."
            ),
            status_code=409,
            extra={"expected": expected_uc, "actual": info["id"]},
        )

    insert_res = yt.commentThreads().insert(
        part="snippet",
        body={
            "snippet": {
                "videoId": vid,
                "topLevelComment": {
                    "snippet": {
                        "textOriginal": cleaned_text,
                    }
                },
            }
        },
    ).execute()

    thread_id = str((insert_res or {}).get("id") or "").strip()
    top = ((insert_res or {}).get("snippet") or {}).get("topLevelComment") or {}
    comment_id = str(top.get("id") or "").strip()
    comment_url = f"https://www.youtube.com/watch?v={vid}&lc={comment_id}" if comment_id else ""
    partial_receipt: Dict[str, Any] = {
        "id": comment_id,
        "thread_id": thread_id,
        "video_id": vid,
        "channel_id": cid,
        "youtube_channel_id": info["id"],
        "url": comment_url,
        "verified": False,
        "pinned": False,
        "pin_status": "PIN_MANUAL_REQUIRED",
    }

    if not comment_id:
        raise channels.ChannelError(
            "PUBLISH_UNVERIFIED",
            "YouTube commentThreads.insert did not return a topLevelComment id.",
            status_code=502,
            extra={"receipt": partial_receipt},
        )

    # Read back comment to verify it exists on the expected video and belongs to this channel.
    readback_snip: Optional[Dict[str, Any]] = None
    readback_vid = ""
    try:
        cres = yt.comments().list(part="snippet", id=comment_id).execute()
        citems = (cres or {}).get("items") or []
        if citems:
            readback_snip = (citems[0] or {}).get("snippet") or {}
            readback_vid = str(readback_snip.get("videoId") or "").strip()
    except Exception:
        readback_snip = None

    if (readback_snip is None or not readback_vid) and thread_id:
        try:
            tres = yt.commentThreads().list(part="snippet", id=thread_id).execute()
            titems = (tres or {}).get("items") or []
            if titems:
                tsnip = (titems[0] or {}).get("snippet") or {}
                t_vid = str(tsnip.get("videoId") or "").strip()
                t_comment_snip = ((tsnip.get("topLevelComment") or {}).get("snippet")) or {}
                if not t_vid:
                    t_vid = str(t_comment_snip.get("videoId") or "").strip()
                if t_vid:
                    readback_vid = t_vid
                if t_comment_snip:
                    readback_snip = t_comment_snip
        except Exception:
            if readback_snip is None:
                readback_snip = None

    if readback_snip is None:
        raise channels.ChannelError(
            "PUBLISH_UNVERIFIED",
            f"YouTube comment '{comment_id}' could not be read back for verification on video '{vid}'.",
            status_code=502,
            extra={"receipt": partial_receipt},
        )

    rb_author_uc = str(((readback_snip.get("authorChannelId") or {}).get("value")) or "").strip()
    if (readback_vid and readback_vid != vid) or (rb_author_uc and rb_author_uc != info["id"]):
        raise channels.ChannelError(
            "PUBLISH_UNVERIFIED",
            (
                f"YouTube comment read-back mismatch for '{comment_id}': "
                f"videoId={readback_vid!r} (expected {vid!r}), author={rb_author_uc!r} (expected {info['id']!r})."
            ),
            status_code=502,
            extra={"receipt": partial_receipt},
        )
    if not readback_vid or not rb_author_uc:
        raise channels.ChannelError(
            "PUBLISH_UNVERIFIED",
            f"YouTube comment read-back for '{comment_id}' omitted videoId or authorChannelId.",
            status_code=502,
            extra={"receipt": partial_receipt},
        )

    return {
        "id": comment_id,
        "thread_id": thread_id,
        "video_id": vid,
        "channel_id": cid,
        "youtube_channel_id": info["id"],
        "url": comment_url,
        "verified": True,
        "pinned": False,
        "pin_status": "PIN_MANUAL_REQUIRED",
    }


def sync_channel_youtube_stats(
    channel_id: str = channels.DEFAULT_CHANNEL_ID,
    *,
    reels_dir: Optional[str] = None,
    days: int = 28,
) -> Dict[str, Any]:
    """Batch-sync YouTube video statistics (and 28d Analytics summary if scope is granted)."""
    cid = _normalize_cid(channel_id)
    yt = get_service(cid)
    info = fetch_authenticated_channel_info(yt)
    channels.assert_youtube_channel_unique(cid, info["id"])
    ch = channels.get_channel(cid)
    expected_uc = str((ch.get("youtube_defaults") or {}).get("expected_youtube_channel_id") or "").strip()
    if expected_uc and expected_uc != info["id"]:
        raise channels.ChannelError(
            "YOUTUBE_CHANNEL_MISMATCH",
            f"Studio channel '{cid}' is locked to '{expected_uc}', but token belongs to '{info['id']}'.",
            status_code=409,
        )
    channels.lock_youtube_channel_id(cid, info["id"], yt_info={**info, "scopes": get_token_scopes(cid)})

    rroot = reels_dir or os.path.join(SCRIPT_DIR, "data", "reels")
    vid_to_paths: Dict[str, List[str]] = {}
    if os.path.isdir(rroot):
        for entry in sorted(os.listdir(rroot)):
            mpath = os.path.join(rroot, entry, "metadata.json")
            if not os.path.isfile(mpath):
                continue
            try:
                m = json.load(open(mpath, "r", encoding="utf-8"))
            except Exception:
                continue
            mcid = str(m.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
            if mcid != cid:
                continue
            vid = extract_youtube_video_id(m.get("youtube_url") or "")
            if vid:
                vid_to_paths.setdefault(vid, []).append(mpath)

    all_vids = list(vid_to_paths.keys())
    updated_reels = 0
    total_views = 0
    video_stats: List[Dict[str, Any]] = []
    for i in range(0, len(all_vids), 50):
        batch = all_vids[i : i + 50]
        resp = yt.videos().list(part="statistics", id=",".join(batch)).execute()
        for item in resp.get("items") or []:
            vid = str(item.get("id") or "")
            st = item.get("statistics") or {}
            views = int(st.get("viewCount") or 0)
            likes = int(st.get("likeCount") or 0)
            comments = int(st.get("commentCount") or 0)
            total_views += views
            video_stats.append({"video_id": vid, "views": views, "likes": likes, "comments": comments})
            for mpath in vid_to_paths.get(vid, []):
                try:
                    m = json.load(open(mpath, "r", encoding="utf-8"))
                    m["youtube_views"] = views
                    m["youtube_likes"] = likes
                    m["youtube_comments"] = comments
                    m["views"] = max(int(m.get("views") or 0), views)
                    tmp = f"{mpath}.tmp-{os.getpid()}"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(m, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, mpath)
                    updated_reels += 1
                except Exception:
                    continue

    analytics_summary: Optional[Dict[str, Any]] = None
    analytics_error: Optional[str] = None
    if has_analytics_scope(cid):
        try:
            yta = get_analytics_service(cid)
            end_d = datetime.now(timezone.utc).date()
            start_d = end_d - timedelta(days=max(1, min(365, int(days))))
            ares = yta.reports().query(
                ids="channel==MINE",
                startDate=start_d.isoformat(),
                endDate=end_d.isoformat(),
                metrics="views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
            ).execute()
            rows = ares.get("rows") or []
            if rows and len(rows[0]) >= 4:
                analytics_summary = {
                    "window_days": days,
                    "start_date": start_d.isoformat(),
                    "end_date": end_d.isoformat(),
                    "views": rows[0][0],
                    "estimated_minutes_watched": rows[0][1],
                    "average_view_duration_sec": rows[0][2],
                    "subscribers_gained": rows[0][3],
                }
        except Exception as exc:
            analytics_error = str(exc)

    return {
        "status": "ok",
        "channel_id": cid,
        "youtube_channel": info,
        "reels_synced": updated_reels,
        "videos_checked": len(video_stats),
        "total_synced_video_views": total_views,
        "has_analytics_scope": has_analytics_scope(cid),
        "analytics_summary": analytics_summary,
        "analytics_error": analytics_error,
    }


def deliver_youtube(
    mp4: str,
    story: dict,
    duration_s: float,
    thumbnail: str = None,
    channel_id: str = channels.DEFAULT_CHANNEL_ID,
) -> dict:
    if not has_credentials(channel_id):
        print(f"[youtube:{channel_id}] skipped (no yt_token.json — run: python3 youtube_upload.py --channel {channel_id} --auth)")
        return {"url": None, "skipped": True}
    meta = default_metadata(story, duration_s)
    return upload_video(mp4, meta, thumbnail, channel_id=channel_id)


def reschedule_video(
    video_id_or_url: str,
    publish_at_rfc3339: str,
    *,
    channel_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Reschedule a private/scheduled YouTube video via Data API v3 (API only)."""
    vid = extract_youtube_video_id(video_id_or_url) or str(video_id_or_url or "").strip()
    if not vid:
        raise ValueError(f"Could not extract YouTube video ID from {video_id_or_url!r}.")
    yt = get_service(channel_id)
    cur = yt.videos().list(part="status", id=vid).execute()
    items = cur.get("items") or []
    if not items:
        raise FileNotFoundError(f"YouTube video '{vid}' not found.")
    status = dict(items[0].get("status") or {})
    status["privacyStatus"] = "private"
    status["publishAt"] = publish_at_rfc3339
    res = yt.videos().update(part="status", body={"id": vid, "status": status}).execute()
    return {
        "video_id": vid,
        "via": "api",
        "publish_at": (res.get("status") or {}).get("publishAt", publish_at_rfc3339),
        "privacy_status": (res.get("status") or {}).get("privacyStatus", "private"),
    }


def delete_video(
    video_id_or_url: str,
    *,
    channel_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Delete a YouTube video via Data API v3 (API only)."""
    vid = extract_youtube_video_id(video_id_or_url) or str(video_id_or_url or "").strip()
    if not vid:
        raise ValueError(f"Could not extract YouTube video ID from {video_id_or_url!r}.")
    yt = get_service(channel_id)
    yt.videos().delete(id=vid).execute()
    return {"video_id": vid, "via": "api", "deleted": True}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", default=channels.DEFAULT_CHANNEL_ID, help="Studio channel ID (default: taaraf)")
    ap.add_argument("--auth", action="store_true", help="One-time OAuth consent for --channel")
    ap.add_argument("--rebind", action="store_true", help="Allow rebinding an already-locked UC... YouTube channel ID")
    ap.add_argument("--verify", action="store_true", help="Verify saved token against YouTube API")
    ap.add_argument("--sync-stats", action="store_true", help="Sync video stats and analytics summary")
    args = ap.parse_args()
    if args.auth:
        run_auth(channel_id=args.channel, allow_rebind=args.rebind)
    elif args.verify:
        print(json.dumps(verify_channel_token(args.channel), ensure_ascii=False, indent=2))
    elif args.sync_stats:
        print(json.dumps(sync_channel_youtube_stats(args.channel), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(get_auth_status(args.channel), ensure_ascii=False, indent=2))
