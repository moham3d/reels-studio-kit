"""Unified multi-platform publisher for reels-studio-kit.

Publishes a rendered reel/long video across:
  - YouTube (youtube_upload.py)
  - Facebook Page (meta_upload.py Graph API with automatic Chrome CDP :9223 fallback)
  - Instagram Business Reels (meta_upload.py Graph API with automatic Chrome CDP :9223 fallback)
  - TikTok (Chrome CDP 127.0.0.1:9223 Studio Upload)

Skips platforms that already have a URL in metadata.json unless --force is set.
"""

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
import subprocess
import tempfile
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

import channels
import job_queue
import meta_upload
import youtube_upload

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REELS_DIR = os.path.join(SCRIPT_DIR, "data", "reels")
CDP_URL = os.environ.get("REELS_CDP_URL", "http://127.0.0.1:9223").rstrip("/")

ALL_REEL_PLATFORMS = ["youtube", "facebook", "instagram", "tiktok"]
ALL_LONG_PLATFORMS = ["youtube", "facebook"]
PLATFORM_ALIASES = {
    "yt": "youtube",
    "youtube": "youtube",
    "fb": "facebook",
    "facebook": "facebook",
    "ig": "instagram",
    "instagram": "instagram",
    "tt": "tiktok",
    "tiktok": "tiktok",
}
PLATFORM_LABELS = {
    "youtube": "YouTube",
    "facebook": "Facebook",
    "instagram": "Instagram",
    "tiktok": "TikTok",
}
PLATFORM_URL_FIELD = {
    "youtube": "youtube_url",
    "facebook": "facebook_url",
    "instagram": "instagram_url",
    "tiktok": "tiktok_url",
}
VALID_PUBLISH_MODES = ("render_only", "schedule", "publish_now")
SCHEDULE_SUPPORTED_PLATFORMS = ("youtube", "facebook")


def normalize_publish_mode(mode: Optional[str]) -> str:
    val = str(mode or "").strip().lower()
    if not val:
        return "render_only"
    if val not in VALID_PUBLISH_MODES:
        raise ValueError(
            f"Invalid publish_mode '{mode}'. Allowed values: {', '.join(VALID_PUBLISH_MODES)}."
        )
    return val


def parse_scheduled_at(raw: Optional[str], *, require_future: bool = True) -> Tuple[datetime, str, int]:
    """Validate an ISO-8601 scheduled_at timestamp with timezone and return (dt_utc, rfc3339_utc, unix_ts)."""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("scheduled_at is required and must be a valid ISO-8601 timestamp with timezone.")
    iso_norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_norm)
    except ValueError as exc:
        raise ValueError(
            f"Invalid scheduled_at '{text}'. Use ISO-8601 with timezone, e.g. '2026-12-27T14:00:00+02:00' or '2026-12-27T12:00:00Z'."
        ) from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(
            f"scheduled_at '{text}' must include a timezone offset (e.g. '+02:00' or 'Z')."
        )
    dt_utc = dt.astimezone(timezone.utc)
    if require_future and dt_utc <= datetime.now(timezone.utc):
        raise ValueError(f"scheduled_at '{text}' must be in the future.")
    rfc3339_utc = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt_utc, rfc3339_utc, int(dt_utc.timestamp())


def normalize_platforms(
    platforms: Optional[List[str]], fmt: str = "reel"
) -> List[str]:
    if not platforms:
        return list(ALL_LONG_PLATFORMS if fmt == "long" else ALL_REEL_PLATFORMS)
    out: List[str] = []
    seen = set()
    for raw in platforms:
        key = PLATFORM_ALIASES.get(str(raw or "").strip().lower())
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    if not out:
        raise ValueError(
            "No valid target platforms specified. Use youtube, facebook, instagram, or tiktok."
        )
    return out


def _find_thumb(rdir: str) -> Optional[str]:
    for prefix in ("cover", "thumb", "post"):
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            p = os.path.join(rdir, f"{prefix}{ext}")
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


def _cdp_ws_url() -> str:
    try:
        raw = urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=10).read().decode()
        ws_url = json.loads(raw).get("webSocketDebuggerUrl")
        if not ws_url:
            raise RuntimeError("Chrome CDP did not return a webSocketDebuggerUrl.")
        return ws_url
    except Exception as exc:
        raise RuntimeError(
            f"Chrome CDP is not reachable on {CDP_URL} for browser publishing ({exc})."
        ) from exc


