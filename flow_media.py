"""Google Flow image generation helper via existing Chrome CDP (127.0.0.1:9223).

Attaches to the running Chrome session (never launches a new browser or
bypasses login/CAPTCHA gates).  If Flow is not signed in or presents a
verification challenge, raises ``FlowAuthRequiredError`` so the caller can
ask the user to complete sign-in over VNC (port 5900).
"""

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from typing import Any, Optional, Tuple

import job_queue
import plate_prompt

logger = logging.getLogger("reels-studio.flow")

CDP_URL = os.environ.get("REELS_CDP_URL", "http://127.0.0.1:9223").rstrip("/")
FLOW_URL = os.environ.get("REELS_FLOW_URL", "https://labs.google/fx/tools/flow")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAKE_THUMB_SCRIPT = os.path.join(BASE_DIR, "make_reel_thumb.py")


def _probe_image_info(path: str) -> Tuple[int, int, str]:
    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    try:
        res = subprocess.run(
            [
                ffprobe_bin, "-v", "quiet",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height,codec_name",
                "-of", "csv=p=0:s=x",
                path,
            ],
            capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
        )
        txt = (res.stdout or "").strip()
        parts = txt.split("x")
        if len(parts) >= 2:
            w = int(parts[0])
            h = int(parts[1])
            codec = parts[2].strip() if len(parts) >= 3 else ""
            return w, h, codec
    except Exception:
        pass
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.width, im.height, str(im.format or "").lower()
    except Exception:
        pass
    return 0, 0, ""


def _probe_image_size(path: str) -> Tuple[int, int]:
    w, h, _ = _probe_image_info(path)
    return w, h


# Flow serves media through URLs with a trailing size token, e.g. ``…=s512-rw``.
# The DOM <img>/<video> elements always point at the small preview; ``=s0``
# returns the full-resolution original from the same CDN object.
_CDN_SIZE_SUFFIX_RE = re.compile(r"=s\d+(?:-[^/?#]*)?$")


def _full_res_url(url: str) -> Optional[str]:
    """Rewrite a Flow CDN thumbnail URL (``…=s512-rw``) to its full-size variant (``…=s0``)."""
    if not url:
        return None
    m = _CDN_SIZE_SUFFIX_RE.search(url)
    if not m:
        return None
    full = url[: m.start()] + "=s0"
    return full if full != url else None


async def _download_media_bytes(page, src: str, expected_prefix, timeout_ms: int = 30000) -> Optional[bytes]:
    """Download ``src``, preferring the full-resolution CDN variant over the preview."""
    prefixes = (expected_prefix,) if isinstance(expected_prefix, str) else tuple(expected_prefix)
    for url in (u for u in (_full_res_url(src), src) if u):
        try:
            resp = await page.context.request.get(url, timeout=timeout_ms)
            ctype = (resp.headers.get("content-type") or "").lower()
            if resp.ok and ctype.startswith(prefixes):
                body = await resp.body()
                if body:
                    if url != src:
                        logger.info("Flow full-resolution media fetched: %s", url[:120])
                    return body
        except Exception:
            continue
    return None


