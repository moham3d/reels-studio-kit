"""Meta (Facebook Page & Instagram Business) Graph API Publisher.

Reads permanent System User / Page credentials from:
  /home/ubuntu/reels-studio-kit/credentials/meta_token.json

Supports:
  - Facebook Page Reels (POST /{page_id}/video_reels -> rupload -> finish)
  - Facebook Page Long Videos (POST graph-video.facebook.com/{page_id}/videos)
  - Facebook Page Photos / Teasers (POST /{page_id}/photos)
  - Instagram Business Reels (POST /{ig_user_id}/media -> poll -> media_publish,
    staging local MP4s temporarily to /var/www/html/uploads/ -> https://digitexc.com/uploads/)
"""

import argparse
import hashlib
import hmac
import json
import os
import shutil
import time
from typing import Optional
import urllib.error
import urllib.parse
import urllib.request
import uuid

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
META_TOKEN_PATH = os.path.join(SCRIPT_DIR, "credentials", "meta_token.json")
REELS_DIR = os.path.join(SCRIPT_DIR, "data", "reels")
PUBLIC_UPLOAD_DIR = os.path.join(SCRIPT_DIR, "data", "public_tmp")
PUBLIC_BASE_URL = (os.environ.get("REELS_PUBLIC_BASE_URL") or "https://co.undo.it").rstrip("/") + "/reels/public-tmp"
GRAPH_VER = "v21.0"


def meta_token_path(channel_id: str = "taaraf") -> str:
    cid = str(channel_id or "taaraf").strip().lower() or "taaraf"
    per_ch = os.path.join(SCRIPT_DIR, "credentials", "channels", cid, "meta_token.json")
    if os.path.isfile(per_ch):
        return per_ch
    # Legacy fallback strictly for 'taaraf' only — never expose Taaraf's Meta token to another channel.
    if cid == "taaraf" and os.path.isfile(META_TOKEN_PATH):
        return META_TOKEN_PATH
    return per_ch


def load_creds(channel_id: str = "taaraf") -> dict:
    tp = meta_token_path(channel_id)
    if not os.path.isfile(tp):
        raise FileNotFoundError(f"Missing {tp}")
    with open(tp, "r", encoding="utf-8") as f:
        return json.load(f)


def _app_secret(creds: Optional[dict] = None) -> str:
    sec = (creds or {}).get("app_secret") or os.environ.get("META_APP_SECRET") or ""
    return str(sec).strip()


def _appsecret_proof(token: str, secret: str) -> str:
    if not token or not secret:
        return ""
    return hmac.new(secret.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def _graph_req(url: str, data: dict = None, method: str = None, app_secret: Optional[str] = None) -> dict:
    secret = (app_secret if app_secret is not None else "").strip()
    if not secret:
        try:
            secret = _app_secret(load_creds())
        except Exception:
            secret = _app_secret(None)

    req_url = url
    req_data = dict(data) if data is not None else None
    if secret:
        token = ""
        if req_data and req_data.get("access_token"):
            token = str(req_data["access_token"])
            if "appsecret_proof" not in req_data:
                req_data["appsecret_proof"] = _appsecret_proof(token, secret)
        else:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(req_url).query)
            if qs.get("access_token") and "appsecret_proof" not in qs:
                token = str(qs["access_token"][0])
                sep = "&" if "?" in req_url else "?"
                req_url = f"{req_url}{sep}appsecret_proof={_appsecret_proof(token, secret)}"

    encoded = urllib.parse.urlencode(req_data).encode("utf-8") if req_data is not None else None
    req = urllib.request.Request(req_url, data=encoded, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Graph API {e.code}: {body}") from e


def check_connection(channel_id: str = "taaraf") -> dict:
    c = load_creds(channel_id)
    sec = _app_secret(c)
    page = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{c['page_id']}?fields=id,name,followers_count&access_token={c['page_access_token']}",
        app_secret=sec,
    )
    ig = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{c['ig_user_id']}?fields=id,username,followers_count&access_token={c['system_user_token']}",
        app_secret=sec,
    )
    return {"channel_id": channel_id, "page": page, "instagram": ig}


