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

import flow_bulk_matcher
import job_queue
import plate_prompt

logger = logging.getLogger("reels-studio.flow")

CDP_URL = os.environ.get("REELS_CDP_URL", "http://127.0.0.1:9223").rstrip("/")
DEFAULT_FLOW_VIDEOS_URL = "https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7"
DEFAULT_FLOW_IMAGES_URL = "https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357"

FLOW_VIDEOS_URL = (
    os.environ.get("REELS_FLOW_VIDEOS_URL", "").strip()
    or DEFAULT_FLOW_VIDEOS_URL
)
FLOW_IMAGES_URL = (
    os.environ.get("REELS_FLOW_IMAGES_URL", "").strip()
    or os.environ.get("REELS_FLOW_URL", "").strip()
    or DEFAULT_FLOW_IMAGES_URL
)
# Legacy alias kept for backwards compatibility (points to Flow Images project)
FLOW_URL = os.environ.get("REELS_FLOW_URL", "").strip() or FLOW_IMAGES_URL
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAKE_THUMB_SCRIPT = os.path.join(BASE_DIR, "make_reel_thumb.py")

_FLOW_PROJECT_ID_RE = re.compile(r"/project/([^/?#]+)", re.IGNORECASE)


def get_flow_url(media_type: str = "image") -> str:
    """Return the configured Google Flow project URL for 'image' or 'video'."""
    kind = str(media_type or "image").strip().lower()
    if kind in ("video", "videos", "flow-videos"):
        return (os.environ.get("REELS_FLOW_VIDEOS_URL") or "").strip() or FLOW_VIDEOS_URL
    if kind in ("image", "images", "flow-images", "cover", "bg"):
        return (os.environ.get("REELS_FLOW_IMAGES_URL") or "").strip() or FLOW_IMAGES_URL
    raise ValueError(f"Unsupported Flow media_type {media_type!r}; expected 'image' or 'video'.")


def get_flow_urls() -> dict[str, str]:
    """Return both configured Google Flow project URLs (images and videos)."""
    return {
        "images": get_flow_url("image"),
        "videos": get_flow_url("video"),
    }


def _flow_project_key(url: str) -> str:
    """Normalize a Flow URL to its canonical project key (e.g. 'project/<uuid>')."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    m = _FLOW_PROJECT_ID_RE.search(raw)
    if m:
        return f"project/{m.group(1).lower()}"
    return raw.split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()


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


async def _find_or_open_flow_page(
    browser,
    media_type: str = "image",
    target_url: Optional[str] = None,
):
    """Find the open Chrome tab matching the dedicated Flow project URL, or open it.

    Flow Images and Flow Videos use separate project URLs so image jobs never
    land in the Videos project (or vice versa) and never clobber each other's tab.
    """
    dest_url = (target_url or get_flow_url(media_type)).strip()
    dest_key = _flow_project_key(dest_url)
    generic_flow_page = None

    for ctx in browser.contexts:
        for page in ctx.pages:
            url = (page.url or "").strip()
            if not url:
                continue
            if dest_key and _flow_project_key(url) == dest_key:
                return page
            low = url.lower()
            if (
                generic_flow_page is None
                and ("labs.google" in low or "flow.google.com" in low)
                and not _FLOW_PROJECT_ID_RE.search(url)
            ):
                generic_flow_page = page

    if generic_flow_page is not None:
        page = generic_flow_page
    else:
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = await ctx.new_page()

    logger.info("Opening Google Flow (%s) -> %s", media_type, dest_url)
    await page.goto(dest_url, wait_until="domcontentloaded", timeout=45000)
    await asyncio.sleep(2.0)
    return page


async def _assert_flow_project(
    page,
    media_type: str,
    target_url: Optional[str] = None,
) -> None:
    """Verify auth and guard against spending Flow credits in the wrong project tab."""
    await _check_auth_gate(page)
    dest_url = (target_url or get_flow_url(media_type)).strip()
    dest_key = _flow_project_key(dest_url)
    if dest_key.startswith("project/") and _flow_project_key(page.url or "") != dest_key:
        raise FlowGenerationError(
            f"Refusing to submit {media_type} prompt on wrong Flow tab ({page.url!r}); "
            f"expected {dest_url!r}."
        )


def _normalize_media_key(url: str) -> str:
    """Normalize a Flow media URL to a stable identity key across <img>/<video> and size suffixes."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    base = raw.split("#", 1)[0].split("?", 1)[0]
    return _CDN_SIZE_SUFFIX_RE.sub("", base)