def _ensure_min_resolution(out_path: str, aspect_ratio: str) -> Tuple[int, int]:
    """Ensure generated Flow images meet platform minimum dimensions and are true JPEG."""
    target_w, target_h = (1920, 1080) if aspect_ratio == "16:9" else (1080, 1920)
    w, h, codec = _probe_image_info(out_path)
    logger.info("Flow downloaded image: %dx%d (%s) -> %s", w, h, codec or "unknown", out_path)
    print(f"[flow_media] downloaded image: {w}x{h} ({codec or 'unknown'}) -> {out_path}", flush=True)

    is_jpeg = codec.lower() in ("mjpeg", "jpeg", "jpg")
    if w >= target_w and h >= target_h and is_jpeg:
        return w, h

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    tmp_up = f"{out_path}.up.jpg"
    vf = (
        f"scale={target_w}:{target_h}:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop={target_w}:{target_h},"
        f"unsharp=5:5:0.35:5:5:0.0"
    )
    try:
        subprocess.run(
            [ffmpeg_bin, "-y", "-i", out_path, "-vf", vf, "-frames:v", "1", "-q:v", "2", tmp_up],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
        )
        os.replace(tmp_up, out_path)
        return target_w, target_h
    except Exception:
        if os.path.isfile(tmp_up):
            try:
                os.remove(tmp_up)
            except Exception:
                pass
    # Pillow fallback (handles animated WebP / unusual containers cleanly)
    try:
        from PIL import Image
        with Image.open(out_path) as im:
            im.seek(0)
            rgb = im.convert("RGB")
            if rgb.width < target_w or rgb.height < target_h:
                scale = max(target_w / max(1, rgb.width), target_h / max(1, rgb.height))
                nw = max(target_w, int(round(rgb.width * scale)))
                nh = max(target_h, int(round(rgb.height * scale)))
                rgb = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
                left = (nw - target_w) // 2
                top = (nh - target_h) // 2
                rgb = rgb.crop((left, top, left + target_w, top + target_h))
            rgb.save(tmp_up, format="JPEG", quality=92)
        os.replace(tmp_up, out_path)
        return _probe_image_size(out_path)
    except Exception:
        if os.path.isfile(tmp_up):
            try:
                os.remove(tmp_up)
            except Exception:
                pass
        return w, h


class FlowAuthRequiredError(RuntimeError):
    """Raised when Chrome CDP is unavailable or Google Flow requires login/CAPTCHA."""


class FlowGenerationError(RuntimeError):
    """Raised when Google Flow fails to produce an image within timeout."""


def _cdp_ws_url() -> str:
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=5) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        ws = info.get("webSocketDebuggerUrl")
        if not ws:
            raise FlowAuthRequiredError("Chrome CDP did not return a webSocketDebuggerUrl.")
        return ws
    except FlowAuthRequiredError:
        raise
    except Exception as exc:
        raise FlowAuthRequiredError(
            f"Chrome CDP is not reachable on {CDP_URL}. Ensure Chromium is running on :99 ({exc})."
        ) from exc


async def _find_or_open_flow_page(browser):
    for ctx in browser.contexts:
        for page in ctx.pages:
            url = (page.url or "").lower()
            if "labs.google" in url or "flow.google.com" in url:
                return page
    ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
    page = await ctx.new_page()
    await page.goto(FLOW_URL, wait_until="domcontentloaded", timeout=45000)
    await asyncio.sleep(2.0)
    return page


async def _check_auth_gate(page) -> None:
    url = (page.url or "").lower()
    if "accounts.google.com" in url or "/signin" in url:
        raise FlowAuthRequiredError(
            "Google Flow requires login. Open VNC (port 5900) and sign in to Google Flow on Chrome, then try again."
        )
    body_text = ""
    try:
        body_text = (await page.inner_text("body"))[:3000].lower()
    except Exception:
        pass
    for marker in ("verify you are human", "unusual traffic", "captcha", "turnstile", "sign in to continue"):
        if marker in body_text:
            raise FlowAuthRequiredError(
                "Google Flow presented a sign-in or verification challenge. Complete it manually in Chrome over VNC (port 5900) and retry."
            )


UNIFIED_VISUAL_IDENTITY = {
    "linework_and_medium": (
        "Detailed pen-and-ink line art featuring fine hatching and cross-hatching for shading, "
        "layered over soft watercolor washes on an aged, parchment-textured background."
    ),
    "color_palette": (
        "A warm, muted vintage palette of sepia, cream, burnt ochre, and deep indigo shadows, "
        "contrasted by a single vibrant pop of glowing red-orange on the key focal subject to anchor the viewer's eye."
    ),
    "framing_and_motifs": (
        "Full-bleed edge-to-edge composition with no outer border, no decorative frame, and no tarot-card styling; "
        "use clean, minimal ink callout boxes or frames only around specific in-scene text or diagram highlights when needed for clarity."
    ),
    "celestial_and_atmospheric_details": (
        "Stylized, swirling wind currents, puffy vintage clouds, tiny hand-drawn stars, "
        "and dotted aroma/energy lines that give the scene a slightly mystical, magical-realism feel."
    ),
}