def upload_facebook_reel(mp4_path: str, description: str, scheduled_ts: int = None, channel_id: str = "taaraf") -> dict:
    """Upload a 9:16 Reel to Facebook Page via Reels Publishing API."""
    c = load_creds(channel_id)
    sec = _app_secret(c)
    pid = c["page_id"]
    ptok = c["page_access_token"]
    fsize = os.path.getsize(mp4_path)

    # 1. Start upload session
    start_res = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{pid}/video_reels",
        data={"upload_phase": "start", "access_token": ptok},
        app_secret=sec,
    )
    video_id = start_res["video_id"]
    upload_url = start_res.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH_VER}/{video_id}"

    # 2. Binary upload
    with open(mp4_path, "rb") as f:
        raw = f.read()
    req = urllib.request.Request(
        upload_url,
        data=raw,
        headers={
            "Authorization": f"OAuth {ptok}",
            "offset": "0",
            "file_size": str(fsize),
            "Content-Type": "application/octet-stream",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        up_res = json.loads(resp.read().decode("utf-8"))
    if not up_res.get("success", True):
        raise RuntimeError(f"FB Reel upload failed: {up_res}")

    # 3. Finish & publish/schedule
    fin_data = {
        "upload_phase": "finish",
        "video_id": video_id,
        "description": description[:2200],
        "access_token": ptok,
    }
    if scheduled_ts:
        fin_data["video_state"] = "SCHEDULED"
        fin_data["scheduled_publish_time"] = str(int(scheduled_ts))
    else:
        fin_data["video_state"] = "PUBLISHED"

    fin_res = _graph_req(f"https://graph.facebook.com/{GRAPH_VER}/{pid}/video_reels", data=fin_data, app_secret=sec)
    return {"video_id": video_id, "url": f"https://www.facebook.com/reel/{video_id}", "response": fin_res}


def upload_facebook_video(mp4_path: str, title: str, description: str, scheduled_ts: int = None, channel_id: str = "taaraf") -> dict:
    """Upload a standard (16:9 long) video to Facebook Page using multipart upload."""
    import mimetypes
    c = load_creds(channel_id)
    pid = c["page_id"]
    ptok = c["page_access_token"]
    boundary = f"----MetaBoundary{uuid.uuid4().hex}"

    fields = {
        "access_token": ptok,
        "title": title[:255],
        "description": description[:5000],
    }
    secret = _app_secret(c)
    if secret:
        fields["appsecret_proof"] = _appsecret_proof(ptok, secret)
    if scheduled_ts:
        fields["published"] = "false"
        fields["scheduled_publish_time"] = str(int(scheduled_ts))

    parts = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))

    fname = os.path.basename(mp4_path)
    ctype = mimetypes.guess_type(mp4_path)[0] or "video/mp4"
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"source\"; filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n".encode("utf-8")
    )
    with open(mp4_path, "rb") as f:
        parts.append(f.read())
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        f"https://graph-video.facebook.com/{GRAPH_VER}/{pid}/videos",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    vid = res.get("id", "")
    return {"video_id": vid, "url": f"https://www.facebook.com/{pid}/videos/{vid}" if vid else "", "response": res}


def is_ig_compliant_mp4(path: str) -> bool:
    """Return True if path is already H.264 yuv420p <=6.3Mbps with 48kHz stereo AAC."""
    if not path or not os.path.isfile(path):
        return False
    import subprocess
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", path,
            ],
            text=True,
            timeout=20,
        )
        info = json.loads(out)
        fmt = info.get("format") or {}
        bitrate = int(fmt.get("bit_rate") or 0)
        if bitrate <= 0 or bitrate > 6_300_000:
            return False
        streams = info.get("streams") or []
        vs = next((s for s in streams if s.get("codec_type") == "video"), None)
        aus = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not vs or not aus:
            return False
        if vs.get("codec_name") != "h264" or vs.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
            return False
        if aus.get("codec_name") != "aac":
            return False
        if str(aus.get("sample_rate") or "") != "48000":
            return False
        if int(aus.get("channels") or 0) > 2:
            return False
        return True
    except Exception:
        return False


