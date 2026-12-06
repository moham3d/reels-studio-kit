"""Unified multi-platform publisher for reels-studio-kit.

Publishes a rendered reel/long video across:
  - YouTube (youtube_upload.py)
  - Facebook Page (meta_upload.py)
  - Instagram Business Reels (meta_upload.py, 9:16 reels only)
  - TikTok (Content Posting API when tiktok_token.json exists, or optional CDP fallback)

Skips platforms that already have a URL in metadata.json unless --force is set.
"""

import argparse
import json
import os
import subprocess
import tempfile
from typing import Dict, List, Optional

import meta_upload
import youtube_upload

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REELS_DIR = os.path.join(SCRIPT_DIR, "data", "reels")


def _find_thumb(rdir: str) -> Optional[str]:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        p = os.path.join(rdir, f"thumb{ext}")
        if os.path.isfile(p):
            return p
    return None


def _prepare_yt_thumb(thumb_path: Optional[str]) -> Optional[str]:
    if not thumb_path or not os.path.isfile(thumb_path):
        return None
    if os.path.getsize(thumb_path) <= 1_900_000 and thumb_path.lower().endswith((".jpg", ".jpeg")):
        return thumb_path
    fd, tmp_jpg = tempfile.mkstemp(prefix="yt_thumb_", suffix=".jpg")
    os.close(fd)
    subprocess.run(
        ["ffmpeg", "-y", "-i", thumb_path, "-vf", "scale='min(1920,iw)':-2", "-q:v", "4", tmp_jpg],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return tmp_jpg


def _publish_tiktok(mp4_path: str, caption: str) -> dict:
    """Publish a Reel to TikTok via Chrome CDP (127.0.0.1:9223) Studio Upload."""
    import asyncio
    import urllib.request
    from playwright.async_api import async_playwright

    async def _run() -> dict:
        ws_url = json.loads(urllib.request.urlopen("http://127.0.0.1:9223/json/version", timeout=10).read().decode())["webSocketDebuggerUrl"]
        async with async_playwright() as p:
            b = await p.chromium.connect_over_cdp(ws_url, timeout=60000)
            pg = next((x for x in b.contexts[0].pages if "tiktok.com" in x.url), None)
            if not pg:
                pg = await b.contexts[0].new_page()
            await pg.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded", timeout=60000)
            await pg.wait_for_timeout(4000)
            await pg.locator("input[type=file]").first.set_input_files(mp4_path, timeout=180000)
            await pg.locator("div[contenteditable=true]").first.wait_for(state="visible", timeout=60000)
            await pg.wait_for_timeout(4000)

            await pg.evaluate("() => document.querySelectorAll('#react-joyride-portal, .TUXModal-overlay').forEach(el => el.remove())")
            cbox = pg.locator("div[contenteditable=true]").first
            await cbox.click(force=True)
            await pg.keyboard.press("Control+A")
            await pg.keyboard.press("Backspace")
            await pg.keyboard.insert_text(caption[:2200])
            await pg.wait_for_timeout(800)

            btn = pg.locator("[data-e2e='post_video_button']").first
            for _ in range(60):
                ad = await btn.get_attribute("aria-disabled")
                txt = (await btn.inner_text()).strip()
                if ad == "false" and txt:
                    break
                await pg.wait_for_timeout(2000)
            await btn.scroll_into_view_if_needed()
            await btn.click()

            for _ in range(15):
                await pg.wait_for_timeout(1000)
                if "/tiktokstudio/content" in pg.url:
                    break
                for txt in ["Post now", "Continue", "Confirm", "Post"]:
                    mb = pg.locator(f"[role=dialog] button:has-text('{txt}'), .TUXModal button:has-text('{txt}')").first
                    if await mb.count() > 0 and await mb.is_visible():
                        await mb.click()
                        await pg.wait_for_timeout(3000)
                        break
                if "/tiktokstudio/content" in pg.url:
                    break
            for _ in range(10):
                if "/tiktokstudio/content" in pg.url:
                    break
                await pg.wait_for_timeout(1000)
            if "/tiktokstudio/content" in pg.url:
                return {"url": "https://www.tiktok.com/@taaraf.eg", "status": "published"}
            raise RuntimeError(f"TikTok upload did not redirect to content (url={pg.url})")

    return asyncio.run(_run())


def publish_unified(
    reel_id: str,
    platforms: Optional[List[str]] = None,
    privacy: str = "public",
    force: bool = False,
) -> Dict[str, dict]:
    rdir = os.path.join(REELS_DIR, reel_id)
    mpath = os.path.join(rdir, "metadata.json")
    mp4 = os.path.join(rdir, "final.mp4")
    if not os.path.isfile(mpath):
        raise FileNotFoundError(f"Missing {mpath}")
    if not os.path.isfile(mp4):
        raise FileNotFoundError(f"Missing {mp4}")

    meta = json.load(open(mpath, "r", encoding="utf-8"))
    fmt = meta.get("format", "reel")
    title = meta.get("title") or reel_id
    desc = meta.get("description") or ""
    hashtags = meta.get("hashtags") or "#shorts #reels"
    full_caption = f"{title}\n\n{desc}\n\n{hashtags}".strip()

    if not platforms:
        platforms = ["youtube", "facebook"] if fmt == "long" else ["youtube", "facebook", "instagram", "tiktok"]

    results: Dict[str, dict] = {}

    # 1. YouTube
    if "youtube" in platforms:
        if meta.get("youtube_url") and not force:
            results["youtube"] = {"skipped": True, "url": meta["youtube_url"]}
        elif not youtube_upload.has_credentials():
            results["youtube"] = {"error": "Missing YouTube credentials"}
        else:
            raw_thumb = _find_thumb(rdir)
            yt_thumb = _prepare_yt_thumb(raw_thumb)
            try:
                tags = [t.lstrip("#") for t in hashtags.split() if t.strip()][:15]
                yt_meta = {
                    "title": title[:95],
                    "description": f"{desc}\n\n{hashtags}".strip(),
                    "tags": tags or ["shorts", "facts"],
                    "privacy": privacy,
                }
                res = youtube_upload.upload_video(mp4, yt_meta, thumbnail=yt_thumb)
                if res.get("url"):
                    meta["youtube_url"] = res["url"]
                results["youtube"] = res
            except Exception as e:
                results["youtube"] = {"error": str(e)}
            finally:
                if yt_thumb and yt_thumb != raw_thumb and os.path.exists(yt_thumb):
                    os.remove(yt_thumb)

    # 2. Facebook
    if "facebook" in platforms:
        if meta.get("facebook_url") and not force:
            results["facebook"] = {"skipped": True, "url": meta["facebook_url"]}
        else:
            try:
                if fmt == "long":
                    res = meta_upload.upload_facebook_video(mp4, title, full_caption)
                else:
                    res = meta_upload.upload_facebook_reel(mp4, full_caption)
                if res.get("url"):
                    meta["facebook_url"] = res["url"]
                results["facebook"] = res
            except Exception as e:
                results["facebook"] = {"error": str(e)}

    # 3. Instagram (9:16 Reels only)
    if "instagram" in platforms and fmt != "long":
        if meta.get("instagram_url") and not force:
            results["instagram"] = {"skipped": True, "url": meta["instagram_url"]}
        else:
            try:
                res = meta_upload.upload_instagram_reel(mp4, full_caption)
                if res.get("url"):
                    meta["instagram_url"] = res["url"]
                results["instagram"] = res
            except Exception as e:
                results["instagram"] = {"error": str(e)}

    # 4. TikTok (9:16 Reels only — Content Posting API if token exists, else Chrome CDP)
    if "tiktok" in platforms and fmt != "long":
        if meta.get("tiktok_url") and not force:
            results["tiktok"] = {"skipped": True, "url": meta["tiktok_url"]}
        else:
            try:
                res = _publish_tiktok(mp4, full_caption)
                if res.get("url"):
                    meta["tiktok_url"] = res["url"]
                results["tiktok"] = res
            except Exception as e:
                results["tiktok"] = {"error": str(e)}

    if any(meta.get(k) for k in ("youtube_url", "facebook_url", "instagram_url", "tiktok_url")):
        meta["status"] = "published"

    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reel-id", required=True)
    ap.add_argument("--platforms", default="", help="Comma-separated: youtube,facebook,instagram")
    ap.add_argument("--privacy", default="public")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    plist = [p.strip().lower() for p in args.platforms.split(",") if p.strip()] or None
    out = publish_unified(args.reel_id, platforms=plist, privacy=args.privacy, force=args.force)
    print(json.dumps(out, ensure_ascii=False, indent=2))