UNIFIED_STYLE_SUFFIX = (
    "STRICT VISUAL STYLE: "
    f"{UNIFIED_VISUAL_IDENTITY['linework_and_medium']} "
    f"{UNIFIED_VISUAL_IDENTITY['color_palette']} "
    f"{UNIFIED_VISUAL_IDENTITY['framing_and_motifs']} "
    f"{UNIFIED_VISUAL_IDENTITY['celestial_and_atmospheric_details']}"
)


_OWN_STYLE_MARKERS = (
    "watercolor",
    "water-colour",
    "gouache",
    "acrylic",
    "oil painting",
    "digital painting",
    "photograph",
    "photorealistic",
    "3d render",
    "vector art",
    "flat illustration",
    "charcoal",
    "pastel",
    "collage",
    "pen-and-ink",
    "ink line art",
    "hand-inked",
    "engraving",
    "etching",
    "lithograph",
    "woodcut",
    "risograph",
    "tarot card",
    "card illustration",
    "thumbnail plate",
)


def _declares_own_style(text: str) -> bool:
    """True when the prompt already states its own medium instead of needing the house ink style."""
    lower = str(text or "").lower()
    return any(marker in lower for marker in _OWN_STYLE_MARKERS)


def apply_unified_visual_style(prompt: str) -> str:
    """Enforce the strict unified pen-and-ink parchment/watercolor visual identity on every Flow prompt."""
    obj = plate_prompt.parse_plate_prompt(prompt)
    if obj is not None:
        if not str(obj.get("style") or "").strip():
            obj = dict(obj)
            obj["style"] = UNIFIED_STYLE_SUFFIX
        return json.dumps(obj, ensure_ascii=False, indent=2)
    base = str(prompt or "").strip()
    if not base:
        return base
    if _declares_own_style(base):
        return base
    lower = base.lower()
    if "pen-and-ink line art" in lower and "parchment-textured background" in lower:
        return base
    return f"{base.rstrip('. ')}. {UNIFIED_STYLE_SUFFIX}"