async def _ensure_prompt_box_ready(page, media_type: str):
    """Ensure the Flow Agent chat prompt textbox is visible, backing out of drawers if needed."""
    box = page.locator("[contenteditable='true'][role='textbox']").first
    for _ in range(2):
        try:
            if await box.count() > 0 and await box.is_visible():
                return box
        except Exception:
            pass
        # If Agent settings or Session history drawer is open, click its Back button first.
        try:
            back = page.locator("button[aria-label='Back']").first
            if await back.count() > 0 and await back.is_visible():
                await back.click()
                await asyncio.sleep(0.5)
                continue
        except Exception:
            pass
        break

    try:
        if await box.count() > 0 and await box.is_visible():
            return box
    except Exception:
        pass

    await page.reload(wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(2.5)
    box = page.locator("[contenteditable='true'][role='textbox']").first
    try:
        await box.wait_for(state="visible", timeout=15000)
        return box
    except Exception as exc:
        await _check_auth_gate(page)
        raise FlowGenerationError(
            f"Could not find the Google Flow prompt box. Open Google Flow in Chrome over VNC and enter the {media_type} workspace."
        ) from exc


async def _fill_prompt_box(page, box, prompt: str) -> None:
    """Clear any leftover text in Flow's contenteditable prompt box and insert ``prompt``."""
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


_SUBMIT_PRIORITY_SELECTORS = (
    "button[aria-label='Start generation']",
    "button[type='submit']",
)


async def _find_submit_button(page):
    """Locate Flow's actual submit button in strict priority order.

    Avoids comma-joined `.first` selectors that match earlier chat buttons in DOM
    order such as 'Show thinking arrow_forward_ios', 'Create new session', or
    'Create a few versions of an image'.
    """
    for sel in _SUBMIT_PRIORITY_SELECTORS:
        loc = page.locator(sel)
        cnt = await loc.count()
        for idx in range(cnt):
            cand = loc.nth(idx)
            try:
                if await cand.is_visible():
                    return cand
            except Exception:
                continue

    # Last-resort exact-text scan (only exact icon/label buttons, never suggestion/history chips)
    btns = page.locator("button")
    cnt = await btns.count()
    for idx in range(cnt - 1, -1, -1):
        cand = btns.nth(idx)
        try:
            if not await cand.is_visible():
                continue
            txt = re.sub(r"\s+", " ", (await cand.inner_text() or "")).strip().lower()
            if txt in ("arrow_forward", "generate", "create"):
                return cand
        except Exception:
            continue
    return None


async def _click_submit_button(page, box) -> str:
    """Click Flow's submit button once enabled, or fall back to pressing Enter."""
    submit = await _find_submit_button(page)
    if submit is not None:
        for _ in range(15):
            try:
                if not await submit.is_disabled():
                    break
            except Exception:
                break
            await asyncio.sleep(0.2)
        if await submit.is_disabled():
            raise FlowGenerationError(
                "Google Flow 'Start generation' button remained disabled after filling the prompt."
            )
        await submit.click()
        return (await submit.get_attribute("aria-label")) or "submit"
    await box.press("Enter")
    return "Enter"


async def _maybe_approve_flow_generation(page) -> bool:
    """Click an active Flow credit-confirmation 'Approve' button if prompted for this job."""
    btns = page.locator("button")
    try:
        cnt = await btns.count()
    except Exception:
        return False
    for idx in range(cnt - 1, -1, -1):
        cand = btns.nth(idx)
        try:
            if not await cand.is_visible() or await cand.is_disabled():
                continue
            txt = re.sub(r"\s+", " ", (await cand.inner_text() or "")).strip().lower()
            # Match ONLY exact single-generation "Approve" (with optional Material icon "check")
            if txt in ("approve", "check approve"):
                logger.info("Flow credit confirmation detected; clicking 'Approve' for requested generation.")
                await cand.click()
                await asyncio.sleep(0.5)
                return True
        except Exception:
            continue
    return False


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
    "medium": (
        "hand-cut documentary paper collage on aged newsprint and archival map surfaces, "
        "black and white halftone photograph cutouts with rough scissor-cut edges and offset accent strokes, "
        "torn paper edges, masking tape fragments, typewriter caption strips, rubber stamp marks, "
        "red string and brass pins where the story calls for connections"
    ),
    "palette": (
        "desaturated archival palette of tan, ink black, and halftone gray "
        "with ONE hot red signal accent and a restrained mustard yellow secondary"
    ),
    "lighting": (
        "matte, flat even documentary lighting with soft cutout drop shadows, "
        "visible print grain and paper fiber, no dark vignettes or black overlays"
    ),
    "framing": (
        "full-bleed edge-to-edge aged newsprint and archival map surface, "
        "no outer border, no decorative frame, no tarot-card styling"
    ),
}

