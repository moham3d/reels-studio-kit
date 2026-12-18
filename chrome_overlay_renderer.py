"""Isolated Headless-Chrome WebGL/PixiJS/Three.js/Lottie overlay renderer.

Launches a completely separate headless Chrome instance (never connecting to the
authenticated Flow Chrome on :9223 or acquiring `cdp_lock`), steps deterministic
frames via `window.__seekFrame(i)`, pipes transparent RGBA PNGs into FFmpeg
ProRes 4444 (`yuva444p10le`), and validates every output with
`overlay_renderer.verify_overlay_alpha()`.
"""

from __future__ import annotations

import base64
import functools
import http.server
import os
import shutil
import subprocess
import threading
from typing import Any, Callable, Dict, Optional

from playwright.sync_api import sync_playwright

import overlay_renderer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CHROME_LANE_DIR = os.path.join(BASE_DIR, "chrome_lane")

CHROME_TEMPLATES = (
    "pixi-god-rays",
    "pixi-ink-bleed",
    "pixi-old-film",
    "pixi-ember-burst",
    "pixi-water-caustics",
    "three-artifact-spin",
    "three-compass-rose",
    "ogl-paper-fold",
    "ogl-heat-shimmer",
    "ogl-ink-wipe",
    "lottie-accent",
    "particles-sand",
)


class ChromeOverlayError(RuntimeError):
    """Raised when the isolated headless Chrome overlay lane fails."""


def is_chrome_template(name: Optional[str]) -> bool:
    return bool(name and str(name).strip().lower() in CHROME_TEMPLATES)


