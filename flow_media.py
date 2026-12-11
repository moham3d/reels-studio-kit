"""Google Flow image generation helper via existing Chrome CDP (127.0.0.1:9223).

Attaches to the running Chrome session (never launches a new browser or
bypasses login/CAPTCHA gates).  If Flow is not signed in or presents a
verification challenge, raises ``FlowAuthRequiredError`` so the caller can
ask the user to complete sign-in over VNC (port 5900).
"""

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from typing import Optional

import job_queue

CDP_URL = os.environ.get("REELS_CDP_URL", "http://127.0.0.1:9223").rstrip("/")
FLOW_URL = os.environ.get("REELS_FLOW_URL", "https://labs.google/fx/tools/flow")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAKE_THUMB_SCRIPT = os.path.join(BASE_DIR, "make_reel_thumb.py")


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


async def generate_flow_image(prompt: str, out_path: str, aspect_ratio: str = "9:16") -> str:
    """Generate a single image in Google Flow via CDP 9223 and save it to ``out_path``."""
    prompt = str(prompt or "").strip()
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

            # Snapshot existing media images so we detect the newly generated output
            existing_srcs = set(
                await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .filter(i => Math.max(i.naturalWidth, i.naturalHeight) >= 400 && i.naturalWidth >= 200 && i.src)
                        .map(i => i.src)"""
                )
            )

            await page.bring_to_front()
            await asyncio.sleep(0.4)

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

            # Click Flow's Start generation button (or fallback submit)
            submit = page.locator(
                "button[aria-label='Start generation'], button[type='submit'], button:has-text('Create'), button:has-text('Generate')"
            ).first
            if await submit.count() > 0 and await submit.is_visible():
                await submit.click()
            else:
                await box.press("Enter")

            # Wait up to 120s for a new image to finish rendering
            target_src: Optional[str] = None
            for _ in range(60):
                await asyncio.sleep(2.0)
                await _check_auth_gate(page)
                srcs = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('img'))
                        .filter(i => i.complete && Math.max(i.naturalWidth, i.naturalHeight) >= 400 && i.naturalWidth >= 200 && i.src)
                        .map(i => i.src)"""
                )
                for s in srcs:
                    if s not in existing_srcs:
                        target_src = s
                        break
                if target_src:
                    break

            if not target_src:
                raise FlowGenerationError("Timed out waiting for Google Flow to generate the image.")

            # Download original bytes using browser context cookies first, fallback to canvas
            raw_bytes: Optional[bytes] = None
            try:
                api_resp = await page.context.request.get(target_src, timeout=30000)
                ctype = (api_resp.headers.get("content-type") or "").lower()
                if api_resp.ok and ctype.startswith("image/"):
                    raw_bytes = await api_resp.body()
            except Exception:
                raw_bytes = None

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
            return out_path


async def generate_reel_cover(
    rdir: str,
    prompt: str,
    aspect_ratio: str = "9:16",
    hook_line1: str = "",
    hook_line2: str = "",
    apply_hooks: bool = True,
) -> dict:
    """Generate cover_bg.jpg in Google Flow and build thumb.jpg (stamping hooks if present)."""
    bg_path = os.path.join(rdir, "cover_bg.jpg")
    thumb_path = os.path.join(rdir, "thumb.jpg")
    await generate_flow_image(prompt, bg_path, aspect_ratio=aspect_ratio)

    l1 = str(hook_line1 or "").strip()
    l2 = str(hook_line2 or "").strip()
    prompt_has_text = bool(re.search(r"[\u0600-\u06FF]", prompt) or "arabic text" in prompt.lower())
    stamped = False
    if apply_hooks and not prompt_has_text and (l1 or l2) and aspect_ratio == "9:16" and os.path.isfile(MAKE_THUMB_SCRIPT):
        subprocess.run(
            [sys.executable, MAKE_THUMB_SCRIPT, bg_path, l1, l2, thumb_path],
            check=True,
            timeout=60,
        )
        stamped = True
    else:
        shutil.copy2(bg_path, thumb_path)

    return {
        "thumb": "thumb.jpg",
        "cover_bg": "cover_bg.jpg",
        "hooks_stamped": stamped,
        "size_bytes": os.path.getsize(thumb_path),
    }


async def generate_reel_post(rdir: str, prompt: str, aspect_ratio: str = "16:9") -> dict:
    """Generate post.jpg in Google Flow from post_prompt."""
    post_path = os.path.join(rdir, "post.jpg")
    await generate_flow_image(prompt, post_path, aspect_ratio=aspect_ratio)
    return {
        "post": "post.jpg",
        "size_bytes": os.path.getsize(post_path),
    }


async def generate_reel_bg(rdir: str, prompt: str, aspect_ratio: str = "9:16") -> dict:
    """Generate reel_bg.jpg in Google Flow for use as the full-timeline reel background."""
    bg_path = os.path.join(rdir, "reel_bg.jpg")
    await generate_flow_image(prompt, bg_path, aspect_ratio=aspect_ratio)
    return {
        "reel_bg": "reel_bg.jpg",
        "size_bytes": os.path.getsize(bg_path),
    }
