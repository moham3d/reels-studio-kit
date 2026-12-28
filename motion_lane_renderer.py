"""Full-reel deterministic HTML/CSS/SVG Playwright renderer for Reels Studio motion_lane.

Supports 4 built-in motion-graphic style modes:
  - evidence-board   : Dark cork 3D tilted camera fly-over (move->dwell, RTL clip-wipe)
  - glass-ui         : Pale-blue grid, glossy spheres, white glass app cards, cursor clicks
  - neon-glow        : Pure #000 void + feathered green/red radial glows, frosted mannequin
  - editorial-cutout : Pinterest-inspired dark/light polarity flips, dotted/square grid,
                       taped/halftone cutouts, diagonal hairlines, crimson accent word
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from playwright.sync_api import sync_playwright

import bgm_catalog
import chrome_overlay_renderer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MOTION_LANE_DIR = os.path.join(BASE_DIR, "motion_lane")
VIEDIT_FONTS_DIR = os.path.join(BASE_DIR, "viedit", "assets", "fonts")
VECTORS_DIR = os.path.join(BASE_DIR, "libraries", "vectors")
CUSTOM_TEMPLATES_PATH = os.path.join(BASE_DIR, "data", "custom_motion_templates.json")
CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR = os.path.join(BASE_DIR, "data", "motion_template_assets")
MAX_TEMPLATE_IMAGE_ASSETS_BYTES = 4 * 1024 * 1024
MAX_TEMPLATE_IMAGE_ASSETS_COUNT = 6
MOTION_STYLE_OVERRIDES_PATH = os.path.join(BASE_DIR, "data", "motion_style_overrides.json")
TEMPLATE_PREVIEWS_DIR = os.path.join(BASE_DIR, "static", "templates")
_CUSTOM_TPL_LOCK = threading.Lock()
_STYLE_OVERRIDES_LOCK = threading.Lock()
_CUSTOM_TPL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,60}$")
AUTO_SFX_DEFAULT = False
AUTO_ALIGN_DEFAULT = True
VALID_MOTION_FPS = (30, 60)
VALID_CAPTION_MODES = ("phrase", "word", "word_lit", "none")
GSAP_VENDOR_VERSION = "3.15.1"
VALID_OVERLAY_BLENDS = ("normal", "screen")
VALID_PARALLAX_DIRECTIONS = ("left", "right", "up", "down", "dolly-in", "dolly-out", "dolly-pan")
VALID_DRAW_EASINGS = ("easeOutCubic", "easeOutExpo", "easeInOutCubic", "linear")
MAX_CUSTOM_TEMPLATE_JS_BYTES = 40000
MAX_CUSTOM_TEMPLATE_CSS_BYTES = 20000
MAX_CUSTOM_TEMPLATE_ASSETS_BYTES = 200000
MAX_DRAW_SVG_BYTES = 65536
CUSTOM_TEMPLATE_LIMITS = {
    "render_js_max_bytes": MAX_CUSTOM_TEMPLATE_JS_BYTES,
    "css_max_bytes": MAX_CUSTOM_TEMPLATE_CSS_BYTES,
    "assets_total_max_bytes": MAX_CUSTOM_TEMPLATE_ASSETS_BYTES,
    "allowed_asset_exts": [".svg", ".css", ".js"],
}


def _validate_motion_fps(raw_fps: Any) -> int:
    if raw_fps is None:
        return 30
    if isinstance(raw_fps, bool) or not isinstance(raw_fps, int) or raw_fps not in VALID_MOTION_FPS:
        raise ValueError(
            f"MOTION_FPS_UNSUPPORTED: fps must be one of {list(VALID_MOTION_FPS)} (got {raw_fps!r})."
        )
    return int(raw_fps)


def _validate_contract_fields(
    obj: Dict[str, Any],
    label: str,
    *,
    max_sec: Optional[float] = None,
    reel_dir: Optional[str] = None,
) -> None:
    if "cues" in obj and obj["cues"] is not None:
        cues = obj["cues"]
        if not isinstance(cues, list):
            raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.cues must be a list of cue objects.")
        for ci, cue in enumerate(cues):
            if not isinstance(cue, dict):
                raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.cues[{ci}] must be an object.")
            ts_val = cue.get("at") if cue.get("at") is not None else (
                cue.get("time") if cue.get("time") is not None else (
                    cue.get("start_sec") if cue.get("start_sec") is not None else cue.get("t")
                )
            )
            if ts_val is None or isinstance(ts_val, (bool, str)):
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.cues[{ci}] requires numeric at/time/start_sec/t (got {ts_val!r})."
                )
            try:
                ts_num = float(ts_val)
            except (TypeError, ValueError):
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.cues[{ci}] timestamp must be numeric (got {ts_val!r})."
                )
            if ts_num < 0:
                raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.cues[{ci}] timestamp must be >= 0.")
            if max_sec is not None and ts_num > max_sec + 0.001:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.cues[{ci}] timestamp {ts_num:.3f}s exceeds scene duration {max_sec:.3f}s."
                )
    if "seed" in obj:
        seed = obj["seed"]
        if seed is None or isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.seed must be an integer (got {seed!r}).")
    if "fallbackStill" in obj and obj["fallbackStill"] is not None:
        fs = obj["fallbackStill"]
        if isinstance(fs, str):
            fs_s = fs.strip()
            looks_valid = (
                fs_s.startswith(("http://", "https://", "data:", "/", "brolls/", "overlays/", "work/"))
                or ("/" in fs_s)
                or ("." in fs_s and " " not in fs_s)
            )
            if not fs_s or not looks_valid:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.fallbackStill must be a valid asset path/URL string or object (got {fs!r})."
                )
            if reel_dir and not fs_s.startswith(("http://", "https://", "data:")):
                try:
                    _normalize_broll_asset_ref(fs_s, reel_dir=reel_dir, strict=True)
                except ValueError as exc:
                    raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.fallbackStill asset invalid/missing ({exc}).")
        elif isinstance(fs, dict):
            allowed_fs_keys = {"url", "path", "asset", "src", "at", "time", "time_sec", "description", "label"}
            unknown_fs = sorted(set(fs.keys()) - allowed_fs_keys)
            if unknown_fs:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: unknown fallbackStill key(s) {unknown_fs} in {label}.fallbackStill. "
                    f"Allowed: {', '.join(sorted(allowed_fs_keys))}."
                )
            has_ref = any(isinstance(fs.get(k), str) and fs[k].strip() for k in ("url", "path", "asset", "src"))
            if reel_dir:
                for rk in ("url", "path", "asset", "src"):
                    rv = fs.get(rk)
                    if isinstance(rv, str) and rv.strip() and not rv.strip().startswith(("http://", "https://", "data:")):
                        try:
                            _normalize_broll_asset_ref(rv.strip(), reel_dir=reel_dir, strict=True)
                        except ValueError as exc:
                            raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.fallbackStill.{rk} asset invalid/missing ({exc}).")
            has_time = False
            for tk in ("time", "time_sec", "at"):
                if tk in fs and fs[tk] is not None:
                    if isinstance(fs[tk], (bool, str)) or not isinstance(fs[tk], (int, float)) or float(fs[tk]) < 0:
                        raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.fallbackStill.{tk} must be a number >= 0.")
                    if max_sec is not None and float(fs[tk]) > max_sec + 0.001:
                        raise ValueError(
                            f"INVALID_CONTRACT_FIELD: {label}.fallbackStill.{tk} ({float(fs[tk]):.3f}s) exceeds scene duration {max_sec:.3f}s."
                        )
                    has_time = True
            if not has_ref and not has_time:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.fallbackStill object requires url/path/asset/src or numeric at/time/time_sec."
                )
        else:
            raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.fallbackStill must be a non-empty string or object.")
    if "budget" in obj and obj["budget"] is not None:
        budget = obj["budget"]
        if not isinstance(budget, dict):
            raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.budget must be an object.")
        if not budget:
            raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.budget must not be empty.")
        budget_caps = {
            "max_ms": 600_000,
            "max_sec": 600,
            "max_bytes": 2_000_000_000,
            "max_render_sec": 600,
            "max_layers": 200,
            "max_frames": 18_000,
            "max_fps": 120,
        }
        for bk, bv in budget.items():
            if bk not in budget_caps:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: unknown budget key {bk!r} in {label}.budget. "
                    f"Allowed: {', '.join(sorted(budget_caps.keys()))}."
                )
            if isinstance(bv, bool) or not isinstance(bv, (int, float)) or float(bv) <= 0:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.budget.{bk} must be a positive number (got {bv!r})."
                )
            if float(bv) > budget_caps[bk]:
                raise ValueError(
                    f"INVALID_CONTRACT_FIELD: {label}.budget.{bk} ({bv}) exceeds cap {budget_caps[bk]}."
                )
    props_obj = obj.get("props")
    if isinstance(props_obj, dict):
        if "cues" in props_obj and props_obj["cues"] is not None:
            pcues = props_obj["cues"]
            if isinstance(pcues, dict):
                for ck, cv in pcues.items():
                    if isinstance(cv, bool) or not isinstance(cv, (int, float)):
                        raise ValueError(
                            f"INVALID_CONTRACT_FIELD: {label}.props.cues.{ck} must be numeric (got {cv!r})."
                        )
                    if float(cv) < 0:
                        raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.props.cues.{ck} must be >= 0.")
                    if max_sec is not None and float(cv) > max_sec + 0.001:
                        raise ValueError(
                            f"INVALID_CONTRACT_FIELD: {label}.props.cues.{ck} ({float(cv):.3f}s) exceeds scene duration {max_sec:.3f}s."
                        )
            elif isinstance(pcues, list):
                _validate_contract_fields({"cues": pcues}, f"{label}.props", max_sec=max_sec, reel_dir=reel_dir)
            else:
                raise ValueError(f"INVALID_CONTRACT_FIELD: {label}.props.cues must be a list or object.")
        for sub_key in ("seed", "fallbackStill", "budget"):
            if sub_key in props_obj and (sub_key == "seed" or props_obj[sub_key] is not None):
                _validate_contract_fields({sub_key: props_obj[sub_key]}, f"{label}.props", max_sec=max_sec, reel_dir=reel_dir)


def _normalize_broll_asset_ref(raw_ref: str, *, reel_dir: Optional[str] = None, strict: bool = False) -> str:
    """Validate and resolve a brolls/... reference to /reel-assets/... while blocking traversal."""
    val = str(raw_ref or "").strip()
    if not val:
        return val
    # Allow data URIs, http(s) URLs, and server-owned static mounts unchanged.
    if val.startswith(("data:", "http://", "https://", "/vectors/", "/viedit-fonts/")):
        return val
    # Reject file:// URIs and absolute filesystem paths.
    if val.lower().startswith("file:") or val.startswith("/"):
        if val.startswith("/reel-assets/"):
            rel_part = val[len("/reel-assets/"):]
            rel_parts = [p for p in rel_part.split("/") if p]
            if ".." in rel_parts or "\\" in rel_part:
                raise ValueError(f"MOTION_ASSET_PATH_FORBIDDEN: path traversal blocked in {val!r}.")
            if reel_dir and rel_parts:
                rdir_abs = os.path.abspath(reel_dir)
                slug = os.path.basename(rdir_abs)
                direct_cand = os.path.join(rdir_abs, *rel_parts)
                if os.path.isfile(direct_cand):
                    return val
                if rel_parts[0] == "work":
                    viedit_cand = os.path.join(BASE_DIR, "data", "viedit_projects", slug, *rel_parts)
                    if os.path.isfile(viedit_cand):
                        return val
                else:
                    viedit_cand = os.path.join(BASE_DIR, "data", "viedit_projects", slug, "work", *rel_parts)
                    if os.path.isfile(viedit_cand):
                        return f"/reel-assets/work/{'/'.join(rel_parts)}"
                if strict:
                    raise ValueError(
                        f"MOTION_LAYER_ASSET_MISSING: {val!r} not found under reel directory or work/."
                    )
            return val
        raise ValueError(f"MOTION_ASSET_PATH_FORBIDDEN: absolute or file:// asset path not allowed ({val!r}).")
    # Reject backslashes or traversal segments.
    normalized_sep = val.replace("\\", "/")
    while normalized_sep.startswith("./"):
        normalized_sep = normalized_sep[2:]
    parts = [p for p in normalized_sep.split("/") if p]
    if any(p == ".." for p in parts):
        raise ValueError(f"MOTION_ASSET_PATH_FORBIDDEN: path traversal blocked in {val!r}.")
    if parts and parts[0] == "work" and len(parts) >= 2:
        rel = "/".join(parts)
        if reel_dir:
            rdir_abs = os.path.abspath(reel_dir)
            slug = os.path.basename(rdir_abs)
            viedit_cand = os.path.join(BASE_DIR, "data", "viedit_projects", slug, *parts)
            if os.path.isfile(viedit_cand):
                return f"/reel-assets/{rel}"
            if strict:
                raise ValueError(
                    f"MOTION_LAYER_ASSET_MISSING: {val!r} not found under {rel}."
                )
        return f"/reel-assets/{rel}"
    if parts and parts[0] == "brolls":
        rel = "/".join(parts)
        if reel_dir:
            rdir_abs = os.path.abspath(reel_dir)
            slug = os.path.basename(rdir_abs)
            viedit_cand = os.path.join(BASE_DIR, "data", "viedit_projects", slug, "work", *parts)
            reel_cand = os.path.join(rdir_abs, *parts)
            if os.path.isfile(viedit_cand):
                return f"/reel-assets/work/{rel}"
            if os.path.isfile(reel_cand):
                return f"/reel-assets/{rel}"
            if strict:
                raise ValueError(
                    f"MOTION_LAYER_ASSET_MISSING: {val!r} not found under reel brolls/ "
                    f"(checked work/{rel} and {rel})."
                )
        return f"/reel-assets/work/{rel}"
    if strict:
        # Bare filename (e.g. "cover.jpg") — try under brolls/ and work/brolls/ before rejecting
        if len(parts) == 1 and "." in parts[0] and reel_dir:
            rdir_abs = os.path.abspath(reel_dir)
            slug = os.path.basename(rdir_abs)
            fname = parts[0]
            viedit_cand = os.path.join(BASE_DIR, "data", "viedit_projects", slug, "work", "brolls", fname)
            reel_cand = os.path.join(rdir_abs, "brolls", fname)
            if os.path.isfile(viedit_cand):
                return f"/reel-assets/work/brolls/{fname}"
            if os.path.isfile(reel_cand):
                return f"/reel-assets/brolls/{fname}"
            raise ValueError(
                f"MOTION_LAYER_ASSET_MISSING: bare layer ref {val!r} not found under brolls/ or work/brolls/."
            )
        raise ValueError(
            f"MOTION_LAYER_ASSET_INVALID: unsupported layer asset ref {val!r}. "
            "Use brolls/<file>, /reel-assets/..., http(s)://, or data: URI."
        )
    return val


def _validate_draw_props(props: Dict[str, Any], beat_idx: int, *, reel_dir: Optional[str] = None) -> Dict[str, Any]:
    """Validate props for a first-class kind='draw' SVG draw-on beat."""
    svg_raw = props.get("svg")
    if not svg_raw or not isinstance(svg_raw, str):
        raise ValueError(f"MOTION_SVG_INVALID: beats[{beat_idx}].props.svg is required for kind='draw'.")
    svg_str = svg_raw.strip()
    if len(svg_str.encode("utf-8")) > MAX_DRAW_SVG_BYTES:
        raise ValueError(
            f"MOTION_SVG_INVALID: beats[{beat_idx}].props.svg exceeds {MAX_DRAW_SVG_BYTES} byte limit."
        )
    if svg_str.startswith("brolls/") or svg_str.startswith("/reel-assets/") or svg_str.lower().startswith("file:") or svg_str.startswith("/"):
        _normalize_broll_asset_ref(svg_str, reel_dir=reel_dir)
    else:
        # Must be either an <svg ...> markup snippet or valid path d="" command starting with M/m.
        looks_like_svg = "<svg" in svg_str.lower() or "<path" in svg_str.lower()
        looks_like_path_d = bool(re.match(r"^[Mm][\d\s,.\-+EeAaCcHhLlQqSsTtVvZz]+$", svg_str))
        if not (looks_like_svg or looks_like_path_d):
            raise ValueError(
                f"MOTION_SVG_INVALID: beats[{beat_idx}].props.svg must be inline <svg>/<path> markup, "
                "a valid SVG path 'd' string, or a 'brolls/*.svg' asset reference."
            )
    easing = str(props.get("easing") or "easeOutCubic").strip()
    if easing not in VALID_DRAW_EASINGS:
        raise ValueError(
            f"MOTION_SVG_INVALID: beats[{beat_idx}].props.easing {easing!r} must be one of {list(VALID_DRAW_EASINGS)}."
        )
    draw_dur = float(props.get("draw_duration") if props.get("draw_duration") is not None else 1.5)
    if draw_dur <= 0.0:
        raise ValueError(f"MOTION_SVG_INVALID: beats[{beat_idx}].props.draw_duration must be > 0.")
    out = dict(props)
    out["draw_duration"] = round(draw_dur, 3)
    out["easing"] = easing
    if out.get("fill_opacity") is not None:
        out["fill_opacity"] = max(0.0, min(1.0, float(out["fill_opacity"])))
    if out.get("stroke_width") is not None:
        out["stroke_width"] = max(0.5, float(out["stroke_width"]))
    if svg_str.startswith("brolls/"):
        out["svg"] = _normalize_broll_asset_ref(svg_str, reel_dir=reel_dir)
    return out


def _validate_parallax_cfg(raw: Any, beat_idx: int) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"beats[{beat_idx}].parallax must be an object.")
    direction = str(raw.get("direction") or "dolly-pan").strip().lower()
    if direction not in VALID_PARALLAX_DIRECTIONS:
        raise ValueError(
            f"beats[{beat_idx}].parallax.direction {direction!r} must be one of {list(VALID_PARALLAX_DIRECTIONS)}."
        )
    strength = float(raw.get("strength") if raw.get("strength") is not None else 1.0)
    if strength < 0.0 or strength > 3.0:
        raise ValueError(f"beats[{beat_idx}].parallax.strength must be in [0, 3] (got {strength}).")
    focus_raw = raw.get("focus")
    focus = [0.5, 0.5]
    if isinstance(focus_raw, (list, tuple)) and len(focus_raw) == 2:
        focus = [
            round(max(0.0, min(1.0, float(focus_raw[0]))), 4),
            round(max(0.0, min(1.0, float(focus_raw[1]))), 4),
        ]
    zoom = float(raw.get("zoom") if raw.get("zoom") is not None else 1.08)
    zoom = max(1.0, min(2.0, zoom))
    return {"direction": direction, "strength": round(strength, 3), "focus": focus, "zoom": round(zoom, 3)}


def _validate_blur_cfg(raw: Any, beat_idx: int) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"beats[{beat_idx}].blur must be an object.")
    radius = float(raw.get("radius") if raw.get("radius") is not None else 0.0)
    if radius < 0.0 or radius > 60.0:
        raise ValueError(f"beats[{beat_idx}].blur.radius must be in [0, 60] (got {radius}).")
    animate_in = max(0.0, float(raw.get("animate_in") if raw.get("animate_in") is not None else 0.0))
    region = raw.get("region")
    if isinstance(region, dict):
        region_norm: Any = {
            "x": max(0.0, min(1.0, float(region.get("x", 0.0)))),
            "y": max(0.0, min(1.0, float(region.get("y", 0.0)))),
            "w": max(0.0, min(1.0, float(region.get("w", 1.0)))),
            "h": max(0.0, min(1.0, float(region.get("h", 1.0)))),
        }
    else:
        region_norm = str(region or "full").strip().lower()
    return {"radius": round(radius, 3), "region": region_norm, "animate_in": round(animate_in, 3)}


def _validate_tail_cfg(raw: Any) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("motion_plan.tail must be an object with {seconds, fade}.")
    seconds = max(0.0, float(raw.get("seconds") if raw.get("seconds") is not None else 1.5))
    fade = max(0.0, float(raw.get("fade") if raw.get("fade") is not None else 2.2))
    return {"seconds": round(seconds, 3), "fade": round(fade, 3)}


def _resolve_motion_overlay_asset(asset: str, reel_dir: Optional[str]) -> Optional[str]:
    raw = str(asset or "").strip()
    if not raw:
        return None
    if os.path.isabs(raw) and os.path.isfile(raw):
        return raw
    if not reel_dir:
        return None
    rdir_abs = os.path.abspath(reel_dir)
    slug = os.path.basename(rdir_abs)
    work_dir = os.path.join(BASE_DIR, "data", "viedit_projects", slug, "work")
    cleaned = raw.lstrip("/")
    candidates = [
        os.path.join(rdir_abs, cleaned),
        os.path.join(rdir_abs, "overlays", os.path.basename(cleaned)),
        os.path.join(work_dir, cleaned),
        os.path.join(work_dir, "overlays", os.path.basename(cleaned)),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


def _probe_media_duration(path: str) -> float:
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    try:
        pr = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
        )
        if pr.returncode == 0 and pr.stdout.strip():
            return float(pr.stdout.strip())
    except Exception:
        pass
    return 0.0

MOTION_STYLES: Dict[str, Dict[str, Any]] = {
    "evidence-board": {
        "id": "evidence-board",
        "name": "Evidence Board Fly-Over",
        "description": "Continuous 3D tilted virtual camera over a spot-lit dark cork board of pinned polaroids, reports, sticky notes, maps, red-pen circle, and 3-card suspect lineup.",
        "templates": ["polaroid", "report", "sticky", "map", "lineup", "wide"],
        "default_template": "polaroid",
        "lead_sec": 0.15,
        "dither": False,
        "default_sfx": {"enter": "paper-turn", "accent": "paper-rustle"},
    },
    "glass-ui": {
        "id": "glass-ui",
        "name": "Glass UI Explainer",
        "description": "Pale-blue grid canvas with floating glossy 3D spheres, top pill badge, blur-in/out white glass app windows, animated cursor click rings, progress meters, and 1 gradient hero word per beat.",
        "templates": ["hero", "app-card", "step-card", "compare", "cta"],
        "default_template": "app-card",
        "lead_sec": 0.08,
        "dither": False,
        "default_sfx": {"enter": "swoosh-soft", "click": "pop", "step": "tick"},
    },
    "neon-glow": {
        "id": "neon-glow",
        "name": "Neon Glow Explainer",
        "description": "Pure #000 void lit by feathered neon-green (good/growth) or red (bad/loss) corner glows with dip-through-black flips, two-layer text halos, frosted-glass mannequins, counters, and S-curve graphs.",
        "templates": ["statement", "mannequin", "counter", "graph", "crowd", "break-card"],
        "default_template": "statement",
        "lead_sec": 0.08,
        "dither": True,
        "default_sfx": {"enter": "whoosh-in", "impact": "thump"},
    },
    "editorial-cutout": {
        "id": "editorial-cutout",
        "name": "Editorial Cutout & Grid",
        "description": "Pinterest-inspired dark/light polarity flips combining halftone cutouts, masking-taped photo cards, sweeping curve bands, quiet-luxury square grid with diagonal hairlines, and one crimson keyword.",
        "templates": ["halftone-hook", "curve-band", "taped-cutout", "diagonal-frame", "pushpin-card"],
        "default_template": "taped-cutout",
        "lead_sec": 0.08,
        "dither": False,
        "default_sfx": {"enter": "paper-turn", "flip": "thump", "sweep": "whoosh-in"},
    },
}


class MotionLaneError(RuntimeError):
    """Raised when motion_lane validation or rendering fails."""


def _is_archived(entry: Any) -> bool:
    return isinstance(entry, dict) and bool(entry.get("archived") is True)


def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_motion_style_overrides() -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(MOTION_STYLE_OVERRIDES_PATH):
        return {}
    try:
        with open(MOTION_STYLE_OVERRIDES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_motion_style_overrides(data: Dict[str, Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(MOTION_STYLE_OVERRIDES_PATH), exist_ok=True)
    tmp = f"{MOTION_STYLE_OVERRIDES_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MOTION_STYLE_OVERRIDES_PATH)


def _read_raw_custom_motion_templates() -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(CUSTOM_TEMPLATES_PATH):
        return {}
    with open(CUSTOM_TEMPLATES_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def _load_custom_motion_templates(include_archived: bool = True) -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(CUSTOM_TEMPLATES_PATH):
        return {}
    try:
        with open(CUSTOM_TEMPLATES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            out: Dict[str, Dict[str, Any]] = {}
            for k, v in data.items():
                if isinstance(v, dict):
                    if not include_archived and _is_archived(v):
                        continue
                    item = dict(v)
                    purl = str(item.get("preview_url") or "")
                    if purl.startswith("/static/templates/"):
                        item["preview_url"] = "/reels/templates-assets/" + purl[len("/static/templates/"):]
                    out[k] = item
            return out
    except Exception:
        pass
    return {}


def _save_custom_motion_templates(data: Dict[str, Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(CUSTOM_TEMPLATES_PATH), exist_ok=True)
    tmp = f"{CUSTOM_TEMPLATES_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CUSTOM_TEMPLATES_PATH)


def list_custom_motion_templates(include_archived: bool = False) -> Dict[str, Any]:
    """List agent-submitted custom motion_lane HTML/CSS/JS templates with preview URLs."""
    with _CUSTOM_TPL_LOCK:
        items = list(_load_custom_motion_templates(include_archived=include_archived).values())
    return {
        "count": len(items),
        "templates": sorted(items, key=lambda x: str(x.get("id") or "")),
    }


def upload_custom_motion_template_asset(
    template_id: str,
    name: str,
    raw_bytes: bytes,
    content_type: str = "",
    *,
    max_width: int = 1080,
    max_height: int = 1920,
) -> Dict[str, Any]:
    """Store an image asset (PNG/JPEG) for a custom motion template, downscaled to frame size."""
    import io
    from PIL import Image

    raw_id = re.sub(r"[^a-z0-9_-]+", "_", str(template_id or "").strip().lower()).strip("_")
    if not raw_id:
        raise ValueError("template_id is required")
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(name or "").strip()).strip("_")
    if not safe_name:
        raise ValueError("name is required")
    if not raw_bytes:
        raise ValueError("Empty image file")

    ct = str(content_type or "").lower().split(";")[0].strip()
    if ct not in ("image/png", "image/jpeg", "image/jpg"):
        # Infer from magic bytes if content_type missing
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            ct = "image/png"
        elif raw_bytes.startswith(b"\xff\xd8\xff"):
            ct = "image/jpeg"
        else:
            raise ValueError("Only image/png and image/jpeg are supported for template image assets.")

    ext = "png" if ct == "image/png" else "jpg"
    norm_ct = "image/png" if ext == "png" else "image/jpeg"

    img = Image.open(io.BytesIO(raw_bytes))
    if img.width > max_width or img.height > max_height:
        img.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    if ext == "png":
        img.save(buf, format="PNG", optimize=True)
    else:
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=92, optimize=True)
    out_bytes = buf.getvalue()

    with _CUSTOM_TPL_LOCK:
        raw_tpls = _read_raw_custom_motion_templates()
        if raw_id not in raw_tpls or not isinstance(raw_tpls[raw_id], dict):
            raise KeyError(f"Custom motion template '{raw_id}' not found")
        tpl = raw_tpls[raw_id]
        img_assets = tpl.get("image_assets")
        if not isinstance(img_assets, dict):
            img_assets = {}
        is_replace = safe_name in img_assets
        if not is_replace and len(img_assets) >= MAX_TEMPLATE_IMAGE_ASSETS_COUNT:
            raise ValueError(f"Template '{raw_id}' already has the maximum of {MAX_TEMPLATE_IMAGE_ASSETS_COUNT} image assets.")
        other_bytes = sum(
            int(v.get("bytes") or 0)
            for k, v in img_assets.items()
            if k != safe_name and isinstance(v, dict)
        )
        if other_bytes + len(out_bytes) > MAX_TEMPLATE_IMAGE_ASSETS_BYTES:
            raise ValueError(
                f"Template image assets exceed {MAX_TEMPLATE_IMAGE_ASSETS_BYTES // (1024 * 1024)} MB total limit."
            )

        tpl_dir = os.path.join(CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR, raw_id)
        os.makedirs(tpl_dir, exist_ok=True)
        fname = f"{safe_name}.{ext}"
        dest = os.path.join(tpl_dir, fname)
        with open(dest, "wb") as f:
            f.write(out_bytes)

        rel_url = f"/reels/api/motion/templates/{raw_id}/assets/{fname}"
        meta = {
            "name": safe_name,
            "file": fname,
            "mime": norm_ct,
            "bytes": len(out_bytes),
            "width": img.width,
            "height": img.height,
            "url": rel_url,
            "ref": f"asset:{safe_name}",
        }
        img_assets[safe_name] = meta
        tpl["image_assets"] = img_assets
        _save_custom_motion_templates(raw_tpls)

    return {"ok": True, "template_id": raw_id, "asset": meta}


def _resolve_template_asset_refs(obj: Any, image_assets: Dict[str, Any]) -> Any:
    if isinstance(obj, str) and obj.startswith("asset:"):
        key = obj[len("asset:"):].strip()
        meta = image_assets.get(key)
        if isinstance(meta, dict) and meta.get("url"):
            return str(meta["url"])
        return obj
    if isinstance(obj, list):
        return [_resolve_template_asset_refs(v, image_assets) for v in obj]
    if isinstance(obj, dict):
        return {k: _resolve_template_asset_refs(v, image_assets) for k, v in obj.items()}
    return obj


def archive_custom_motion_template(template_id: str, reason: str = "") -> Dict[str, Any]:
    raw_id = str(template_id or "").strip().lower()
    if not raw_id:
        raise ValueError("template_id is required")
    now = _utc_now_iso()
    clean_reason = str(reason or "").strip()
    with _CUSTOM_TPL_LOCK:
        raw_tpls = _read_raw_custom_motion_templates()
        if raw_id not in raw_tpls or not isinstance(raw_tpls[raw_id], dict):
            raise KeyError(f"Custom motion template '{raw_id}' not found")
        raw_tpls[raw_id]["archived"] = True
        raw_tpls[raw_id]["archived_at"] = now
        raw_tpls[raw_id]["archive_reason"] = clean_reason
        _save_custom_motion_templates(raw_tpls)
    return {
        "kind": "custom_motion_template",
        "id": raw_id,
        "archived": True,
        "archived_at": now,
        "archive_reason": clean_reason,
    }


def restore_custom_motion_template(template_id: str) -> Dict[str, Any]:
    raw_id = str(template_id or "").strip().lower()
    if not raw_id:
        raise ValueError("template_id is required")
    with _CUSTOM_TPL_LOCK:
        raw_tpls = _read_raw_custom_motion_templates()
        if raw_id not in raw_tpls or not isinstance(raw_tpls[raw_id], dict):
            raise KeyError(f"Custom motion template '{raw_id}' not found")
        was_archived = _is_archived(raw_tpls[raw_id])
        raw_tpls[raw_id].pop("archived", None)
        raw_tpls[raw_id].pop("archived_at", None)
        raw_tpls[raw_id].pop("archive_reason", None)
        _save_custom_motion_templates(raw_tpls)
        restored = dict(raw_tpls[raw_id])
    return {
        "kind": "custom_motion_template",
        "id": raw_id,
        "archived": False,
        "was_archived": was_archived,
        "template": restored,
    }


def archive_motion_style(style_id: str, reason: str = "") -> Dict[str, Any]:
    sid = str(style_id or "").strip().lower()
    if sid not in MOTION_STYLES:
        raise KeyError(f"Built-in motion style '{sid}' not found")
    now = _utc_now_iso()
    clean_reason = str(reason or "").strip()
    with _STYLE_OVERRIDES_LOCK:
        overrides = _load_motion_style_overrides()
        overrides[sid] = {
            "archived": True,
            "archived_at": now,
            "archive_reason": clean_reason,
        }
        _save_motion_style_overrides(overrides)
    return {
        "kind": "motion_style",
        "id": sid,
        "archived": True,
        "archived_at": now,
        "archive_reason": clean_reason,
    }


def restore_motion_style(style_id: str) -> Dict[str, Any]:
    sid = str(style_id or "").strip().lower()
    if sid not in MOTION_STYLES:
        raise KeyError(f"Built-in motion style '{sid}' not found")
    with _STYLE_OVERRIDES_LOCK:
        overrides = _load_motion_style_overrides()
        was_archived = sid in overrides and _is_archived(overrides[sid])
        overrides.pop(sid, None)
        _save_motion_style_overrides(overrides)
    return {
        "kind": "motion_style",
        "id": sid,
        "archived": False,
        "was_archived": was_archived,
        "style": dict(MOTION_STYLES[sid]),
    }


def register_custom_motion_template(payload: Dict[str, Any], render_preview: bool = True) -> Dict[str, Any]:
    """Register or update a custom motion_lane HTML/CSS/JS template and auto-render its PNG preview."""
    if not isinstance(payload, dict):
        raise ValueError("Template payload must be a JSON object.")
    raw_id = str(payload.get("id") or "").strip().lower()
    if not _CUSTOM_TPL_ID_RE.match(raw_id):
        raise ValueError("Template id must match ^[a-z0-9][a-z0-9_-]{1,60}$ (e.g. 'pastel-diorama').")
    render_js = str(payload.get("render_js") or "").strip()
    if not render_js:
        raise ValueError("render_js is required (JS body receiving: stage, beat, localT, bDur, ctx, ML).")
    if len(render_js) > MAX_CUSTOM_TEMPLATE_JS_BYTES:
        raise ValueError(f"render_js exceeds {MAX_CUSTOM_TEMPLATE_JS_BYTES // 1000} KB limit.")
    css = str(payload.get("css") or "")
    if len(css) > MAX_CUSTOM_TEMPLATE_CSS_BYTES:
        raise ValueError(f"css exceeds {MAX_CUSTOM_TEMPLATE_CSS_BYTES // 1000} KB limit.")

    # Optional multi-file assets (e.g. {"map.svg": "<svg>...</svg>"})
    raw_assets = payload.get("assets") or {}
    if not isinstance(raw_assets, dict):
        raise ValueError("assets must be an object mapping filename -> string content.")
    norm_assets: Dict[str, str] = {}
    total_assets_bytes = 0
    for ak, av in raw_assets.items():
        fname = str(ak or "").strip()
        if not fname or "/" in fname or "\\" in fname or ".." in fname:
            raise ValueError(f"MOTION_ASSET_PATH_FORBIDDEN: invalid template asset filename {fname!r}.")
        ext = os.path.splitext(fname)[1].lower()
        if ext not in CUSTOM_TEMPLATE_LIMITS["allowed_asset_exts"]:
            raise ValueError(f"Unsupported template asset extension {ext!r} for {fname!r}.")
        content = str(av or "")
        total_assets_bytes += len(content.encode("utf-8"))
        if total_assets_bytes > MAX_CUSTOM_TEMPLATE_ASSETS_BYTES:
            raise ValueError(f"Template assets exceed {MAX_CUSTOM_TEMPLATE_ASSETS_BYTES // 1000} KB total limit.")
        norm_assets[fname] = content

    name = str(payload.get("name") or raw_id.replace("-", " ").title()).strip()
    description = str(payload.get("description") or "").strip()
    tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]
    lang = str(payload.get("lang") or "ar").strip().lower()
    sample_beat = dict(payload.get("sample_beat") or {})
    sample_beat.setdefault("text", "معاينة القالب" if lang.startswith("ar") else "Template Preview")
    sample_beat.setdefault("accent_word", "القالب" if lang.startswith("ar") else "Preview")
    sample_beat["template"] = raw_id
    sample_beat["start_sec"] = 0.0
    sample_beat["end_sec"] = max(1.5, float(sample_beat.get("end_sec") or 3.0))

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    preview_fname = f"motion_{raw_id}.png"
    preview_url = f"/reels/templates-assets/{preview_fname}"

    record: Dict[str, Any] = {
        "id": raw_id,
        "name": name,
        "style": "custom",
        "description": description,
        "tags": tags,
        "lang": lang,
        "css": css,
        "render_js": render_js,
        "assets": norm_assets,
        "sample_beat": sample_beat,
        "preview_url": preview_url,
        "updated_at": now,
    }

    if render_preview:
        os.makedirs(TEMPLATE_PREVIEWS_DIR, exist_ok=True)
        preview_plan = {
            "style": "custom",
            "lang": lang,
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "beats": [sample_beat],
            "_custom_templates": {raw_id: {"css": css, "render_js": render_js}},
        }
        tmp_dir = os.path.join(TEMPLATE_PREVIEWS_DIR, f"_tmp_{raw_id}")
        try:
            stills_res = render_motion_stills(
                preview_plan,
                tmp_dir,
                times=[min(1.2, sample_beat["end_sec"] * 0.5)],
                contact_sheet=False,
                scale=0.45,
            )
            if not stills_res["stills"] or not os.path.isfile(stills_res["stills"][0]["path"]):
                raise MotionLaneError("Preview still render produced no PNG.")
            os.replace(stills_res["stills"][0]["path"], os.path.join(TEMPLATE_PREVIEWS_DIR, preview_fname))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    with _CUSTOM_TPL_LOCK:
        all_tpls = _load_custom_motion_templates()
        if raw_id in all_tpls and all_tpls[raw_id].get("created_at"):
            record["created_at"] = all_tpls[raw_id]["created_at"]
        else:
            record["created_at"] = now
        all_tpls[raw_id] = record
        _save_custom_motion_templates(all_tpls)

    return {"status": "ok", "template": record, "preview_url": preview_url}


def delete_custom_motion_template(template_id: str) -> bool:
    raw_id = str(template_id or "").strip().lower()
    if not raw_id:
        return False
    with _CUSTOM_TPL_LOCK:
        all_tpls = _load_custom_motion_templates()
        if raw_id not in all_tpls:
            return False
        del all_tpls[raw_id]
        _save_custom_motion_templates(all_tpls)
    prev_path = os.path.join(TEMPLATE_PREVIEWS_DIR, f"motion_{raw_id}.png")
    if os.path.isfile(prev_path):
        try:
            os.remove(prev_path)
        except Exception:
            pass
    return True


def list_motion_styles(include_archived: bool = False) -> Dict[str, Any]:
    custom = list_custom_motion_templates(include_archived=include_archived)
    with _STYLE_OVERRIDES_LOCK:
        overrides = _load_motion_style_overrides()
    styles_out: List[Dict[str, Any]] = []
    for sid, spec in MOTION_STYLES.items():
        ov = overrides.get(sid)
        if _is_archived(ov):
            if not include_archived:
                continue
            item = dict(spec)
            item["archived"] = True
            item["archived_at"] = ov.get("archived_at")
            item["archive_reason"] = ov.get("archive_reason") or ""
            styles_out.append(item)
        else:
            styles_out.append(dict(spec))
    return {
        "version": 1,
        "styles": styles_out,
        "custom_templates": custom["templates"],
        "custom_templates_count": custom["count"],
        "custom_template_limits": CUSTOM_TEMPLATE_LIMITS,
        "gsap_version": GSAP_VENDOR_VERSION,
        "fps_options": list(VALID_MOTION_FPS),
        "schema": {
            "style": "One of: " + ", ".join([s["id"] for s in styles_out] + ["custom"]),
            "lang": "'ar' (RTL) or 'en' (LTR)",
            "width": 1080,
            "height": 1920,
            "fps": "30 (default) or 60. Any other value fails with MOTION_FPS_UNSUPPORTED.",
            "caption_mode": "'phrase' (default), 'word' (5-word window highlight), 'word_lit' (full-line RTL karaoke lighting in gold #F5B301 synced to ASR onsets, with optional static English translation via subtitle/translation), or 'none'.",
            "auto_align": "bool (default true). When true, shifts beats to ASR words and emits MOTION_ALIGN_BEAT_MOVED warnings for moves > 0.5s.",
            "tail": {"seconds": 1.5, "fade": 2.2},
            "auto_sfx": AUTO_SFX_DEFAULT,
            "auto_sfx_note": (
                "Default false (silent cuts). Set auto_sfx: true to auto-map bundled SFX per beat "
                "(whoosh-in/pop/paper-turn/shimmer by style, aligned via measured t_hit); "
                "explicit sfx[] events always play regardless."
            ),
            "overlays": [
                {
                    "asset": "overlays/<file>.webm or .mov",
                    "start_sec": 0.0,
                    "end_sec": 3.0,
                    "blend": "normal|screen",
                    "transform": {"scale": 1.0, "anchor": [0.5, 0.5], "opacity": 1.0, "fade_in": 0.25, "fade_out": 0.25},
                }
            ],
            "beats": [
                {
                    "id": "b1",
                    "kind": "optional 'draw' for first-class SVG draw-on beat",
                    "start_sec": 0.0,
                    "end_sec": 3.0,
                    "anchor": "optional word/phrase in VO for Whisper auto-alignment",
                    "template": "style-specific template name (or custom template id when style='custom')",
                    "caption_mode": "optional 'phrase'|'word'|'word_lit'|'none' override",
                    "text": "Short headline (1-6 words)",
                    "accent_word": "Single highlighted keyword",
                    "subtitle": "Optional secondary line",
                    "tone": "green|red|dark|light|blue|warning|success",
                    "parallax": {"direction": "dolly-pan", "strength": 1.0, "focus": [0.5, 0.5], "zoom": 1.08},
                    "blur": {"radius": 8, "region": "full", "animate_in": 0.6},
                    "props": {
                        "kind": "portrait|map|keyboard|bills|lantern|document",
                        "image": "brolls/plate.jpg (or data: URI)",
                        "svg": "inline <svg>/<path>, path 'd' string, or brolls/*.svg (for kind='draw')",
                        "draw_duration": 1.5,
                        "easing": "easeOutCubic|easeOutExpo|easeInOutCubic|linear",
                        "fill_color": "#c9a24b",
                        "fill_opacity": 0.25,
                        "label": "Optional RTL-safe pin label at path end",
                    },
                }
            ],
        },
    }


def _normalize_word(w: str) -> str:
    w = re.sub(r"[\u064B-\u065F\u0670]", "", str(w or ""))
    w = re.sub(r"[^\w\u0600-\u06FF]+", "", w).lower().strip()
    return w


_AR_DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_AR_PUNCT_RE = re.compile(r"[،؛:.؟!,;?\"'«»()\[\]{}\-—–…]+")
_ASR_CONFUSION_TABLE = str.maketrans({"ظ": "ض", "ذ": "ز", "ث": "س", "ق": "ك", "ط": "ت", "ص": "س"})


def _norm_script_token(tok: str) -> str:
    s = _AR_DIACRITICS_RE.sub("", str(tok or ""))
    s = _AR_PUNCT_RE.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
    s = s.replace("ى", "ي").replace("ة", "ه")
    return s.strip().lower()


def _fold_asr_confusions(norm_tok: str) -> str:
    return norm_tok.translate(_ASR_CONFUSION_TABLE)


def _diacritic_count(tok: str) -> int:
    return len(_AR_DIACRITICS_RE.findall(str(tok or "")))


def _load_script_tokens(reel_dir: Optional[str]) -> List[str]:
    if not reel_dir:
        return []
    spath = os.path.join(os.path.abspath(reel_dir), "script.txt")
    if not os.path.isfile(spath):
        return []
    try:
        with open(spath, "r", encoding="utf-8") as f:
            raw = f.read()
    except Exception:
        return []
    return [t for t in raw.split() if _norm_script_token(t)]


def _upgrade_tokens_from_script(
    beat_tokens: List[str],
    script_tokens: List[str],
) -> Tuple[List[str], str]:
    """Match beat_tokens against verified vocalized script_tokens.

    Returns (tokens, match_kind) where match_kind is:
      - "none": beat_tokens or script_tokens is empty
      - "exact": contiguous match ignoring tashkeel/punct/hamza/alef-maqsura/taa-marbuta
      - "corrected": contiguous match after folding common Arabic ASR consonant confusions
      - "mismatch": script_tokens is present but no matching span was found
    """
    if not beat_tokens or not script_tokens:
        return beat_tokens, "none"
    b_norm = [_norm_script_token(t) for t in beat_tokens]
    s_norm = [_norm_script_token(t) for t in script_tokens]
    m = len(b_norm)
    n = len(s_norm)
    if m == 0 or not all(b_norm):
        return beat_tokens, "none"
    if n < m:
        return beat_tokens, "mismatch"
    for start in range(n - m + 1):
        if s_norm[start:start + m] == b_norm:
            out: List[str] = []
            for j in range(m):
                bt = beat_tokens[j]
                st = script_tokens[start + j]
                out.append(st if _diacritic_count(st) > _diacritic_count(bt) else bt)
            return out, "exact"
    b_fold = [_fold_asr_confusions(t) for t in b_norm]
    s_fold = [_fold_asr_confusions(t) for t in s_norm]
    for start in range(n - m + 1):
        if s_fold[start:start + m] == b_fold:
            return list(script_tokens[start:start + m]), "corrected"
    return beat_tokens, "mismatch"


def _align_word_lit_beats(
    norm: Dict[str, Any],
    asr_words: List[Dict[str, Any]],
    reel_dir: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Align vocalized beat/script text to ASR word timings for caption_mode='word_lit'.

    - ASR supplies timing ONLY, never display text.
    - Each ASR word is assigned to the SINGLE beat containing its midpoint (no bleed across beats).
    - Emits WORD_LIT_NO_ASR when no ASR words fall in the beat.
    - Emits WORD_LIT_COUNT_MISMATCH when script word count != ASR word count in the beat.
    """
    warnings: List[Dict[str, Any]] = []
    beats = norm.get("beats") or []
    if not beats:
        return warnings
    script_tokens = _load_script_tokens(reel_dir)

    # Partition ASR words strictly by midpoint so boundary words never bleed into neighbor beats.
    beat_asr_buckets: List[List[Dict[str, Any]]] = [[] for _ in beats]
    ordered_indices = sorted(range(len(beats)), key=lambda i: (float(beats[i].get("start_sec") or 0.0), float(beats[i].get("end_sec") or 0.0)))
    for w in asr_words or []:
        ws = float(w.get("start", 0.0))
        we = float(w.get("end", ws))
        mid = (ws + we) * 0.5
        for pos, bi in enumerate(ordered_indices):
            b0 = float(beats[bi].get("start_sec") or 0.0)
            b1 = float(beats[bi].get("end_sec") or (b0 + 3.0))
            is_last = pos == len(ordered_indices) - 1
            if (b0 <= mid < b1) or (is_last and b0 <= mid <= b1 + 1e-6):
                beat_asr_buckets[bi].append({"start": ws, "end": max(ws, we)})
                break

    for bi, b in enumerate(beats):
        if b.get("caption_mode") != "word_lit":
            continue
        # Respect explicit pre-timed beat.words if caller provided them.
        explicit = b.get("words")
        if isinstance(explicit, list) and len(explicit) > 0:
            continue

        b_start = float(b.get("start_sec") or 0.0)
        b_end = float(b.get("end_sec") or (b_start + 3.0))
        beat_id = b.get("id") or f"b{bi + 1}"
        raw_tokens = [t for t in str(b.get("text") or "").strip().split() if t]
        display_tokens, script_match = _upgrade_tokens_from_script(raw_tokens, script_tokens)
        if script_match == "corrected":
            warnings.append({
                "code": "WORD_LIT_SCRIPT_CORRECTED",
                "beat_id": beat_id,
                "original_text": " ".join(raw_tokens),
                "corrected_text": " ".join(display_tokens),
                "message": f"Beat '{beat_id}' matched verified script.txt after folding ASR consonant confusion; using verified script text.",
            })
        elif script_match == "mismatch":
            warnings.append({
                "code": "WORD_LIT_SCRIPT_MISMATCH",
                "beat_id": beat_id,
                "beat_text": " ".join(raw_tokens),
                "message": f"Beat '{beat_id}' text did not match any contiguous span in script.txt; verify text before publishing.",
            })
        asr_slice = sorted(beat_asr_buckets[bi], key=lambda x: (x["start"], x["end"]))

        if not display_tokens:
            warnings.append({
                "code": "WORD_LIT_NO_SCRIPT",
                "beat_id": beat_id,
                "message": f"Beat '{beat_id}' uses caption_mode='word_lit' with empty beat.text; ASR display text is never used.",
            })
            b["words"] = []
            continue

        m = len(display_tokens)
        n = len(asr_slice)
        if n == 0:
            span = max(0.2, b_end - b_start)
            b["words"] = [
                {
                    "text": tok,
                    "start": round(b_start + (span * i) / m, 3),
                    "end": round(b_start + (span * (i + 1)) / m, 3),
                }
                for i, tok in enumerate(display_tokens)
            ]
            warnings.append({
                "code": "WORD_LIT_NO_ASR",
                "beat_id": beat_id,
                "script_word_count": m,
                "asr_word_count": 0,
                "message": f"Beat '{beat_id}' uses caption_mode='word_lit' without matching ASR word timings; falling back to even division across beat.",
            })
            continue

        if m == n:
            b["words"] = [
                {
                    "text": display_tokens[i],
                    "start": round(asr_slice[i]["start"], 3),
                    "end": round(asr_slice[i]["end"], 3),
                }
                for i in range(m)
            ]
        else:
            # Sequence-proportional mapping onto the beat's ASR speech span [t0, t1].
            # Never starts ahead of the first ASR onset, strictly monotonic.
            t0 = asr_slice[0]["start"]
            t1 = max(t0 + 0.05, asr_slice[-1]["end"])
            # Interpolate piecewise linearly over ASR word boundaries for tighter rhythm.
            boundaries = [t0] + [w["end"] for w in asr_slice]
            def _interp(frac: float) -> float:
                pos = max(0.0, min(1.0, frac)) * n
                idx = min(n - 1, int(pos))
                rem = pos - idx
                return boundaries[idx] + (boundaries[idx + 1] - boundaries[idx]) * rem
            b["words"] = [
                {
                    "text": display_tokens[i],
                    "start": round(_interp(i / m), 3),
                    "end": round(max(_interp(i / m) + 0.02, _interp((i + 1) / m)), 3),
                }
                for i in range(m)
            ]
            warnings.append({
                "code": "WORD_LIT_COUNT_MISMATCH",
                "beat_id": beat_id,
                "script_word_count": m,
                "asr_word_count": n,
                "message": f"Beat '{beat_id}' script word count ({m}) differs from ASR word count ({n}); aligned by sequence using verified script text and ASR timings.",
            })

    if warnings:
        norm.setdefault("meta", {}).setdefault("caption_warnings", []).extend(warnings)
    return warnings