def _probe_video_fps(video_path: str) -> float:
    import subprocess
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=r_frame_rate",
                "-of", "default=noprint_wrappers=1:nokey=1", video_path,
            ],
            capture_output=True, text=True, timeout=10,
        )
        raw = (out.stdout or "").strip()
        if "/" in raw:
            num, den = raw.split("/", 1)
            d = float(den)
            return round(float(num) / d, 3) if d > 0 else 0.0
        return round(float(raw), 3) if raw else 0.0
    except Exception:
        return 0.0


def ensure_publish_copy(src_path: str, dst_path: str, *, force: bool = False) -> dict:
    """Create or reuse a compressed, Instagram-ready publish copy (final.publish.mp4)."""
    import subprocess

    env_maxrate = (os.environ.get("REELS_PUBLISH_MAXRATE") or "").strip()
    encoder = (os.environ.get("REELS_PUBLISH_ENCODER") or "libx264").strip()
    preset = (os.environ.get("REELS_PUBLISH_PRESET") or "veryfast").strip()
    crf = (os.environ.get("REELS_PUBLISH_CRF") or "23").strip()
    audio_br = (os.environ.get("REELS_PUBLISH_AUDIO_BITRATE") or "128k").strip()

    src_bytes = os.path.getsize(src_path)
    if (
        not force
        and os.path.isfile(dst_path)
        and os.path.getsize(dst_path) > 0
        and os.path.getmtime(dst_path) >= os.path.getmtime(src_path)
        and is_ig_compliant_mp4(dst_path)
    ):
        return {
            "path": dst_path,
            "source_bytes": src_bytes,
            "publish_bytes": os.path.getsize(dst_path),
            "encode_sec": 0.0,
            "reused": True,
            "encoder": encoder,
            "crf": crf,
            "maxrate": env_maxrate or "6M",
        }

    src_fps = _probe_video_fps(src_path)
    is_high_fps = src_fps >= 50.0
    # 60fps carries ~2x temporal detail; bump default maxrate to 10M unless explicitly overridden.
    maxrate = env_maxrate or ("10M" if is_high_fps else "6M")
    if maxrate.upper() == "6M":
        bufsize = "12M"
    elif maxrate.upper() == "10M":
        bufsize = "20M"
    else:
        bufsize = maxrate

    # If the source master is already IG-compliant and small, reuse without lossy re-encode.
    if not force and is_ig_compliant_mp4(src_path) and src_bytes <= 30 * 1024 * 1024:
        return {
            "path": src_path,
            "source_bytes": src_bytes,
            "publish_bytes": src_bytes,
            "fps": src_fps,
            "encode_sec": 0.0,
            "reused": True,
            "skipped_already_compact": True,
            "encoder": "copy",
            "crf": crf,
            "maxrate": maxrate,
        }

    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    tmp_dst = f"{dst_path}.tmp-{os.getpid()}.mp4"
    if encoder == "h264_nvenc":
        vargs = ["-c:v", "h264_nvenc", "-preset", preset if preset.startswith("p") else "p5", "-rc", "vbr", "-cq", crf]
    else:
        vargs = ["-c:v", "libx264", "-preset", preset, "-crf", crf]
    fps_args = ["-r", str(int(round(src_fps)))] if is_high_fps else []
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", src_path,
        *vargs,
        *fps_args,
        "-maxrate", maxrate, "-bufsize", bufsize, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", audio_br,
        "-movflags", "+faststart",
        tmp_dst,
    ]
    t0 = time.monotonic()
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if res.returncode != 0 or not os.path.isfile(tmp_dst) or os.path.getsize(tmp_dst) == 0:
            raise RuntimeError(f"publish copy transcode failed (rc={res.returncode}): {(res.stderr or '')[-400:]}")
        os.replace(tmp_dst, dst_path)
    finally:
        if os.path.exists(tmp_dst):
            try:
                os.remove(tmp_dst)
            except OSError:
                pass
    dt = round(time.monotonic() - t0, 2)
    return {
        "path": dst_path,
        "source_bytes": src_bytes,
        "publish_bytes": os.path.getsize(dst_path),
        "fps": _probe_video_fps(dst_path) or src_fps,
        "encode_sec": dt,
        "reused": False,
        "encoder": encoder,
        "crf": crf,
        "maxrate": maxrate,
    }