async def _check_cdp_auth(pg: Any, platform_name: str) -> None:
    url = (pg.url or "").lower()
    if any(marker in url for marker in ("/login", "/accounts/login", "checkpoint", "challenge")):
        raise RuntimeError(
            f"{platform_name} requires login or verification in Chrome CDP (:9223). Complete it manually via VNC (:5900) and retry."
        )
    body_text = ""
    try:
        body_text = (await pg.inner_text("body"))[:3000].lower()
    except Exception:
        pass
    for marker in (
        "captcha",
        "verify you are human",
        "turnstile",
        "two-factor",
        "enter security code",
    ):
        if marker in body_text:
            raise RuntimeError(
                f"{platform_name} requires login or verification in Chrome CDP (:9223). Complete it manually via VNC (:5900) and retry."
            )


def verify_publish_keys(channel_id: str = "taaraf") -> dict:
    """Pre-flight check for per-channel publishing credentials and On/Off toggles."""
    cid = str(channel_id or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    try:
        ch = channels.get_channel(cid)
        enabled_map = ch.get("enabled_platforms") or {}
    except Exception:
        enabled_map = dict(channels.DEFAULT_ENABLED_PLATFORMS)
    yt_ok = bool(youtube_upload.has_credentials(cid))
    meta_ok = False
    try:
        creds = meta_upload.load_creds(cid) if hasattr(meta_upload, "load_creds") else {}
        meta_ok = bool(creds and (creds.get("page_access_token") or creds.get("access_token")))
    except Exception:
        meta_ok = False
    cdp_allowed = cid == channels.DEFAULT_CHANNEL_ID
    return {
        "youtube": {"enabled": bool(enabled_map.get("youtube", False)), "configured": yt_ok, "via": "api" if yt_ok else "unconfigured"},
        "facebook": {"enabled": bool(enabled_map.get("facebook", False)), "configured": meta_ok, "via": "api" if meta_ok else ("cdp_fallback" if cdp_allowed else "unconfigured")},
        "instagram": {"enabled": bool(enabled_map.get("instagram", False)), "configured": meta_ok, "via": "api" if meta_ok else ("cdp_fallback" if cdp_allowed else "unconfigured")},
        "tiktok": {"enabled": bool(enabled_map.get("tiktok", False)), "configured": cdp_allowed, "via": "cdp" if cdp_allowed else "unconfigured"},
    }


def _open_youtube_studio_cdp() -> dict:
    """Open YouTube Studio in shared Chrome CDP (:9223) when YouTube API upload fails or lacks keys."""
    async def _run():
        from playwright.async_api import async_playwright
        ws_url = _cdp_ws_url()
        async with async_playwright() as p:
            b = await p.chromium.connect_over_cdp(ws_url, timeout=30000)
            ctx = b.contexts[0]
            pg = next((x for x in ctx.pages if "studio.youtube.com" in x.url), None)
            if not pg:
                pg = await ctx.new_page()
            await pg.goto("https://studio.youtube.com/", wait_until="domcontentloaded", timeout=30000)
            await pg.bring_to_front()
            return {"status": "browser_opened", "via": "cdp", "url": pg.url}

    with job_queue.cdp_lock:
        return asyncio.run(_run())


async def _cdp_set_file_input(pg: Any, file_path: str, selector: str = "input[type=file]") -> None:
    """Set <input type=file> via native CDP DOM.setFileInputFiles to bypass Playwright's 50MB RPC limit."""
    abs_path = os.path.abspath(file_path)
    loc = pg.locator(selector).first
    await loc.wait_for(state="attached", timeout=30000)
    if os.path.getsize(abs_path) < 45 * 1024 * 1024:
        await loc.set_input_files(abs_path, timeout=180000)
        return
    cdp = await pg.context.new_cdp_session(pg)
    try:
        doc = await cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})
        res = await cdp.send(
            "DOM.querySelector",
            {"nodeId": doc["root"]["nodeId"], "selector": selector},
        )
        node_id = res.get("nodeId") or 0
        if not node_id:
            raise RuntimeError(f"CDP DOM.querySelector could not find '{selector}'")
        await cdp.send("DOM.setFileInputFiles", {"files": [abs_path], "nodeId": node_id})
    finally:
        try:
            await cdp.detach()
        except Exception:
            pass


def _should_meta_cdp_fallback(err: Exception) -> bool:
    msg = str(err or "").lower()
    if "missing final.mp4" in msg:
        return False
    return True


def _normalize_reel_href(base_origin: str, href: str) -> str:
    clean = str(href or "").split("?")[0].strip()
    if not clean:
        return ""
    if clean.startswith("/"):
        return f"{base_origin.rstrip('/')}{clean}"
    return clean