async def generate_flow_image(prompt: str, out_path: str, aspect_ratio: str = "9:16", enforce_style: bool = True) -> str:
    """Generate a single image in Google Flow via CDP 9223 and save it to ``out_path``."""
    prompt = apply_unified_visual_style(prompt) if enforce_style else str(prompt or "").strip()
    if not prompt:
        raise ValueError("Prompt is empty.")

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise FlowGenerationError("Playwright is not installed in this environment.") from exc

    ws_url = _cdp_ws_url()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    async with job_queue.acquire_cdp_lock():
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(ws_url)
            page = await _find_or_open_flow_page(browser)
            await _check_auth_gate(page)

            # Snapshot ALL existing image srcs (including lazy/offscreen) so we only detect newly generated output
            existing_srcs = set(
                await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .filter(i => i.src)
                        .map(i => i.src)"""
                )
            )

            await page.bring_to_front()
            await asyncio.sleep(0.4)

            # Ensure Flow is in Image mode (not leftover Video mode)
            for selector in (
                "button:has-text('Image')",
                "[role='tab']:has-text('Image')",
                "[aria-label*='Image' i]",
            ):
                try:
                    btn = page.locator(selector).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click()
                        await asyncio.sleep(0.3)
                        break
                except Exception:
                    pass

            # Locate visible prompt input (Flow uses contenteditable role=textbox)
            box = page.locator("[contenteditable='true'][role='textbox']").first
            if not await box.is_visible():
                # Reload current project view if a filter/drawer hid the floating prompt bar
                await page.reload(wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(2.5)
            try:
                await box.wait_for(state="visible", timeout=15000)
            except Exception as exc:
                await _check_auth_gate(page)
                raise FlowGenerationError(
                    "Could not find the Google Flow prompt box. Open Google Flow in Chrome over VNC and enter the image workspace."
                ) from exc

            # Clear any leftover prompt and type new prompt
            try:
                clear_btn = page.locator("button[aria-label='Clear prompt']").first
                if await clear_btn.count() > 0 and await clear_btn.is_visible():
                    await clear_btn.click()
                    await asyncio.sleep(0.2)
            except Exception:
                pass

            await box.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await box.fill(prompt)
            await asyncio.sleep(0.35)
            try:
                filled_txt = (await box.inner_text() or "").strip()
                if len(filled_txt) < min(20, len(prompt.strip())):
                    await page.keyboard.press("Control+A")
                    await page.keyboard.press("Backspace")
                    await page.keyboard.insert_text(prompt)
                    await asyncio.sleep(0.35)
            except Exception:
                pass

            # Click Flow's Start generation button (or fallback submit)
            submit = page.locator(
                "button[aria-label='Start generation'], button[type='submit'], button:has-text('Create'), button:has-text('Generate')"
            ).first
            if await submit.count() > 0 and await submit.is_visible():
                await submit.click()
            else:
                await box.press("Enter")

            # Wait up to 120s for a new image to finish rendering (Flow prepends newest at top -> index 0)
            target_src: Optional[str] = None
            await asyncio.sleep(4.0)
            for _ in range(58):
                await asyncio.sleep(2.0)
                await _check_auth_gate(page)
                srcs = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .filter(i => i.complete && Math.max(i.naturalWidth, i.naturalHeight) >= 400 && i.naturalWidth >= 200 && i.src)
                        .map(i => i.src)"""
                )
                new_srcs = [s for s in srcs if s not in existing_srcs]
                if new_srcs:
                    await asyncio.sleep(0.8)
                    srcs2 = await page.evaluate(
                        """() => Array.from(document.querySelectorAll('img'))
                            .filter(i => i.complete && Math.max(i.naturalWidth, i.naturalHeight) >= 400 && i.naturalWidth >= 200 && i.src)
                            .map(i => i.src)"""
                    )
                    new_srcs2 = [s for s in srcs2 if s not in existing_srcs]
                    target_src = (new_srcs2 or new_srcs)[0]
                    break

            if not target_src:
                raise FlowGenerationError("Timed out waiting for Google Flow to generate the image.")

            # Download original bytes using browser context cookies first (full-res CDN variant), fallback to canvas
            raw_bytes: Optional[bytes] = await _download_media_bytes(page, target_src, "image/")

            if not raw_bytes:
                b64_data = await page.evaluate(
                    """(src) => {
                        const img = Array.from(document.querySelectorAll('img')).find(i => i.src === src);
                        if (!img) return null;
                        const c = document.createElement('canvas');
                        c.width = img.naturalWidth;
                        c.height = img.naturalHeight;
                        const ctx = c.getContext('2d');
                        ctx.drawImage(img, 0, 0);
                        return c.toDataURL('image/jpeg', 0.94).split(',')[1] || null;
                    }""",
                    target_src,
                )
                if b64_data:
                    raw_bytes = base64.b64decode(b64_data)

            if not raw_bytes:
                raise FlowGenerationError("Generated image appeared in Flow but could not be downloaded.")
            tmp_path = f"{out_path}.tmp"
            with open(tmp_path, "wb") as f:
                f.write(raw_bytes)
            os.replace(tmp_path, out_path)
            _ensure_min_resolution(out_path, aspect_ratio)
            return out_path


_TEXT_INTENT_RE = re.compile(
    r"\b(text|headline|title|lettering|letters|calligraph\w*|reading|caption|wording|spell(?:ed|ing)?)\b",
    re.I,
)
_NEGATED_TEXT_RE = re.compile(
    r"\b(?:no|without|zero|free of|avoid|exclude)\b[^.;]{0,48}?\b(?:text|lettering|letters|words|wording|caption|headline|title)\b",
    re.I,
)


def _prompt_includes_text(prompt: str) -> bool:
    """True only when the prompt asks Flow to *draw* Arabic text.

    Negated clauses ("no text", "without text", "text-free") are removed first,
    so an art-only prompt is never mistaken for a text-bearing one.
    """
    p = _NEGATED_TEXT_RE.sub(" ", str(prompt or ""))
    if not re.search(r"[\u0600-\u06FF]", p):
        return False
    return bool(_TEXT_INTENT_RE.search(p))


def _strip_text_clauses_for_bg(prompt: str) -> str:
    """Strip text/headline/ribbon instructions so cover_bg is a clean art-only render."""
    cleaned = re.sub(r'"[^"]*[\u0600-\u06FF][^"]*"', "", str(prompt or ""))
    cleaned = re.sub(r"[\u0600-\u06FF]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:")
    return f"{cleaned}, clean art-only illustration, no text, no words, no ribbons, no banners"


