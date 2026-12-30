"""Clean Publisher-Only reel store & temporary media ingestion.

Each reel directory ``data/reels/<reel_id>/`` retains ONLY:
  - ``metadata.json`` (clean schema: cover, platform URLs, schedule, stats)
  - cover image (e.g. ``cover.jpg`` / ``cover.png`` / ``cover.webp``)
  - optional ``social_items.json`` (comments/social drafts)
  - temporary ``.ig_scheduled.mp4`` ONLY while an Instagram reel is waiting
    for its scheduled publish time (deleted immediately once published).

All other uploaded/downloaded videos are deleted immediately after upload.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import channels

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REELS_DIR = os.path.join(BASE_DIR, "data", "reels")
PUBLIC_TMP_DIR = os.path.join(BASE_DIR, "data", "public_tmp")

_REEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_SAFE_COVER_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_SAFE_VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".webm", ".mkv")
_IG_PENDING_FILENAME = ".ig_scheduled.mp4"

MAX_VIDEO_BYTES = int(os.environ.get("REELS_MAX_UPLOAD_BYTES", str(512 * 1024 * 1024)))
MAX_COVER_BYTES = int(os.environ.get("REELS_MAX_COVER_BYTES", str(25 * 1024 * 1024)))

# Allowed base directories for local-path video/cover ingestion (never credentials or .env).
_DEFAULT_ALLOWED_LOCAL_ROOTS = [
    "/tmp",
    "/media",
    os.path.join(BASE_DIR, "data", "public_tmp"),
    os.path.expanduser("~"),
]
_FORBIDDEN_LOCAL_PREFIXES = (
    os.path.join(BASE_DIR, "credentials"),
    os.path.join(BASE_DIR, ".env"),
    os.path.join(BASE_DIR, "data", "api_keys.json"),
    os.path.join(BASE_DIR, "data", "oauth"),
    "/etc",
    "/proc",
    "/sys",
    "/root",
)

PLATFORM_URL_KEYS = {
    "youtube": "youtube_url",
    "facebook": "facebook_url",
    "instagram": "instagram_url",
    "tiktok": "tiktok_url",
}

_LOCK = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize_reel_id(raw: str) -> str:
    rid = str(raw or "").strip()
    if not rid or ".." in rid or "/" in rid or "\\" in rid or not _REEL_ID_RE.match(rid):
        raise ValueError(f"Invalid reel_id: {raw!r}")
    return rid


def generate_reel_id(prefix: str = "reel") -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{ts}_{secrets.token_hex(3)}"


def reel_dir(reel_id: str) -> str:
    rid = sanitize_reel_id(reel_id)
    d = os.path.realpath(os.path.join(REELS_DIR, rid))
    root = os.path.realpath(REELS_DIR)
    if not d.startswith(root + os.sep):
        raise ValueError(f"Invalid reel_id path: {reel_id!r}")
    return d


def ig_pending_video_path(reel_id: str) -> str:
    return os.path.join(reel_dir(reel_id), _IG_PENDING_FILENAME)


def find_cover(reel_id: str) -> Optional[str]:
    rdir = reel_dir(reel_id)
    if not os.path.isdir(rdir):
        return None
    for prefix in ("cover", "thumb", "post"):
        for ext in _SAFE_COVER_EXTS:
            p = os.path.join(rdir, f"{prefix}{ext}")
            if os.path.isfile(p):
                return f"{prefix}{ext}"
    return None


def clean_metadata(raw: Dict[str, Any], reel_id: str) -> Dict[str, Any]:
    """Normalize any legacy or new metadata dict into the strict Publisher-Only schema."""
    cid = str(raw.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    fmt = str(raw.get("format") or "reel").strip().lower()
    if fmt not in ("reel", "long"):
        fmt = "reel"

    yt_url = str(raw.get("youtube_url") or "").strip()
    fb_url = str(raw.get("facebook_url") or "").strip()
    ig_url = str(raw.get("instagram_url") or "").strip()
    tt_url = str(raw.get("tiktok_url") or "").strip()

    cover_file = str(raw.get("cover_file") or "").strip() or (find_cover(reel_id) or "")
    has_any_url = bool(yt_url or fb_url or ig_url or tt_url)
    scheduled_at = str(raw.get("scheduled_at") or "").strip() or None
    pending_ig = bool(raw.get("pending_ig_video")) and os.path.isfile(ig_pending_video_path(reel_id))

    status = str(raw.get("status") or "").strip().lower()
    if status not in ("published", "scheduled", "partial", "failed", "pending"):
        if pending_ig or (scheduled_at and not has_any_url):
            status = "scheduled"
        elif has_any_url:
            status = "published"
        else:
            status = "pending"

    hashtags = raw.get("hashtags")
    if isinstance(hashtags, str):
        hashtags = [t.strip() for t in hashtags.split() if t.strip()]
    elif not isinstance(hashtags, list):
        hashtags = []
    else:
        hashtags = [str(t).strip() for t in hashtags if str(t).strip()]

    return {
        "reel_id": reel_id,
        "channel_id": cid,
        "format": fmt,
        "title": str(raw.get("title") or reel_id).strip(),
        "description": str(raw.get("description") or "").strip(),
        "hashtags": hashtags,
        "status": status,
        "created_at": str(raw.get("created_at") or now_iso()),
        "updated_at": str(raw.get("updated_at") or now_iso()),
        "scheduled_at": scheduled_at,
        "published_at": str(raw.get("published_at") or "").strip() or None,
        "cover_file": cover_file or None,
        "cover_url": f"/reels/files/{reel_id}/{cover_file}" if cover_file else None,
        "youtube_url": yt_url or None,
        "facebook_url": fb_url or None,
        "instagram_url": ig_url or None,
        "tiktok_url": tt_url or None,
        "views": raw.get("views"),
        "youtube_views": raw.get("youtube_views"),
        "youtube_likes": raw.get("youtube_likes"),
        "youtube_comments": raw.get("youtube_comments"),
        "youtube_stats_updated_at": raw.get("youtube_stats_updated_at"),
        "pending_ig_video": pending_ig,
        "ig_scheduled_at": str(raw.get("ig_scheduled_at") or "").strip() or None,
        "ig_caption": str(raw.get("ig_caption") or "").strip() or None,
        "last_error": str(raw.get("last_error") or "").strip() or None,
        "publish_results": raw.get("publish_results") if isinstance(raw.get("publish_results"), dict) else {},
    }


def _atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{secrets.token_hex(3)}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def read_reel(reel_id: str) -> Dict[str, Any]:
    rid = sanitize_reel_id(reel_id)
    mpath = os.path.join(reel_dir(rid), "metadata.json")
    if not os.path.isfile(mpath):
        raise FileNotFoundError(f"Reel '{rid}' not found.")
    with open(mpath, "r", encoding="utf-8") as f:
        raw = json.load(f) or {}
    return clean_metadata(raw, rid)


def save_reel(meta: Dict[str, Any]) -> Dict[str, Any]:
    rid = sanitize_reel_id(str(meta.get("reel_id") or ""))
    rdir = reel_dir(rid)
    os.makedirs(rdir, exist_ok=True)
    meta["updated_at"] = now_iso()
    cleaned = clean_metadata(meta, rid)
    _atomic_write_json(os.path.join(rdir, "metadata.json"), cleaned)
    return cleaned


def list_reels(
    *,
    channel_id: Optional[str] = None,
    allowed_channels: Optional[List[str]] = None,
    status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    if not os.path.isdir(REELS_DIR):
        return []
    cid_filter = str(channel_id or "").strip().lower() or None
    st_filter = str(status or "").strip().lower() or None
    allow_set = {c.strip().lower() for c in allowed_channels} if allowed_channels is not None else None

    out: List[Dict[str, Any]] = []
    for entry in os.listdir(REELS_DIR):
        if not _REEL_ID_RE.match(entry):
            continue
        mpath = os.path.join(REELS_DIR, entry, "metadata.json")
        if not os.path.isfile(mpath):
            continue
        try:
            with open(mpath, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            item = clean_metadata(raw, entry)
        except Exception:
            continue
        if allow_set is not None and item["channel_id"] not in allow_set:
            continue
        if cid_filter and item["channel_id"] != cid_filter:
            continue
        if st_filter and item["status"] != st_filter:
            continue
        out.append(item)

    out.sort(key=lambda r: r.get("updated_at") or r.get("created_at") or "", reverse=True)
    return out


def delete_reel_dir(reel_id: str) -> bool:
    rdir = reel_dir(reel_id)
    if not os.path.isdir(rdir):
        return False
    shutil.rmtree(rdir, ignore_errors=False)
    return True


def remove_pending_ig_video(reel_id: str) -> bool:
    p = ig_pending_video_path(reel_id)
    if os.path.isfile(p):
        try:
            os.remove(p)
            return True
        except OSError:
            return False
    return False


def clear_platform_url(reel_id: str, platform: str) -> Dict[str, Any]:
    meta = read_reel(reel_id)
    key = PLATFORM_URL_KEYS.get(platform)
    if key:
        meta[key] = None
    if platform == "instagram" and meta.get("pending_ig_video"):
        remove_pending_ig_video(reel_id)
        meta["pending_ig_video"] = False
        meta["ig_scheduled_at"] = None
        meta["ig_caption"] = None
    if isinstance(meta.get("publish_results"), dict):
        meta["publish_results"].pop(platform, None)
    return save_reel(meta)


def has_any_platform_url(meta: Dict[str, Any]) -> bool:
    return any(bool(meta.get(k)) for k in PLATFORM_URL_KEYS.values())


# ------------------------------------------------------------------ Media Ingestion


def _is_safe_remote_url(url: str) -> Tuple[bool, str]:
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False, "Only http:// and https:// URLs are allowed."
    host = parsed.hostname
    if not host:
        return False, "URL is missing hostname."
    if host.lower() in ("localhost", "localhost.localdomain"):
        return False, "Loopback URLs are forbidden."
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        return False, f"Cannot resolve hostname '{host}': {exc}"
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False, f"Refusing to download from non-public IP address ({ip_str})."
    return True, ""


def download_url_to_temp(url: str, *, allowed_exts: Tuple[str, ...], max_bytes: int) -> str:
    ok, reason = _is_safe_remote_url(url)
    if not ok:
        raise ValueError(f"Unsafe URL: {reason}")
    parsed = urllib.parse.urlsplit(url)
    ext = os.path.splitext(parsed.path)[1].lower()
    if ext not in allowed_exts:
        ext = allowed_exts[0]
    fd, tmp_path = tempfile.mkstemp(prefix="rsk_dl_", suffix=ext)
    os.close(fd)
    total = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "reels-studio-publisher/2.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_path, "wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Downloaded file exceeds max size ({max_bytes} bytes).")
                out.write(chunk)
        if total == 0:
            raise ValueError("Downloaded file is empty.")
        return tmp_path
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def validate_local_path(raw_path: str, *, allowed_exts: Tuple[str, ...], max_bytes: int) -> str:
    p = os.path.realpath(os.path.expanduser(str(raw_path or "").strip()))
    if not p or not os.path.isfile(p):
        raise FileNotFoundError(f"Local file not found: {raw_path}")
    for forbidden in _FORBIDDEN_LOCAL_PREFIXES:
        fp = os.path.realpath(forbidden)
        if p == fp or p.startswith(fp + os.sep):
            raise PermissionError(f"Access to local path is forbidden: {raw_path}")
    extra_roots = [r.strip() for r in (os.environ.get("REELS_ALLOWED_LOCAL_ROOTS") or "").split(":") if r.strip()]
    roots = [os.path.realpath(r) for r in (_DEFAULT_ALLOWED_LOCAL_ROOTS + extra_roots)]
    if not any(p == r or p.startswith(r + os.sep) for r in roots):
        raise PermissionError(f"Local path is outside allowed roots: {raw_path}")
    ext = os.path.splitext(p)[1].lower()
    if ext not in allowed_exts:
        raise ValueError(f"Unsupported file extension '{ext}'. Allowed: {', '.join(allowed_exts)}")
    size = os.path.getsize(p)
    if size <= 0:
        raise ValueError("Local file is empty.")
    if size > max_bytes:
        raise ValueError(f"Local file exceeds max size ({max_bytes} bytes).")
    return p


def copy_to_temp(src_path: str, *, suffix: str = ".mp4") -> str:
    fd, tmp_path = tempfile.mkstemp(prefix="rsk_vid_", suffix=suffix)
    os.close(fd)
    shutil.copy2(src_path, tmp_path)
    return tmp_path


COVER_MAX_WIDTH = int(os.environ.get("REELS_COVER_MAX_WIDTH", "720"))
COVER_WEBP_QUALITY = int(os.environ.get("REELS_COVER_WEBP_QUALITY", "80"))


def compress_cover_to_webp(
    src_path: str,
    dest_path: str,
    *,
    max_width: int = COVER_MAX_WIDTH,
    quality: int = COVER_WEBP_QUALITY,
) -> bool:
    """Compress & resize a cover image to a lightweight WebP for fast webapp loading.

    Returns True if WebP compression succeeded, False if it fell back to copying.
    """
    try:
        from PIL import Image, ImageOps

        with Image.open(src_path) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            if max_width > 0 and im.width > max_width:
                new_h = max(1, int(round(im.height * (max_width / float(im.width)))))
                im = im.resize((max_width, new_h), Image.Resampling.LANCZOS)
            tmp = f"{dest_path}.tmp-{os.getpid()}"
            im.save(tmp, format="WEBP", quality=quality, method=6)
            os.replace(tmp, dest_path)
            return True
    except Exception:
        return False


def save_cover_file(reel_id: str, src_path: str, *, original_filename: str = "") -> str:
    rdir = reel_dir(reel_id)
    os.makedirs(rdir, exist_ok=True)
    webp_name = "cover.webp"
    webp_dest = os.path.join(rdir, webp_name)
    tmp_webp = f"{webp_dest}.new-{os.getpid()}"
    compressed = compress_cover_to_webp(src_path, tmp_webp)

    if compressed and os.path.isfile(tmp_webp):
        dest_name = webp_name
        dest_final = webp_dest
        os.replace(tmp_webp, dest_final)
    else:
        if os.path.exists(tmp_webp):
            os.remove(tmp_webp)
        ext = os.path.splitext(original_filename or src_path)[1].lower()
        if ext not in _SAFE_COVER_EXTS:
            ext = ".jpg"
        dest_name = f"cover{ext}"
        dest_final = os.path.join(rdir, dest_name)
        if os.path.realpath(src_path) != os.path.realpath(dest_final):
            shutil.copy2(src_path, dest_final)

    # Remove old cover variants ONLY AFTER the new cover is safely in place
    for prefix in ("cover", "thumb", "post"):
        for old_ext in _SAFE_COVER_EXTS:
            old_p = os.path.join(rdir, f"{prefix}{old_ext}")
            if os.path.realpath(old_p) != os.path.realpath(dest_final) and os.path.isfile(old_p):
                try:
                    os.remove(old_p)
                except OSError:
                    pass
    return dest_name


def save_pending_ig_video(reel_id: str, src_video_path: str) -> str:
    rdir = reel_dir(reel_id)
    os.makedirs(rdir, exist_ok=True)
    dest = ig_pending_video_path(reel_id)
    tmp = f"{dest}.tmp-{os.getpid()}"
    shutil.copy2(src_video_path, tmp)
    os.replace(tmp, dest)
    return dest


def resolve_video_source(
    *,
    uploaded_temp_path: Optional[str] = None,
    video_url: Optional[str] = None,
    local_path: Optional[str] = None,
) -> Tuple[str, bool]:
    """Return (video_path, should_delete_after_upload)."""
    if uploaded_temp_path:
        return uploaded_temp_path, True
    if video_url and str(video_url).strip():
        return download_url_to_temp(
            str(video_url).strip(),
            allowed_exts=_SAFE_VIDEO_EXTS,
            max_bytes=MAX_VIDEO_BYTES,
        ), True
    if local_path and str(local_path).strip():
        validated = validate_local_path(
            str(local_path).strip(),
            allowed_exts=_SAFE_VIDEO_EXTS,
            max_bytes=MAX_VIDEO_BYTES,
        )
        return copy_to_temp(validated, suffix=os.path.splitext(validated)[1].lower() or ".mp4"), True
    raise ValueError("Provide a video via multipart upload, video_url, or local_path.")