def _pick_verified_tiktok_href(
    candidates: List[Dict[str, str]],
    before_hrefs: set,
    caption_snippet: str = "",
) -> Optional[str]:
    """Return a newly created TikTok /video/ href not in before_hrefs, or None if unverified."""
    new_items = []
    seen = set()
    for item in candidates or []:
        href = _normalize_reel_href("https://www.tiktok.com", item.get("href") or "")
        if not href or "/video/" not in href or href in seen:
            continue
        seen.add(href)
        if href in before_hrefs:
            continue
        new_items.append((href, str(item.get("text") or "").strip()))

    if not new_items:
        return None

    needle = " ".join((caption_snippet or "").split())[:28].lower()
    if needle:
        for href, row_text in new_items:
            if needle in " ".join(row_text.split()).lower():
                return href
    # Exactly one brand-new video href appeared after posting — safe to accept.
    if len(new_items) == 1:
        return new_items[0][0]
    return None


def _publish_tiktok(mp4_path: str, caption: str) -> dict:
    """Publish a Reel to TikTok via Chrome CDP (127.0.0.1:9223) Studio Upload."""
    from playwright.async_api import async_playwright

    caption_snippet = (caption or "").splitlines()[0].strip() if caption else ""

    async def _run() -> dict:
        ws_url = _cdp_ws_url()
        async with async_playwright() as p:
            b = await p.chromium.connect_over_cdp(ws_url, timeout=60000)
            ctx = b.contexts[0]
            pg = await ctx.new_page()
            try:
                # Snapshot existing video hrefs so a stale previous reel is never returned as this reel's URL.
                before_hrefs: set = set()
                try:
                    await pg.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=30000)
                    await pg.wait_for_timeout(2500)
                    raw_before = await pg.evaluate(
                        "() => Array.from(document.querySelectorAll('a[href*=\"/video/\"]')).map(a => a.getAttribute('href') || '')"
                    )
                    for h in raw_before or []:
                        norm = _normalize_reel_href("https://www.tiktok.com", h)
                        if norm and "/video/" in norm:
                            before_hrefs.add(norm)
                except Exception:
                    pass

                await pg.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded", timeout=60000)
                await pg.wait_for_timeout(4000)
                await _check_cdp_auth(pg, "TikTok")
                await _cdp_set_file_input(pg, mp4_path)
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
                btn_ready = False
                for _ in range(60):
                    ad = await btn.get_attribute("aria-disabled")
                    txt = (await btn.inner_text()).strip()
                    if ad == "false" and txt:
                        btn_ready = True
                        break
                    await pg.wait_for_timeout(2000)
                if not btn_ready:
                    raise RuntimeError("TikTok post_video_button stayed disabled after upload (120s timeout).")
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
                    await pg.wait_for_timeout(2500)
                    candidates = await pg.evaluate(
                        "() => Array.from(document.querySelectorAll('a[href*=\"/video/\"]')).map(a => ({"
                        "  href: a.getAttribute('href') || '',"
                        "  text: (a.closest('[role=\"row\"], tr, li, div')?.innerText || a.innerText || '').slice(0, 300)"
                        "}))"
                    )
                    verified_url = _pick_verified_tiktok_href(candidates, before_hrefs, caption_snippet)
                    if verified_url:
                        return {"url": verified_url, "status": "published", "via": "cdp", "verified": True}
                    return {
                        "url": "",
                        "status": "published_unverified",
                        "warning": "PUBLISH_UNVERIFIED",
                        "verified": False,
                        "via": "cdp",
                        "message": "TikTok redirected to content, but no new matching video URL could be verified. Verify manually in TikTok Studio.",
                    }
                raise RuntimeError(f"TikTok upload did not redirect to content (url={pg.url})")
            finally:
                await pg.close()

    with job_queue.cdp_lock:
        return asyncio.run(_run())