async def generate_reel_cover(
    rdir: str,
    prompt: str,
    aspect_ratio: str = "9:16",
    **_ignored: Any,
) -> dict:
    """Send the saved thumbnail prompt to Google Flow verbatim and save it as thumb.jpg.

    No style prefix, no text rendering, no PIL stamping, no cover_bg duplicate:
    the prompt file is the whole instruction.
    """
    text = str(prompt or "").strip()
    if not text:
        raise ValueError("Prompt is empty.")
    thumb_path = os.path.join(rdir, "thumb.jpg")
    await generate_flow_image(text, thumb_path, aspect_ratio=aspect_ratio, enforce_style=False)
    w, h = _probe_image_size(thumb_path)
    return {
        "thumb": "thumb.jpg",
        "width": w,
        "height": h,
        "size_bytes": os.path.getsize(thumb_path),
        "prompt_chars": len(text),
        "prompt_sent": text,
    }


async def generate_reel_post(
    rdir: str,
    prompt: str,
    aspect_ratio: str = "9:16",
    **_ignored: Any,
) -> dict:
    """Send the saved post prompt to Google Flow verbatim and save it as post.jpg."""
    text = str(prompt or "").strip()
    if not text:
        raise ValueError("Prompt is empty.")
    post_path = os.path.join(rdir, "post.jpg")
    await generate_flow_image(text, post_path, aspect_ratio=aspect_ratio, enforce_style=False)
    w, h = _probe_image_size(post_path)
    return {
        "post": "post.jpg",
        "width": w,
        "height": h,
        "size_bytes": os.path.getsize(post_path),
        "prompt_chars": len(text),
        "prompt_sent": text,
    }


async def generate_reel_bg(rdir: str, prompt: str, aspect_ratio: str = "9:16") -> dict:
    """Generate reel_bg.jpg in Google Flow for use as the full-timeline reel background."""
    bg_path = os.path.join(rdir, "reel_bg.jpg")
    await generate_flow_image(prompt, bg_path, aspect_ratio=aspect_ratio)
    return {
        "reel_bg": "reel_bg.jpg",
        "size_bytes": os.path.getsize(bg_path),
    }