def _prepare_ig_mp4(src_path: str, dst_path: str) -> None:
    """Ensure Instagram-compliant MP4 (48kHz AAC, yuv420p, +faststart, <=6Mbps)."""
    if is_ig_compliant_mp4(src_path):
        shutil.copy2(src_path, dst_path)
        return
    import subprocess
    cmd = [
        "ffmpeg", "-y", "-i", src_path,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-maxrate", "6M", "-bufsize", "12M", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "128k",
        "-movflags", "+faststart",
        dst_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if res.returncode != 0 or not os.path.isfile(dst_path):
        shutil.copy2(src_path, dst_path)


def upload_instagram_reel(mp4_path: str, caption: str, channel_id: str = "taaraf") -> dict:
    """Upload a Reel to Instagram Business by temporarily staging to data/public_tmp/."""
    c = load_creds(channel_id)
    sec = _app_secret(c)
    ig_id = c["ig_user_id"]
    tok = c["system_user_token"]

    os.makedirs(PUBLIC_UPLOAD_DIR, exist_ok=True)
    staged_name = f"ig_{uuid.uuid4().hex[:10]}.mp4"
    staged_path = os.path.join(PUBLIC_UPLOAD_DIR, staged_name)
    _prepare_ig_mp4(mp4_path, staged_path)
    video_url = f"{PUBLIC_BASE_URL}/{staged_name}"

    try:
        # 1. Create media container
        cont = _graph_req(
            f"https://graph.facebook.com/{GRAPH_VER}/{ig_id}/media",
            data={
                "media_type": "REELS",
                "video_url": video_url,
                "caption": caption[:2200],
                "share_to_feed": "true",
                "access_token": tok,
            },
            app_secret=sec,
        )
        creation_id = cont["id"]

        # 2. Poll container status until FINISHED
        for _ in range(60):
            time.sleep(4)
            st = _graph_req(
                f"https://graph.facebook.com/{GRAPH_VER}/{creation_id}?fields=status_code,status&access_token={tok}",
                app_secret=sec,
            )
            code = st.get("status_code")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"IG container failed: {st}")
        else:
            raise TimeoutError("IG container processing timed out")

        # 3. Publish media
        pub = _graph_req(
            f"https://graph.facebook.com/{GRAPH_VER}/{ig_id}/media_publish",
            data={"creation_id": creation_id, "access_token": tok},
            app_secret=sec,
        )
        media_id = pub.get("id", "")
        perm_res = _graph_req(
            f"https://graph.facebook.com/{GRAPH_VER}/{media_id}?fields=permalink&access_token={tok}",
            app_secret=sec,
        )
        return {"id": media_id, "url": perm_res.get("permalink", "")}
    finally:
        if os.path.exists(staged_path):
            os.remove(staged_path)