def _publish_facebook_cdp(mp4_path: str, caption: str) -> dict:
    """Publish a 9:16 Reel to Facebook Page via Chrome CDP (127.0.0.1:9223)."""
    from playwright.async_api import async_playwright

    async def _run() -> dict:
        ws_url = _cdp_ws_url()
        async with async_playwright() as p:
            b = await p.chromium.connect_over_cdp(ws_url, timeout=60000)
            ctx = b.contexts[0]
            pg = await ctx.new_page()
            try:
                await pg.goto("https://www.facebook.com/taaraf.eg/reels/", wait_until="domcontentloaded", timeout=45000)
                await pg.wait_for_timeout(3000)
                await _check_cdp_auth(pg, "Facebook")
                existing_hrefs = set(
                    await pg.evaluate(
                        """() => Array.from(document.querySelectorAll('a[href*="/reel/"]'))
                            .map(a => (a.getAttribute('href') || '').split('?')[0].replace(/\\/+$/, ''))
                            .filter(Boolean)"""
                    )
                )

                await pg.goto("https://www.facebook.com/reels/create/", wait_until="domcontentloaded", timeout=60000)
                await pg.wait_for_timeout(3500)
                await _check_cdp_auth(pg, "Facebook")

                await _cdp_set_file_input(pg, mp4_path)
                await pg.wait_for_timeout(4000)

                for _ in range(3):
                    post_btn = pg.locator("[role=button][aria-label='Post'], [role=button][aria-label='Publish']").first
                    if await post_btn.count() > 0 and await post_btn.is_visible():
                        break
                    nxt = pg.locator("[role=button][aria-label='Next'], [role=button]:has-text('Next')").last
                    if await nxt.count() > 0 and await nxt.is_visible():
                        await nxt.click()
                        await pg.wait_for_timeout(2500)

                cbox = pg.locator(
                    "[role=textbox][aria-label*='Describe'], [role=textbox][contenteditable='true'], div[contenteditable='true'][role='textbox']"
                ).first
                await cbox.wait_for(state="visible", timeout=30000)
                await cbox.click()
                await pg.keyboard.press("Control+A")
                await pg.keyboard.press("Backspace")
                await pg.keyboard.insert_text(caption[:2200])
                await pg.wait_for_timeout(1000)

                post_btn = pg.locator("[role=button][aria-label='Post'], [role=button][aria-label='Publish']").first
                for _ in range(30):
                    ad = await post_btn.get_attribute("aria-disabled")
                    if ad != "true":
                        break
                    await pg.wait_for_timeout(2000)
                await post_btn.scroll_into_view_if_needed()
                await post_btn.click()

                for _ in range(30):
                    await pg.wait_for_timeout(2000)
                    if "/reels/create" not in pg.url:
                        break
                    body_low = (await pg.inner_text("body"))[:2000].lower()
                    if "your reel is" in body_low or "reel has been" in body_low:
                        break

                fb_url = "https://www.facebook.com/taaraf.eg/reels/"
                for attempt in range(2):
                    await pg.goto("https://www.facebook.com/taaraf.eg/reels/", wait_until="domcontentloaded", timeout=45000)
                    await pg.wait_for_timeout(5000 if attempt == 0 else 3000)
                    new_hrefs = await pg.evaluate(
                        """() => Array.from(document.querySelectorAll('a[href*="/reel/"]'))
                            .map(a => (a.getAttribute('href') || '').split('?')[0].replace(/\\/+$/, ''))
                            .filter(Boolean)"""
                    )
                    diff = [h for h in new_hrefs if h not in existing_hrefs]
                    if diff:
                        fb_url = _normalize_reel_href("https://www.facebook.com", diff[0])
                        break

                return {"url": fb_url, "status": "published", "via": "cdp"}
            finally:
                await pg.close()

    with job_queue.cdp_lock:
        return asyncio.run(_run())