def load_asr_words(reel_dir: str, viedit_proj_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Load Whisper word-level timestamps from a reel or viedit project directory."""
    candidates = []
    if viedit_proj_dir:
        candidates.append(os.path.join(viedit_proj_dir, "work", "asr.json"))
        candidates.append(os.path.join(viedit_proj_dir, "work", "words.json"))
    candidates.extend([
        os.path.join(reel_dir, "asr.json"),
        os.path.join(reel_dir, "words.json"),
    ])
    raw = None
    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                break
            except Exception:
                continue
    if not raw:
        return []

    words: List[Dict[str, Any]] = []

    def _push(text: str, start: Any, end: Any) -> None:
        t = str(text or "").strip()
        if not t:
            return
        try:
            s = float(start)
            e = float(end) if end is not None else s + 0.25
        except (TypeError, ValueError):
            return
        words.append({"word": t, "norm": _normalize_word(t), "start": s, "end": max(s, e)})

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                _push(item.get("word") or item.get("text") or "", item.get("start"), item.get("end"))
    elif isinstance(raw, dict):
        if isinstance(raw.get("words"), list):
            for item in raw["words"]:
                if isinstance(item, dict):
                    _push(item.get("word") or item.get("text") or "", item.get("start"), item.get("end"))
        elif isinstance(raw.get("segments"), list):
            for seg in raw["segments"]:
                if isinstance(seg, dict) and isinstance(seg.get("words"), list):
                    for item in seg["words"]:
                        if isinstance(item, dict):
                            _push(item.get("word") or item.get("text") or "", item.get("start"), item.get("end"))
                elif isinstance(seg, dict):
                    _push(seg.get("text") or "", seg.get("start"), seg.get("end"))
        elif isinstance(raw.get("transcription"), list):
            for seg in raw["transcription"]:
                if isinstance(seg, dict):
                    offs = seg.get("offsets") or {}
                    s = offs.get("from", 0) / 1000.0 if "from" in offs else seg.get("start", 0)
                    e = offs.get("to", 0) / 1000.0 if "to" in offs else seg.get("end", s)
                    _push(seg.get("text") or "", s, e)
    return words


def validate_and_normalize_plan(
    plan: Dict[str, Any],
    *,
    reel_dir: Optional[str] = None,
    reject_archived: bool = False,
) -> Dict[str, Any]:
    """Validate and normalize a motion_plan.json dictionary."""
    if not isinstance(plan, dict):
        raise ValueError("motion_plan must be a JSON object.")
    style = str(plan.get("style") or "").strip().lower()
    custom_all = _load_custom_motion_templates(include_archived=True)
    inline_custom = plan.get("_custom_templates") if isinstance(plan.get("_custom_templates"), dict) else {}
    merged_custom = {
        **{
            k: {
                "css": v.get("css", ""),
                "render_js": v.get("render_js", ""),
                "assets": v.get("assets") if isinstance(v.get("assets"), dict) else {},
                "image_assets": v.get("image_assets") if isinstance(v.get("image_assets"), dict) else {},
            }
            for k, v in custom_all.items()
        },
        **inline_custom,
    }

    if style == "custom":
        spec = {
            "templates": list(merged_custom.keys()),
            "default_template": next(iter(merged_custom.keys()), ""),
            "lead_sec": 0.08,
            "dither": False,
        }
    elif style in MOTION_STYLES:
        if reject_archived:
            with _STYLE_OVERRIDES_LOCK:
                ov = _load_motion_style_overrides().get(style)
            if _is_archived(ov):
                raise ValueError(
                    f"LIBRARY_ITEM_ARCHIVED: motion_style '{style}' is archived "
                    f"(archived_at={ov.get('archived_at')}, reason={ov.get('archive_reason')!r}). "
                    "Restore it via restore_library_item before creating a new plan with it."
                )
        spec = MOTION_STYLES[style]
    else:
        raise ValueError(f"Unknown motion style {style!r}. Choose one of: {', '.join(list(MOTION_STYLES.keys()) + ['custom'])}")

    lang = str(plan.get("lang") or "ar").strip().lower()
    direction = str(plan.get("dir") or ("rtl" if lang.startswith("ar") else "ltr")).strip().lower()
    if direction not in ("rtl", "ltr"):
        direction = "rtl" if lang.startswith("ar") else "ltr"

    width = int(plan.get("width") or 1080)
    height = int(plan.get("height") or 1920)
    fps = _validate_motion_fps(plan.get("fps"))
    plan_caption_mode = str(plan.get("caption_mode") or "phrase").strip().lower()
    if plan_caption_mode not in VALID_CAPTION_MODES:
        raise ValueError(f"Invalid caption_mode {plan_caption_mode!r}. Allowed: {', '.join(VALID_CAPTION_MODES)}.")
    auto_align_val = AUTO_ALIGN_DEFAULT if plan.get("auto_align") is None else bool(plan.get("auto_align"))
    tail_cfg = _validate_tail_cfg(plan.get("tail"))
    _validate_contract_fields(plan, "motion_plan")

    raw_beats = plan.get("beats")
    if not isinstance(raw_beats, list) or not raw_beats:
        raise ValueError("motion_plan.beats must be a non-empty list of beat objects.")

    wps = 2.3 if lang.startswith("ar") else 2.6
    cursor = 0.0
    norm_beats: List[Dict[str, Any]] = []
    for idx, b in enumerate(raw_beats):
        if not isinstance(b, dict):
            raise ValueError(f"beats[{idx}] must be an object.")
        beat_kind = str(b.get("kind") or "").strip().lower() or None
        text = str(b.get("text") or b.get("headline") or "").strip()
        if not text and beat_kind != "draw":
            raise ValueError(f"beats[{idx}].text is required.")
        if not text and beat_kind == "draw":
            text = str((b.get("props") or {}).get("label") or "draw")
        tpl = str(b.get("template") or spec["default_template"]).strip().lower()
        if style == "custom" and tpl not in spec["templates"]:
            raise ValueError(
                f"MOTION_TEMPLATE_NOT_FOUND: beats[{idx}].template {tpl!r} does not exist "
                f"(it may have been deleted). Available custom templates: {', '.join(spec['templates']) or 'none'}."
            )
        if reject_archived and style == "custom" and tpl not in inline_custom:
            tpl_rec = custom_all.get(tpl)
            if _is_archived(tpl_rec):
                raise ValueError(
                    f"LIBRARY_ITEM_ARCHIVED: custom_motion_template '{tpl}' is archived "
                    f"(archived_at={tpl_rec.get('archived_at')}, reason={tpl_rec.get('archive_reason')!r}). "
                    "Restore it via restore_library_item before creating a new plan with it."
                )
        if beat_kind != "draw" and tpl not in spec["templates"]:
            raise ValueError(
                f"beats[{idx}].template {tpl!r} not valid for style '{style}'. "
                f"Allowed: {', '.join(spec['templates'])}"
            )
        beat_cap_mode = str(b.get("caption_mode") or plan_caption_mode).strip().lower()
        if beat_cap_mode not in VALID_CAPTION_MODES:
            raise ValueError(f"beats[{idx}].caption_mode {beat_cap_mode!r} invalid. Allowed: {', '.join(VALID_CAPTION_MODES)}.")
        has_start = b.get("start_sec") is not None
        has_end = b.get("end_sec") is not None
        if has_start:
            raw_start = float(b["start_sec"])
            if raw_start < 0:
                raise ValueError(f"beats[{idx}].start_sec must be >= 0 (got {raw_start}).")
            start_sec = raw_start
        else:
            start_sec = cursor
        if has_end:
            end_sec = float(b["end_sec"])
            if end_sec <= start_sec:
                raise ValueError(
                    f"beats[{idx}] must satisfy start_sec < end_sec (got {start_sec}..{end_sec})."
                )
        else:
            word_count = max(1, len((b.get("say") or text).split()))
            est = max(1.6, round(word_count / wps + 0.55, 2))
            end_sec = round(start_sec + est, 3)
        cursor = end_sec

        norm_props = dict(b.get("props") or {})
        tpl_meta = merged_custom.get(tpl) if tpl in merged_custom else None
        if isinstance(tpl_meta, dict) and isinstance(tpl_meta.get("image_assets"), dict) and tpl_meta["image_assets"]:
            norm_props = _resolve_template_asset_refs(norm_props, tpl_meta["image_assets"])
        for img_key in ("image", "image_url", "url", "vector_url"):
            if isinstance(norm_props.get(img_key), str) and norm_props[img_key].strip():
                if norm_props[img_key].strip().startswith("/reels/api/motion/templates/"):
                    continue
                resolved_ref = _normalize_broll_asset_ref(norm_props[img_key], reel_dir=reel_dir)
                norm_props[img_key] = resolved_ref
        if norm_props.get("image") and not norm_props.get("image_url"):
            norm_props["image_url"] = norm_props["image"]
        if "layers" in norm_props and norm_props["layers"] is not None:
            raw_layers = norm_props["layers"]
            if not isinstance(raw_layers, dict):
                raise ValueError(
                    f"MOTION_LAYER_ASSET_INVALID: beats[{idx}].props.layers must be an object mapping layer names to asset refs (got {type(raw_layers).__name__})."
                )
            _tpl_allowed_layers = {
                "muse-parallax-gsap-v1": ("far", "mid", "near"),
            }
            allowed_layer_names = _tpl_allowed_layers.get(tpl)
            _layer_ref_keys = ("url", "src", "image", "image_url", "asset", "path", "file")
            norm_layers_dict: Dict[str, Any] = {}
            for lk, lv in raw_layers.items():
                if allowed_layer_names is not None and lk not in allowed_layer_names:
                    raise ValueError(
                        f"MOTION_LAYER_NAME_INVALID: beats[{idx}].props.layers.{lk!r} is not supported by template {tpl!r}. "
                        f"Allowed: {', '.join(allowed_layer_names)}."
                    )
                if isinstance(lv, str):
                    if not lv.strip():
                        raise ValueError(f"MOTION_LAYER_ASSET_INVALID: beats[{idx}].props.layers.{lk} must not be empty.")
                    norm_layers_dict[lk] = _normalize_broll_asset_ref(lv, reel_dir=reel_dir, strict=True)
                elif isinstance(lv, dict):
                    chosen_key = next(
                        (subk for subk in _layer_ref_keys if isinstance(lv.get(subk), str) and lv[subk].strip()),
                        None,
                    )
                    if not chosen_key:
                        bad_keys = ", ".join(sorted(str(k) for k in lv.keys())) or "empty"
                        raise ValueError(
                            f"MOTION_LAYER_ASSET_INVALID: beats[{idx}].props.layers.{lk} object must contain a non-empty string ref under one of {', '.join(_layer_ref_keys)} (got keys: {bad_keys})."
                        )
                    norm_layers_dict[lk] = _normalize_broll_asset_ref(lv[chosen_key], reel_dir=reel_dir, strict=True)
                else:
                    raise ValueError(
                        f"MOTION_LAYER_ASSET_INVALID: beats[{idx}].props.layers.{lk} must be a string or object with a ref key (got {type(lv).__name__})."
                    )
            norm_props["layers"] = norm_layers_dict
        _validate_contract_fields(b, f"beats[{idx}]", max_sec=max(0.0, end_sec - start_sec), reel_dir=reel_dir)
        if beat_kind == "draw":
            norm_props = _validate_draw_props(norm_props, idx, reel_dir=reel_dir)

        parallax_cfg = _validate_parallax_cfg(b.get("parallax"), idx)
        blur_cfg = _validate_blur_cfg(b.get("blur"), idx)

        norm_beat: Dict[str, Any] = {
            "id": str(b.get("id") or f"b{idx + 1}"),
            "start_sec": round(start_sec, 3),
            "end_sec": round(end_sec, 3),
            "anchor": str(b.get("anchor") or "").strip() or None,
            "say": str(b.get("say") or "").strip() or None,
            "template": tpl,
            "text": text,
            "accent_word": str(b.get("accent_word") or "").strip() or None,
            "subtitle": str(b.get("subtitle") or "").strip() or None,
            "tone": str(b.get("tone") or "").strip().lower() or None,
            "caption_mode": beat_cap_mode,
            "props": norm_props,
        }
        if b.get("translation") is not None:
            norm_beat["translation"] = str(b.get("translation") or "").strip() or None
        if b.get("caption_bottom") is not None:
            norm_beat["caption_bottom"] = b.get("caption_bottom")
        if isinstance(b.get("words"), list):
            norm_beat["words"] = list(b["words"])
        if beat_kind:
            norm_beat["kind"] = beat_kind
        if parallax_cfg is not None:
            norm_beat["parallax"] = parallax_cfg
        if blur_cfg is not None:
            norm_beat["blur"] = blur_cfg
        for contract_key in ("cues", "seed", "fallbackStill", "budget"):
            if contract_key in b and b[contract_key] is not None:
                norm_beat[contract_key] = b[contract_key]
        norm_beats.append(norm_beat)

    # Reject overlapping beats (F-03)
    ordered_beats = sorted(norm_beats, key=lambda x: (x["start_sec"], x["end_sec"]))
    for i in range(1, len(ordered_beats)):
        prev_b = ordered_beats[i - 1]
        cur_b = ordered_beats[i]
        if prev_b["end_sec"] > cur_b["start_sec"] + 1e-6:
            raise ValueError(
                f"Overlapping motion beats: '{prev_b['id']}' ({prev_b['start_sec']}..{prev_b['end_sec']}s) "
                f"overlaps '{cur_b['id']}' ({cur_b['start_sec']}..{cur_b['end_sec']}s)."
            )

    duration_sec = max(
        float(plan.get("duration_sec") or 0.0),
        max(b["end_sec"] for b in norm_beats),
    )
    if duration_sec > 182.0:
        raise ValueError(f"motion_plan duration {duration_sec:.1f}s exceeds 180s reel limit.")
    # Re-validate plan-level contract fields against resolved reel duration
    _validate_contract_fields(plan, "motion_plan", max_sec=max(0.0, duration_sec), reel_dir=reel_dir)

    scene_overlay_meta: Dict[str, tuple[str, str]] = {}
    if reel_dir:
        meta_path = os.path.join(reel_dir, "metadata.json")
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, encoding="utf-8") as _mf:
                    _rmeta = json.load(_mf)
                for _sc in (_rmeta.get("scenes") or []):
                    if not isinstance(_sc, dict):
                        continue
                    _ovm = _sc.get("overlay")
                    if not isinstance(_ovm, dict):
                        continue
                    _ot = str(_ovm.get("template") or "").strip().lower()
                    _or = str(_ovm.get("renderer") or "").strip().lower()
                    _oa = str(_ovm.get("asset") or "").strip().lower().lstrip("./")
                    if _oa:
                        scene_overlay_meta[_oa] = (_ot, _or)
                        scene_overlay_meta[os.path.basename(_oa)] = (_ot, _or)
            except Exception:
                pass

    raw_overlays = plan.get("overlays") or []
    if not isinstance(raw_overlays, list):
        raise ValueError("motion_plan.overlays must be a list of overlay objects.")
    norm_overlays: List[Dict[str, Any]] = []
    for oidx, ov in enumerate(raw_overlays):
        if not isinstance(ov, dict):
            raise ValueError(f"overlays[{oidx}] must be an object.")
        asset = str(ov.get("asset") or "").strip()
        if not asset:
            raise ValueError(f"OVERLAY_ASSET_MISSING: overlays[{oidx}].asset is required.")
        raw_start = ov.get("start_sec") if ov.get("start_sec") is not None else ov.get("startSec")
        start_sec = float(raw_start) if raw_start is not None else 0.0
        raw_end = ov.get("end_sec") if ov.get("end_sec") is not None else ov.get("endSec")
        raw_dur = ov.get("duration_sec") if ov.get("duration_sec") is not None else ov.get("durationSec")
        if raw_end is not None:
            end_sec = float(raw_end)
        elif raw_dur is not None:
            end_sec = start_sec + float(raw_dur)
        else:
            raise ValueError(f"OVERLAY_WINDOW_OUT_OF_RANGE: overlays[{oidx}] ({asset}) requires end_sec or duration_sec.")
        if start_sec < 0 or end_sec <= start_sec or end_sec > duration_sec + 0.5:
            raise ValueError(
                f"OVERLAY_WINDOW_OUT_OF_RANGE: overlays[{oidx}] ({asset}) window {start_sec:.2f}..{end_sec:.2f}s "
                f"is outside reel duration 0..{duration_sec:.2f}s."
            )
        blend = str(ov.get("blend") or ov.get("blend_mode") or "normal").strip().lower()
        if blend not in VALID_OVERLAY_BLENDS:
            raise ValueError(
                f"UNKNOWN_OVERLAY_BLEND: overlays[{oidx}] ({asset}) blend {blend!r} is not supported. "
                f"Allowed: {', '.join(VALID_OVERLAY_BLENDS)}."
            )
        ov_tr = ov.get("transform") if isinstance(ov.get("transform"), dict) else {}
        opacity = float(
            ov_tr.get("opacity") if ov_tr.get("opacity") is not None
            else (ov.get("opacity") if ov.get("opacity") is not None else 1.0)
        )
        if opacity <= 0.0 or opacity > 1.0:
            raise ValueError(f"INVALID_OVERLAY_OPACITY: overlays[{oidx}] ({asset}) opacity must be in (0, 1] (got {opacity}).")
        fade_in_sec = max(
            0.0,
            float(
                ov_tr.get("fade_in") if ov_tr.get("fade_in") is not None
                else (ov.get("fade_in_sec") if ov.get("fade_in_sec") is not None else (ov.get("fadeInSec") or 0.0))
            ),
        )
        fade_out_sec = max(
            0.0,
            float(
                ov_tr.get("fade_out") if ov_tr.get("fade_out") is not None
                else (ov.get("fade_out_sec") if ov.get("fade_out_sec") is not None else (ov.get("fadeOutSec") or 0.0))
            ),
        )
        win_dur = end_sec - start_sec
        if fade_in_sec + fade_out_sec > win_dur + 1e-6:
            raise ValueError(
                f"OVERLAY_FADE_EXCEEDS_DURATION: overlays[{oidx}] ({asset}) fade_in ({fade_in_sec:.2f}s) + "
                f"fade_out ({fade_out_sec:.2f}s) exceeds window duration ({win_dur:.2f}s)."
            )
        ov_scale = float(
            ov_tr.get("scale") if ov_tr.get("scale") is not None
            else (ov.get("scale") if ov.get("scale") is not None else 1.0)
        )
        if ov_scale <= 0.0 or ov_scale > 4.0:
            raise ValueError(f"INVALID_OVERLAY_SCALE: overlays[{oidx}] ({asset}) scale must be in (0, 4] (got {ov_scale}).")

        anchor_raw = ov_tr.get("anchor") if ov_tr.get("anchor") is not None else ov.get("anchor")
        anchor: Optional[List[float]] = None
        if isinstance(anchor_raw, (list, tuple)) and len(anchor_raw) == 2:
            ax = max(0.0, min(1.0, float(anchor_raw[0])))
            ay = max(0.0, min(1.0, float(anchor_raw[1])))
            anchor = [round(ax, 4), round(ay, 4)]
        has_explicit_xy = (ov.get("offset_x") is not None or ov.get("x") is not None or ov.get("offset_y") is not None or ov.get("y") is not None)
        if anchor is not None and not has_explicit_xy:
            tw_est = int(round(width * ov_scale))
            th_est = int(round(height * ov_scale))
            offset_x = int(round((width - tw_est) * anchor[0]))
            offset_y = int(round((height - th_est) * anchor[1]))
        else:
            offset_x = int(ov.get("offset_x") if ov.get("offset_x") is not None else (ov.get("x") or 0))
            offset_y = int(ov.get("offset_y") if ov.get("offset_y") is not None else (ov.get("y") or 0))
        crop = ov.get("crop") if isinstance(ov.get("crop"), dict) else None

        # P1.8: enforce proven overlay budget envelope on heavy templates (e.g. gold-seal)
        _asset_key = asset.strip().lower().lstrip("./")
        _mapped_tpl, _mapped_ren = (
            scene_overlay_meta.get(_asset_key)
            or scene_overlay_meta.get(os.path.basename(_asset_key))
            or ("", "")
        )
        ov_template = str(ov.get("template") or _mapped_tpl or "").strip().lower()
        ov_renderer = str(ov.get("renderer") or _mapped_ren or "").strip().lower()
        if not ov_template and "gold-seal" in asset.lower():
            ov_template = "gold-seal"
        if ov_template:
            import overlay_renderer as _ov_ren
            ov_vals = dict(ov.get("values") or {})
            ov_vals.setdefault("size", ov_scale)
            try:
                _ov_ren.check_render_budget_envelope(ov_template, ov_vals, win_dur, fps=fps)
            except _ov_ren.OverlayRenderBudgetError as budget_exc:
                raise ValueError(str(budget_exc)) from budget_exc

        if reel_dir:
            resolved = _resolve_motion_overlay_asset(asset, reel_dir)
            if not resolved:
                raise ValueError(f"OVERLAY_ASSET_MISSING: overlays[{oidx}] asset '{asset}' not found under reel overlays/.")
            asset_dur = _probe_media_duration(resolved)
            if asset_dur > 0.0 and win_dur > asset_dur + 0.35:
                raise ValueError(
                    f"OVERLAY_DURATION_MISMATCH: overlays[{oidx}] ({asset}) window is {win_dur:.2f}s "
                    f"but rendered overlay is {asset_dur:.2f}s."
                )

        norm_ov: Dict[str, Any] = {
            "asset": asset,
            "start_sec": round(start_sec, 3),
            "end_sec": round(end_sec, 3),
            "blend": blend,
            "opacity": round(opacity, 4),
            "fade_in_sec": round(fade_in_sec, 3),
            "fade_out_sec": round(fade_out_sec, 3),
            "scale": round(ov_scale, 4),
            "offset_x": offset_x,
            "offset_y": offset_y,
            "transform": {
                "scale": round(ov_scale, 4),
                "anchor": anchor if anchor is not None else [0.0, 0.0],
                "opacity": round(opacity, 4),
                "fade_in": round(fade_in_sec, 3),
                "fade_out": round(fade_out_sec, 3),
            },
        }
        if anchor is not None:
            norm_ov["anchor"] = anchor
        if ov_template:
            norm_ov["template"] = ov_template
        if ov_renderer:
            norm_ov["renderer"] = ov_renderer
        if crop:
            norm_ov["crop"] = crop
        norm_overlays.append(norm_ov)

    out_plan = {
        "version": 1,
        "style": style,
        "lang": lang,
        "dir": direction,
        "width": width,
        "height": height,
        "fps": fps,
        "caption_mode": plan_caption_mode,
        "auto_align": auto_align_val,
        "duration_sec": round(duration_sec, 3),
        "title": str(plan.get("title") or "").strip() or None,
        "auto_sfx": bool(plan.get("auto_sfx", AUTO_SFX_DEFAULT)),
        "sfx": list(plan.get("sfx") or []),
        "overlays": norm_overlays,
        "meta": dict(plan.get("meta") or {}),
        "beats": norm_beats,
    }
    if tail_cfg is not None:
        out_plan["tail"] = tail_cfg
    if plan.get("captions"):
        out_plan["captions"] = str(plan.get("captions")).strip().lower()
    for contract_key in ("cues", "seed", "fallbackStill", "budget"):
        if contract_key in plan and plan[contract_key] is not None:
            out_plan[contract_key] = plan[contract_key]
    if style == "custom":
        used_ids = {b["template"] for b in norm_beats}
        out_plan["_custom_templates"] = {k: merged_custom[k] for k in used_ids if k in merged_custom}
    return out_plan


def align_plan_to_asr(plan: Dict[str, Any], asr_words: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Align beat start_sec to Whisper ASR words with visual-leads-voice anticipation.

    When alignment moves any beat by more than 0.5s, appends a structured warning
    (code='MOTION_ALIGN_BEAT_MOVED') to norm['meta']['align_warnings'] instead of moving silently.
    """
    norm = validate_and_normalize_plan(plan)
    if not asr_words:
        return norm
    lead = float((MOTION_STYLES.get(norm["style"]) or {}).get("lead_sec", 0.08))
    beats = [dict(b) for b in norm["beats"]]
    orig_starts = [float(b["start_sec"]) for b in beats]
    orig_ends = [float(b["end_sec"]) for b in beats]

    search_idx = 0
    matched_starts: List[Optional[float]] = []
    for b in beats:
        anchor_raw = b.get("anchor") or b.get("accent_word") or b.get("say") or b.get("text") or ""
        tokens = [_normalize_word(tok) for tok in str(anchor_raw).split() if _normalize_word(tok)]
        found_t: Optional[float] = None
        if tokens:
            target = tokens[0]
            for i in range(search_idx, len(asr_words)):
                w_norm = asr_words[i].get("norm") or _normalize_word(asr_words[i].get("word", ""))
                if w_norm and (w_norm == target or target in w_norm or w_norm in target):
                    found_t = max(0.0, float(asr_words[i]["start"]) - lead)
                    search_idx = i + 1
                    break
        matched_starts.append(found_t)

    # Apply matched starts monotonically
    if matched_starts and matched_starts[0] is not None:
        beats[0]["start_sec"] = round(min(beats[0]["start_sec"], matched_starts[0]), 3)
    for i in range(1, len(beats)):
        if matched_starts[i] is not None and matched_starts[i] > beats[i - 1]["start_sec"] + 0.5:
            beats[i]["start_sec"] = round(matched_starts[i], 3)
            beats[i - 1]["end_sec"] = beats[i]["start_sec"]

    vo_end = max(float(w.get("end") or 0.0) for w in asr_words)
    tail_cfg = norm.get("tail")
    tail_sec = float(tail_cfg["seconds"]) if isinstance(tail_cfg, dict) and tail_cfg.get("seconds") is not None else 0.65
    if beats and vo_end > 0:
        beats[-1]["end_sec"] = round(max(beats[-1]["end_sec"], vo_end + tail_sec), 3)

    align_warnings: List[Dict[str, Any]] = []
    for i, b in enumerate(beats):
        delta_s = float(b["start_sec"]) - orig_starts[i]
        delta_e = float(b["end_sec"]) - orig_ends[i]
        if abs(delta_s) > 0.5:
            align_warnings.append({
                "code": "MOTION_ALIGN_BEAT_MOVED",
                "beat_index": i,
                "beat_id": b["id"],
                "field": "start_sec",
                "old_time": round(orig_starts[i], 3),
                "new_time": round(float(b["start_sec"]), 3),
                "delta_sec": round(delta_s, 3),
            })
        elif abs(delta_e) > 0.5 and i == len(beats) - 1:
            align_warnings.append({
                "code": "MOTION_ALIGN_BEAT_MOVED",
                "beat_index": i,
                "beat_id": b["id"],
                "field": "end_sec",
                "old_time": round(orig_ends[i], 3),
                "new_time": round(float(b["end_sec"]), 3),
                "delta_sec": round(delta_e, 3),
            })

    norm["beats"] = beats
    norm["duration_sec"] = round(max(b["end_sec"] for b in beats), 3)
    norm["meta"] = {
        **norm.get("meta", {}),
        "asr_aligned": True,
        "lead_sec": lead,
        "align_warnings": align_warnings,
    }
    return norm


def build_motion_sfx_events(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build timed bundled SFX events aligned via each SFX's measured t_hit."""
    norm = validate_and_normalize_plan(plan)
    sfx_cat = bgm_catalog.sfx_catalog()
    by_id = {x["id"]: x for x in (sfx_cat.get("sfx") or [])}

    events: List[Dict[str, Any]] = []
    # Explicit user-provided SFX events
    for ev in norm.get("sfx") or []:
        if not isinstance(ev, dict):
            continue
        asset = str(ev.get("asset") or ev.get("id") or "").strip()
        if not asset:
            continue
        path = bgm_catalog.get_sfx_file_path(asset)
        if not path:
            continue
        stem = os.path.splitext(os.path.basename(path))[0]
        t_hit = float((by_id.get(stem) or {}).get("t_hit") or 0.0)
        raw_t = float(ev.get("at_sec") if ev.get("at_sec") is not None else ev.get("atSec", 0.0))
        events.append({
            "asset": stem,
            "path": path,
            "at_sec": round(max(0.0, raw_t - t_hit), 3),
            "volume": float(ev.get("volume", 0.35)),
        })

    if not norm.get("auto_sfx", AUTO_SFX_DEFAULT):
        return events

    style = norm["style"]
    prev_tone = None
    for idx, b in enumerate(norm["beats"]):
        t0 = float(b["start_sec"])
        tpl = b["template"]
        tone = b.get("tone")

        chosen = None
        vol = 0.28
        if style == "evidence-board":
            chosen = "paper-rustle" if tpl in ("report", "wide", "lineup") else "paper-turn"
            vol = 0.26
        elif style == "glass-ui":
            chosen = "tick" if tpl == "step-card" else "swoosh-soft"
            vol = 0.24
            if tpl == "app-card":
                click_t = t0 + min((b["end_sec"] - t0) * 0.45, 1.0)
                pop_path = bgm_catalog.get_sfx_file_path("pop")
                if pop_path:
                    pop_hit = float((by_id.get("pop") or {}).get("t_hit") or 0.0)
                    events.append({
                        "asset": "pop",
                        "path": pop_path,
                        "at_sec": round(max(0.0, click_t - pop_hit), 3),
                        "volume": 0.30,
                    })
        elif style == "neon-glow":
            is_impact = tpl == "break-card" or (prev_tone and tone and tone != prev_tone)
            chosen = "thump" if is_impact else "whoosh-in"
            vol = 0.32 if is_impact else 0.24
        elif style == "editorial-cutout":
            is_flip = bool(prev_tone and tone and tone != prev_tone)
            if is_flip:
                chosen, vol = "thump", 0.30
            elif tpl in ("diagonal-frame", "curve-band"):
                chosen, vol = "whoosh-in", 0.24
            else:
                chosen, vol = "paper-turn", 0.24

        prev_tone = tone or prev_tone
        if idx == 0 and t0 <= 0.05 and chosen == "whoosh-in":
            continue
        if chosen:
            path = bgm_catalog.get_sfx_file_path(chosen)
            if path:
                t_hit = float((by_id.get(chosen) or {}).get("t_hit") or 0.0)
                events.append({
                    "asset": chosen,
                    "path": path,
                    "at_sec": round(max(0.0, t0 - t_hit), 3),
                    "volume": vol,
                })
    return events


def _apply_tail_extension(norm: Dict[str, Any], reel_dir: Optional[str]) -> Dict[str, Any]:
    """Extend the final beat/duration when opt-in tail {seconds, fade} exceeds current plan end."""
    if not (isinstance(norm.get("tail"), dict) and norm["tail"].get("seconds") is not None and reel_dir):
        return norm
    rdir_abs = os.path.abspath(reel_dir)
    slug = os.path.basename(rdir_abs)
    proj_dir = os.path.join(BASE_DIR, "data", "viedit_projects", slug)
    raw_words = norm.get("_asr_words") or load_asr_words(rdir_abs, proj_dir)
    if raw_words:
        last_end = max(float(w.get("end") or 0.0) for w in raw_words)
        target_end = round(last_end + float(norm["tail"]["seconds"]), 3)
        if target_end > float(norm["duration_sec"]):
            norm["beats"][-1]["end_sec"] = target_end
            norm["duration_sec"] = target_end
    return norm


def mix_motion_audio(
    reel_dir: str,
    plan: Dict[str, Any],
    meta: Optional[Dict[str, Any]],
    out_wav: str,
) -> Optional[str]:
    """Mix VO + BGM (bgm_segments or bgm_track) + auto/explicit SFX into a 48kHz stereo WAV."""
    norm = validate_and_normalize_plan(plan)
    norm = _apply_tail_extension(norm, reel_dir)
    dur = float(norm["duration_sec"])
    meta = meta or {}
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    vo_path = None
    for ext in (".wav", ".mp3", ".m4a", ".ogg"):
        cand = os.path.join(reel_dir, f"vo{ext}")
        if os.path.isfile(cand):
            vo_path = cand
            break

    bgm_segs = meta.get("bgm_segments") or []
    bgm_track = str(meta.get("bgm_track") or "").strip()
    sfx_events = build_motion_sfx_events(norm)

    if not vo_path and not bgm_segs and not bgm_track and not sfx_events:
        return None

    inputs: List[str] = [
        "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
    ]
    filter_parts: List[str] = ["[0:a]volume=0.0[base]"]
    mix_labels: List[str] = ["[base]"]
    in_idx = 1

    if vo_path:
        inputs.extend(["-i", vo_path])
        filter_parts.append(f"[{in_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f}[vo]")
        mix_labels.append("[vo]")
        in_idx += 1

    if bgm_segs:
        for s_i, seg in enumerate(bgm_segs):
            tname = os.path.basename(str(seg.get("track") or ""))
            tpath = os.path.join(bgm_catalog.BGM_DIR, tname)
            if not os.path.isfile(tpath):
                continue
            s0 = max(0.0, float(seg.get("start_sec", 0.0)))
            s1 = min(dur, float(seg.get("end_sec", dur)))
            if s1 <= s0:
                continue
            off = max(0.0, float(seg.get("offset_sec", 0.0)))
            vol = float(seg.get("volume", 0.18 if vo_path else 0.30))
            fi = max(0.0, float(seg.get("fade_in_sec", 0.25)))
            fo = max(0.0, float(seg.get("fade_out_sec", 0.4)))
            seg_dur = s1 - s0
            delay_ms = int(round(s0 * 1000))
            inputs.extend(["-ss", f"{off:.3f}", "-t", f"{seg_dur:.3f}", "-i", tpath])
            lbl = f"bgm{s_i}"
            f_chain = [
                "aformat=sample_rates=48000:channel_layouts=stereo",
                f"volume={vol:.4f}",
            ]
            if fi > 0.02:
                f_chain.append(f"afade=t=in:st=0:d={min(fi, seg_dur / 2):.3f}")
            if fo > 0.02:
                f_chain.append(f"afade=t=out:st={max(0.0, seg_dur - fo):.3f}:d={min(fo, seg_dur / 2):.3f}")
            if delay_ms > 0:
                f_chain.append(f"adelay={delay_ms}|{delay_ms}")
            filter_parts.append(f"[{in_idx}:a]{','.join(f_chain)}[{lbl}]")
            mix_labels.append(f"[{lbl}]")
            in_idx += 1
    elif bgm_track:
        tpath = os.path.join(bgm_catalog.BGM_DIR, os.path.basename(bgm_track))
        if os.path.isfile(tpath):
            vol = float(meta.get("bgm_volume") or (0.14 if vo_path else 0.28))
            inputs.extend(["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", tpath])
            tail_cfg = norm.get("tail")
            req_fade = float(tail_cfg["fade"]) if isinstance(tail_cfg, dict) and tail_cfg.get("fade") is not None else min(1.0, dur * 0.2)
            fo = min(max(0.0, req_fade), dur * 0.9)
            filter_parts.append(
                f"[{in_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={vol:.4f},"
                f"afade=t=out:st={max(0.0, dur - fo):.3f}:d={fo:.3f}[bgm0]"
            )
            mix_labels.append("[bgm0]")
            in_idx += 1

    for e_i, ev in enumerate(sfx_events):
        if ev["at_sec"] >= dur:
            continue
        delay_ms = int(round(ev["at_sec"] * 1000))
        inputs.extend(["-i", ev["path"]])
        lbl = f"sfx{e_i}"
        chain = f"aformat=sample_rates=48000:channel_layouts=stereo,volume={ev['volume']:.3f}"
        if delay_ms > 0:
            chain += f",adelay={delay_ms}|{delay_ms}"
        filter_parts.append(f"[{in_idx}:a]{chain}[{lbl}]")
        mix_labels.append(f"[{lbl}]")
        in_idx += 1

    n_mix = len(mix_labels)
    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={n_mix}:duration=first:dropout_transition=0:normalize=0,"
        f"loudnorm=I=-14:TP=-1.5:LRA=11[outa]"
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[outa]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        out_wav,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not os.path.isfile(out_wav):
        raise MotionLaneError(f"Motion audio mix failed: {(proc.stderr or '')[-400:]}")
    return out_wav


def _start_motion_server(reel_dir: Optional[str] = None) -> Tuple[http.server.ThreadingHTTPServer, int]:
    mounts: List[Tuple[str, str]] = [
        ("/viedit-fonts/", VIEDIT_FONTS_DIR),
        ("/vectors/", VECTORS_DIR),
    ]
    if reel_dir and os.path.isdir(reel_dir):
        rdir_abs = os.path.abspath(reel_dir)
        slug = os.path.basename(rdir_abs)
        viedit_work = os.path.join(BASE_DIR, "data", "viedit_projects", slug, "work")
        if os.path.isdir(viedit_work):
            mounts.append(("/reel-assets/work/", viedit_work))
        mounts.append(("/reel-assets/", rdir_abs))

    _TPL_ASSETS_PREFIX = "/reels/api/motion/templates/"
    _TPL_ASSETS_ROOT = os.path.realpath(CUSTOM_TEMPLATE_IMAGE_ASSETS_DIR)

    class _MountedHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def translate_path(self, path: str) -> str:
            from urllib.parse import unquote
            clean = path.split("?", 1)[0].split("#", 1)[0]
            decoded = unquote(clean)
            if decoded.startswith(_TPL_ASSETS_PREFIX):
                rest = decoded[len(_TPL_ASSETS_PREFIX):]
                parts = rest.split("/")
                if len(parts) != 3 or parts[1] != "assets":
                    return os.path.join(_TPL_ASSETS_ROOT, "__forbidden__")
                raw_tid, _, raw_fname = parts
                if not raw_tid or not raw_fname or ".." in raw_tid or ".." in raw_fname or "\\" in raw_tid or "\\" in raw_fname:
                    return os.path.join(_TPL_ASSETS_ROOT, "__forbidden__")
                safe_tid = re.sub(r"[^a-z0-9_-]+", "_", raw_tid.strip().lower()).strip("_")
                safe_file = os.path.basename(raw_fname.strip())
                if not safe_tid or not safe_file or safe_file != raw_fname.strip():
                    return os.path.join(_TPL_ASSETS_ROOT, "__forbidden__")
                cand = os.path.realpath(os.path.join(_TPL_ASSETS_ROOT, safe_tid, safe_file))
                if not cand.startswith(_TPL_ASSETS_ROOT + os.sep):
                    return os.path.join(_TPL_ASSETS_ROOT, "__forbidden__")
                return cand
            for prefix, root in mounts:
                if clean.startswith(prefix):
                    rel = os.path.normpath(clean[len(prefix):]).lstrip(os.sep)
                    if rel.startswith(".."):
                        return os.path.join(root, "__forbidden__")
                    return os.path.join(root, rel)
            return super().translate_path(path)

    handler = functools.partial(_MountedHandler, directory=MOTION_LANE_DIR)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port


def _playwright_launch_kwargs() -> Dict[str, Any]:
    chrome_bin = chrome_overlay_renderer._resolve_chrome_executable()
    args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--ignore-gpu-blocklist",
    ]
    if os.environ.get("REELS_MOTION_GPU", "1").strip().lower() not in ("0", "false", "no", "off"):
        args.extend([
            "--use-gl=angle",
            "--use-angle=gl-egl",
            "--enable-gpu-rasterization",
        ])
    kwargs: Dict[str, Any] = {
        "headless": True,
        "args": args,
    }
    if chrome_bin:
        kwargs["executable_path"] = chrome_bin
    return kwargs


@functools.lru_cache(maxsize=4)
def _has_h264_nvenc(ffmpeg_bin: str) -> bool:
    """Return True if the given ffmpeg binary advertises the h264_nvenc encoder."""
    try:
        out = subprocess.check_output(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return bool(re.search(r"\bh264_nvenc\b", out))
    except Exception:
        return False


def _composite_overlays_on_still(
    still_path: str,
    overlays: List[Dict[str, Any]],
    t_sec: float,
    vw: int,
    vh: int,
    scale: float,
    reel_dir: Optional[str],
) -> None:
    """Composite any active alpha overlays onto a single preview still PNG at time t_sec."""
    active = [ov for ov in overlays if float(ov["start_sec"]) <= t_sec <= float(ov["end_sec"])]
    if not active:
        return
    from PIL import Image, ImageChops
    import io

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    base = Image.open(still_path).convert("RGBA")
    for ov in active:
        asset_path = _resolve_motion_overlay_asset(ov["asset"], reel_dir)
        if not asset_path:
            continue
        start_s = float(ov["start_sec"])
        end_s = float(ov["end_sec"])
        rel_t = max(0.0, t_sec - start_s)
        win_dur = max(0.001, end_s - start_s)
        fi = float(ov.get("fade_in_sec") or 0.0)
        fo = float(ov.get("fade_out_sec") or 0.0)
        eff_alpha = float(ov.get("opacity", 1.0))
        if fi > 0.0 and rel_t < fi:
            eff_alpha *= max(0.0, min(1.0, rel_t / fi))
        if fo > 0.0 and (end_s - t_sec) < fo:
            eff_alpha *= max(0.0, min(1.0, (end_s - t_sec) / fo))
        if eff_alpha <= 0.001:
            continue

        cmd: List[str] = [ffmpeg, "-y", "-v", "error"]
        if asset_path.lower().endswith(".webm"):
            cmd.extend(["-c:v", "libvpx-vp9"])
        cmd.extend(["-ss", f"{rel_t:.4f}", "-i", asset_path, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"])
        proc = subprocess.run(cmd, capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
        if proc.returncode != 0 or not proc.stdout:
            continue
        ov_img = Image.open(io.BytesIO(proc.stdout)).convert("RGBA")

        crop = ov.get("crop")
        if isinstance(crop, dict) and all(k in crop for k in ("w", "h")):
            cx = int(crop.get("x") or 0)
            cy = int(crop.get("y") or 0)
            cw = int(crop["w"])
            ch = int(crop["h"])
            ov_img = ov_img.crop((cx, cy, cx + cw, cy + ch))

        ov_scale = float(ov.get("scale", 1.0))
        tw = max(2, int(round(vw * ov_scale)))
        th = max(2, int(round(vh * ov_scale)))
        if ov_img.size != (tw, th):
            ov_img = ov_img.resize((tw, th), Image.Resampling.LANCZOS)

        if eff_alpha < 0.999:
            r, g, b, a = ov_img.split()
            a = a.point(lambda p: int(round(p * eff_alpha)))
            ov_img = Image.merge("RGBA", (r, g, b, a))

        ox = int(round(float(ov.get("offset_x") or 0) * scale))
        oy = int(round(float(ov.get("offset_y") or 0) * scale))
        layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
        layer.paste(ov_img, (ox, oy))

        if ov.get("blend") == "screen":
            screened_rgb = ImageChops.screen(base.convert("RGB"), layer.convert("RGB"))
            screened = screened_rgb.convert("RGBA")
            screened.putalpha(layer.getchannel("A"))
            base = Image.alpha_composite(base, screened)
        else:
            base = Image.alpha_composite(base, layer)

    base.convert("RGB").save(still_path, format="PNG")


def composite_motion_overlays(
    base_mp4: str,
    overlays: List[Dict[str, Any]],
    out_mp4: str,
    *,
    audio_path: Optional[str],
    vw: int,
    vh: int,
    fps: int,
    reel_dir: Optional[str],
    use_nvenc: bool,
) -> None:
    """Composite alpha overlays onto a rendered motion_lane video and mux optional audio."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    cmd: List[str] = [ffmpeg, "-y", "-i", base_mp4]
    resolved_overlays: List[Tuple[Dict[str, Any], str]] = []
    for ov in overlays:
        path = _resolve_motion_overlay_asset(ov["asset"], reel_dir)
        if not path:
            raise MotionLaneError(f"OVERLAY_ASSET_MISSING: Overlay asset '{ov['asset']}' not found.")
        if path.lower().endswith(".webm"):
            cmd.extend(["-c:v", "libvpx-vp9"])
        cmd.extend(["-i", path])
        resolved_overlays.append((ov, path))

    has_audio = bool(audio_path and os.path.isfile(audio_path))
    audio_idx = 1 + len(resolved_overlays)
    if has_audio and audio_path:
        cmd.extend(["-i", audio_path])

    fg: List[str] = ["[0:v]format=rgba[b0]"]
    for idx, (ov, _) in enumerate(resolved_overlays):
        in_idx = idx + 1
        start_s = float(ov["start_sec"])
        end_s = float(ov["end_sec"])
        win_dur = max(0.001, end_s - start_s)
        ov_scale = float(ov.get("scale", 1.0))
        tw = max(2, int(round(vw * ov_scale)))
        th = max(2, int(round(vh * ov_scale)))
        tw -= tw % 2
        th -= th % 2
        ox = int(ov.get("offset_x") or 0)
        oy = int(ov.get("offset_y") or 0)

        chain = [f"[{in_idx}:v]format=rgba"]
        crop = ov.get("crop")
        if isinstance(crop, dict) and all(k in crop for k in ("w", "h")):
            chain.append(f"crop={int(crop['w'])}:{int(crop['h'])}:{int(crop.get('x') or 0)}:{int(crop.get('y') or 0)}")
        chain.append(f"scale={tw}:{th}")
        fi = float(ov.get("fade_in_sec") or 0.0)
        fo = float(ov.get("fade_out_sec") or 0.0)
        if fi > 0.0:
            chain.append(f"fade=t=in:st=0:d={fi:.4f}:alpha=1")
        if fo > 0.0:
            fo_st = max(0.0, win_dur - fo)
            chain.append(f"fade=t=out:st={fo_st:.4f}:d={fo:.4f}:alpha=1")
        opacity = float(ov.get("opacity", 1.0))
        if opacity < 0.999:
            chain.append(f"colorchannelmixer=aa={opacity:.4f}")
        chain.append(f"setpts=PTS-STARTPTS+{start_s:.4f}/TB")

        if ov.get("blend") == "screen":
            # Pad/place overlay onto full-frame transparent canvas, screen-blend RGB, then mask by overlay alpha.
            fg.append(",".join(chain) + f"[ovraw{idx}]")
            fg.append(f"color=c=black@0.0:s={vw}x{vh}:r={fps},format=rgba[canv{idx}]")
            fg.append(f"[canv{idx}][ovraw{idx}]overlay=x={ox}:y={oy}:shortest=0:eof_action=pass[ovp{idx}]")
            fg.append(f"[ovp{idx}]split=2[ovr{idx}][ova{idx}]")
            fg.append(f"[b{idx}]split=2[bo{idx}][bs{idx}]")
            fg.append(f"[bs{idx}][ovr{idx}]blend=all_mode=screen:shortest=0:eof_action=pass[bl{idx}]")
            fg.append(f"[ova{idx}]alphaextract[am{idx}]")
            fg.append(f"[bl{idx}][am{idx}]alphamerge[ovm{idx}]")
            fg.append(
                f"[bo{idx}][ovm{idx}]overlay=0:0:shortest=0:eof_action=pass:enable='between(t,{start_s:.4f},{end_s:.4f})'[b{idx + 1}]"
            )
        else:
            fg.append(",".join(chain) + f"[ov{idx}]")
            fg.append(
                f"[b{idx}][ov{idx}]overlay=x={ox}:y={oy}:shortest=0:eof_action=pass:enable='between(t,{start_s:.4f},{end_s:.4f})'[b{idx + 1}]"
            )

    fg.append(f"[b{len(resolved_overlays)}]format=yuv420p[vout]")
    vcodec_args = (
        ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "16", "-b:v", "0"]
        if use_nvenc
        else ["-c:v", "libx264", "-profile:v", "high", "-crf", "16", "-preset", "veryfast"]
    )
    cmd.extend([
        "-filter_complex", ";".join(fg),
        "-map", "[vout]",
        *vcodec_args,
        "-r", str(fps),
        "-movflags", "+faststart",
    ])
    if has_audio:
        cmd.extend(["-map", f"{audio_idx}:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(out_mp4)

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not os.path.isfile(out_mp4):
        raise MotionLaneError(f"Overlay composite FFmpeg failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[-500:]}")


def render_motion_stills(
    plan: Dict[str, Any],
    out_dir: str,
    *,
    times: Optional[List[float]] = None,
    contact_sheet: bool = True,
    reel_dir: Optional[str] = None,
    scale: float = 0.5,
) -> Dict[str, Any]:
    """Render fast preview PNG stills (one per beat by default) + tiled contact sheet."""
    norm = validate_and_normalize_plan(plan, reel_dir=reel_dir)
    os.makedirs(out_dir, exist_ok=True)
    if times:
        sample_times = [max(0.0, float(t)) for t in times]
    else:
        # Midpoint of each beat (capped to 9 stills for quick contact sheet)
        beats = norm["beats"]
        sample_times = [
            round(b["start_sec"] + min(0.8, (b["end_sec"] - b["start_sec"]) * 0.55), 2)
            for b in beats[:9]
        ]

    caption_warnings: List[Dict[str, Any]] = []
    needs_asr = any(b.get("caption_mode") in ("word", "word_lit") for b in norm["beats"])
    raw_words: List[Dict[str, Any]] = []
    if reel_dir and needs_asr:
        rdir_abs = os.path.abspath(reel_dir)
        slug = os.path.basename(rdir_abs)
        proj_dir = os.path.join(BASE_DIR, "data", "viedit_projects", slug)
        raw_words = load_asr_words(rdir_abs, proj_dir)
        if raw_words:
            norm["_asr_words"] = [
                {
                    "text": w["word"],
                    "start": round(float(w["start"]), 3),
                    "end": round(float(w["end"]), 3),
                    "confidence": float(w.get("confidence", 1.0)),
                }
                for w in raw_words
            ]
    if needs_asr and any(b.get("caption_mode") == "word_lit" for b in norm["beats"]):
        caption_warnings = _align_word_lit_beats(norm, norm.get("_asr_words") or [], reel_dir=reel_dir)

    vw = max(180, int(round(norm["width"] * scale)))
    vh = max(320, int(round(norm["height"] * scale)))
    server, port = _start_motion_server(reel_dir=reel_dir)
    stills: List[Dict[str, Any]] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**_playwright_launch_kwargs())
            try:
                context = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=1)
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=30000)
                page.wait_for_function("() => window.__motionLaneReady === true", timeout=15000)
                page.evaluate("(pl) => window.__initMotionPlan(pl)", norm)

                for i, t_sec in enumerate(sample_times):
                    page.evaluate("(t) => window.__seekTime(t)", t_sec)
                    fname = f"still_{i + 1:02d}_{t_sec:.2f}s.png"
                    fpath = os.path.join(out_dir, fname)
                    page.screenshot(path=fpath, type="png")
                    if norm.get("overlays"):
                        _composite_overlays_on_still(fpath, norm["overlays"], t_sec, vw, vh, scale, reel_dir)
                    stills.append({"time_sec": t_sec, "filename": fname, "path": fpath})
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    sheet_path = None
    if contact_sheet and stills:
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        cols = min(3, len(stills))
        rows = (len(stills) + cols - 1) // cols
        sheet_path = os.path.join(out_dir, "contact_sheet.png")
        in_args: List[str] = []
        for s in stills:
            in_args.extend(["-i", s["path"]])
        if len(stills) == 1:
            shutil.copy2(stills[0]["path"], sheet_path)
        else:
            filt = "".join(f"[{i}:v]" for i in range(len(stills))) + f"concat=n={len(stills)}:v=1:a=0,tile={cols}x{rows}:padding=8:color=0x111111"
            proc = subprocess.run(
                [ffmpeg, "-y", *in_args, "-filter_complex", filt, "-frames:v", "1", sheet_path],
                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
            )
            if proc.returncode != 0 or not os.path.isfile(sheet_path):
                sheet_path = None

    return {
        "style": norm["style"],
        "fps": int(norm["fps"]),
        "stills": stills,
        "contact_sheet": sheet_path,
        "width": vw,
        "height": vh,
        "warnings": caption_warnings,
    }


def render_motion_video(
    plan: Dict[str, Any],
    out_mp4: str,
    *,
    audio_path: Optional[str] = None,
    scale: float = 1.0,
    reel_dir: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Render full deterministic MP4 (H.264 High yuv420p + AAC faststart) via Playwright -> FFmpeg."""
    norm = validate_and_normalize_plan(plan, reel_dir=reel_dir)
    caption_warnings: List[Dict[str, Any]] = []
    needs_asr = any(b.get("caption_mode") in ("word", "word_lit") for b in norm["beats"])
    if reel_dir and needs_asr:
        rdir_abs = os.path.abspath(reel_dir)
        slug = os.path.basename(rdir_abs)
        proj_dir = os.path.join(BASE_DIR, "data", "viedit_projects", slug)
        raw_words = load_asr_words(rdir_abs, proj_dir)
        if raw_words:
            norm["_asr_words"] = [
                {
                    "text": w["word"],
                    "start": round(float(w["start"]), 3),
                    "end": round(float(w["end"]), 3),
                    "confidence": float(w.get("confidence", 1.0)),
                }
                for w in raw_words
            ]
    if needs_asr and any(b.get("caption_mode") == "word_lit" for b in norm["beats"]):
        caption_warnings = _align_word_lit_beats(norm, norm.get("_asr_words") or [], reel_dir=reel_dir)
    norm = _apply_tail_extension(norm, reel_dir)
    spec = MOTION_STYLES.get(norm["style"]) or {"dither": False}
    fps = int(norm["fps"])
    dur = float(norm["duration_sec"])
    total_frames = max(2, int(round(dur * fps)))
    overlays = norm.get("overlays") or []

    vw = max(180, int(round(norm["width"] * scale)))
    vh = max(320, int(round(norm["height"] * scale)))
    vw -= vw % 2
    vh -= vh % 2

    out_abs = os.path.abspath(out_mp4)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    tmp_out = f"{out_abs}.tmp.mp4"
    tmp_base = f"{out_abs}.base.tmp.mp4" if overlays else tmp_out

    frame_fmt = os.environ.get("REELS_MOTION_FRAME_FORMAT", "jpeg").strip().lower()
    if frame_fmt not in ("jpeg", "png"):
        frame_fmt = "jpeg"
    pipe_vcodec = "mjpeg" if frame_fmt == "jpeg" else "png"

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    use_nvenc = (
        os.environ.get("REELS_MOTION_NVENC", "1").strip().lower() not in ("0", "false", "no", "off")
        and _has_h264_nvenc(ffmpeg)
    )
    ff_cmd: List[str] = [
        ffmpeg, "-y",
        "-f", "image2pipe",
        "-vcodec", pipe_vcodec,
        "-framerate", str(fps),
        "-i", "-",
    ]
    if not overlays and audio_path and os.path.isfile(audio_path):
        ff_cmd.extend(["-i", audio_path])

    vf_parts = [f"scale={vw}:{vh}"]
    if spec.get("dither"):
        vf_parts.append("noise=alls=2:allf=t")
    vf_parts.append("format=yuv420p")

    vcodec_args = (
        ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "16", "-b:v", "0"]
        if use_nvenc
        else ["-c:v", "libx264", "-profile:v", "high", "-crf", "16", "-preset", "veryfast"]
    )
    ff_cmd.extend([
        "-vf", ",".join(vf_parts),
        *vcodec_args,
        "-r", str(fps),
        "-movflags", "+faststart",
    ])
    if not overlays and audio_path and os.path.isfile(audio_path):
        ff_cmd.extend(["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest"])
    else:
        ff_cmd.append("-an")
    ff_cmd.append(tmp_base)

    server, port = _start_motion_server(reel_dir=reel_dir)
    ff_proc: Optional[subprocess.Popen] = None
    try:
        ff_proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with sync_playwright() as p:
            browser = p.chromium.launch(**_playwright_launch_kwargs())
            try:
                context = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=1)
                page = context.new_page()
                page_errors: List[str] = []
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=30000)
                page.wait_for_function("() => window.__motionLaneReady === true", timeout=15000)
                page.evaluate("(pl) => window.__initMotionPlan(pl)", norm)

                assert ff_proc.stdin is not None
                for frame_idx in range(total_frames):
                    page.evaluate("(i) => window.__seekFrame(i)", frame_idx)
                    frame_bytes = (
                        page.screenshot(type="jpeg", quality=95)
                        if frame_fmt == "jpeg"
                        else page.screenshot(type="png")
                    )
                    ff_proc.stdin.write(frame_bytes)
                    if on_progress and (frame_idx % 10 == 0 or frame_idx == total_frames - 1):
                        max_pct = 78 if overlays else 82
                        pct = 10 + int(max_pct * (frame_idx + 1) / total_frames)
                        on_progress(pct, "rendering", f"motion_lane ({norm['style']}): frame {frame_idx + 1}/{total_frames}")
                if page_errors:
                    raise MotionLaneError(f"Browser pageerror during render: {page_errors[0]}")
            finally:
                browser.close()

        assert ff_proc.stdin is not None
        ff_proc.stdin.close()
        stderr = (ff_proc.stderr.read() if ff_proc.stderr else b"").decode("utf-8", "replace")
        rc = ff_proc.wait(timeout=120)
        if rc != 0 or not os.path.isfile(tmp_base):
            raise MotionLaneError(f"FFmpeg encode failed (rc={rc}): {stderr[-500:]}")

        if overlays:
            if on_progress:
                on_progress(90, "compositing", f"Compositing {len(overlays)} overlay(s) onto motion_lane video…")
            composite_motion_overlays(
                tmp_base,
                overlays,
                tmp_out,
                audio_path=audio_path,
                vw=vw,
                vh=vh,
                fps=fps,
                reel_dir=reel_dir,
                use_nvenc=use_nvenc,
            )

        os.replace(tmp_out, out_abs)
    finally:
        if ff_proc and ff_proc.poll() is None:
            try:
                ff_proc.kill()
            except Exception:
                pass
        for tmp_f in (tmp_base, tmp_out):
            if tmp_f and os.path.isfile(tmp_f):
                try:
                    os.remove(tmp_f)
                except Exception:
                    pass
        server.shutdown()
        server.server_close()

    qa = qa_motion_plan_and_video(norm, out_abs)
    return {
        "rendered": True,
        "output": out_abs,
        "style": norm["style"],
        "width": vw,
        "height": vh,
        "fps": fps,
        "duration_sec": dur,
        "frames": total_frames,
        "size_bytes": os.path.getsize(out_abs),
        "qa": qa,
        "warnings": caption_warnings,
    }


def qa_motion_plan_and_video(plan: Dict[str, Any], video_path: Optional[str] = None) -> Dict[str, Any]:
    """Run automated QA checks on a motion_plan and optional rendered MP4."""
    norm = validate_and_normalize_plan(plan)
    checks: List[Dict[str, Any]] = []

    checks.append({
        "check": "duration_limit",
        "ok": norm["duration_sec"] <= 180.0,
        "detail": f"{norm['duration_sec']:.2f}s (max 180s)",
    })
    checks.append({
        "check": "beat_count",
        "ok": len(norm["beats"]) >= 1,
        "detail": f"{len(norm['beats'])} beats",
    })
    if norm["lang"].startswith("ar"):
        checks.append({
            "check": "arabic_rtl",
            "ok": norm["dir"] == "rtl",
            "detail": f"dir={norm['dir']}",
        })

    if video_path and os.path.isfile(video_path):
        ffprobe = shutil.which("ffprobe") or "ffprobe"
        pr = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate",
             "-show_entries", "format=duration", "-of", "json", video_path],
            capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
        )
        if pr.returncode == 0 and pr.stdout:
            info = json.loads(pr.stdout)
            streams = info.get("streams") or []
            v_streams = [s for s in streams if s.get("codec_type") == "video"]
            a_streams = [s for s in streams if s.get("codec_type") == "audio"]
            checks.append({
                "check": "video_stream",
                "ok": bool(v_streams),
                "detail": f"{v_streams[0].get('width')}x{v_streams[0].get('height')} @ {v_streams[0].get('r_frame_rate')}" if v_streams else "missing",
            })
            checks.append({
                "check": "audio_stream",
                "ok": bool(a_streams),
                "detail": "present" if a_streams else "silent/none",
            })

    return {
        "passed": all(c["ok"] for c in checks if c["check"] != "audio_stream"),
        "checks": checks,
    }