def extract_meta_id(url_or_id: str) -> Optional[str]:
    """Extract numeric Facebook/Instagram video/media ID from a URL or raw ID string."""
    import re
    raw = str(url_or_id or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return raw
    for pat in (
        r"/reel/(\d+)",
        r"/videos/(\d+)",
        r"v=(\d+)",
        r"/posts/(\d+)",
    ):
        m = re.search(pat, raw)
        if m:
            return m.group(1)
    return None


def reschedule_facebook_video(video_id_or_url: str, scheduled_ts: int, channel_id: str = "taaraf") -> dict:
    """Reschedule a Facebook Page video/reel via Graph API."""
    c = load_creds(channel_id)
    sec = _app_secret(c)
    ptok = c["page_access_token"]
    vid = extract_meta_id(video_id_or_url)
    if not vid:
        raise ValueError(f"Could not extract Facebook video ID from {video_id_or_url!r}.")
    res = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{vid}",
        data={
            "published": "false",
            "scheduled_publish_time": str(int(scheduled_ts)),
            "access_token": ptok,
        },
        method="POST",
        app_secret=sec,
    )
    return {"video_id": vid, "via": "api", "scheduled_ts": int(scheduled_ts), "response": res}


def delete_facebook_video(video_id_or_url: str, channel_id: str = "taaraf") -> dict:
    """Delete a Facebook Page video/reel via Graph API."""
    c = load_creds(channel_id)
    sec = _app_secret(c)
    ptok = c["page_access_token"]
    vid = extract_meta_id(video_id_or_url)
    if not vid:
        raise ValueError(f"Could not extract Facebook video ID from {video_id_or_url!r}.")
    res = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{vid}?access_token={urllib.parse.quote(ptok)}",
        method="DELETE",
        app_secret=sec,
    )
    return {"video_id": vid, "via": "api", "deleted": bool(res.get("success", True)), "response": res}


def delete_instagram_media(media_id_or_url: str, channel_id: str = "taaraf") -> dict:
    """Delete an Instagram Business media object via Graph API."""
    c = load_creds(channel_id)
    sec = _app_secret(c)
    tok = c.get("system_user_token") or c.get("page_access_token") or ""
    mid = extract_meta_id(media_id_or_url)
    if not mid:
        raise ValueError(
            "Instagram Graph API delete requires a numeric media_id (or shortcode fallback via browser CDP)."
        )
    res = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{mid}?access_token={urllib.parse.quote(tok)}",
        method="DELETE",
        app_secret=sec,
    )
    return {"media_id": mid, "via": "api", "deleted": bool(res.get("success", True)), "response": res}


def publish_reel_by_id(reel_id: str, platform: str = "both") -> dict:
    rdir = os.path.join(REELS_DIR, reel_id)
    mpath = os.path.join(rdir, "metadata.json")
    mp4 = os.path.join(rdir, "final.mp4")
    if not os.path.isfile(mp4):
        raise FileNotFoundError(f"Missing {mp4}")

    meta = json.load(open(mpath, encoding="utf-8"))
    caption = f"{meta.get('title', '')}\n\n{meta.get('description', '')}\n\n{meta.get('hashtags', '')}".strip()
    fmt = meta.get("format", "reel")
    results = {}

    if platform in ("fb", "both"):
        if fmt == "long":
            fb_res = upload_facebook_video(mp4, meta.get("title", reel_id), caption)
        else:
            fb_res = upload_facebook_reel(mp4, caption)
        meta["facebook_url"] = fb_res.get("url", "")
        results["facebook"] = fb_res

    if platform in ("ig", "both") and fmt != "long":
        ig_res = upload_instagram_reel(mp4, caption)
        meta["instagram_url"] = ig_res.get("url", "")
        results["instagram"] = ig_res

    if meta.get("facebook_url") or meta.get("instagram_url"):
        if meta.get("status") in ("", "draft", "ready", "rendered"):
            meta["status"] = "published"
    json.dump(meta, open(mpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="Verify Facebook Page & Instagram API access")
    ap.add_argument("--reel-id", help="Reel ID to publish")
    ap.add_argument("--platform", choices=["fb", "ig", "both"], default="both")
    args = ap.parse_args()

    if args.check:
        print(json.dumps(check_connection(), ensure_ascii=False, indent=2))
    elif args.reel_id:
        print(json.dumps(publish_reel_by_id(args.reel_id, args.platform), ensure_ascii=False, indent=2))
    else:
        ap.print_help()