def _publish_instagram_cdp(mp4_path: str, caption: str, fmt: str = "reel") -> dict:
    """Publish a Reel/Video to Instagram Business via Chrome CDP (127.0.0.1:9223)."""
    from playwright.async_api import async_playwright

    async def _run() -> dict:
        ws_url = _cdp_ws_url()
        async with async_playwright() as p:
            b = await p.chromium.connect_over_cdp(ws_url, timeout=60000)
            ctx = b.contexts[0]
            pg = await ctx.new_page()
            try:
                await pg.goto("https://www.instagram.com/taaraf.eg/reels/", wait_until="domcontentloaded", timeout=45000)
                await pg.wait_for_timeout(3000)
                await _check_cdp_auth(pg, "Instagram")
                existing_hrefs = set(
                    await pg.evaluate(
                        """() => Array.from(document.querySelectorAll('a[href*="/reel/"]'))
                            .map(a => (a.getAttribute('href') || '').split('?')[0].replace(/\\/+$/, ''))
                            .filter(Boolean)"""
                    )
                )

                await pg.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45000)
                await pg.wait_for_timeout(3500)
                await _check_cdp_auth(pg, "Instagram")

                clicked_create = await pg.evaluate(
                    """() => {
                        const svg = document.querySelector("svg[aria-label='New post']");
                        const target = svg ? (svg.closest('a,[role=button],button,[role=link]') || svg.parentElement) : null;
                        if (target) { target.click(); return true; }
                        return false;
                    }"""
                )
                if not clicked_create:
                    raise RuntimeError("Could not find Instagram 'New post' button in CDP session.")
                await pg.wait_for_timeout(1500)

                if await pg.locator("input[type=file]").count() == 0:
                    await pg.evaluate(
                        """() => {
                            const postSvg = document.querySelector("svg[aria-label='Post']");
                            if (postSvg) {
                                (postSvg.closest('a,[role=button],button,[role=link]') || postSvg.parentElement).click();
                                return;
                            }
                            const spans = Array.from(document.querySelectorAll('span'))
                                .filter(s => s.textContent.trim() === 'Post' && s.offsetParent !== null);
                            if (spans[0]) (spans[0].closest('a,[role=button],button,[role=link]') || spans[0]).click();
                        }"""
                    )
                    await pg.wait_for_timeout(2000)

                await _cdp_set_file_input(pg, mp4_path)
                await pg.wait_for_timeout(4000)

                ok_btn = pg.locator("button:text-is('OK')").first
                if await ok_btn.count() > 0 and await ok_btn.is_visible():
                    await ok_btn.click()
                    await pg.wait_for_timeout(800)

                if await pg.locator("svg[aria-label='Select crop']").count() > 0:
                    await pg.evaluate(
                        """() => {
                            const s = document.querySelector("svg[aria-label='Select crop']");
                            if (s) (s.closest('button,[role=button]') || s.parentElement).click();
                        }"""
                    )
                    await pg.wait_for_timeout(700)
                    crop_choice = "Original" if fmt == "long" else "9:16"
                    await pg.evaluate(
                        """(choice) => {
                            const opts = Array.from(document.querySelectorAll('[role=dialog] span'))
                                .filter(s => s.textContent.trim() === choice && s.offsetParent !== null);
                            const fallback = Array.from(document.querySelectorAll('[role=dialog] span'))
                                .filter(s => /^(Original|9:16)$/.test(s.textContent.trim()) && s.offsetParent !== null);
                            const pick = opts[0] || fallback[0];
                            if (pick) (pick.closest('button,[role=button]') || pick).click();
                        }""",
                        crop_choice,
                    )
                    await pg.wait_for_timeout(600)

                for _ in range(2):
                    nb = pg.locator("[role=dialog] [role=button]:text-is('Next'), [role=dialog] button:text-is('Next')").first
                    if await nb.count() > 0 and await nb.is_visible():
                        await nb.click()
                        await pg.wait_for_timeout(1800)

                cap_box = pg.locator(
                    "[role=dialog] [role=textbox][aria-label='Add a caption...'], [role=dialog] [role=textbox]"
                ).first
                await cap_box.wait_for(state="visible", timeout=20000)
                await cap_box.click()
                await pg.keyboard.insert_text(caption[:2200])
                await pg.wait_for_timeout(800)

                share_btn = pg.locator("[role=dialog] [role=button]:text-is('Share'), [role=dialog] button:text-is('Share')").first
                await share_btn.wait_for(state="visible", timeout=15000)
                await share_btn.click()

                shared = False
                for _ in range(60):
                    await pg.wait_for_timeout(2000)
                    state_info = await pg.evaluate(
                        """() => {
                            const dlg = document.querySelector('[role=dialog]');
                            if (!dlg) return { closed: true, text: '', check: false };
                            return {
                                closed: false,
                                text: (dlg.innerText || '').toLowerCase(),
                                check: !!dlg.querySelector("img[alt*='checkmark' i]"),
                            };
                        }"""
                    )
                    if (
                        state_info["closed"]
                        or state_info["check"]
                        or "has been shared" in state_info["text"]
                        or "reel shared" in state_info["text"]
                    ):
                        shared = True
                        break
                if not shared:
                    raise RuntimeError("Instagram Share confirmation did not appear within 120s.")

                await pg.goto("https://www.instagram.com/taaraf.eg/reels/", wait_until="domcontentloaded", timeout=45000)
                await pg.wait_for_timeout(4000)
                new_hrefs = await pg.evaluate(
                    """() => Array.from(document.querySelectorAll('a[href*="/reel/"]'))
                        .map(a => (a.getAttribute('href') || '').split('?')[0].replace(/\\/+$/, ''))
                        .filter(Boolean)"""
                )
                diff = [h for h in new_hrefs if h not in existing_hrefs]
                ig_url = (
                    _normalize_reel_href("https://www.instagram.com", diff[0])
                    if diff
                    else "https://www.instagram.com/taaraf.eg/reels/"
                )
                return {"url": ig_url, "status": "published", "via": "cdp"}
            finally:
                await pg.close()

    with job_queue.cdp_lock:
        return asyncio.run(_run())