UNIFIED_STYLE_SUFFIX = (
    "STRICT VISUAL STYLE: "
    f"{UNIFIED_VISUAL_IDENTITY['medium']}. "
    f"{UNIFIED_VISUAL_IDENTITY['palette']}. "
    f"{UNIFIED_VISUAL_IDENTITY['lighting']}. "
    f"{UNIFIED_VISUAL_IDENTITY['framing']}."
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
    """Enforce the strict unified hand-cut documentary paper collage visual identity on every Flow prompt."""
    obj = plate_prompt.parse_plate_prompt(prompt)
    if obj is not None:
        if not obj.get("style"):
            obj = dict(obj)
            obj["style"] = {
                "medium": UNIFIED_VISUAL_IDENTITY["medium"],
                "palette": UNIFIED_VISUAL_IDENTITY["palette"],
                "lighting": UNIFIED_VISUAL_IDENTITY["lighting"],
            }
        return json.dumps(obj, ensure_ascii=False, indent=2)
    base = str(prompt or "").strip()
    if not base:
        return base
    if _declares_own_style(base):
        return base
    lower = base.lower()
    if "hand-cut documentary paper collage" in lower and "aged newsprint" in lower:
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
            page = await _find_or_open_flow_page(browser, media_type="image")
            await _assert_flow_project(page, "image")

            await page.bring_to_front()
            await asyncio.sleep(0.4)

            # Switch to Image tab only on legacy tabbed Flow UI (avoid clicking filter/defaults buttons)
            try:
                btn = page.locator("[role='tab']:has-text('Image')").first
                if await btn.count() > 0 and await btn.is_visible():
                    await btn.click()
                    await asyncio.sleep(0.3)
            except Exception:
                pass

            box = await _ensure_prompt_box_ready(page, "image")

            # Snapshot ALL existing image keys (normalized across size suffixes) right before submit
            existing_keys = {
                _normalize_media_key(s)
                for s in await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .map(i => i.currentSrc || i.src || '')
                        .filter(Boolean)"""
                )
            }

            await _fill_prompt_box(page, box, prompt)

            # Click Flow's Start generation button in strict priority order
            await _assert_flow_project(page, "image")
            await _click_submit_button(page, box)

            # Wait up to 120s for a new image to finish rendering (Flow prepends newest at top -> index 0)
            target_src: Optional[str] = None
            await asyncio.sleep(4.0)
            for _ in range(58):
                await asyncio.sleep(2.0)
                await _check_auth_gate(page)
                await _maybe_approve_flow_generation(page)
                srcs = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .filter(i => i.complete && Math.max(i.naturalWidth, i.naturalHeight) >= 400 && i.naturalWidth >= 200 && (i.currentSrc || i.src))
                        .map(i => i.currentSrc || i.src)"""
                )
                new_srcs = [s for s in srcs if _normalize_media_key(s) not in existing_keys]
                if new_srcs:
                    await asyncio.sleep(0.8)
                    srcs2 = await page.evaluate(
                        """() => Array.from(document.querySelectorAll('img'))
                            .filter(i => i.complete && Math.max(i.naturalWidth, i.naturalHeight) >= 400 && i.naturalWidth >= 200 && (i.currentSrc || i.src))
                            .map(i => i.currentSrc || i.src)"""
                    )
                    new_srcs2 = [s for s in srcs2 if _normalize_media_key(s) not in existing_keys]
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
    """Send the saved unified cover prompt to Google Flow verbatim and save it as cover.jpg."""
    text = str(prompt or "").strip()
    if not text:
        raise ValueError("Prompt is empty.")
    cover_path = os.path.join(rdir, "cover.jpg")
    await generate_flow_image(text, cover_path, aspect_ratio=aspect_ratio, enforce_style=False)
    w, h = _probe_image_size(cover_path)
    return {
        "cover": "cover.jpg",
        "width": w,
        "height": h,
        "size_bytes": os.path.getsize(cover_path),
        "prompt_chars": len(text),
        "prompt_sent": text,
    }


async def generate_reel_post(
    rdir: str,
    prompt: str,
    aspect_ratio: str = "9:16",
    **_ignored: Any,
) -> dict:
    """Deprecated alias for generate_reel_cover (unified cover.jpg)."""
    return await generate_reel_cover(rdir=rdir, prompt=prompt, aspect_ratio=aspect_ratio)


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
            page = await _find_or_open_flow_page(browser, media_type="video")
            await _assert_flow_project(page, "video")

            await page.bring_to_front()
            await asyncio.sleep(0.4)

            # Switch to Video tab only on legacy tabbed Flow UI (avoid clicking filter/defaults buttons)
            try:
                btn = page.locator("[role='tab']:has-text('Video')").first
                if await btn.count() > 0 and await btn.is_visible():
                    await btn.click()
                    await asyncio.sleep(0.35)
            except Exception:
                pass

            box = await _ensure_prompt_box_ready(page, "video")

            # Snapshot ALL existing <video> AND <img> flow.google.com/asb/ keys so an old tile
            # hydrating between thumbnail <img> and <video> is never mistaken for a new video.
            existing_media_keys = {
                _normalize_media_key(s)
                for s in await page.evaluate(
                    """() => {
                        const out = [];
                        for (const v of document.querySelectorAll('video')) {
                            const s = v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '';
                            if (s) out.push(s);
                        }
                        for (const i of document.querySelectorAll('img')) {
                            const s = i.currentSrc || i.src || '';
                            if (s && s.includes('flow.google.com/asb/')) out.push(s);
                        }
                        return out;
                    }"""
                )
                if s
            }

            await _fill_prompt_box(page, box, prompt)
            await _assert_flow_project(page, "video")
            clicked_label = await _click_submit_button(page, box)
            logger.info("Flow video prompt submitted via %s (%d existing media keys)", clicked_label, len(existing_media_keys))

            # Video generation takes ~45-120s; poll up to 240s for a new <video> or play_circle tile.
            target_src: Optional[str] = None
            target_dl_idx: Optional[int] = None
            await asyncio.sleep(4.0)
            for _ in range(118):
                await asyncio.sleep(2.0)
                await _check_auth_gate(page)
                await _maybe_approve_flow_generation(page)

                probe = await page.evaluate(
                    """() => {
                        const videos = Array.from(document.querySelectorAll('video'))
                            .map(v => v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '')
                            .filter(Boolean);
                        const tiles = [];
                        const btns = Array.from(document.querySelectorAll('button[aria-label="Download"]'));
                        btns.forEach((btn, idx) => {
                            let node = btn.parentElement;
                            for (let depth = 0; depth < 8 && node; depth++) {
                                const v = node.querySelector('video');
                                const img = node.querySelector('img[src*="flow.google.com/asb/"]');
                                if (v) {
                                    const s = v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '';
                                    if (s) {
                                        tiles.push({ idx, src: s, kind: 'video' });
                                        break;
                                    }
                                }
                                if (img) {
                                    const s = img.currentSrc || img.src || '';
                                    const isVidTile = (
                                        (img.alt || '').toLowerCase().includes('video')
                                        || (node.innerText || '').includes('play_circle')
                                    );
                                    if (s && isVidTile) {
                                        tiles.push({ idx, src: s, kind: 'video_thumb' });
                                        break;
                                    }
                                }
                                node = node.parentElement;
                            }
                        });
                        return { videos, tiles };
                    }"""
                )

                # Prefer a new tile with a Download button (gives full-quality original MP4 vs preview stream).
                for tile in probe.get("tiles") or []:
                    s = tile.get("src") or ""
                    if s and _normalize_media_key(s) not in existing_media_keys:
                        target_dl_idx = int(tile["idx"])
                        target_src = s
                        break
                if target_dl_idx is not None:
                    await asyncio.sleep(1.0)
                    break

                # Fallback: bare <video> element without an enclosing Download button
                for s in probe.get("videos") or []:
                    if s and _normalize_media_key(s) not in existing_media_keys:
                        target_src = s
                        break
                if target_src:
                    # Wait briefly to see if its Download button mounts, then proceed
                    await asyncio.sleep(1.5)
                    break

            downloaded = False
            target_key = _normalize_media_key(target_src or "")
            if target_dl_idx is not None or target_key:
                try:
                    # Re-resolve the Download button by canonical media key right before clicking
                    resolved_idx = await page.evaluate(
                        """({targetKey, fallbackIdx}) => {
                            const norm = (u) => (u || '').split('#')[0].split('?')[0].replace(/=s\\d+(?:-[^/?#]*)?$/, '');
                            const btns = Array.from(document.querySelectorAll('button[aria-label="Download"]'));
                            if (targetKey) {
                                for (let idx = 0; idx < btns.length; idx++) {
                                    let node = btns[idx].parentElement;
                                    for (let depth = 0; depth < 8 && node; depth++) {
                                        const v = node.querySelector('video');
                                        const img = node.querySelector('img[src*="flow.google.com/asb/"]');
                                        const vs = v ? (v.currentSrc || v.src || (v.querySelector('source') && v.querySelector('source').src) || '') : '';
                                        const isrc = img ? (img.currentSrc || img.src || '') : '';
                                        if ((vs && norm(vs) === targetKey) || (isrc && norm(isrc) === targetKey)) {
                                            return idx;
                                        }
                                        node = node.parentElement;
                                    }
                                }
                            }
                            return (typeof fallbackIdx === 'number' && fallbackIdx >= 0 && fallbackIdx < btns.length)
                                ? fallbackIdx
                                : -1;
                        }""",
                        {"targetKey": target_key, "fallbackIdx": target_dl_idx},
                    )
                    if isinstance(resolved_idx, int) and resolved_idx >= 0:
                        async with page.expect_download(timeout=60000) as dl_info:
                            await page.evaluate(
                                f"""() => {{
                                    const btns = document.querySelectorAll('button[aria-label="Download"]');
                                    if (btns[{resolved_idx}]) btns[{resolved_idx}].click();
                                }}"""
                            )
                        dl = await dl_info.value
                        await dl.save_as(raw_tmp)
                        if os.path.isfile(raw_tmp) and os.path.getsize(raw_tmp) > 0:
                            logger.info(
                                "Flow video downloaded via Download button: %s (%d bytes)",
                                dl.suggested_filename,
                                os.path.getsize(raw_tmp),
                            )
                            downloaded = True
                except Exception as exc:
                    logger.warning("Flow video Download button failed (%s); trying direct fetch fallback.", exc)

            if not downloaded and target_src:
                raw_bytes: Optional[bytes] = await _download_media_bytes(
                    page, target_src, ("video/", "application/octet-stream"), timeout_ms=60000
                )
                if raw_bytes:
                    with open(raw_tmp, "wb") as f:
                        f.write(raw_bytes)
                    logger.info("Flow video downloaded via direct fetch (%d bytes)", len(raw_bytes))
                    downloaded = True

            if not downloaded:
                if target_src or target_dl_idx is not None:
                    raise FlowGenerationError("Generated video appeared in Flow but could not be downloaded.")
                raise FlowGenerationError("Timed out waiting for Google Flow to generate the video.")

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


async def generate_flow_images_bulk(
    image_jobs: list[dict],
    aspect_ratio: str = "9:16",
    *,
    batch_size: int = flow_bulk_matcher.DEFAULT_BATCH_SIZE,
    timeout_sec: int = 240,
    enforce_style: bool = True,
) -> dict[str, dict]:
    """Generate up to 24 Flow images per one-shot batch and save each by exact scene_id.

    Uses ``flow_bulk_matcher.prepare_bulk_prompts`` to place ``scene_id``,
    ``filename_hint``, and ``subject_anchor`` at the top of each JSON prompt,
    submits each batch one-shot to the Flow agent chat box over CDP 9223, waits
    for all new tiles, pairs each tile's ``Download`` button with its DOM
    ``<img>`` ``alt`` metadata (``T0_DOM_ALT``), and falls back to keyword
    matching (including ``…``-truncation prefixes) only if ``alt`` lacks an ID.

    Returns ``{scene_id: {out_path, size_bytes, filename_hint, match_tier, flow_filename}}``.
    """
    if not image_jobs:
        return {}

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise FlowGenerationError("Playwright is not installed in this environment.") from exc

    prepared_inputs: list[dict] = []
    job_by_id: dict[str, dict] = {}
    for idx, job in enumerate(image_jobs, start=1):
        raw_sid = str(job["scene_id"]).strip()
        parsed = plate_prompt.parse_plate_prompt(job["prompt"])
        if parsed is None:
            styled = apply_unified_visual_style(str(job["prompt"])) if enforce_style else str(job["prompt"]).strip()
            p_obj: dict = {
                "task": "image_generation",
                "aspect_ratio": aspect_ratio,
                "scene_and_subjects": styled,
                "negative_prompt": ["scene id or filename hint rendered in image"],
            }
        else:
            p_obj = dict(parsed)
            if enforce_style and not p_obj.get("style"):
                p_obj["style"] = {
                    "medium": UNIFIED_VISUAL_IDENTITY["medium"],
                    "palette": UNIFIED_VISUAL_IDENTITY["palette"],
                    "lighting": UNIFIED_VISUAL_IDENTITY["lighting"],
                }
            p_obj.setdefault("aspect_ratio", aspect_ratio)
        p_obj["scene_id"] = raw_sid
        prepared_inputs.append(p_obj)
        job_by_id[raw_sid.upper()] = job

    bundle = flow_bulk_matcher.prepare_bulk_prompts(prepared_inputs, batch_size=batch_size)
    manifest_by_id = {str(m["scene_id"]).upper(): m for m in bundle["manifest"]}

    ws_url = _cdp_ws_url()
    saved_map: dict[str, dict] = {}

    async with job_queue.acquire_cdp_lock():
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(ws_url)
            page = await _find_or_open_flow_page(browser, media_type="image")
            await _assert_flow_project(page, "image")
            await page.bring_to_front()
            await asyncio.sleep(0.3)
            editor = await _ensure_prompt_box_ready(page, "image")

            seen_keys: set[str] = {
                _normalize_media_key(s)
                for s in await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .map(i => i.currentSrc || i.src || '')
                        .filter(Boolean)"""
                )
            }

            for batch_idx, batch in enumerate(bundle["batches"], start=1):
                batch_ids = [str(item["scene_id"]).upper() for item in batch]
                expected_count = len(batch)
                prompt_text = (
                    f"Generate 1 image for each of the following {expected_count} JSON prompts "
                    f"({expected_count} images total, aspect ratio {aspect_ratio}). "
                    "Treat scene_id and filename_hint as internal metadata only — "
                    "do NOT render them as text inside the images.\n\n"
                    + json.dumps(batch, ensure_ascii=False, indent=2)
                )

                editor = await _ensure_prompt_box_ready(page, "image")
                await editor.click()
                await page.wait_for_timeout(200)
                await page.evaluate(
                    """(txt) => {
                        const el = document.querySelector('[contenteditable="true"][role="textbox"]')
                            || document.querySelector('[contenteditable="true"]');
                        if (!el) throw new Error('Flow prompt input not found');
                        el.focus();
                        document.execCommand('selectAll', false, null);
                        document.execCommand('insertText', false, txt);
                    }""",
                    prompt_text,
                )
                await page.wait_for_timeout(400)

                await _assert_flow_project(page, "image")
                await _click_submit_button(page, editor)
                logger.info("Flow bulk batch %d/%d submitted (%d images)", batch_idx, bundle["batch_count"], expected_count)

                # Wait until all new unique Flow image tiles appear and generation finishes.
                deadline = asyncio.get_event_loop().time() + timeout_sec
                new_srcs: list[str] = []
                while asyncio.get_event_loop().time() < deadline:
                    await _check_auth_gate(page)
                    await _maybe_approve_flow_generation(page)
                    current_srcs = await page.evaluate(
                        """() => Array.from(document.querySelectorAll('img'))
                            .map(i => i.currentSrc || i.src || '')
                            .filter(s => s.includes('flow.google.com/asb/'))"""
                    )
                    unique_new = sorted({s for s in current_srcs if _normalize_media_key(s) not in seen_keys})
                    has_stop = await page.locator('button:has-text("stop")').count()
                    if len(unique_new) >= expected_count and has_stop == 0:
                        new_srcs = unique_new
                        break
                    if unique_new and len(unique_new) > len(new_srcs):
                        new_srcs = unique_new
                    await asyncio.sleep(2.5)

                if not new_srcs:
                    logger.warning("Flow bulk batch %d/%d produced no new tiles before timeout.", batch_idx, bundle["batch_count"])
                    continue

                # Pair each new tile's Download button with the longest DOM alt attribute for its src.
                tile_meta = await page.evaluate(
                    """(newSrcList) => {
                        const wanted = new Set(newSrcList);
                        const altBySrc = {};
                        for (const img of document.querySelectorAll('img')) {
                            const s = img.currentSrc || img.src || '';
                            if (!wanted.has(s)) continue;
                            const alt = img.alt || '';
                            if (!altBySrc[s] || alt.length > altBySrc[s].length) {
                                altBySrc[s] = alt;
                            }
                        }
                        const btns = Array.from(document.querySelectorAll('button[aria-label="Download"]'));
                        const out = [];
                        btns.forEach((btn, idx) => {
                            let node = btn.parentElement;
                            let src = '';
                            let localAlt = '';
                            for (let depth = 0; depth < 8 && node; depth++) {
                                const img = node.querySelector('img[src*="flow.google.com/asb/"]');
                                if (img) {
                                    src = img.currentSrc || img.src || '';
                                    localAlt = img.alt || '';
                                    break;
                                }
                                node = node.parentElement;
                            }
                            if (!wanted.has(src)) return;
                            const bestAlt = (altBySrc[src] && altBySrc[src].length >= localAlt.length)
                                ? altBySrc[src]
                                : localAlt;
                            out.push({ btn_index: idx, src, alt: bestAlt });
                        });
                        return out;
                    }""",
                    new_srcs,
                )

                batch_manifest = [manifest_by_id[bid] for bid in batch_ids if bid in manifest_by_id]
                for entry in tile_meta:
                    idx = entry["btn_index"]
                    alt = entry.get("alt") or ""
                    sid, hint = flow_bulk_matcher.extract_scene_meta_from_alt(alt)

                    async with page.expect_download(timeout=30000) as dl_info:
                        await page.evaluate(
                            f"""() => {{
                                const btns = document.querySelectorAll('button[aria-label="Download"]');
                                if (btns[{idx}]) btns[{idx}].click();
                            }}"""
                        )
                    dl = await dl_info.value
                    flow_name = dl.suggested_filename
                    tier = "T0_DOM_ALT"

                    if (not sid or sid not in job_by_id) and batch_manifest:
                        mrep = flow_bulk_matcher.match_bulk_downloads([flow_name], batch_manifest)
                        hit = mrep["results"][0] if mrep["results"] else {}
                        sid = hit.get("scene_id")
                        tier = hit.get("tier") or "T3_AMBIGUOUS"

                    if not sid or sid not in job_by_id:
                        logger.warning("Flow bulk tile %d (%s) could not be matched to a planned scene_id.", idx, flow_name)
                        continue

                    target_job = job_by_id[sid]
                    out_path = target_job["out_path"]
                    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
                    await dl.save_as(out_path)
                    _ensure_min_resolution(out_path, aspect_ratio)
                    saved_map[sid] = {
                        "out_path": out_path,
                        "size_bytes": os.path.getsize(out_path),
                        "filename_hint": hint or manifest_by_id.get(sid, {}).get("filename_hint"),
                        "match_tier": tier,
                        "flow_filename": flow_name,
                    }

                seen_keys.update(_normalize_media_key(s) for s in new_srcs)

            await browser.close()

    return saved_map


async def generate_flow_scenes(
    rdir: str,
    scenes: list[dict],
    media_type: Optional[str] = None,
    aspect_ratio: str = "9:16",
) -> list[dict]:
    """Generate N Flow scenes using one-shot bulk images (<=24/batch) with DOM alt ordering.

    - Reused overlay scenes (whose plate already exists) skip Flow.
    - Image batches of 2+ scenes run one-shot via ``generate_flow_images_bulk``
      (exact ``T0_DOM_ALT`` ordering, keyword fallback if needed, and sequential
      ``generate_flow_image`` fallback only for any missing scene).
    - Single image scenes use ``generate_flow_image``.
    - Video scenes use ``generate_flow_video``.
    """
    if not scenes:
        raise ValueError("scenes[] must contain at least 1 scene.")
    fallback_kind = str(media_type or "").strip().lower() or None
    if fallback_kind is not None and fallback_kind not in ("image", "video"):
        raise ValueError("media_type must be 'image' or 'video'.")

    scenes_dir = os.path.join(rdir, "scenes")
    brolls_dir = os.path.join(rdir, "brolls")
    os.makedirs(scenes_dir, exist_ok=True)
    os.makedirs(brolls_dir, exist_ok=True)

    prepared: list[dict] = []
    image_jobs: list[dict] = []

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
        reused = False
        existing_rel = str(scene.get("asset") or f"scenes/{scene_id}.jpg").strip()
        existing_abs = os.path.join(rdir, existing_rel)
        if scene.get("overlay") and os.path.isfile(existing_abs) and os.path.getsize(existing_abs) > 0:
            reused = True

        spec = {
            "scene_id": scene_id,
            "prompt": prompt,
            "stored_prompt": stored_prompt,
            "kind": "image" if reused else kind,
            "dur": dur,
            "model": str(scene.get("model") or ("google-flow-video" if kind == "video" and not reused else "google-flow-image")),
            "seed": seed,
            "placement": placement,
            "reused": reused,
            "existing_rel": existing_rel,
            "existing_abs": existing_abs,
            "out_path": os.path.join(scenes_dir, f"{scene_id}.jpg") if (reused or kind == "image") else os.path.join(brolls_dir, f"{scene_id}.mp4"),
        }
        prepared.append(spec)
        if not reused and kind == "image":
            image_jobs.append(spec)

    bulk_saved: dict[str, dict] = {}
    if len(image_jobs) >= 2:
        try:
            bulk_saved = await generate_flow_images_bulk(image_jobs, aspect_ratio=aspect_ratio)
        except FlowAuthRequiredError:
            raise
        except Exception as exc:
            logger.warning("Bulk Flow generation failed (%s); falling back to per-scene generation.", exc)
            bulk_saved = {}

    results: list[dict] = []
    for spec in prepared:
        scene_id = spec["scene_id"]
        if spec["reused"]:
            results.append({
                "scene_id": scene_id,
                "prompt": spec["stored_prompt"],
                "media_type": "image",
                "duration_sec": spec["dur"],
                "model": spec["model"],
                "seed": spec["seed"],
                "asset": spec["existing_rel"],
                "placement": spec["placement"],
                "size_bytes": os.path.getsize(spec["existing_abs"]),
                "reused": True,
            })
            continue

        if spec["kind"] == "image":
            out_path = spec["out_path"]
            meta_hit = bulk_saved.get(scene_id.upper())
            if meta_hit and os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
                results.append({
                    "scene_id": scene_id,
                    "prompt": spec["stored_prompt"],
                    "media_type": "image",
                    "duration_sec": spec["dur"],
                    "model": spec["model"],
                    "seed": spec["seed"],
                    "asset": f"scenes/{scene_id}.jpg",
                    "placement": spec["placement"],
                    "size_bytes": meta_hit["size_bytes"],
                    "filename_hint": meta_hit.get("filename_hint"),
                    "match_tier": meta_hit.get("match_tier"),
                    "flow_filename": meta_hit.get("flow_filename"),
                })
            else:
                await generate_flow_image(spec["prompt"], out_path, aspect_ratio=aspect_ratio)
                results.append({
                    "scene_id": scene_id,
                    "prompt": spec["stored_prompt"],
                    "media_type": "image",
                    "duration_sec": spec["dur"],
                    "model": spec["model"],
                    "seed": spec["seed"],
                    "asset": f"scenes/{scene_id}.jpg",
                    "placement": spec["placement"],
                    "size_bytes": os.path.getsize(out_path),
                    "match_tier": "FALLBACK_SINGLE" if len(image_jobs) >= 2 else "SINGLE",
                })
        else:
            video_dur = spec["dur"] if spec["dur"] is not None else 4.0
            out_path = spec["out_path"]
            await generate_flow_video(spec["prompt"], out_path, aspect_ratio=aspect_ratio, duration_sec=video_dur)
            results.append({
                "scene_id": scene_id,
                "prompt": spec["stored_prompt"],
                "media_type": "video",
                "duration_sec": round(video_dur, 2),
                "model": spec["model"],
                "seed": spec["seed"],
                "asset": f"brolls/{scene_id}.mp4",
                "placement": spec["placement"],
                "size_bytes": os.path.getsize(out_path),
            })

    if len(results) != len(scenes):
        raise FlowGenerationError(
            f"Scene count mismatch: requested {len(scenes)} scene(s), generated {len(results)}."
        )
    return results
