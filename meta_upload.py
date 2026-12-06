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
import json
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
META_TOKEN_PATH = os.path.join(SCRIPT_DIR, "credentials", "meta_token.json")
REELS_DIR = os.path.join(SCRIPT_DIR, "data", "reels")
PUBLIC_UPLOAD_DIR = "/var/www/html/uploads"
PUBLIC_BASE_URL = "https://digitexc.com/uploads"
GRAPH_VER = "v21.0"


def load_creds() -> dict:
    if not os.path.isfile(META_TOKEN_PATH):
        raise FileNotFoundError(f"Missing {META_TOKEN_PATH}")
    with open(META_TOKEN_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _graph_req(url: str, data: dict = None, method: str = None) -> dict:
    encoded = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=encoded, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Graph API {e.code}: {body}") from e


def check_connection() -> dict:
    c = load_creds()
    page = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{c['page_id']}?fields=id,name,followers_count&access_token={c['page_access_token']}"
    )
    ig = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{c['ig_user_id']}?fields=id,username,followers_count&access_token={c['system_user_token']}"
    )
    return {"page": page, "instagram": ig}


def upload_facebook_reel(mp4_path: str, description: str, scheduled_ts: int = None) -> dict:
    """Upload a 9:16 Reel to Facebook Page via Reels Publishing API."""
    c = load_creds()
    pid = c["page_id"]
    ptok = c["page_access_token"]
    fsize = os.path.getsize(mp4_path)

    # 1. Start upload session
    start_res = _graph_req(
        f"https://graph.facebook.com/{GRAPH_VER}/{pid}/video_reels",
        data={"upload_phase": "start", "access_token": ptok},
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

    fin_res = _graph_req(f"https://graph.facebook.com/{GRAPH_VER}/{pid}/video_reels", data=fin_data)
    return {"video_id": video_id, "url": f"https://www.facebook.com/reel/{video_id}", "response": fin_res}


def upload_facebook_video(mp4_path: str, title: str, description: str, scheduled_ts: int = None) -> dict:
    """Upload a standard (16:9 long) video to Facebook Page using multipart upload."""
    import mimetypes
    c = load_creds()
    pid = c["page_id"]
    ptok = c["page_access_token"]
    boundary = f"----MetaBoundary{uuid.uuid4().hex}"

    fields = {
        "access_token": ptok,
        "title": title[:255],
        "description": description[:5000],
    }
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


def upload_instagram_reel(mp4_path: str, caption: str) -> dict:
    """Upload a Reel to Instagram Business by temporarily staging to /var/www/html/uploads/."""
    c = load_creds()
    ig_id = c["ig_user_id"]
    tok = c["system_user_token"]

    os.makedirs(PUBLIC_UPLOAD_DIR, exist_ok=True)
    staged_name = f"ig_{uuid.uuid4().hex[:10]}.mp4"
    staged_path = os.path.join(PUBLIC_UPLOAD_DIR, staged_name)
    shutil.copy2(mp4_path, staged_path)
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
        )
        creation_id = cont["id"]

        # 2. Poll container status until FINISHED
        for _ in range(60):
            time.sleep(4)
            st = _graph_req(
                f"https://graph.facebook.com/{GRAPH_VER}/{creation_id}?fields=status_code,status&access_token={tok}"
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
        )
        media_id = pub.get("id", "")
        perm_res = _graph_req(
            f"https://graph.facebook.com/{GRAPH_VER}/{media_id}?fields=permalink&access_token={tok}"
        )
        return {"id": media_id, "url": perm_res.get("permalink", "")}
    finally:
        if os.path.exists(staged_path):
            os.remove(staged_path)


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
