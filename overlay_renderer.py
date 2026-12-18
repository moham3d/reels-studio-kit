"""Headless EffectCraft overlay renderer with mandatory alpha verification,
live effect catalog discovery, preview stills, preset library, and budget guard."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import overlay_templates

DEFAULT_EFFECTCRAFT_CLI = "/home/mohamed/.local/opt/effectcraft/effectcraft-0.26.0-linux-x86_64/bin/effectcraft-cli"
PINNED_EFFECTCRAFT_VERSION = "0.26.0"
EFFECTCRAFT_VERSION_CHANGELOG: List[Dict[str, str]] = [
    {
        "version": "0.26.0",
        "date": "2026-12-17",
        "notes": "Pinned EffectCraft CLI v0.26.0 (308 built-in effects, 766 commands, 9 Layer Styles, 3D cameras/lights, .ecpreset import). Added live effect catalog discovery, preview stills, strict prop validation, 6 preset recipes (glow-text, light-trail-orbit, particle-burst, gold-seal, formula-card, camera-3d-orbit), and render-time budget guard.",
    },
]

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
ECPRESETS_DIR = os.path.join(ROOT_DIR, "libraries", "ecpresets")

_INFO_CACHE: Dict[str, Any] = {}
_EFFECTS_CACHE: Dict[str, Any] = {}
_BUILTIN_PRESETS_CACHE: Dict[str, Any] = {}


class OverlayRenderError(RuntimeError):
    """Raised when EffectCraft fails to render an overlay."""


class OverlayRenderBudgetError(OverlayRenderError):
    """Raised when an EffectCraft render exceeds its render-time budget."""

    def __init__(self, message: str, budget_sec: float = 0.0):
        self.code = "RENDER_BUDGET_EXCEEDED"
        self.budget_sec = budget_sec
        super().__init__(f"RENDER_BUDGET_EXCEEDED: {message}")


class OverlayAlphaError(RuntimeError):
    """Raised when a rendered overlay lacks an alpha channel or is opaque at (0,0)."""


def _read_env_var(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    env_path = os.path.join(ROOT_DIR, ".env")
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


def _cli_cache_key(cli: str) -> str:
    try:
        st = os.stat(cli)
        return f"{cli}:{int(st.st_mtime)}:{st.st_size}"
    except OSError:
        return cli


def get_effectcraft_info(force_refresh: bool = False) -> Dict[str, Any]:
    """Return cached live EffectCraft CLI version, effect/command counts, and version tracking."""
    cli = get_effectcraft_cli()
    key = _cli_cache_key(cli)
    if not force_refresh and _INFO_CACHE.get("key") == key:
        return dict(_INFO_CACHE["data"])

    proc = subprocess.run(
        [cli, "--empty", "info", "--json"],
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise OverlayRenderError(f"effectcraft-cli info failed: {(proc.stderr or proc.stdout).strip()}")
    try:
        parsed = json.loads(proc.stdout or "{}")
    except Exception as exc:
        raise OverlayRenderError(f"Failed to parse effectcraft-cli info JSON: {exc}") from exc

    version = str(parsed.get("version") or "unknown")
    data = {
        "ok": True,
        "cli": cli,
        "version": version,
        "pinned_version": PINNED_EFFECTCRAFT_VERSION,
        "version_matches_pinned": version == PINNED_EFFECTCRAFT_VERSION,
        "effects_count": int(parsed.get("effects") or 0),
        "commands_count": int(parsed.get("commands") or 0),
        "mode": str(parsed.get("mode") or "headless"),
        "changelog": EFFECTCRAFT_VERSION_CHANGELOG,
    }
    _INFO_CACHE["key"] = key
    _INFO_CACHE["data"] = data
    return dict(data)


def verify_cli() -> Dict[str, Any]:
    """Run `effectcraft-cli info` and return summary."""
    info = get_effectcraft_info()
    return {
        "cli": info["cli"],
        "ok": True,
        "version": info["version"],
        "effects_count": info["effects_count"],
        "commands_count": info["commands_count"],
        "summary": f"effectcraft-cli v{info['version']} ({info['effects_count']} effects, {info['commands_count']} commands)",
    }


def _load_all_effects(force_refresh: bool = False) -> Tuple[str, List[Dict[str, Any]]]:
    cli = get_effectcraft_cli()
    key = _cli_cache_key(cli)
    if not force_refresh and _EFFECTS_CACHE.get("key") == key:
        return _EFFECTS_CACHE["version"], _EFFECTS_CACHE["effects"]

    info = get_effectcraft_info(force_refresh=force_refresh)
    proc = subprocess.run(
        [cli, "--empty", "exec", "effect.list", "--json"],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise OverlayRenderError(f"effectcraft-cli effect.list failed: {(proc.stderr or proc.stdout).strip()}")
    try:
        items = json.loads(proc.stdout or "[]")
    except Exception as exc:
        raise OverlayRenderError(f"Failed to parse effect.list JSON: {exc}") from exc
    if not isinstance(items, list):
        items = []

    _EFFECTS_CACHE["key"] = key
    _EFFECTS_CACHE["version"] = info["version"]
    _EFFECTS_CACHE["effects"] = items
    return info["version"], items


def get_effect_categories() -> List[str]:
    """Return sorted list of EffectCraft effect categories from the live CLI."""
    try:
        _, items = _load_all_effects()
        cats = sorted({str(it.get("category") or "Other") for it in items if isinstance(it, dict)})
        return cats
    except Exception:
        return []


def list_effectcraft_effects(
    filter_str: str = "",
    category: str = "",
    include_params: bool = True,
    limit: int = 100,
) -> Dict[str, Any]:
    """Discover built-in effects, categories, and parameter schemas from the installed effectcraft-cli."""
    version, items = _load_all_effects()
    all_categories = sorted({str(it.get("category") or "Other") for it in items if isinstance(it, dict)})

    needle = str(filter_str or "").strip().lower()
    cat_needle = str(category or "").strip().lower()

    matched: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        it_cat = str(it.get("category") or "")
        if cat_needle and cat_needle not in it_cat.lower():
            continue
        if needle:
            hay = " ".join([
                str(it.get("id") or ""),
                str(it.get("name") or ""),
                it_cat,
                " ".join(str(p.get("name") or "") + " " + str(p.get("id") or "") for p in (it.get("params") or []) if isinstance(p, dict)),
            ]).lower()
            if needle not in hay:
                continue
        entry: Dict[str, Any] = {
            "id": it.get("id"),
            "name": it.get("name"),
            "category": it_cat,
            "gpu": bool(it.get("gpu", False)),
            "float": bool(it.get("float", False)),
            "jsx_add_property": f'layer.property("Effects").addProperty({json.dumps(it.get("name") or it.get("id"))})',
            "cli_apply": {"command": "effect.apply", "params": {"effect": it.get("name") or it.get("id")}},
        }
        if include_params:
            entry["params"] = it.get("params") or []
        else:
            entry["param_names"] = [p.get("name") for p in (it.get("params") or []) if isinstance(p, dict)]
        matched.append(entry)

    total_matched = len(matched)
    lim = max(1, min(500, int(limit or 100)))
    returned = matched[:lim]
    return {
        "cli_version": version,
        "pinned_version": PINNED_EFFECTCRAFT_VERSION,
        "total_catalog_effects": len(items),
        "categories": all_categories,
        "matched": total_matched,
        "returned": len(returned),
        "effects": returned,
        "note": "Popup/enum param values are 0-based in CLI commands (prop.set) and 1-based in JSX (fx.property('Name').setValue(...)).",
    }


def _load_builtin_presets(force_refresh: bool = False) -> List[Dict[str, Any]]:
    cli = get_effectcraft_cli()
    key = _cli_cache_key(cli)
    if not force_refresh and _BUILTIN_PRESETS_CACHE.get("key") == key:
        return list(_BUILTIN_PRESETS_CACHE["presets"])
    proc = subprocess.run(
        [cli, "--empty", "exec", "anim.builtinPresets", "--json"],
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        return []
    try:
        items = json.loads(proc.stdout or "[]")
    except Exception:
        items = []
    if not isinstance(items, list):
        items = []
    _BUILTIN_PRESETS_CACHE["key"] = key
    _BUILTIN_PRESETS_CACHE["presets"] = items
    return list(items)


def _sanitize_preset_name(name: str) -> str:
    raw = str(name or "").strip()
    if raw.lower().endswith(".ecpreset"):
        raw = raw[:-9]
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw).strip("-._")
    if not safe:
        raise ValueError("INVALID_PRESET_NAME: preset name must contain alphanumeric characters.")
    return safe


def list_effectcraft_presets(filter_str: str = "", category: str = "") -> Dict[str, Any]:
    """List custom .ecpreset files in libraries/ecpresets/ and EffectCraft built-in animation presets."""
    os.makedirs(ECPRESETS_DIR, exist_ok=True)
    needle = str(filter_str or "").strip().lower()
    cat_needle = str(category or "").strip().lower()

    custom: List[Dict[str, Any]] = []
    for fn in sorted(os.listdir(ECPRESETS_DIR)):
        if not fn.lower().endswith(".ecpreset"):
            continue
        full = os.path.join(ECPRESETS_DIR, fn)
        if not os.path.isfile(full):
            continue
        stem = fn[:-9]
        if needle and needle not in stem.lower():
            continue
        if cat_needle and cat_needle not in "custom":
            continue
        custom.append({
            "name": stem,
            "filename": fn,
            "path": full,
            "size_bytes": os.path.getsize(full),
            "source": "custom",
        })

    builtins: List[Dict[str, Any]] = []
    for item in _load_builtin_presets():
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "")
        if cat_needle and cat_needle not in cat.lower():
            continue
        if needle:
            hay = f"{item.get('id','')} {item.get('name','')} {item.get('description','')} {cat}".lower()
            if needle not in hay:
                continue
        builtins.append({**item, "source": "builtin"})

    return {
        "custom_dir": ECPRESETS_DIR,
        "custom_count": len(custom),
        "builtin_count": len(builtins),
        "custom_presets": custom,
        "builtin_presets": builtins,
    }


def save_effectcraft_preset(name: str, content: bytes) -> Dict[str, Any]:
    """Save a designer-authored .ecpreset file into libraries/ecpresets/."""
    if not content:
        raise ValueError("EMPTY_PRESET: preset content cannot be empty.")
    safe = _sanitize_preset_name(name)
    os.makedirs(ECPRESETS_DIR, exist_ok=True)
    fn = f"{safe}.ecpreset"
    dest = os.path.join(ECPRESETS_DIR, fn)
    with open(dest, "wb") as f:
        f.write(content)
    return {
        "ok": True,
        "name": safe,
        "filename": fn,
        "path": dest,
        "size_bytes": len(content),
    }


def resolve_effectcraft_preset(preset_ref: str) -> Dict[str, str]:
    """Resolve a preset reference to either a custom .ecpreset file path or a built-in preset ID."""
    ref = str(preset_ref or "").strip()
    if not ref:
        raise ValueError("INVALID_PRESET: preset name is empty.")
    # Check custom libraries/ecpresets/ first
    os.makedirs(ECPRESETS_DIR, exist_ok=True)
    cand_name = ref if ref.lower().endswith(".ecpreset") else f"{ref}.ecpreset"
    custom_path = os.path.abspath(os.path.join(ECPRESETS_DIR, os.path.basename(cand_name)))
    if custom_path.startswith(os.path.abspath(ECPRESETS_DIR) + os.sep) and os.path.isfile(custom_path):
        return {"kind": "custom", "path": custom_path, "name": os.path.basename(custom_path)[:-9]}
    # Check built-in presets
    builtins = _load_builtin_presets()
    ref_low = ref.lower()
    for b in builtins:
        if str(b.get("id") or "").lower() == ref_low or str(b.get("name") or "").lower() == ref_low:
            return {"kind": "builtin", "id": str(b.get("id") or b.get("name")), "name": str(b.get("name") or b.get("id"))}
    raise ValueError(
        f"UNKNOWN_PRESET: EffectCraft preset '{ref}' not found in libraries/ecpresets/ or built-in presets. "
        "Call list_effectcraft_presets to see available presets."
    )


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


def _build_overlay_project(
    cli: str,
    tmp_dir: str,
    *,
    template: Optional[str] = None,
    values: Optional[Dict[str, Any]] = None,
    duration_sec: float,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    jsx: Optional[str] = None,
    commands: Optional[list] = None,
    preset: Optional[str] = None,
    preset_layers: Optional[List[str]] = None,
    comp: str = "Overlay",
) -> Dict[str, Any]:
    """Build an EffectCraft .ecproj from jsx, commands, or template (+ optional post_commands & preset)."""
    jsx_path = os.path.join(tmp_dir, "overlay.jsx")
    cmds_path = os.path.join(tmp_dir, "commands.json")
    post_cmds_path = os.path.join(tmp_dir, "post_commands.json")
    proj_path = os.path.join(tmp_dir, "overlay.ecproj")
    post_commands: List[Dict[str, Any]] = []
    seed_used: Optional[int] = None
    deterministic: bool = False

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
        spec = overlay_templates.build_overlay_spec(
            tpl_name,
            values,
            duration_sec=duration_sec,
            width=width,
            height=height,
            fps=fps,
        )
        jsx_code = spec["jsx"]
        post_commands = list(spec.get("post_commands") or [])
        seed_used = spec.get("seed")
        deterministic = bool(spec.get("deterministic", True))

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

    # Apply optional preset (.ecpreset or built-in preset)
    applied_preset: Optional[str] = None
    if preset and str(preset).strip():
        resolved = resolve_effectcraft_preset(str(preset).strip())
        applied_preset = resolved["name"]
        params: Dict[str, Any] = {}
        if preset_layers:
            params["layers"] = list(preset_layers)
        if resolved["kind"] == "custom":
            params["path"] = resolved["path"]
            post_commands.append({"command": "anim.applyPreset", "params": params})
        else:
            params["preset"] = resolved["id"]
            post_commands.append({"command": "anim.applyBuiltinPreset", "params": params})

    if post_commands:
        with open(post_cmds_path, "w", encoding="utf-8") as f:
            json.dump(post_commands, f, ensure_ascii=False)
        step_post = subprocess.run(
            [cli, "--project", proj_path, "run", "--commands", post_cmds_path, "--save"],
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
        if step_post.returncode != 0:
            raise OverlayRenderError(
                f"EffectCraft post-build commands failed: {(step_post.stderr or step_post.stdout).strip()}"
            )

    target_comp = _detect_comp_name(cli, proj_path, preferred=comp or "Overlay")
    return {
        "proj_path": proj_path,
        "mode": mode,
        "comp": target_comp,
        "seed": seed_used,
        "deterministic": deterministic,
        "preset": applied_preset,
    }


def _build_checkerboard_contact_sheet(still_paths: List[str], labels: List[str], out_path: str) -> str:
    """Compose candidate transparent PNG stills onto a checkerboard grid PNG for visual alpha QA."""
    from PIL import Image, ImageDraw

    if not still_paths:
        raise OverlayRenderError("No stills provided for contact sheet.")

    thumb_w = 360
    imgs: List[Tuple[Image.Image, str]] = []
    for sp, lbl in zip(still_paths, labels):
        im = Image.open(sp).convert("RGBA")
        scale = thumb_w / max(1, im.width)
        th = max(1, int(round(im.height * scale)))
        imgs.append((im.resize((thumb_w, th), Image.Resampling.LANCZOS), lbl))

    pad = 16
    header_h = 28
    cell_w = thumb_w
    cell_h = max(im.height for im, _ in imgs)
    cols = len(imgs)
    sheet_w = pad + cols * (cell_w + pad)
    sheet_h = pad + header_h + cell_h + pad

    sheet = Image.new("RGBA", (sheet_w, sheet_h), (24, 24, 28, 255))
    draw = ImageDraw.Draw(sheet)

    # Pre-build checkerboard tile for cell background
    tile = 16
    checker = Image.new("RGBA", (cell_w, cell_h), (58, 58, 66, 255))
    cdraw = ImageDraw.Draw(checker)
    for y in range(0, cell_h, tile):
        for x in range(0, cell_w, tile):
            if ((x // tile) + (y // tile)) % 2 == 0:
                cdraw.rectangle([x, y, x + tile - 1, y + tile - 1], fill=(82, 82, 92, 255))

    for idx, (im, lbl) in enumerate(imgs):
        x0 = pad + idx * (cell_w + pad)
        y0 = pad + header_h
        draw.text((x0 + 4, pad + 4), lbl, fill=(235, 235, 240, 255))
        cell = checker.copy()
        cell.alpha_composite(im, (0, 0))
        sheet.paste(cell, (x0, y0))
        draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], outline=(120, 120, 132, 255), width=1)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sheet.convert("RGB").save(out_path, "PNG")
    return out_path


def preview_overlay(
    template: Optional[str] = None,
    values: Optional[Dict[str, Any]] = None,
    out_dir: str = "",
    *,
    duration_sec: float = 3.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    jsx: Optional[str] = None,
    commands: Optional[list] = None,
    preset: Optional[str] = None,
    preset_layers: Optional[List[str]] = None,
    comp: str = "Overlay",
    times: Optional[List[float]] = None,
    max_side: int = 720,
    max_render_sec: float = 60.0,
) -> Dict[str, Any]:
    """Render fast transparent candidate PNG stills + checkerboard contact sheet before full video render."""
    cli = get_effectcraft_cli()
    dur = max(0.2, float(duration_sec))
    if not out_dir:
        raise ValueError("out_dir is required.")
    out_dir_abs = os.path.abspath(out_dir)
    os.makedirs(out_dir_abs, exist_ok=True)

    if times and isinstance(times, list):
        sample_times = [max(0.0, min(dur - (1.0 / max(1, fps)), float(t))) for t in times[:6]]
    else:
        sample_times = [
            round(dur * 0.15, 3),
            round(dur * 0.50, 3),
            round(dur * 0.85, 3),
        ]

    tmp_dir = tempfile.mkdtemp(prefix="ec_preview_")
    t_start = time.monotonic()
    budget = max(5.0, float(max_render_sec or 60.0))

    try:
        built = _build_overlay_project(
            cli,
            tmp_dir,
            template=template,
            values=values,
            duration_sec=dur,
            width=width,
            height=height,
            fps=fps,
            jsx=jsx,
            commands=commands,
            preset=preset,
            preset_layers=preset_layers,
            comp=comp,
        )
        proj_path = built["proj_path"]
        target_comp = built["comp"]

        stills: List[Dict[str, Any]] = []
        still_paths: List[str] = []
        still_labels: List[str] = []
        for idx, t_sec in enumerate(sample_times):
            elapsed = time.monotonic() - t_start
            remaining = budget - elapsed
            if remaining <= 1.0:
                raise OverlayRenderBudgetError(
                    f"Preview exceeded render budget of {budget:.1f}s at still {idx + 1}/{len(sample_times)}.",
                    budget_sec=budget,
                )
            fn = f"still_{idx + 1}_{int(round(t_sec * 1000)):05d}ms.png"
            out_png = os.path.join(out_dir_abs, fn)
            cmd = [
                cli, "--project", proj_path,
                "render-frame",
                "--comp", target_comp,
                "--time", f"{t_sec:.4f}",
                "--transparent",
                "--out", out_png,
            ]
            if max_side and int(max_side) > 0:
                cmd.extend(["--max-side", str(int(max_side))])
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=max(5.0, remaining),
                    stdin=subprocess.DEVNULL,
                )
            except subprocess.TimeoutExpired as exc:
                raise OverlayRenderBudgetError(
                    f"Preview frame at t={t_sec:.2f}s exceeded render budget ({budget:.1f}s).",
                    budget_sec=budget,
                ) from exc
            if proc.returncode != 0 or not os.path.isfile(out_png):
                raise OverlayRenderError(
                    f"EffectCraft render-frame failed at t={t_sec:.2f}s: {(proc.stderr or proc.stdout).strip()}"
                )
            alpha_ok = False
            alpha_stats: Dict[str, Any] = {}
            alpha_err = ""
            try:
                ai = verify_overlay_alpha(out_png)
                alpha_ok = bool(ai.get("ok"))
                alpha_stats = ai.get("alpha_stats") or {}
            except OverlayAlphaError as exc:
                alpha_err = str(exc)

            still_paths.append(out_png)
            still_labels.append(f"t={t_sec:.2f}s ({int(round((t_sec / dur) * 100))}%)")
            stills.append({
                "index": idx,
                "time_sec": round(t_sec, 3),
                "filename": fn,
                "path": out_png,
                "size_bytes": os.path.getsize(out_png),
                "alpha_verified": alpha_ok,
                "alpha_stats": alpha_stats,
                **({"alpha_note": alpha_err} if alpha_err else {}),
            })

        sheet_path = os.path.join(out_dir_abs, "contact_sheet.png")
        _build_checkerboard_contact_sheet(still_paths, still_labels, sheet_path)

        return {
            "ok": True,
            "template": str(template or "custom"),
            "mode": built["mode"],
            "comp": target_comp,
            "renderer": "effectcraft",
            "duration_sec": round(dur, 4),
            "seed": built["seed"],
            "deterministic": built["deterministic"],
            "preset": built["preset"],
            "elapsed_sec": round(time.monotonic() - t_start, 3),
            "stills": stills,
            "contact_sheet": sheet_path,
            "any_opaque_still": any(s["alpha_verified"] for s in stills),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def check_render_budget_envelope(
    template: Optional[str],
    values: Optional[Dict[str, Any]],
    duration_sec: float,
    *,
    fps: int = 30,
    max_render_sec: Optional[float] = None,
    budget: float = 180.0,
) -> None:
    """Fail fast when a heavy template's duration × size exceeds the proven safe render envelope."""
    tpl_low = str(template or "").strip().lower()
    vals = values if isinstance(values, dict) else {}
    if tpl_low == "gold-seal":
        try:
            size_val = float(vals.get("size") if vals.get("size") is not None else 0.38)
        except Exception:
            size_val = 0.38
        dur_val = max(0.0, float(duration_sec or 0.0))
        fps_scale = max(12, int(fps or 30)) / 30.0
        load_metric = dur_val * size_val * fps_scale
        # Proven envelope: 3.0s @ size=0.50 @ 30fps (1.50) succeeds; 3.6s @ size=0.55 (1.98) fails after ~139s.
        if load_metric > 1.70 and not (max_render_sec is not None and float(max_render_sec) > 180.0):
            raise OverlayRenderBudgetError(
                f"OVERLAY_BUDGET_ENVELOPE_EXCEEDED: gold-seal duration_sec ({dur_val:.2f}s) × size ({size_val:.2f}) "
                f"= {load_metric:.2f} exceeds proven safe envelope (<= 1.70, e.g. duration_sec <= 3.0 at size <= 0.50). "
                "Reduce duration_sec or size, or pass max_render_sec > 180 to override.",
                budget_sec=budget,
            )