def verify_publish_receipt(
    reel_id: str,
    platform: str,
    res: Dict[str, Any],
    *,
    reels_dir: Optional[str] = None,
    job_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Ensure a returned platform URL/ID is not already assigned to another reel."""
    if not isinstance(res, dict) or not res.get("url"):
        return res
    url_field = PLATFORM_URL_FIELD.get(platform)
    if not url_field:
        return res
    candidate_url = str(res["url"]).strip().rstrip("/")
    candidate_id = str(res.get("video_id") or res.get("id") or "").strip()
    root = reels_dir or REELS_DIR
    if os.path.isdir(root):
        for other in os.listdir(root):
            if other == reel_id:
                continue
            ompath = os.path.join(root, other, "metadata.json")
            if not os.path.isfile(ompath):
                continue
            try:
                om = json.load(open(ompath, "r", encoding="utf-8"))
            except Exception:
                continue
            other_url = str(om.get(url_field) or "").strip().rstrip("/")
            if other_url and (other_url == candidate_url or (candidate_id and candidate_id in other_url)):
                return {
                    "verified": False,
                    "error_code": "PUBLISH_UNVERIFIED",
                    "error": (
                        f"PUBLISH_UNVERIFIED: {platform} returned URL/ID already assigned to reel '{other}' "
                        f"({candidate_url}). Refusing to record stale link."
                    ),
                    "duplicate_of": other,
                    "job_id": job_id or "",
                    "platform": platform,
                }
    out = dict(res)
    out.setdefault("verified", True)
    return out


def publish_unified(
    reel_id: str,
    platforms: Optional[List[str]] = None,
    privacy: str = "",
    force: bool = False,
    on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    expected_channel_id: Optional[str] = None,
    scheduled_at: Optional[str] = None,
) -> Dict[str, dict]:
    rdir = os.path.join(REELS_DIR, reel_id)
    mpath = os.path.join(rdir, "metadata.json")
    mp4 = os.path.join(rdir, "final.mp4")
    if not os.path.isfile(mpath):
        raise FileNotFoundError(f"Missing {mpath}")
    if not os.path.isfile(mp4):
        raise FileNotFoundError(f"Missing {mp4}")

    sched_raw = str(scheduled_at or "").strip() or None
    sched_rfc3339: Optional[str] = None
    sched_ts: Optional[int] = None
    if sched_raw:
        _, sched_rfc3339, sched_ts = parse_scheduled_at(sched_raw, require_future=True)

    meta = json.load(open(mpath, "r", encoding="utf-8"))
    channel_id = str(meta.get("channel_id") or channels.DEFAULT_CHANNEL_ID).strip().lower() or channels.DEFAULT_CHANNEL_ID
    if expected_channel_id:
        exp_cid = str(expected_channel_id).strip().lower()
        if exp_cid and exp_cid != channel_id:
            raise ValueError(
                f"CHANNEL_MISMATCH: Reel '{reel_id}' belongs to channel '{channel_id}', not '{exp_cid}'."
            )
    ch = channels.get_channel(channel_id)
    enabled_map = ch.get("enabled_platforms") or {}
    yt_defaults = ch.get("youtube_defaults") or {}
    effective_privacy = str(privacy or yt_defaults.get("privacy") or "public").strip().lower() or "public"

    fmt = meta.get("format", "reel")
    title = meta.get("title") or reel_id
    desc = meta.get("description") or ""
    hashtags = meta.get("hashtags") or "#shorts"
    full_caption = f"{title}\n\n{desc}\n\n{hashtags}".strip()

    if platforms:
        target_platforms = normalize_platforms(platforms, fmt)
    else:
        target_platforms = channels.get_enabled_platforms(channel_id, fmt)
        if not target_platforms:
            return {
                "_keys": verify_publish_keys(channel_id),
                "channel_id": channel_id,
                "code": "ALL_PLATFORMS_DISABLED",
                "error": f"All publishing platforms are turned OFF in Settings for channel '{channel_id}'.",
            }

    results: Dict[str, Any] = {"_keys": verify_publish_keys(channel_id)}
    total = max(1, len(target_platforms))

    def _emit(pct: int, current_p: str, message: str) -> None:
        if on_progress:
            try:
                on_progress({
                    "percent": max(0, min(100, int(pct))),
                    "current_platform": current_p,
                    "message": message,
                    "platforms": list(target_platforms),
                    "results": dict(results),
                })
            except Exception:
                pass

    def _persist_platform_url(field_name: str, url_val: str) -> None:
        if not url_val:
            return
        cur_meta = json.load(open(mpath, "r", encoding="utf-8"))
        cur_meta[field_name] = url_val
        cur_meta["status"] = "published"
        if sched_raw:
            cur_meta["scheduled_at"] = sched_raw
            cur_meta["publish_mode"] = "schedule"
        else:
            cur_meta["publish_mode"] = "publish_now"
        tmp_path = f"{mpath}.tmp-{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cur_meta, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, mpath)

    # Build or reuse compressed publish copy only if at least one ENABLED target platform needs uploading.
    upload_mp4 = mp4
    transcode_enabled = (os.environ.get("REELS_PUBLISH_TRANSCODE") or "1").strip().lower() not in ("0", "false", "no", "off")
    enabled_targets = [p for p in target_platforms if enabled_map.get(p, False)]
    if sched_raw:
        enabled_targets = [p for p in enabled_targets if p in SCHEDULE_SUPPORTED_PLATFORMS]
    if transcode_enabled and enabled_targets:
        cur_snapshot = json.load(open(mpath, "r", encoding="utf-8"))
        needs_any = force or any(not cur_snapshot.get(PLATFORM_URL_FIELD[p]) for p in enabled_targets)
        if needs_any:
            publish_mp4 = os.path.join(rdir, "final.publish.mp4")
            try:
                _emit(2, "prepare", "Preparing compressed publish copy (final.publish.mp4)…")
                pub_info = meta_upload.ensure_publish_copy(mp4, publish_mp4)
                upload_mp4 = pub_info["path"]
                results["_publish_copy"] = pub_info
            except Exception as tc_err:
                results["_publish_copy"] = {"error": str(tc_err), "fallback": mp4}
                upload_mp4 = mp4

    cdp_allowed = channel_id == channels.DEFAULT_CHANNEL_ID

    for idx, plat in enumerate(target_platforms):
        label = PLATFORM_LABELS.get(plat, plat)
        url_field = PLATFORM_URL_FIELD[plat]
        cur_meta = json.load(open(mpath, "r", encoding="utf-8"))
        action_verb = "Scheduling" if sched_raw else "Publishing"
        _emit(int((idx / total) * 100), plat, f"{action_verb} {idx + 1}/{total}: {label}…")

        # Hard-block platforms turned OFF in Settings for this channel.
        if not enabled_map.get(plat, False):
            results[plat] = {
                "disabled": True,
                "skipped": True,
                "code": "PLATFORM_DISABLED",
                "error": f"{label} uploads are turned OFF in Settings for channel '{channel_id}'.",
            }
            _emit(int(((idx + 1) / total) * 100), plat, f"{label} is turned OFF (blocked)")
            continue

        if cur_meta.get(url_field) and not force:
            results[plat] = {"skipped": True, "url": cur_meta[url_field]}
            _emit(int(((idx + 1) / total) * 100), plat, f"{label} already published (skipped)")
            continue

        if plat == "youtube":
            if not youtube_upload.has_credentials(channel_id):
                results["youtube"] = {
                    "code": "YOUTUBE_NOT_AUTHORIZED",
                    "error": (
                        f"Missing YouTube token for channel '{channel_id}'. "
                        f"Authorize it in /reels/settings or run: python3 youtube_upload.py --channel {channel_id} --auth"
                    ),
                }
            else:
                raw_thumb = _find_thumb(rdir)
                yt_thumb = _prepare_yt_thumb(raw_thumb)
                try:
                    tags = [t.lstrip("#") for t in hashtags.split() if t.strip()][:15]
                    yt_title = title[:95]
                    if fmt != "long" and "#shorts" not in yt_title.lower():
                        yt_title = f"{yt_title[:87]} #Shorts"
                    yt_meta = {
                        "title": yt_title,
                        "description": f"{desc}\n\n{hashtags}".strip(),
                        "tags": tags or list(yt_defaults.get("default_tags") or ["shorts"]),
                        "privacy": effective_privacy,
                        "category_id": yt_defaults.get("category_id") or "27",
                        "made_for_kids": bool(yt_defaults.get("made_for_kids", False)),
                        "default_language": yt_defaults.get("default_language") or ch.get("language") or "",
                    }
                    res = youtube_upload.upload_video(
                        upload_mp4,
                        yt_meta,
                        thumbnail=yt_thumb,
                        channel_id=channel_id,
                        publish_at=sched_rfc3339,
                    )
                    res["via"] = "api"
                    if sched_raw:
                        res["scheduled_at"] = sched_raw
                        res["scheduled_at_utc"] = sched_rfc3339
                    res = verify_publish_receipt(reel_id, "youtube", res)
                    if res.get("url") and res.get("verified", True):
                        _persist_platform_url("youtube_url", res["url"])
                    results["youtube"] = res
                except Exception as e:
                    # Never fall back to shared Chrome CDP YouTube Studio — prevents cross-channel uploads.
                    results["youtube"] = {"error": str(e), "via": "api", "channel_id": channel_id}
                finally:
                    if yt_thumb and yt_thumb != raw_thumb and os.path.exists(yt_thumb):
                        os.remove(yt_thumb)

        elif plat == "facebook":
            try:
                if fmt == "long":
                    res = meta_upload.upload_facebook_video(
                        upload_mp4, title, full_caption, scheduled_ts=sched_ts, channel_id=channel_id
                    )
                else:
                    res = meta_upload.upload_facebook_reel(
                        upload_mp4, full_caption, scheduled_ts=sched_ts, channel_id=channel_id
                    )
                res["via"] = "api"
                if sched_raw:
                    res["scheduled_at"] = sched_raw
                    res["scheduled_at_utc"] = sched_rfc3339
                res = verify_publish_receipt(reel_id, "facebook", res)
                if res.get("url") and res.get("verified", True):
                    _persist_platform_url("facebook_url", res["url"])
                results["facebook"] = res
            except Exception as e:
                # Never fall back to immediate CDP publish when scheduling — that would publish now.
                if (not sched_raw) and cdp_allowed and fmt != "long" and _should_meta_cdp_fallback(e):
                    try:
                        res = _publish_facebook_cdp(upload_mp4, full_caption)
                        res = verify_publish_receipt(reel_id, "facebook", res)
                        if res.get("url") and res.get("verified", True):
                            _persist_platform_url("facebook_url", res["url"])
                        results["facebook"] = res
                    except Exception as cdp_e:
                        results["facebook"] = {"error": f"{e} | CDP fallback failed: {cdp_e}"}
                else:
                    results["facebook"] = {"error": str(e)}

        elif plat == "instagram":
            if sched_raw:
                results["instagram"] = {
                    "code": "SCHEDULE_UNSUPPORTED",
                    "error": (
                        "Instagram does not support native API scheduling via Graph API; "
                        "refusing immediate publish."
                    ),
                }
            else:
                try:
                    res = meta_upload.upload_instagram_reel(upload_mp4, full_caption, channel_id=channel_id)
                    res["via"] = "api"
                    res = verify_publish_receipt(reel_id, "instagram", res)
                    if res.get("url") and res.get("verified", True):
                        _persist_platform_url("instagram_url", res["url"])
                    results["instagram"] = res
                except Exception as e:
                    if cdp_allowed and _should_meta_cdp_fallback(e):
                        try:
                            res = _publish_instagram_cdp(upload_mp4, full_caption, fmt=fmt)
                            res = verify_publish_receipt(reel_id, "instagram", res)
                            if res.get("url") and res.get("verified", True):
                                _persist_platform_url("instagram_url", res["url"])
                            results["instagram"] = res
                        except Exception as cdp_e:
                            results["instagram"] = {"error": f"{e} | CDP fallback failed: {cdp_e}"}
                    else:
                        results["instagram"] = {"error": str(e)}

        elif plat == "tiktok":
            if sched_raw:
                results["tiktok"] = {
                    "code": "SCHEDULE_UNSUPPORTED",
                    "error": (
                        "TikTok CDP uploader does not support scheduling; "
                        "refusing immediate publish."
                    ),
                }
            elif not cdp_allowed:
                results["tiktok"] = {
                    "code": "TIKTOK_UNCONFIGURED_FOR_CHANNEL",
                    "error": (
                        f"TikTok publishing is not configured for channel '{channel_id}'. "
                        "Shared Chrome CDP (:9223) is restricted to 'taaraf' to prevent cross-channel uploads."
                    ),
                }
            else:
                try:
                    res = _publish_tiktok(upload_mp4, full_caption)
                    res = verify_publish_receipt(reel_id, "tiktok", res)
                    if res.get("url") and res.get("verified", True):
                        _persist_platform_url("tiktok_url", res["url"])
                    results["tiktok"] = res
                except Exception as e:
                    results["tiktok"] = {"error": str(e)}

        state_word = "done" if not results[plat].get("error") else "error"
        _emit(int(((idx + 1) / total) * 100), plat, f"{label} {state_word}")

    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reel-id", required=True)
    ap.add_argument("--platforms", default="", help="Comma-separated: youtube,facebook,instagram,tiktok")
    ap.add_argument("--privacy", default="public")
    ap.add_argument("--scheduled-at", default="", help="ISO-8601 timestamp with timezone for native scheduling")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    plist = [p.strip().lower() for p in args.platforms.split(",") if p.strip()] or None
    out = publish_unified(
        args.reel_id,
        platforms=plist,
        privacy=args.privacy,
        force=args.force,
        scheduled_at=args.scheduled_at or None,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
