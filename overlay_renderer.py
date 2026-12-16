"""Headless EffectCraft overlay renderer with mandatory alpha verification."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, Optional

import overlay_templates

DEFAULT_EFFECTCRAFT_CLI = "/home/mohamed/.local/opt/effectcraft/effectcraft-0.26.0-linux-x86_64/bin/effectcraft-cli"


class OverlayRenderError(RuntimeError):
    """Raised when EffectCraft fails to render an overlay."""


class OverlayAlphaError(RuntimeError):
    """Raised when a rendered overlay lacks an alpha channel or is opaque at (0,0)."""


def _read_env_var(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.isfile(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    if k.strip() == name:
                        return v.strip().strip('"').strip("'")
        except Exception:
            pass
    return ""


def get_effectcraft_cli() -> str:
    """Return the resolved absolute path to effectcraft-cli from config."""
    configured = _read_env_var("EFFECTCRAFT_CLI") or DEFAULT_EFFECTCRAFT_CLI
    if not os.path.isabs(configured) or not os.path.isfile(configured):
        raise OverlayRenderError(
            f"EffectCraft CLI binary not found at configured path '{configured}'. "
            "Set EFFECTCRAFT_CLI to the absolute path of effectcraft-cli."
        )
    return configured


def verify_cli() -> Dict[str, Any]:
    """Run `effectcraft-cli info` and return summary."""
    cli = get_effectcraft_cli()
    proc = subprocess.run(
        [cli, "info"],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise OverlayRenderError(f"effectcraft-cli info failed: {(proc.stderr or proc.stdout).strip()}")
    first_line = (proc.stdout or "").splitlines()[0] if proc.stdout else ""
    return {"cli": cli, "ok": True, "summary": first_line}


def verify_overlay_alpha(asset_path: str) -> Dict[str, Any]:
    """Verify that ``asset_path`` has an alpha channel and top-left pixel (0,0) is fully transparent."""
    if not asset_path or not os.path.isfile(asset_path) or os.path.getsize(asset_path) == 0:
        raise OverlayAlphaError(f"Overlay asset missing or empty: {asset_path}")

    ffprobe = shutil.which("ffprobe") or "ffprobe"
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    probe = subprocess.run(
        [
            ffprobe, "-v", "quiet",
            "-select_streams", "v:0",
            "-show_entries", "stream=pix_fmt,codec_name,width,height,nb_frames:stream_tags=alpha_mode:format=duration",
            "-of", "default=nw=1",
            asset_path,
        ],
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    if probe.returncode != 0:
        raise OverlayAlphaError(f"ffprobe failed on overlay '{asset_path}': {(probe.stderr or '').strip()}")

    info: Dict[str, str] = {}
    for line in (probe.stdout or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()

    pix_fmt = info.get("pix_fmt", "")
    codec_name = info.get("codec_name", "").lower()
    is_vpx_alpha = codec_name in ("vp9", "vp8") and info.get("TAG:alpha_mode") == "1"
    if is_vpx_alpha and "yuva" not in pix_fmt.lower():
        pix_fmt = "yuva420p"
    has_alpha_fmt = is_vpx_alpha or any(tok in pix_fmt.lower() for tok in ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap"))
    if not has_alpha_fmt:
        raise OverlayAlphaError(
            f"Rendered overlay '{asset_path}' has no alpha pixel format (pix_fmt='{pix_fmt}')."
        )

    dur = 0.0
    try:
        dur = float(info.get("duration") or 0.0)
    except Exception:
        dur = 0.0

    def _decode_rgba_at(seek_sec: Optional[float]) -> bytes:
        cmd = [ffmpeg, "-v", "quiet", "-y"]
        if seek_sec is not None and seek_sec > 0:
            cmd.extend(["-ss", f"{seek_sec:.3f}"])
        if is_vpx_alpha:
            cmd.extend(["-c:v", "libvpx-vp9" if codec_name == "vp9" else "libvpx"])
        cmd.extend(["-i", asset_path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
        proc = subprocess.run(cmd, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        if proc.returncode != 0 or len(proc.stdout) < 4:
            return b""
        return proc.stdout

    raw_frame = _decode_rgba_at(None)
    if not raw_frame:
        raise OverlayAlphaError(f"Could not decode RGBA frame from overlay '{asset_path}'.")

    sampled_at = 0.0
    alphas = raw_frame[3::4]
    total_pixels = len(alphas)
    transparent_pixels = alphas.count(0)
    opaque_pixels = total_pixels - transparent_pixels

    # F-13: If frame 1 starts at alpha=0 (fade-in from 0%), probe mid/quarter frames before declaring empty.
    if opaque_pixels == 0 and dur > 0.05:
        for frac in (0.5, 0.25, 0.75, 0.1):
            cand_t = max(0.02, min(dur - 0.02, dur * frac))
            cand_raw = _decode_rgba_at(cand_t)
            if cand_raw:
                cand_alphas = cand_raw[3::4]
                cand_opaque = len(cand_alphas) - cand_alphas.count(0)
                if cand_opaque > 0:
                    raw_frame = cand_raw
                    alphas = cand_alphas
                    total_pixels = len(alphas)
                    transparent_pixels = alphas.count(0)
                    opaque_pixels = cand_opaque
                    sampled_at = round(cand_t, 3)
                    break

    transparent_pct = round((transparent_pixels / total_pixels) * 100.0, 2) if total_pixels else 0.0
    opaque_pct = round((opaque_pixels / total_pixels) * 100.0, 2) if total_pixels else 0.0

    r, g, b, a = raw_frame[0], raw_frame[1], raw_frame[2], raw_frame[3]
    if a != 0:
        raise OverlayAlphaError(
            f"Rendered overlay '{asset_path}' is not transparent at top-left pixel (0,0): rgba=({r},{g},{b},{a})."
        )
    if transparent_pixels == 0:
        raise OverlayAlphaError(
            f"Rendered overlay '{asset_path}' has 0 transparent pixels out of {total_pixels}."
        )
    if opaque_pixels == 0:
        raise OverlayAlphaError(
            f"Rendered overlay '{asset_path}' is completely empty (0 opaque pixels across sampled frames out of {total_pixels})."
        )

    return {
        "ok": True,
        "pix_fmt": pix_fmt,
        "codec": info.get("codec_name", ""),
        "duration_sec": round(dur, 4),
        "sampled_at_sec": sampled_at,
        "top_left_rgba": [r, g, b, a],
        "alpha_stats": {
            "total_pixels": total_pixels,
            "transparent_pixels": transparent_pixels,
            "opaque_pixels": opaque_pixels,
            "transparent_pct": transparent_pct,
            "opaque_pct": opaque_pct,
        },
    }


def _detect_comp_name(cli: str, proj_path: str, preferred: str = "Overlay") -> str:
    """Return the composition name to render from an EffectCraft project."""
    proc = subprocess.run(
        [cli, "--project", proj_path, "info"],
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode == 0 and proc.stdout:
        comps = []
        for line in proc.stdout.splitlines():
            m = re.search(r"Composition\s+(.+)$", line.strip())
            if m:
                comps.append(m.group(1).strip())
        if preferred in comps:
            return preferred
        if comps:
            return comps[0]
    return preferred


def render_overlay(
    template: Optional[str] = None,
    values: Optional[Dict[str, Any]] = None,
    out_path: str = "",
    *,
    duration_sec: float,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    jsx: Optional[str] = None,
    commands: Optional[list] = None,
    comp: str = "Overlay",
) -> Dict[str, Any]:
    """Render a transparent local motion overlay via EffectCraft CLI and verify alpha.

    Supports three modes:
      1. Custom ``jsx`` (After Effects-style JS drawing & animation code)
      2. Custom ``commands`` (JSON list of EffectCraft CLI commands)
      3. Reusable ``template`` + ``values`` from ``overlay_templates``
    """
    cli = get_effectcraft_cli()
    dur = max(0.2, float(duration_sec))
    if not out_path:
        raise ValueError("out_path is required.")

    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="ec_overlay_")
    jsx_path = os.path.join(tmp_dir, "overlay.jsx")
    cmds_path = os.path.join(tmp_dir, "commands.json")
    proj_path = os.path.join(tmp_dir, "overlay.ecproj")
    tmp_out = f"{out_abs}.tmp.mov"

    try:
        if jsx and str(jsx).strip():
            mode = "jsx"
            with open(jsx_path, "w", encoding="utf-8") as f:
                f.write(str(jsx))
            step1 = subprocess.run(
                [cli, "--empty", "script", jsx_path, "--save-as", proj_path],
                capture_output=True,
                text=True,
                timeout=60,
                stdin=subprocess.DEVNULL,
            )
            if step1.returncode != 0:
                raise OverlayRenderError(
                    f"EffectCraft custom JSX failed: {(step1.stderr or step1.stdout).strip()}"
                )
        elif isinstance(commands, list) and commands:
            mode = "commands"
            with open(cmds_path, "w", encoding="utf-8") as f:
                json.dump(commands, f, ensure_ascii=False)
            step1 = subprocess.run(
                [cli, "--empty", "run", "--commands", cmds_path, "--save-as", proj_path],
                capture_output=True,
                text=True,
                timeout=60,
                stdin=subprocess.DEVNULL,
            )
            if step1.returncode != 0:
                raise OverlayRenderError(
                    f"EffectCraft custom commands failed: {(step1.stderr or step1.stdout).strip()}"
                )
        else:
            mode = "template"
            tpl_name = str(template or "").strip().lower()
            jsx_code = overlay_templates.build_overlay_jsx(
                tpl_name,
                values,
                duration_sec=dur,
                width=width,
                height=height,
                fps=fps,
            )
            with open(jsx_path, "w", encoding="utf-8") as f:
                f.write(jsx_code)
            step1 = subprocess.run(
                [cli, "--empty", "script", jsx_path, "--save-as", proj_path],
                capture_output=True,
                text=True,
                timeout=60,
                stdin=subprocess.DEVNULL,
            )
            if step1.returncode != 0:
                raise OverlayRenderError(
                    f"EffectCraft script build failed for '{tpl_name}': {(step1.stderr or step1.stdout).strip()}"
                )

        target_comp = _detect_comp_name(cli, proj_path, preferred=comp or "Overlay")
        step2 = subprocess.run(
            [
                cli, "--project", proj_path,
                "render", "--comp", target_comp,
                "--out", tmp_out,
                "--format", "prores", "--prores", "4444",
                "--channels", "rgba",
                "--fps", str(int(fps)),
            ],
            capture_output=True,
            text=True,
            timeout=180,
            stdin=subprocess.DEVNULL,
        )
        if step2.returncode != 0 or not os.path.isfile(tmp_out):
            raise OverlayRenderError(
                f"EffectCraft render failed ({mode}): {(step2.stderr or step2.stdout).strip()}"
            )

        alpha_info = verify_overlay_alpha(tmp_out)
        os.replace(tmp_out, out_abs)
        return {
            "template": str(template or "custom"),
            "mode": mode,
            "comp": target_comp,
            "renderer": "effectcraft",
            "asset": out_abs,
            "duration_sec": alpha_info["duration_sec"] or round(dur, 4),
            "pix_fmt": alpha_info["pix_fmt"],
            "alpha_verified": True,
            "alpha_stats": alpha_info["alpha_stats"],
            "size_bytes": os.path.getsize(out_abs),
        }
    finally:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)