OVERLAY_CACHE_DIR = os.environ.get(
    "REELS_OVERLAY_CACHE_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "overlay_cache"),
)


def overlay_cache_key(payload: Dict[str, Any]) -> str:
    """Return a deterministic sha256 cache key for an overlay render request."""
    import hashlib
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def lookup_overlay_cache(cache_key: str, ext: str, dst_path: str) -> Optional[Dict[str, Any]]:
    """If a cached overlay + metadata exist for cache_key, copy into dst_path and return metadata."""
    if not cache_key or (os.environ.get("REELS_OVERLAY_CACHE") or "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    cache_dir = OVERLAY_CACHE_DIR
    cached_media = os.path.join(cache_dir, f"{cache_key}{ext}")
    cached_meta = os.path.join(cache_dir, f"{cache_key}.json")
    if not (os.path.isfile(cached_media) and os.path.getsize(cached_media) > 0 and os.path.isfile(cached_meta)):
        return None
    try:
        with open(cached_meta, "r", encoding="utf-8") as f:
            meta = json.load(f)
        os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
        tmp_dst = f"{dst_path}.cachetmp{ext}"
        shutil.copy2(cached_media, tmp_dst)
        os.replace(tmp_dst, dst_path)
        size_bytes = os.path.getsize(dst_path)
        meta["asset"] = os.path.abspath(dst_path)
        meta["size_bytes"] = size_bytes
        meta["bytes"] = size_bytes
        meta["cache_hit"] = True
        meta["cache_key"] = cache_key
        meta["elapsed_sec"] = 0.0
        return meta
    except Exception:
        return None


def store_overlay_cache(cache_key: str, ext: str, src_path: str, meta: Dict[str, Any]) -> None:
    """Best-effort store of a verified rendered overlay into the content-addressed cache."""
    if not cache_key or (os.environ.get("REELS_OVERLAY_CACHE") or "1").strip().lower() in ("0", "false", "no", "off"):
        return
    if not os.path.isfile(src_path) or os.path.getsize(src_path) == 0:
        return
    try:
        cache_dir = OVERLAY_CACHE_DIR
        os.makedirs(cache_dir, exist_ok=True)
        cached_media = os.path.join(cache_dir, f"{cache_key}{ext}")
        cached_meta = os.path.join(cache_dir, f"{cache_key}.json")
        tmp_media = f"{cached_media}.tmp-{os.getpid()}"
        tmp_meta = f"{cached_meta}.tmp-{os.getpid()}"
        shutil.copy2(src_path, tmp_media)
        os.replace(tmp_media, cached_media)
        to_save = dict(meta)
        to_save["cache_key"] = cache_key
        to_save["cache_hit"] = False
        with open(tmp_meta, "w", encoding="utf-8") as f:
            json.dump(to_save, f, ensure_ascii=False, indent=2)
        os.replace(tmp_meta, cached_meta)
    except Exception:
        pass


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
    preset: Optional[str] = None,
    preset_layers: Optional[List[str]] = None,
    comp: str = "Overlay",
    output_format: str = "prores",
    max_render_sec: Optional[float] = None,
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

    fmt = str(output_format or "prores").strip().lower()
    if fmt not in ("prores", "webm"):
        raise ValueError(f"INVALID_OUTPUT_FORMAT: output_format must be 'prores' or 'webm' (got '{fmt}').")

    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    ext = ".webm" if fmt == "webm" else ".mov"
    cache_key = overlay_cache_key({
        "renderer": "effectcraft",
        "template": str(template or "custom").strip().lower(),
        "values": values or {},
        "duration_sec": round(dur, 4),
        "width": int(width),
        "height": int(height),
        "fps": int(fps),
        "jsx": jsx or "",
        "commands": commands or [],
        "preset": preset or "",
        "preset_layers": preset_layers or [],
        "comp": comp,
        "output_format": fmt,
    })
    cached = lookup_overlay_cache(cache_key, ext, out_abs)
    if cached is not None:
        return cached

    tmp_dir = tempfile.mkdtemp(prefix="ec_overlay_")
    tmp_out = f"{out_abs}.tmp{ext}"

    # Render-time budget guard (default 180s; tighter default 90s for 3D camera templates)
    tpl_low = str(template or "").strip().lower()
    default_budget = 90.0 if tpl_low == "camera-3d-orbit" else 180.0
    budget = float(max_render_sec) if max_render_sec is not None else default_budget
    budget = max(5.0, min(600.0, budget))
    check_render_budget_envelope(tpl_low, values, dur, fps=fps, max_render_sec=max_render_sec, budget=budget)
    t_start = time.monotonic()

    try:
        built = _build_overlay_project(
            cli,
            tmp_dir,
            template=template,
            values=values,
            duration_sec=dur,
            width=width,
            height=height,
            fps=fps,
            jsx=jsx,
            commands=commands,
            preset=preset,
            preset_layers=preset_layers,
            comp=comp,
        )
        proj_path = built["proj_path"]
        target_comp = built["comp"]
        mode = built["mode"]

        elapsed = time.monotonic() - t_start
        remaining = budget - elapsed
        if remaining <= 2.0:
            raise OverlayRenderBudgetError(
                f"Project build consumed render budget ({budget:.1f}s) before render started.",
                budget_sec=budget,
            )

        render_cmd = [
            cli, "--project", proj_path,
            "render", "--comp", target_comp,
            "--out", tmp_out,
            "--channels", "rgba",
            "--fps", str(int(fps)),
        ]
        if fmt == "webm":
            render_cmd.extend(["--format", "webm", "--webm-codec", "vp9"])
        else:
            render_cmd.extend(["--format", "prores", "--prores", "4444"])

        try:
            step2 = subprocess.run(
                render_cmd,
                capture_output=True,
                text=True,
                timeout=remaining,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise OverlayRenderBudgetError(
                f"OVERLAY_RENDER_TIMEOUT: EffectCraft render ({template or mode}) exceeded budget of {budget:.1f}s.",
                budget_sec=budget,
            ) from exc

        if step2.returncode != 0 or not os.path.isfile(tmp_out):
            elapsed_fail = round(time.monotonic() - t_start, 1)
            raw_err = (step2.stderr or step2.stdout or "").strip()
            low_err = raw_err.lower()
            if step2.returncode in (-9, 137) or any(tok in low_err for tok in ("out of memory", "oom", "cannot allocate memory", "killed")):
                code = "OVERLAY_RENDER_OOM"
            elif step2.returncode in (-15, 143) or "timeout" in low_err or "timed out" in low_err:
                code = "OVERLAY_RENDER_TIMEOUT"
            else:
                code = "OVERLAY_RENDER_EXPORT_ERROR"
            raise OverlayRenderError(
                f"{code}: EffectCraft render failed ({template or mode}, rc={step2.returncode}, elapsed={elapsed_fail}s): {raw_err[-500:]}"
            )

        alpha_info = verify_overlay_alpha(tmp_out)
        os.replace(tmp_out, out_abs)
        size_bytes = os.path.getsize(out_abs)
        result = {
            "template": str(template or "custom"),
            "mode": mode,
            "comp": target_comp,
            "renderer": "effectcraft",
            "output_format": fmt,
            "codec": alpha_info.get("codec", ""),
            "asset": out_abs,
            "duration_sec": alpha_info["duration_sec"] or round(dur, 4),
            "pix_fmt": alpha_info["pix_fmt"],
            "alpha_verified": True,
            "alpha_stats": alpha_info["alpha_stats"],
            "size_bytes": size_bytes,
            "bytes": size_bytes,
            "seed": built["seed"],
            "deterministic": built["deterministic"],
            "preset": built["preset"],
            "elapsed_sec": round(time.monotonic() - t_start, 3),
            "budget_sec": budget,
            "cache_hit": False,
            "cache_key": cache_key,
        }
        store_overlay_cache(cache_key, ext, out_abs, result)
        return result
    finally:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)