async def generate_flow_video(
    prompt: str,
    out_path: str,
    aspect_ratio: str = "9:16",
    duration_sec: float = 4.0,
    enforce_style: bool = True,
) -> str:
    """Generate a 3s-4s video in Google Flow via CDP 9223 and save normalized MP4 to ``out_path``."""
    prompt = apply_unified_visual_style(prompt) if enforce_style else str(prompt or "").strip()
    if not prompt:
        raise ValueError("Prompt is empty.")
    target_dur = max(3.0, min(4.0, float(duration_sec or 4.0)))

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise FlowGenerationError("Playwright is not installed in this environment.") from exc

    ws_url = _cdp_ws_url()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    raw_tmp = f"{out_path}.raw.mp4"

    async with job_queue.acquire_cdp_lock():
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(ws_url)
            page = await _find_or_open_flow_page(browser)
            await _check_auth_gate(page)

            # Snapshot existing video elements before submission
            existing_vids = set(
                await page.evaluate(
                    """() => Array.from(document.querySelectorAll('video'))
                        .map(v => v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '')
                        .filter(Boolean)"""
                )
            )

            await page.bring_to_front()
            await asyncio.sleep(0.4)

            # Switch to Video mode in Google Flow if a Video tab/button is visible
            for selector in (
                "button:has-text('Video')",
                "[role='tab']:has-text('Video')",
                "[aria-label*='Video' i]",
            ):
                try:
                    btn = page.locator(selector).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click()
                        await asyncio.sleep(0.35)
                        break
                except Exception:
                    pass

            box = page.locator("[contenteditable='true'][role='textbox']").first
            if not await box.is_visible():
                await page.reload(wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(2.5)
            try:
                await box.wait_for(state="visible", timeout=15000)
            except Exception as exc:
                await _check_auth_gate(page)
                raise FlowGenerationError(
                    "Could not find the Google Flow prompt box. Open Google Flow in Chrome over VNC and enter the video workspace."
                ) from exc

            await box.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await box.fill(prompt)
            await asyncio.sleep(0.35)
            try:
                filled_txt = (await box.inner_text() or "").strip()
                if len(filled_txt) < min(20, len(prompt.strip())):
                    await page.keyboard.press("Control+A")
                    await page.keyboard.press("Backspace")
                    await page.keyboard.insert_text(prompt)
                    await asyncio.sleep(0.35)
            except Exception:
                pass

            submit = page.locator(
                "button[aria-label='Start generation'], button[type='submit'], button:has-text('Create'), button:has-text('Generate')"
            ).first
            if await submit.count() > 0 and await submit.is_visible():
                await submit.click()
            else:
                await box.press("Enter")

            # Video generation takes longer than images; poll up to 240s
            target_src: Optional[str] = None
            for _ in range(120):
                await asyncio.sleep(2.0)
                await _check_auth_gate(page)
                srcs = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('video'))
                        .map(v => v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '')
                        .filter(Boolean)"""
                )
                for s in srcs:
                    if s not in existing_vids:
                        target_src = s
                        break
                if target_src:
                    break

            if not target_src:
                raise FlowGenerationError("Timed out waiting for Google Flow to generate the video.")

            raw_bytes: Optional[bytes] = await _download_media_bytes(page, target_src, ("video/", "application/octet-stream"), timeout_ms=60000)

            if not raw_bytes:
                raise FlowGenerationError("Generated video appeared in Flow but could not be downloaded.")

            with open(raw_tmp, "wb") as f:
                f.write(raw_bytes)

    # Normalize to 30fps and clamp duration strictly to [3.0, 4.0] seconds
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    w, h = (1920, 1080) if aspect_ratio == "16:9" else (1080, 1920)
    tmp_out = f"{out_path}.tmp.mp4"
    subprocess.run(
        [
            ffmpeg_bin, "-y", "-i", raw_tmp,
            "-t", f"{target_dur:.2f}",
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30,format=yuv420p",
            "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            tmp_out,
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    try:
        os.remove(raw_tmp)
    except OSError:
        pass
    os.replace(tmp_out, out_path)
    return out_path


_MOTION_SCENE_RE = re.compile(
    r"(?:"
    r"under\s+a\s+(?:lens|microscope)|through\s+a\s+(?:lens|microscope)|microscop(?:ic|e)|magnifying|cellular|plankton|"
    r"inside\s+a\s+liquid|underwater|in\s+(?:the\s+)?(?:water|ocean|sea|liquid)|submerged|ocean\s+floor|seabed|currents?|flowing|swirling|bubbling|waves?|"
    r"in\s+motion|moving|eroding|erosion|forming|depositing|accumulating|drifting|rising|falling|crumbling|carving|process\s+happening|time[- ]?lapse|slowly\s+(?:blowing|moving|drifting|turning)|panning|tracking\s+shot|"
    r"تحت\s+(?:العدسة|المجهر|الماء)|مجهر|كائنات\s+مجهرية|في\s+(?:الماء|البحر|القاع|سائل)|تحت\s+الماء|يتدفق|تيارات|"
    r"حركة|يتحرك|تتحرك|تآكل|تترسب|تتراكم|تتشكل|ينحت|عملية"
    r")",
    re.IGNORECASE,
)


def resolve_scene_media_type(
    scene: dict,
    default_media_type: Optional[str] = None,
) -> Tuple[str, Optional[float]]:
    """Resolve (media_type, duration_sec) per scene after the scene is written.

    Rule:
    1. Explicit scene['media_type'] ('image' or 'video') wins.
    2. Otherwise, explicit batch default_media_type ('image' or 'video') wins.
    3. Otherwise (when neither is specified), infer 'video' if the scene's
       framing/prompt/description is under a lens, inside a liquid, in motion,
       or a process happening; else 'image'.
    """
    explicit = str(scene.get("media_type") or "").strip().lower()
    batch_default = str(default_media_type or "").strip().lower()
    if explicit in ("image", "video"):
        resolved_type = explicit
    elif batch_default in ("image", "video"):
        resolved_type = batch_default
    else:
        haystack = " ".join(
            str(scene.get(k) or "")
            for k in ("framing", "motion", "action", "camera", "description", "scene_type", "prompt")
        )
        resolved_type = "video" if _MOTION_SCENE_RE.search(haystack) else "image"

    raw_dur = scene.get("duration_sec")
    if resolved_type == "video":
        try:
            dur = float(raw_dur if raw_dur is not None else 4.0)
        except Exception:
            dur = 4.0
        dur = round(max(3.0, min(4.0, dur)), 2)
        return resolved_type, dur

    if raw_dur is not None:
        try:
            return resolved_type, round(float(raw_dur), 2)
        except Exception:
            pass
    return resolved_type, None


async def generate_flow_scenes(
    rdir: str,
    scenes: list[dict],
    media_type: Optional[str] = None,
    aspect_ratio: str = "9:16",
) -> list[dict]:
    """Generate N Flow scenes, resolving media_type and duration_sec per scene."""
    if not scenes:
        raise ValueError("scenes[] must contain at least 1 scene.")
    fallback_kind = str(media_type or "").strip().lower() or None
    if fallback_kind is not None and fallback_kind not in ("image", "video"):
        raise ValueError("media_type must be 'image' or 'video'.")

    scenes_dir = os.path.join(rdir, "scenes")
    brolls_dir = os.path.join(rdir, "brolls")
    os.makedirs(scenes_dir, exist_ok=True)
    os.makedirs(brolls_dir, exist_ok=True)
    results: list[dict] = []

    for idx, scene in enumerate(scenes, start=1):
        scene_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(scene.get("scene_id") or f"scene_{idx:02d}")).strip("_") or f"scene_{idx:02d}"
        raw_prompt = scene.get("prompt")
        parsed_prompt = plate_prompt.parse_plate_prompt(raw_prompt)
        prompt = plate_prompt.serialize_plate_prompt(raw_prompt)
        stored_prompt = parsed_prompt if parsed_prompt is not None else prompt
        if not prompt:
            raise ValueError(f"Scene '{scene_id}' is missing a prompt.")
        placement = str(scene.get("placement") or "center").strip().lower()
        kind, dur = resolve_scene_media_type(scene, default_media_type=fallback_kind)
        seed = scene.get("seed")

        # Cost rule: never call Flow for a scene that has a template overlay unless its plate is missing.
        if scene.get("overlay"):
            existing_rel = str(scene.get("asset") or f"scenes/{scene_id}.jpg").strip()
            existing_abs = os.path.join(rdir, existing_rel)
            if os.path.isfile(existing_abs) and os.path.getsize(existing_abs) > 0:
                results.append({
                    "scene_id": scene_id,
                    "prompt": stored_prompt,
                    "media_type": "image",
                    "duration_sec": dur,
                    "model": str(scene.get("model") or "google-flow-image"),
                    "seed": seed,
                    "asset": existing_rel,
                    "placement": placement,
                    "size_bytes": os.path.getsize(existing_abs),
                    "reused": True,
                })
                continue

        if kind == "image":
            out_path = os.path.join(scenes_dir, f"{scene_id}.jpg")
            await generate_flow_image(prompt, out_path, aspect_ratio=aspect_ratio)
            item: dict = {
                "scene_id": scene_id,
                "prompt": stored_prompt,
                "media_type": "image",
                "duration_sec": dur,
                "model": str(scene.get("model") or "google-flow-image"),
                "seed": seed,
                "asset": f"scenes/{scene_id}.jpg",
                "placement": placement,
                "size_bytes": os.path.getsize(out_path),
            }
            results.append(item)
        else:
            video_dur = dur if dur is not None else 4.0
            out_path = os.path.join(brolls_dir, f"{scene_id}.mp4")
            await generate_flow_video(prompt, out_path, aspect_ratio=aspect_ratio, duration_sec=video_dur)
            results.append({
                "scene_id": scene_id,
                "prompt": stored_prompt,
                "media_type": "video",
                "duration_sec": round(video_dur, 2),
                "model": str(scene.get("model") or "google-flow-video"),
                "seed": seed,
                "asset": f"brolls/{scene_id}.mp4",
                "placement": placement,
                "size_bytes": os.path.getsize(out_path),
            })

    if len(results) != len(scenes):
        raise FlowGenerationError(
            f"Scene count mismatch: requested {len(scenes)} scene(s), generated {len(results)}."
        )
    return results