def _resolve_chrome_executable() -> Optional[str]:
    env_bin = os.environ.get("REELS_CHROME_LANE_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    for cand in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if os.path.isfile(cand):
            return cand
    return None


def _ensure_bundle_built() -> None:
    bundle = os.path.join(CHROME_LANE_DIR, "dist", "harness.js")
    if os.path.isfile(bundle):
        return
    if not os.path.isfile(os.path.join(CHROME_LANE_DIR, "package.json")):
        raise ChromeOverlayError(f"chrome_lane directory missing at {CHROME_LANE_DIR}")
    proc = subprocess.run(
        ["npm", "run", "build"],
        cwd=CHROME_LANE_DIR,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0 or not os.path.isfile(bundle):
        raise ChromeOverlayError(f"Failed to build chrome_lane bundle: {(proc.stderr or proc.stdout)[-400:]}")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def _start_static_server(root_dir: str):
    handler = functools.partial(_QuietHandler, directory=root_dir)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def render_chrome_overlay(
    template: str,
    values: Optional[Dict[str, Any]] = None,
    out_path: str = "",
    *,
    duration_sec: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    output_format: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Render a transparent overlay (VP9 yuva420p `.webm` or ProRes 4444 `.mov`) using isolated headless Chrome."""
    tpl = str(template or "").strip().lower()
    if not tpl:
        raise ValueError("template is required for chrome overlay rendering.")
    if not out_path:
        raise ValueError("out_path is required.")

    if output_format is None or not str(output_format).strip():
        fmt = "webm" if out_path.lower().endswith(".webm") else "prores"
    else:
        fmt = str(output_format).strip().lower()
    if fmt not in ("prores", "webm"):
        raise ValueError(f"INVALID_OUTPUT_FORMAT: output_format must be 'prores' or 'webm' (got '{fmt}').")

    _ensure_bundle_built()
    dur = max(0.2, float(duration_sec))
    fps_i = max(12, min(60, int(fps)))
    total_frames = max(2, int(round(dur * fps_i)))

    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    ext = ".webm" if fmt == "webm" else ".mov"
    cache_key = overlay_renderer.overlay_cache_key({
        "renderer": "chrome-lane",
        "template": tpl,
        "values": values or {},
        "duration_sec": round(dur, 4),
        "width": int(width),
        "height": int(height),
        "fps": fps_i,
        "output_format": fmt,
    })
    cached = overlay_renderer.lookup_overlay_cache(cache_key, ext, out_abs)
    if cached is not None:
        return cached
    tmp_out = f"{out_abs}.tmp{ext}"

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    if fmt == "webm":
        ff_cmd = [
            ffmpeg,
            "-y",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-framerate", str(fps_i),
            "-i", "-",
            "-c:v", "libvpx-vp9",
            "-pix_fmt", "yuva420p",
            "-auto-alt-ref", "0",
            "-b:v", "0",
            "-crf", "28",
            "-deadline", "good",
            "-cpu-used", "4",
            "-r", str(fps_i),
            tmp_out,
        ]
    else:
        ff_cmd = [
            ffmpeg,
            "-y",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-framerate", str(fps_i),
            "-i", "-",
            "-c:v", "prores_ks",
            "-profile:v", "4444",
            "-pix_fmt", "yuva444p10le",
            "-r", str(fps_i),
            tmp_out,
        ]

    server, port = _start_static_server(CHROME_LANE_DIR)
    ff_proc: Optional[subprocess.Popen] = None
    try:
        ff_proc = subprocess.Popen(
            ff_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        chrome_bin = _resolve_chrome_executable()
        launch_kwargs: Dict[str, Any] = {
            "headless": True,
            "args": [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--enable-webgl",
                "--ignore-gpu-blocklist",
                "--use-gl=angle",
                "--enable-unsafe-swiftshader",
            ],
        }
        if chrome_bin:
            launch_kwargs["executable_path"] = chrome_bin

        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(
                    viewport={"width": int(width), "height": int(height)},
                    device_scale_factor=1,
                )
                page = context.new_page()
                page_errors: list[str] = []
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=30000)
                page.wait_for_function("() => window.__chromeLaneReady === true", timeout=15000)
                page.evaluate(
                    "([tpl, props, w, h, f, d]) => window.__initOverlay(tpl, props, w, h, f, d)",
                    [tpl, dict(values or {}), int(width), int(height), fps_i, dur],
                )

                assert ff_proc.stdin is not None
                has_canvas = bool(page.evaluate("() => Boolean(document.querySelector('#stage canvas'))"))
                for frame_idx in range(total_frames):
                    if has_canvas:
                        data_url = page.evaluate(
                            """async (i) => {
                                await window.__seekFrame(i);
                                const c = document.querySelector('#stage canvas');
                                return c ? c.toDataURL('image/png') : null;
                            }""",
                            frame_idx,
                        )
                        if isinstance(data_url, str) and "," in data_url:
                            png_bytes = base64.b64decode(data_url.split(",", 1)[1])
                        else:
                            png_bytes = page.screenshot(type="png", omit_background=True)
                    else:
                        page.evaluate("(i) => window.__seekFrame(i)", frame_idx)
                        png_bytes = page.screenshot(type="png", omit_background=True)
                    ff_proc.stdin.write(png_bytes)
                    if on_progress and (frame_idx % 5 == 0 or frame_idx == total_frames - 1):
                        pct = 10 + int(80 * (frame_idx + 1) / total_frames)
                        on_progress(pct, "rendering", f"Chrome overlay {tpl}: frame {frame_idx + 1}/{total_frames}")

                if page_errors:
                    raise ChromeOverlayError(f"Page error in '{tpl}': {page_errors[0]}")
            finally:
                browser.close()

        assert ff_proc.stdin is not None
        ff_proc.stdin.close()
        stderr = ff_proc.stderr.read().decode("utf-8", errors="replace") if ff_proc.stderr else ""
        rc = ff_proc.wait(timeout=120)
        if rc != 0 or not os.path.isfile(tmp_out):
            codec_label = "VP9 alpha WebM" if fmt == "webm" else "ProRes 4444"
            raise ChromeOverlayError(f"FFmpeg {codec_label} encode failed (rc={rc}): {stderr[-400:]}")

        alpha_info = overlay_renderer.verify_overlay_alpha(tmp_out)
        os.replace(tmp_out, out_abs)
        size_bytes = os.path.getsize(out_abs)
        result = {
            "template": tpl,
            "mode": "chrome-template",
            "comp": "ChromeStage",
            "renderer": "chrome-lane",
            "output_format": fmt,
            "codec": alpha_info.get("codec", ""),
            "asset": out_abs,
            "duration_sec": alpha_info["duration_sec"] or round(dur, 4),
            "pix_fmt": alpha_info["pix_fmt"],
            "alpha_verified": True,
            "alpha_stats": alpha_info["alpha_stats"],
            "size_bytes": size_bytes,
            "bytes": size_bytes,
            "cache_hit": False,
            "cache_key": cache_key,
        }
        overlay_renderer.store_overlay_cache(cache_key, ext, out_abs, result)
        return result
    finally:
        server.shutdown()
        server.server_close()
        if ff_proc and ff_proc.poll() is None:
            try:
                ff_proc.terminate()
            except Exception:
                pass
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
