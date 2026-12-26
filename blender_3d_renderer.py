"""Reels Studio 3D Creations Lane — asset registry & headless Blender renderer.

Two-tier render architecture:
  - Fast default: Sculta -> .glb -> `chrome_lane` Three.js (`chrome_overlay_renderer`)
  - Hero opt-in:  Sculta -> .glb/.blend -> Blender 5.x headless (`EEVEE` default,
                  `CYCLES` CUDA/OptiX opt-in), scheduled on the `gpu` queue lane.

Asset layout under `libraries/models/<slug>/`:
  - manifest.json
  - <slug>.glb
  - optional <slug>.sculta / <slug>.py / <slug>.blend / preview.png
Backwards compatible with flat `libraries/models/*.glb` (e.g. `brass_astrolabe.glb`).
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import overlay_renderer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_LIB_DIR = os.path.join(BASE_DIR, "libraries", "models")
TEXTURES_LIB_DIR = os.path.join(BASE_DIR, "libraries", "textures")
BLENDER_WORKER_SCRIPT = os.path.join(BASE_DIR, "blender_workers", "render_scene.py")

VALID_ENGINES = ("three", "blender")
VALID_BLENDER_ENGINES = ("eevee", "cycles")
VALID_STYLES = ("paper-collage-3d", "raw", "none")
VALID_CAMERA_PRESETS = ("turntable", "orbit", "push-in", "cutaway-reveal")
VALID_OUTPUT_MODES = ("overlay", "broll")
VALID_BACKGROUND_MODES = ("transparent", "solid", "gradient", "newsprint", "image_asset", "hdri_asset")
VALID_GRADIENT_DIRECTIONS = ("vertical", "horizontal", "radial")
VALID_GROUND_MODES = ("none", "shadow_catcher", "paper_plane", "surface")
VALID_LIGHTING_PRESETS = ("neutral", "paper_collage_key", "soft_archival", "dramatic_side", "flat_doc")
VALID_LIGHT_TYPES = ("sun", "point", "spot", "area")
VALID_EASINGS = ("linear", "ease_in_out", "bezier")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".hdr", ".exr")

ALLOWED_TOP_LEVEL_FIELDS = frozenset({
    "model", "modelUrl", "objects", "sculta_code", "sculta_slug", "name", "tags", "register_sculta",
    "engine", "blender_engine", "style", "camera_preset", "camera_keyframes", "object_anim",
    "blender_script", "output_mode", "output_format", "format", "width", "height", "fps",
    "duration_sec", "samples", "accent", "timeout_sec", "reel_id", "output_name", "out_path",
    "wait", "template", "values",
    "background", "ground", "materials", "lighting", "ink_edges", "camera", "post",
})
ALLOWED_BACKGROUND_FIELDS = frozenset({
    "mode", "color", "color_end", "gradient_direction", "texture_asset_id",
    "environment_strength", "grain", "vignette",
})
ALLOWED_GROUND_FIELDS = frozenset({
    "enabled", "mode", "color", "offset_z", "roughness",
    "shadow_strength", "shadow_softness", "contact_shadow_strength",
})
ALLOWED_MATERIALS_FIELDS = frozenset({
    "keep_original", "override_palette", "overrides",
    "newsprint", "ink", "halftone_gray", "hot_red", "mustard",
    "roughness", "texture_asset_id", "texture_scale", "repeat", "offset", "bump_strength",
})
ALLOWED_MAT_OVERRIDE_FIELDS = frozenset({
    "target", "base_color", "roughness", "metallic", "emission_color",
    "emission_strength", "opacity", "texture_asset_id", "repeat", "offset", "bump_strength",
})
ALLOWED_LIGHTING_FIELDS = frozenset({
    "preset", "key_angle_deg", "key_strength", "fill_strength", "ambient_strength",
    "key", "fill", "ambient", "rim", "environment_intensity",
})
ALLOWED_LIGHT_FIELDS = frozenset({
    "enabled", "type", "position", "direction", "intensity", "color", "shadow", "shadow_softness",
})
ALLOWED_INK_EDGE_FIELDS = frozenset({"enabled", "thickness_px", "color"})
ALLOWED_POST_FIELDS = frozenset({"grain", "vignette"})
ALLOWED_CAMERA_FIELDS = frozenset({
    "preset", "start_angle_deg", "end_angle_deg", "radius", "distance_scale",
    "height", "target", "focal_length_mm", "fov_deg", "easing", "fit_margin",
})

PAPER_COLLAGE_PALETTE = {
    "newsprint": "#E8DEC8",
    "ink_black": "#1A1816",
    "halftone": "#8E8A82",
    "hot_red": "#D93829",
    "mustard": "#D49E2A",
}

DEFAULT_FPS = 60


def _err(field: str, message: str, code: str = "INVALID_3D_SPEC") -> Dict[str, str]:
    return {"code": code, "field": field, "message": message}


def _check_unknown_fields(obj: Dict[str, Any], allowed: frozenset, prefix: str, errors: List[Dict[str, str]]) -> None:
    for key in sorted(obj.keys()):
        if key not in allowed:
            fname = f"{prefix}.{key}" if prefix else key
            errors.append(_err(fname, f"Unknown field '{fname}'."))


def _validate_hex_color(value: Any, field: str, default: str, errors: List[Dict[str, str]]) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not _HEX_COLOR_RE.match(value.strip()):
        errors.append(_err(field, f"{field} must be a 6-digit hex color like '#E8DEC8'."))
        return default
    return value.strip().upper()


def _validate_float_range(
    value: Any, field: str, min_v: float, max_v: float, default: float, errors: List[Dict[str, str]]
) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(_err(field, f"{field} must be a number between {min_v} and {max_v}."))
        return default
    fv = float(value)
    if fv < min_v or fv > max_v:
        errors.append(_err(field, f"{field} must be between {min_v} and {max_v} (got {fv})."))
        return default
    return fv


def _validate_bool(value: Any, field: str, default: bool, errors: List[Dict[str, str]]) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        errors.append(_err(field, f"{field} must be a boolean."))
        return default
    return value


def _validate_vec(
    value: Any, field: str, length: int, default: Optional[List[float]], errors: List[Dict[str, str]]
) -> Optional[List[float]]:
    if value is None:
        return default
    if not isinstance(value, (list, tuple)) or len(value) != length:
        errors.append(_err(field, f"{field} must be an array of {length} numbers."))
        return default
    out: List[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            errors.append(_err(field, f"{field} must contain only numbers."))
            return default
        out.append(float(item))
    return out


def _validate_light_spec(
    raw: Any,
    prefix: str,
    defaults: Dict[str, Any],
    errors: List[Dict[str, str]],
) -> Dict[str, Any]:
    if raw is None:
        return dict(defaults)
    if not isinstance(raw, dict):
        errors.append(_err(prefix, f"{prefix} must be an object."))
        return dict(defaults)
    _check_unknown_fields(raw, ALLOWED_LIGHT_FIELDS, prefix, errors)
    ltype = str(raw.get("type") if raw.get("type") is not None else defaults.get("type", "area")).strip().lower()
    if ltype not in VALID_LIGHT_TYPES:
        errors.append(_err(f"{prefix}.type", f"{prefix}.type must be one of {list(VALID_LIGHT_TYPES)}."))
        ltype = defaults.get("type", "area")
    return {
        "enabled": _validate_bool(raw.get("enabled"), f"{prefix}.enabled", bool(defaults.get("enabled", True)), errors),
        "type": ltype,
        "position": _validate_vec(raw.get("position"), f"{prefix}.position", 3, defaults.get("position"), errors),
        "direction": _validate_vec(raw.get("direction"), f"{prefix}.direction", 3, defaults.get("direction"), errors),
        "intensity": _validate_float_range(raw.get("intensity"), f"{prefix}.intensity", 0.0, 50.0, float(defaults.get("intensity", 1.0)), errors),
        "color": _validate_hex_color(raw.get("color"), f"{prefix}.color", str(defaults.get("color", "#FFFFFF")), errors),
        "shadow": _validate_bool(raw.get("shadow"), f"{prefix}.shadow", bool(defaults.get("shadow", True)), errors),
        "shadow_softness": _validate_float_range(raw.get("shadow_softness"), f"{prefix}.shadow_softness", 0.0, 1.0, float(defaults.get("shadow_softness", 0.5)), errors),
    }


def list_texture_assets(textures_dir: str = TEXTURES_LIB_DIR) -> List[Dict[str, Any]]:
    """Return registered manifest-backed texture assets under libraries/textures/."""
    if not os.path.isdir(textures_dir):
        return []
    items: List[Dict[str, Any]] = []
    for entry in sorted(os.listdir(textures_dir)):
        full = os.path.join(textures_dir, entry)
        if not os.path.isdir(full):
            continue
        manifest_path = os.path.join(full, "manifest.json")
        if not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
            if isinstance(meta, dict):
                meta.setdefault("slug", entry)
                meta.setdefault("id", meta["slug"])
                meta["dir"] = full
                items.append(meta)
        except Exception:
            continue
    return items


def resolve_texture_asset_path(
    asset_id: str,
    *,
    field: str = "texture_asset_id",
    textures_dir: str = TEXTURES_LIB_DIR,
) -> str:
    """Resolve a registered texture asset ID to an image path. Rejects URLs and arbitrary paths."""
    raw = str(asset_id or "").strip()
    if not raw:
        raise Blender3DError("INVALID_3D_SPEC", f"{field} cannot be empty.")
    if "://" in raw or raw.startswith("/") or ".." in raw or os.sep in raw:
        raise Blender3DError(
            "INVALID_3D_SPEC",
            f"{field} must be a registered library texture asset ID, not a URL or path ('{raw}').",
        )
    if not _SLUG_RE.match(raw):
        raise Blender3DError("INVALID_3D_SPEC", f"{field} has invalid asset ID '{raw}'.")

    asset_dir = os.path.realpath(os.path.join(textures_dir, raw))
    if not _is_within_dir(asset_dir, textures_dir) or not os.path.isdir(asset_dir):
        raise Blender3DError("INVALID_3D_SPEC", f"Unknown texture asset ID '{raw}' for {field}.")

    manifest_path = os.path.join(asset_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise Blender3DError("INVALID_3D_SPEC", f"Texture asset '{raw}' for {field} is missing manifest.json.")
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except Exception as exc:
        raise Blender3DError("INVALID_3D_SPEC", f"Texture asset '{raw}' manifest could not be read.") from exc

    files = meta.get("files") if isinstance(meta, dict) else {}
    rel = None
    if isinstance(files, dict):
        for key in ("texture", "image", "albedo", "file"):
            if files.get(key):
                rel = str(files[key])
                break
    if rel:
        for base in (textures_dir, asset_dir):
            cand = os.path.realpath(os.path.join(base, rel if base == textures_dir else os.path.basename(rel)))
            if _is_within_dir(cand, textures_dir) and os.path.isfile(cand):
                return cand

    for ext in _IMAGE_EXTS:
        cand = os.path.realpath(os.path.join(asset_dir, f"{raw}{ext}"))
        if _is_within_dir(cand, textures_dir) and os.path.isfile(cand):
            return cand
    raise Blender3DError("INVALID_3D_SPEC", f"Texture asset '{raw}' for {field} has no image file.")


def _resolve_visual_options(
    spec: Dict[str, Any],
    *,
    style: str,
    output_mode: str,
    camera_preset: str,
    textures_dir: str = TEXTURES_LIB_DIR,
    errors: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Validate and fill defaults for background, ground, materials, lighting, ink_edges, camera, post.

    Design-freedom principle:
      - `style='none'` / `'raw'` applies NO hidden identity (transparent bg, keep GLB materials, no outlines/grain/vignette).
      - `style='paper-collage-3d'` is only a bundle of overridable defaults; every explicit agent field wins.
      - GLB materials are NEVER silently recolored (`keep_original=True`, `override_palette=False` by default).
      - Grain and vignette default to 0.0 (explicit opt-in only).
    """
    errs = errors if errors is not None else []
    is_paper = style == "paper-collage-3d"
    accent_key = str(spec.get("accent") or "hot_red").strip().lower()
    default_hot_red = PAPER_COLLAGE_PALETTE["mustard"] if accent_key == "mustard" else PAPER_COLLAGE_PALETTE["hot_red"]

    # post (explicit opt-in grain / vignette)
    post_raw = spec.get("post")
    if post_raw is None:
        post_raw = {}
    elif not isinstance(post_raw, dict):
        errs.append(_err("post", "post must be an object."))
        post_raw = {}
    else:
        _check_unknown_fields(post_raw, ALLOWED_POST_FIELDS, "post", errs)

    # background
    bg_raw = spec.get("background")
    if bg_raw is None:
        bg_raw = {}
    elif not isinstance(bg_raw, dict):
        errs.append(_err("background", "background must be an object."))
        bg_raw = {}
    else:
        _check_unknown_fields(bg_raw, ALLOWED_BACKGROUND_FIELDS, "background", errs)

    default_bg_mode = "transparent" if (output_mode == "overlay" or not is_paper) else "newsprint"
    bg_mode = str(bg_raw.get("mode") if bg_raw.get("mode") is not None else default_bg_mode).strip().lower()
    if bg_mode not in VALID_BACKGROUND_MODES:
        errs.append(_err("background.mode", f"background.mode must be one of {list(VALID_BACKGROUND_MODES)}."))
        bg_mode = default_bg_mode
    bg_color = _validate_hex_color(
        bg_raw.get("color"), "background.color", PAPER_COLLAGE_PALETTE["newsprint"] if is_paper else "#121418", errs
    )
    bg_color_end = _validate_hex_color(bg_raw.get("color_end"), "background.color_end", "#1A1816", errs)
    grad_dir = str(bg_raw.get("gradient_direction") or "vertical").strip().lower()
    if grad_dir not in VALID_GRADIENT_DIRECTIONS:
        errs.append(_err("background.gradient_direction", f"background.gradient_direction must be one of {list(VALID_GRADIENT_DIRECTIONS)}."))
        grad_dir = "vertical"
    bg_tex_id = bg_raw.get("texture_asset_id")
    bg_tex_path = None
    if bg_tex_id is not None:
        if not isinstance(bg_tex_id, str):
            errs.append(_err("background.texture_asset_id", "background.texture_asset_id must be a string or null."))
        elif bg_tex_id.strip():
            try:
                bg_tex_path = resolve_texture_asset_path(
                    bg_tex_id, field="background.texture_asset_id", textures_dir=textures_dir
                )
                bg_tex_id = bg_tex_id.strip()
            except Blender3DError as exc:
                errs.append(_err("background.texture_asset_id", exc.message))
        else:
            bg_tex_id = None
    if bg_mode in ("image_asset", "hdri_asset") and not bg_tex_path and not bg_tex_id:
        errs.append(_err("background.texture_asset_id", f"background.texture_asset_id is required when background.mode='{bg_mode}'."))

    bg_env_strength = _validate_float_range(
        bg_raw.get("environment_strength"), "background.environment_strength", 0.0, 10.0,
        0.65 if bg_mode == "hdri_asset" else 0.15, errs,
    )
    bg_grain = _validate_float_range(
        bg_raw.get("grain") if bg_raw.get("grain") is not None else post_raw.get("grain"),
        "background.grain", 0.0, 1.0, 0.0, errs,
    )
    bg_vignette = _validate_float_range(
        bg_raw.get("vignette") if bg_raw.get("vignette") is not None else post_raw.get("vignette"),
        "background.vignette", 0.0, 1.0, 0.0, errs,
    )

    # ground
    gr_raw = spec.get("ground")
    if gr_raw is None:
        gr_raw = {}
    elif not isinstance(gr_raw, dict):
        errs.append(_err("ground", "ground must be an object."))
        gr_raw = {}
    else:
        _check_unknown_fields(gr_raw, ALLOWED_GROUND_FIELDS, "ground", errs)

    gr_enabled = _validate_bool(gr_raw.get("enabled"), "ground.enabled", True, errs)
    default_gr_mode = (
        "none" if (not is_paper and gr_raw.get("mode") is None and gr_raw.get("enabled") is None)
        else ("shadow_catcher" if bg_mode == "transparent" else "paper_plane")
    )
    gr_mode = str(gr_raw.get("mode") if gr_raw.get("mode") is not None else default_gr_mode).strip().lower()
    if gr_mode not in VALID_GROUND_MODES:
        errs.append(_err("ground.mode", f"ground.mode must be one of {list(VALID_GROUND_MODES)}."))
        gr_mode = default_gr_mode
    if not gr_enabled:
        gr_mode = "none"
    gr_color = _validate_hex_color(
        gr_raw.get("color"), "ground.color", bg_color if is_paper else "#1C1E24", errs
    )
    gr_offset_z = _validate_float_range(gr_raw.get("offset_z"), "ground.offset_z", -5.0, 5.0, 0.0, errs)
    gr_roughness = _validate_float_range(gr_raw.get("roughness"), "ground.roughness", 0.0, 1.0, 0.92, errs)
    gr_shadow_strength = _validate_float_range(
        gr_raw.get("shadow_strength"), "ground.shadow_strength", 0.0, 1.0, 0.45, errs
    )
    gr_shadow_softness = _validate_float_range(
        gr_raw.get("shadow_softness"), "ground.shadow_softness", 0.0, 1.0, 0.6, errs
    )
    gr_contact_shadow = _validate_float_range(
        gr_raw.get("contact_shadow_strength"), "ground.contact_shadow_strength", 0.0, 1.0, 0.0, errs
    )

    # materials (never silently recolor GLB materials!)
    mat_raw = spec.get("materials")
    if mat_raw is None:
        mat_raw = {}
    elif not isinstance(mat_raw, dict):
        errs.append(_err("materials", "materials must be an object."))
        mat_raw = {}
    else:
        _check_unknown_fields(mat_raw, ALLOWED_MATERIALS_FIELDS, "materials", errs)

    # Backwards-compat: if agent explicitly sets override_palette=True, honor it; otherwise default keep_original=True
    mat_override_palette = _validate_bool(mat_raw.get("override_palette"), "materials.override_palette", False, errs)
    mat_keep_original = _validate_bool(
        mat_raw.get("keep_original"), "materials.keep_original", not mat_override_palette, errs
    )
    mat_newsprint = _validate_hex_color(mat_raw.get("newsprint"), "materials.newsprint", PAPER_COLLAGE_PALETTE["newsprint"], errs)
    mat_ink = _validate_hex_color(mat_raw.get("ink"), "materials.ink", PAPER_COLLAGE_PALETTE["ink_black"], errs)
    mat_halftone = _validate_hex_color(mat_raw.get("halftone_gray"), "materials.halftone_gray", PAPER_COLLAGE_PALETTE["halftone"], errs)
    mat_hot_red = _validate_hex_color(mat_raw.get("hot_red"), "materials.hot_red", default_hot_red, errs)
    mat_mustard = _validate_hex_color(mat_raw.get("mustard"), "materials.mustard", PAPER_COLLAGE_PALETTE["mustard"], errs)
    mat_roughness = (
        _validate_float_range(mat_raw.get("roughness"), "materials.roughness", 0.0, 1.0, 0.92, errs)
        if mat_raw.get("roughness") is not None else None
    )
    mat_tex_id = mat_raw.get("texture_asset_id")
    mat_tex_path = None
    if mat_tex_id is not None:
        if not isinstance(mat_tex_id, str):
            errs.append(_err("materials.texture_asset_id", "materials.texture_asset_id must be a string or null."))
        elif mat_tex_id.strip():
            try:
                mat_tex_path = resolve_texture_asset_path(
                    mat_tex_id, field="materials.texture_asset_id", textures_dir=textures_dir
                )
                mat_tex_id = mat_tex_id.strip()
            except Blender3DError as exc:
                errs.append(_err("materials.texture_asset_id", exc.message))
        else:
            mat_tex_id = None
    mat_tex_scale = _validate_float_range(mat_raw.get("texture_scale"), "materials.texture_scale", 0.05, 20.0, 1.0, errs)
    mat_repeat = _validate_vec(mat_raw.get("repeat"), "materials.repeat", 2, [mat_tex_scale, mat_tex_scale], errs)
    mat_offset = _validate_vec(mat_raw.get("offset"), "materials.offset", 2, [0.0, 0.0], errs)
    mat_bump_strength = _validate_float_range(mat_raw.get("bump_strength"), "materials.bump_strength", 0.0, 2.0, 0.0, errs)

    # Per-part/per-material overrides list
    mat_overrides: List[Dict[str, Any]] = []
    ov_raw = mat_raw.get("overrides")
    if ov_raw is not None:
        if not isinstance(ov_raw, list):
            errs.append(_err("materials.overrides", "materials.overrides must be a list of objects."))
        else:
            for idx, ov in enumerate(ov_raw):
                pfx = f"materials.overrides[{idx}]"
                if not isinstance(ov, dict):
                    errs.append(_err(pfx, f"{pfx} must be an object."))
                    continue
                _check_unknown_fields(ov, ALLOWED_MAT_OVERRIDE_FIELDS, pfx, errs)
                target = str(ov.get("target") or "").strip()
                if not target:
                    errs.append(_err(f"{pfx}.target", f"{pfx}.target (part or material name) is required."))
                    continue
                ov_tex_id = ov.get("texture_asset_id")
                ov_tex_path = None
                if ov_tex_id is not None:
                    if not isinstance(ov_tex_id, str):
                        errs.append(_err(f"{pfx}.texture_asset_id", f"{pfx}.texture_asset_id must be a string or null."))
                    elif ov_tex_id.strip():
                        try:
                            ov_tex_path = resolve_texture_asset_path(
                                ov_tex_id, field=f"{pfx}.texture_asset_id", textures_dir=textures_dir
                            )
                            ov_tex_id = ov_tex_id.strip()
                        except Blender3DError as exc:
                            errs.append(_err(f"{pfx}.texture_asset_id", exc.message))
                    else:
                        ov_tex_id = None
                mat_overrides.append({
                    "target": target,
                    "base_color": _validate_hex_color(ov.get("base_color"), f"{pfx}.base_color", "", errs) if ov.get("base_color") is not None else None,
                    "roughness": _validate_float_range(ov.get("roughness"), f"{pfx}.roughness", 0.0, 1.0, 0.5, errs) if ov.get("roughness") is not None else None,
                    "metallic": _validate_float_range(ov.get("metallic"), f"{pfx}.metallic", 0.0, 1.0, 0.0, errs) if ov.get("metallic") is not None else None,
                    "emission_color": _validate_hex_color(ov.get("emission_color"), f"{pfx}.emission_color", "#000000", errs) if ov.get("emission_color") is not None else None,
                    "emission_strength": _validate_float_range(ov.get("emission_strength"), f"{pfx}.emission_strength", 0.0, 50.0, 0.0, errs) if ov.get("emission_strength") is not None else None,
                    "opacity": _validate_float_range(ov.get("opacity"), f"{pfx}.opacity", 0.0, 1.0, 1.0, errs) if ov.get("opacity") is not None else None,
                    "texture_asset_id": ov_tex_id,
                    "texture_path": ov_tex_path,
                    "repeat": _validate_vec(ov.get("repeat"), f"{pfx}.repeat", 2, [1.0, 1.0], errs),
                    "offset": _validate_vec(ov.get("offset"), f"{pfx}.offset", 2, [0.0, 0.0], errs),
                    "bump_strength": _validate_float_range(ov.get("bump_strength"), f"{pfx}.bump_strength", 0.0, 2.0, 0.0, errs) if ov.get("bump_strength") is not None else None,
                })

    # lighting
    lit_raw = spec.get("lighting")
    if lit_raw is None:
        lit_raw = {}
    elif not isinstance(lit_raw, dict):
        errs.append(_err("lighting", "lighting must be an object."))
        lit_raw = {}
    else:
        _check_unknown_fields(lit_raw, ALLOWED_LIGHTING_FIELDS, "lighting", errs)

    default_lit_preset = "paper_collage_key" if is_paper else "neutral"
    lit_preset = str(lit_raw.get("preset") or default_lit_preset).strip().lower()
    if lit_preset not in VALID_LIGHTING_PRESETS:
        errs.append(_err("lighting.preset", f"lighting.preset must be one of {list(VALID_LIGHTING_PRESETS)}."))
        lit_preset = default_lit_preset
    lit_key_angle = _validate_float_range(lit_raw.get("key_angle_deg"), "lighting.key_angle_deg", -180.0, 180.0, 35.0, errs)
    lit_key_strength = _validate_float_range(lit_raw.get("key_strength"), "lighting.key_strength", 0.0, 10.0, 1.0, errs)
    lit_fill_strength = _validate_float_range(lit_raw.get("fill_strength"), "lighting.fill_strength", 0.0, 10.0, 0.35 if not is_paper else 0.25, errs)
    lit_ambient_strength = _validate_float_range(lit_raw.get("ambient_strength"), "lighting.ambient_strength", 0.0, 10.0, 0.25 if not is_paper else 0.15, errs)
    lit_env_intensity = _validate_float_range(
        lit_raw.get("environment_intensity"), "lighting.environment_intensity", 0.0, 10.0, bg_env_strength, errs
    )

    key_light = _validate_light_spec(
        lit_raw.get("key"),
        "lighting.key",
        {
            "enabled": True, "type": "area", "position": None, "direction": None,
            "intensity": lit_key_strength,
            "color": "#FFF5E0" if is_paper else "#FFFFFF",
            "shadow": True, "shadow_softness": gr_shadow_softness,
        },
        errs,
    )
    fill_light = _validate_light_spec(
        lit_raw.get("fill"),
        "lighting.fill",
        {
            "enabled": True, "type": "area", "position": None, "direction": None,
            "intensity": lit_fill_strength,
            "color": "#F0F2F8" if is_paper else "#D8E0F0",
            "shadow": False, "shadow_softness": 0.9,
        },
        errs,
    )
    rim_light = _validate_light_spec(
        lit_raw.get("rim"),
        "lighting.rim",
        {
            "enabled": False, "type": "area", "position": None, "direction": None,
            "intensity": 0.6, "color": "#FFFFFF", "shadow": False, "shadow_softness": 0.5,
        },
        errs,
    )
    ambient_raw = lit_raw.get("ambient")
    if ambient_raw is not None and not isinstance(ambient_raw, dict):
        errs.append(_err("lighting.ambient", "lighting.ambient must be an object."))
        ambient_raw = {}
    ambient_cfg = {
        "intensity": _validate_float_range(
            (ambient_raw or {}).get("intensity"), "lighting.ambient.intensity", 0.0, 10.0, lit_ambient_strength, errs
        ),
        "color": _validate_hex_color(
            (ambient_raw or {}).get("color"), "lighting.ambient.color", bg_color if is_paper else "#FFFFFF", errs
        ),
    }

    # ink_edges
    ink_raw = spec.get("ink_edges")
    if ink_raw is None:
        ink_raw = {}
    elif not isinstance(ink_raw, dict):
        errs.append(_err("ink_edges", "ink_edges must be an object."))
        ink_raw = {}
    else:
        _check_unknown_fields(ink_raw, ALLOWED_INK_EDGE_FIELDS, "ink_edges", errs)

    ink_enabled = _validate_bool(ink_raw.get("enabled"), "ink_edges.enabled", is_paper, errs)
    ink_thickness_px = _validate_float_range(ink_raw.get("thickness_px"), "ink_edges.thickness_px", 0.0, 20.0, 2.0, errs)
    ink_color = _validate_hex_color(ink_raw.get("color"), "ink_edges.color", PAPER_COLLAGE_PALETTE["ink_black"], errs)

    # camera
    cam_raw = spec.get("camera")
    if cam_raw is None:
        cam_raw = {}
    elif not isinstance(cam_raw, dict):
        errs.append(_err("camera", "camera must be an object."))
        cam_raw = {}
    else:
        _check_unknown_fields(cam_raw, ALLOWED_CAMERA_FIELDS, "camera", errs)

    cam_preset = str(cam_raw.get("preset") or camera_preset).strip().lower()
    if cam_preset not in VALID_CAMERA_PRESETS:
        errs.append(_err("camera.preset", f"camera.preset must be one of {list(VALID_CAMERA_PRESETS)}."))
        cam_preset = camera_preset
    cam_easing = str(cam_raw.get("easing") or ("linear" if cam_preset == "turntable" else "ease_in_out")).strip().lower()
    if cam_easing not in VALID_EASINGS:
        errs.append(_err("camera.easing", f"camera.easing must be one of {list(VALID_EASINGS)}."))
        cam_easing = "linear"
    cam_fov = (
        _validate_float_range(cam_raw.get("fov_deg"), "camera.fov_deg", 5.0, 120.0, 39.6, errs)
        if cam_raw.get("fov_deg") is not None else None
    )
    cam_focal_mm = _validate_float_range(cam_raw.get("focal_length_mm"), "camera.focal_length_mm", 12.0, 200.0, 50.0, errs)
    cam_start_angle = (
        _validate_float_range(cam_raw.get("start_angle_deg"), "camera.start_angle_deg", -720.0, 720.0, 0.0, errs)
        if cam_raw.get("start_angle_deg") is not None else None
    )
    cam_end_angle = (
        _validate_float_range(cam_raw.get("end_angle_deg"), "camera.end_angle_deg", -720.0, 720.0, 360.0, errs)
        if cam_raw.get("end_angle_deg") is not None else None
    )
    cam_radius = (
        _validate_float_range(cam_raw.get("radius"), "camera.radius", 0.1, 50.0, 3.0, errs)
        if cam_raw.get("radius") is not None else None
    )
    cam_height = (
        _validate_float_range(cam_raw.get("height"), "camera.height", -10.0, 10.0, 0.26, errs)
        if cam_raw.get("height") is not None else None
    )
    cam_target = _validate_vec(cam_raw.get("target"), "camera.target", 3, None, errs)
    cam_fit_margin = (
        _validate_float_range(cam_raw.get("fit_margin"), "camera.fit_margin", 0.0, 1.5, 0.2, errs)
        if cam_raw.get("fit_margin") is not None else None
    )
    cam_dist_scale = _validate_float_range(cam_raw.get("distance_scale"), "camera.distance_scale", 0.15, 5.0, 1.0, errs)

    return {
        "background": {
            "mode": bg_mode,
            "color": bg_color,
            "color_end": bg_color_end,
            "gradient_direction": grad_dir,
            "texture_asset_id": bg_tex_id,
            "texture_path": bg_tex_path,
            "environment_strength": bg_env_strength,
            "grain": bg_grain,
            "vignette": bg_vignette,
        },
        "ground": {
            "enabled": gr_enabled and gr_mode != "none",
            "mode": gr_mode,
            "color": gr_color,
            "offset_z": gr_offset_z,
            "roughness": gr_roughness,
            "shadow_strength": gr_shadow_strength,
            "shadow_softness": gr_shadow_softness,
            "contact_shadow_strength": gr_contact_shadow,
        },
        "materials": {
            "keep_original": mat_keep_original,
            "override_palette": mat_override_palette,
            "overrides": mat_overrides,
            "newsprint": mat_newsprint,
            "ink": mat_ink,
            "halftone_gray": mat_halftone,
            "hot_red": mat_hot_red,
            "mustard": mat_mustard,
            "roughness": mat_roughness,
            "texture_asset_id": mat_tex_id,
            "texture_path": mat_tex_path,
            "texture_scale": mat_tex_scale,
            "repeat": mat_repeat,
            "offset": mat_offset,
            "bump_strength": mat_bump_strength,
        },
        "lighting": {
            "preset": lit_preset,
            "key_angle_deg": lit_key_angle,
            "key_strength": lit_key_strength,
            "fill_strength": lit_fill_strength,
            "ambient_strength": lit_ambient_strength,
            "environment_intensity": lit_env_intensity,
            "key": key_light,
            "fill": fill_light,
            "ambient": ambient_cfg,
            "rim": rim_light,
        },
        "ink_edges": {
            "enabled": ink_enabled,
            "thickness_px": ink_thickness_px,
            "color": ink_color,
        },
        "post": {
            "grain": bg_grain,
            "vignette": bg_vignette,
        },
        "camera": {
            "preset": cam_preset,
            "start_angle_deg": cam_start_angle,
            "end_angle_deg": cam_end_angle,
            "radius": cam_radius,
            "distance_scale": cam_dist_scale,
            "height": cam_height,
            "target": cam_target,
            "focal_length_mm": cam_focal_mm,
            "fov_deg": cam_fov,
            "easing": cam_easing,
            "fit_margin": cam_fit_margin,
        },
    }


class Blender3DError(RuntimeError):
    """Structured error raised by the 3D Creations Lane."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def resolve_sculta_bin() -> Optional[str]:
    """Locate the native Sculta CLI binary."""
    env_bin = os.environ.get("REELS_SCULTA_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    in_path = shutil.which("sculta")
    if in_path:
        return in_path
    home = os.path.expanduser("~")
    for cand in (
        os.path.join(home, "sculta", "target", "release", "sculta"),
        os.path.join(home, ".local", "bin", "sculta"),
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def build_sculta_model(
    code: str,
    slug: str,
    *,
    name: Optional[str] = None,
    tags: Optional[List[str]] = None,
    view: str = "iso",
    size: int = 512,
    strict: bool = True,
    register: bool = True,
    timeout_sec: int = 60,
    models_dir: str = MODELS_LIB_DIR,
) -> Dict[str, Any]:
    """Compile Sculta-Pipe code via the native `sculta` CLI into .glb + preview.png + optional manifest."""
    sculta_bin = resolve_sculta_bin()
    if not sculta_bin:
        raise Blender3DError("SCULTA_NOT_FOUND", "Sculta CLI binary not found (checked REELS_SCULTA_BIN, PATH, ~/sculta/target/release/sculta).")
    src = str(code or "").strip()
    if not src:
        raise Blender3DError("INVALID_3D_SPEC", "sculta code is required.")
    s = str(slug or "").strip().lower()
    if not _SLUG_RE.match(s):
        raise Blender3DError("INVALID_3D_SPEC", f"Invalid asset slug '{slug}'.")

    asset_dir = os.path.join(models_dir, s)
    os.makedirs(asset_dir, exist_ok=True)
    glb_path = os.path.join(asset_dir, f"{s}.glb")
    preview_path = os.path.join(asset_dir, "preview.png")
    source_path = os.path.join(asset_dir, f"{s}.sculta")
    with open(source_path, "w", encoding="utf-8") as fh:
        fh.write(src + "\n")

    cmd = [
        sculta_bin, "eval",
        "--scene",
        "--critique",
        "--strict" if strict else "--no-strict",
        "--out", glb_path,
        "--render", preview_path,
        "--view", str(view or "iso"),
        "--size", str(max(128, min(1024, int(size or 512)))),
        "-",
    ]
    try:
        proc = subprocess.run(cmd, input=src, capture_output=True, text=True, timeout=max(10, int(timeout_sec)))
    except subprocess.TimeoutExpired as exc:
        raise Blender3DError("SCULTA_TIMEOUT", f"Sculta eval exceeded {timeout_sec}s.") from exc

    if proc.returncode != 0 or not os.path.isfile(glb_path):
        tail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise Blender3DError("SCULTA_BUILD_FAILED", f"Sculta exited with code {proc.returncode}: {tail}")

    manifest = None
    if register:
        manifest = register_3d_asset(
            s,
            name=name,
            glb_path=glb_path,
            source_path=source_path,
            preview_path=preview_path if os.path.isfile(preview_path) else None,
            tags=tags or ["sculta", "procedural"],
            models_dir=models_dir,
        )
    return {
        "ok": True,
        "slug": s,
        "glb_path": glb_path,
        "source_path": source_path,
        "preview_path": preview_path if os.path.isfile(preview_path) else None,
        "manifest": manifest,
        "sculta_output": (proc.stdout or "").strip()[-1500:],
    }


def resolve_blender_bin() -> Optional[str]:
    """Locate the Blender executable without assuming ~/.local/bin is in PATH."""
    env_bin = os.environ.get("REELS_BLENDER_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    in_path = shutil.which("blender")
    if in_path:
        return in_path
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, ".local", "bin", "blender")]
    candidates.extend(sorted(glob.glob(os.path.join(home, ".local", "opt", "blender", "*", "blender")), reverse=True))
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _is_within_dir(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root)
    except ValueError:
        return False


def list_3d_assets(models_dir: str = MODELS_LIB_DIR) -> List[Dict[str, Any]]:
    """Return all registered manifest assets AND legacy flat *.glb files."""
    if not os.path.isdir(models_dir):
        return []
    assets: List[Dict[str, Any]] = []
    for entry in sorted(os.listdir(models_dir)):
        full = os.path.join(models_dir, entry)
        if os.path.isdir(full):
            manifest_path = os.path.join(full, "manifest.json")
            if os.path.isfile(manifest_path):
                try:
                    with open(manifest_path, "r", encoding="utf-8") as fh:
                        meta = json.load(fh)
                    meta.setdefault("slug", entry)
                    meta["layout"] = "manifest"
                    meta["dir"] = full
                    assets.append(meta)
                    continue
                except Exception:
                    pass
            glb_cand = os.path.join(full, f"{entry}.glb")
            if os.path.isfile(glb_cand):
                assets.append({
                    "slug": entry,
                    "name": entry.replace("_", " ").replace("-", " ").title(),
                    "layout": "folder",
                    "files": {"glb": f"{entry}/{entry}.glb"},
                    "default_style": "paper-collage-3d",
                    "dir": full,
                })
        elif entry.lower().endswith((".glb", ".gltf")):
            slug = os.path.splitext(entry)[0]
            assets.append({
                "slug": slug,
                "name": slug.replace("_", " ").replace("-", " ").title(),
                "layout": "flat",
                "files": {"glb": entry},
                "default_style": "paper-collage-3d",
                "dir": models_dir,
            })
    return assets


def get_3d_asset(slug: str, models_dir: str = MODELS_LIB_DIR) -> Optional[Dict[str, Any]]:
    target = str(slug or "").strip()
    if not target:
        return None
    for item in list_3d_assets(models_dir=models_dir):
        if item.get("slug") == target:
            return item
    return None


def resolve_asset_model_path(ref: str, *, prefer_blend: bool = False, models_dir: str = MODELS_LIB_DIR) -> str:
    """Resolve an asset slug or path to an existing .glb/.gltf/.blend file."""
    raw = str(ref or "").strip()
    if not raw:
        raise Blender3DError("MODEL_NOT_FOUND", "model reference is empty.")

    if os.path.isabs(raw):
        cand = os.path.realpath(raw)
        if not os.path.isfile(cand):
            raise Blender3DError("MODEL_NOT_FOUND", f"Model file does not exist: {raw}")
        return cand

    # 1. Folder-based manifest asset: libraries/models/<slug>/
    asset_dir = os.path.realpath(os.path.join(models_dir, raw))
    if _is_within_dir(asset_dir, models_dir) and os.path.isdir(asset_dir):
        order = (".blend", ".glb", ".gltf") if prefer_blend else (".glb", ".gltf", ".blend")
        for ext in order:
            p = os.path.join(asset_dir, f"{raw}{ext}")
            if os.path.isfile(p):
                return p
        # Check manifest files mapping
        manifest_path = os.path.join(asset_dir, "manifest.json")
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
                files = meta.get("files") if isinstance(meta, dict) else {}
                keys = ("blend", "glb", "gltf") if prefer_blend else ("glb", "gltf", "blend")
                for k in keys:
                    rel = files.get(k) if isinstance(files, dict) else None
                    if rel:
                        p = os.path.realpath(os.path.join(models_dir, rel))
                        if os.path.isfile(p):
                            return p
                        p2 = os.path.realpath(os.path.join(asset_dir, os.path.basename(rel)))
                        if os.path.isfile(p2):
                            return p2
            except Exception:
                pass

    # 2. Legacy flat file: libraries/models/<raw> or <raw>.glb
    for cand_name in (raw, f"{raw}.glb", f"{raw}.gltf", f"{raw}.blend"):
        cand = os.path.realpath(os.path.join(models_dir, cand_name))
        if _is_within_dir(cand, models_dir) and os.path.isfile(cand):
            return cand

    raise Blender3DError("MODEL_NOT_FOUND", f"3D asset '{raw}' not found in {models_dir}.")


def register_3d_asset(
    slug: str,
    *,
    name: Optional[str] = None,
    glb_path: Optional[str] = None,
    blend_path: Optional[str] = None,
    source_path: Optional[str] = None,
    preview_path: Optional[str] = None,
    tags: Optional[List[str]] = None,
    dimensions: Optional[Dict[str, Any]] = None,
    palette: Optional[Dict[str, str]] = None,
    license_str: str = "studio-internal",
    default_style: str = "paper-collage-3d",
    models_dir: str = MODELS_LIB_DIR,
) -> Dict[str, Any]:
    """Create or update a manifest-backed 3D asset folder under libraries/models/<slug>/."""
    s = str(slug or "").strip().lower()
    if not _SLUG_RE.match(s):
        raise Blender3DError("INVALID_3D_SPEC", f"Invalid asset slug '{slug}'. Use lowercase letters, digits, _ or -.")
    if default_style not in VALID_STYLES:
        raise Blender3DError("INVALID_3D_SPEC", f"default_style must be one of {VALID_STYLES}.")

    asset_dir = os.path.join(models_dir, s)
    os.makedirs(asset_dir, exist_ok=True)
    files: Dict[str, str] = {}

    def _copy_if(src: Optional[str], key: str, dest_name: str) -> None:
        if not src:
            return
        if not os.path.isfile(src):
            raise Blender3DError("MODEL_NOT_FOUND", f"Source file for '{key}' not found: {src}")
        dest = os.path.join(asset_dir, dest_name)
        if os.path.realpath(src) != os.path.realpath(dest):
            shutil.copy2(src, dest)
        files[key] = f"{s}/{dest_name}"

    _copy_if(glb_path, "glb", f"{s}.glb")
    _copy_if(blend_path, "blend", f"{s}.blend")
    if source_path:
        ext = os.path.splitext(source_path)[1].lower() or ".sculta"
        _copy_if(source_path, "source", f"{s}{ext}")
    _copy_if(preview_path, "preview", "preview.png")

    # Preserve existing files when updating manifest metadata only
    manifest_path = os.path.join(asset_dir, "manifest.json")
    existing: Dict[str, Any] = {}
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                existing = json.load(fh)
        except Exception:
            existing = {}

    merged_files = dict(existing.get("files") or {})
    merged_files.update(files)

    manifest = {
        "slug": s,
        "name": (name or existing.get("name") or s.replace("_", " ").replace("-", " ").title()).strip(),
        "tags": list(tags) if tags is not None else list(existing.get("tags") or []),
        "dimensions": dict(dimensions) if dimensions is not None else dict(existing.get("dimensions") or {}),
        "palette": dict(palette) if palette is not None else dict(existing.get("palette") or PAPER_COLLAGE_PALETTE),
        "default_style": default_style,
        "license": license_str,
        "files": merged_files,
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    }
    manifest.setdefault("created_at", existing.get("created_at") or manifest["updated_at"])

    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    manifest["layout"] = "manifest"
    manifest["dir"] = asset_dir
    return manifest


def validate_3d_spec(
    spec: Dict[str, Any],
    *,
    models_dir: str = MODELS_LIB_DIR,
    textures_dir: str = TEXTURES_LIB_DIR,
) -> Dict[str, Any]:
    """Validate a 3D render request spec without executing a render."""
    errors: List[Dict[str, str]] = []
    if not isinstance(spec, dict):
        return {"ok": False, "errors": [_err("spec", "Spec must be a JSON object.")]}

    _check_unknown_fields(spec, ALLOWED_TOP_LEVEL_FIELDS, "", errors)

    engine = str(spec.get("engine") or "three").strip().lower()
    if engine not in VALID_ENGINES:
        errors.append(_err("engine", f"engine must be one of {list(VALID_ENGINES)}."))

    blender_engine = str(spec.get("blender_engine") or "eevee").strip().lower()
    if blender_engine not in VALID_BLENDER_ENGINES:
        errors.append(_err("blender_engine", f"blender_engine must be one of {list(VALID_BLENDER_ENGINES)}."))

    style = str(spec.get("style") or "paper-collage-3d").strip().lower()
    if style not in VALID_STYLES:
        errors.append(_err("style", f"style must be one of {list(VALID_STYLES)}."))

    camera_preset = str(spec.get("camera_preset") or "turntable").strip().lower()
    if camera_preset not in VALID_CAMERA_PRESETS:
        errors.append(_err("camera_preset", f"camera_preset must be one of {list(VALID_CAMERA_PRESETS)}."))

    output_mode = str(spec.get("output_mode") or "overlay").strip().lower()
    if output_mode not in VALID_OUTPUT_MODES:
        errors.append(_err("output_mode", f"output_mode must be one of {list(VALID_OUTPUT_MODES)}."))

    fps = spec.get("fps", DEFAULT_FPS)
    try:
        fps_i = int(fps)
        if fps_i < 12 or fps_i > 60:
            raise ValueError("fps out of range")
    except Exception:
        fps_i = DEFAULT_FPS
        errors.append(_err("fps", "fps must be an integer between 12 and 60."))

    dur = spec.get("duration_sec", 3.0)
    try:
        dur_f = float(dur)
        if dur_f <= 0.1 or dur_f > 60.0:
            raise ValueError("duration out of range")
    except Exception:
        errors.append(_err("duration_sec", "duration_sec must be between 0.1 and 60.0."))

    visual = _resolve_visual_options(
        spec,
        style=style if style in VALID_STYLES else "paper-collage-3d",
        output_mode=output_mode if output_mode in VALID_OUTPUT_MODES else "overlay",
        camera_preset=camera_preset if camera_preset in VALID_CAMERA_PRESETS else "turntable",
        textures_dir=textures_dir,
        errors=errors,
    )
    camera_preset = visual["camera"]["preset"]

    model_ref = str(spec.get("model") or spec.get("modelUrl") or "").strip()
    objects_raw = spec.get("objects") if isinstance(spec.get("objects"), list) else []
    has_blender_script = bool(str(spec.get("blender_script") or "").strip())
    has_sculta_code = bool(str(spec.get("sculta_code") or "").strip())
    resolved_model = None
    resolved_objects: List[Dict[str, Any]] = []

    if has_sculta_code and resolve_sculta_bin() is None:
        errors.append(_err("sculta_code", "Sculta CLI binary not found for sculta_code compilation.", code="SCULTA_NOT_FOUND"))

    if objects_raw:
        for idx, obj_item in enumerate(objects_raw):
            if not isinstance(obj_item, dict) or not str(obj_item.get("model") or "").strip():
                errors.append(_err(f"objects[{idx}].model", f"objects[{idx}].model is required."))
                continue
            try:
                mp = resolve_asset_model_path(str(obj_item["model"]), prefer_blend=(engine == "blender"), models_dir=models_dir)
                resolved_objects.append({**obj_item, "model_path": mp})
            except Blender3DError as exc:
                errors.append(_err(f"objects[{idx}].model", exc.message, code=exc.code))
    elif model_ref:
        try:
            resolved_model = resolve_asset_model_path(model_ref, prefer_blend=(engine == "blender"), models_dir=models_dir)
        except Blender3DError as exc:
            errors.append(_err("model", exc.message, code=exc.code))
    elif not has_blender_script and not has_sculta_code:
        errors.append(_err("model", "Provide one of: model, objects[], sculta_code, or blender_script."))

    if (has_blender_script or objects_raw or spec.get("camera_keyframes") or spec.get("object_anim")) and engine != "blender":
        errors.append(_err("engine", "objects[], camera_keyframes[], object_anim[], and blender_script require engine='blender'."))

    if engine == "blender" and resolve_blender_bin() is None:
        errors.append(_err("engine", "Blender executable not found (checked REELS_BLENDER_BIN, PATH, ~/.local/bin/blender).", code="BLENDER_NOT_FOUND"))

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "resolved": {
            "engine": engine,
            "blender_engine": blender_engine,
            "style": style,
            "camera_preset": camera_preset,
            "output_mode": output_mode,
            "fps": fps_i,
            "model_path": resolved_model,
            "objects": resolved_objects,
            "blender_bin": resolve_blender_bin() if engine == "blender" else None,
            "sculta_bin": resolve_sculta_bin(),
            "background": visual["background"],
            "ground": visual["ground"],
            "materials": visual["materials"],
            "lighting": visual["lighting"],
            "ink_edges": visual["ink_edges"],
            "camera": visual["camera"],
            "post": visual["post"],
        },
    }


def _classify_blender_failure(stderr: str, stdout: str, rc: int) -> Blender3DError:
    blob = f"{stderr}\n{stdout}".lower()
    if any(k in blob for k in ("out of memory", "cuda error: out of memory", "optix", "vram", "failed to allocate")):
        if "out of memory" in blob or "failed to allocate" in blob:
            return Blender3DError("BLENDER_VRAM_OOM", f"Blender ran out of GPU VRAM (exit {rc}).")
    tail = (stderr or stdout or "").strip()[-600:]
    return Blender3DError("BLENDER_RENDER_FAILED", f"Blender exited with code {rc}: {tail}")


def render_blender_scene(
    model_ref: str = "",
    out_path: str = "",
    *,
    blender_engine: str = "eevee",
    style: str = "paper-collage-3d",
    camera_preset: str = "turntable",
    camera_keyframes: Optional[List[Dict[str, Any]]] = None,
    object_anim: Optional[List[Dict[str, Any]]] = None,
    objects: Optional[List[Dict[str, Any]]] = None,
    blender_script: Optional[str] = None,
    output_mode: str = "overlay",
    width: int = 1080,
    height: int = 1920,
    fps: int = DEFAULT_FPS,
    duration_sec: float = 3.0,
    samples: Optional[int] = None,
    accent: str = "hot_red",
    background: Optional[Dict[str, Any]] = None,
    ground: Optional[Dict[str, Any]] = None,
    materials: Optional[Dict[str, Any]] = None,
    lighting: Optional[Dict[str, Any]] = None,
    ink_edges: Optional[Dict[str, Any]] = None,
    camera: Optional[Dict[str, Any]] = None,
    post: Optional[Dict[str, Any]] = None,
    timeout_sec: int = 300,
    models_dir: str = MODELS_LIB_DIR,
    textures_dir: str = TEXTURES_LIB_DIR,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Render a hero 3D scene via headless Blender 5.x into .mov (alpha) or .mp4 (broll).

    Supports single `model_ref`, multi-object `objects[]`, custom `camera_keyframes[]`,
    `object_anim[]` (`location`/`rotation`/`scale`/`spin`/`explode`), structured visual
    options (`background`, `ground`, `materials`, `lighting`, `ink_edges`, `camera`),
    and full custom `blender_script` (`bpy`). Fails loudly with structured Blender3DError codes.
    """
    blender_bin = resolve_blender_bin()
    if not blender_bin:
        raise Blender3DError(
            "BLENDER_NOT_FOUND",
            "Blender binary not found. Set REELS_BLENDER_BIN or install Blender at ~/.local/bin/blender.",
        )

    if not os.path.isfile(BLENDER_WORKER_SCRIPT):
        raise Blender3DError("BLENDER_RENDER_FAILED", f"Missing Blender worker script: {BLENDER_WORKER_SCRIPT}")

    resolved_objects: List[Dict[str, Any]] = []
    model_path = ""
    if objects:
        for obj_item in objects:
            mp = obj_item.get("model_path") or resolve_asset_model_path(str(obj_item.get("model") or ""), prefer_blend=True, models_dir=models_dir)
            resolved_objects.append({**obj_item, "model_path": mp})
    elif model_ref:
        model_path = resolve_asset_model_path(model_ref, prefer_blend=True, models_dir=models_dir)
    elif not (blender_script and str(blender_script).strip()):
        raise Blender3DError("INVALID_3D_SPEC", "Provide model_ref, objects[], or blender_script.")

    mode = str(output_mode or "overlay").strip().lower()
    if mode not in VALID_OUTPUT_MODES:
        raise Blender3DError("INVALID_3D_SPEC", f"output_mode must be one of {VALID_OUTPUT_MODES}.")

    # Resolve & validate structured visual options (background, ground, materials, lighting, ink_edges, camera)
    vis_errs: List[Dict[str, str]] = []
    visual = _resolve_visual_options(
        {
            "accent": accent,
            "background": background,
            "ground": ground,
            "materials": materials,
            "lighting": lighting,
            "ink_edges": ink_edges,
            "camera": camera,
            "post": post,
        },
        style=style,
        output_mode=mode,
        camera_preset=camera_preset,
        textures_dir=textures_dir,
        errors=vis_errs,
    )
    if vis_errs:
        raise Blender3DError(vis_errs[0]["code"], vis_errs[0]["message"])

    transparent = visual["background"]["mode"] == "transparent"
    camera_preset = visual["camera"]["preset"]
    fps_i = max(12, min(60, int(fps)))
    dur_f = max(0.2, float(duration_sec))
    out_abs = os.path.abspath(out_path)
    # Ensure container supports alpha when background.mode == "transparent"
    if transparent and out_abs.lower().endswith(".mp4"):
        out_abs = os.path.splitext(out_abs)[0] + ".mov"
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    still_sheet_path = os.path.splitext(out_abs)[0] + "_sheet.png"

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="reels_blender_") as tmp_dir:
        frames_dir = os.path.join(tmp_dir, "frames")
        os.makedirs(frames_dir, exist_ok=True)
        spec_path = os.path.join(tmp_dir, "spec.json")
        spec_payload = {
            "model_path": model_path,
            "objects": resolved_objects,
            "frames_dir": frames_dir,
            "engine": blender_engine,
            "style": style,
            "camera_preset": camera_preset,
            "camera_keyframes": list(camera_keyframes) if camera_keyframes else None,
            "object_anim": list(object_anim) if object_anim else [],
            "blender_script": str(blender_script or ""),
            "transparent": transparent,
            "width": int(width),
            "height": int(height),
            "fps": fps_i,
            "duration_sec": dur_f,
            "samples": samples if samples is not None else (16 if blender_engine != "cycles" else 32),
            "accent": accent,
            "background": visual["background"],
            "ground": visual["ground"],
            "materials": visual["materials"],
            "lighting": visual["lighting"],
            "ink_edges": visual["ink_edges"],
            "camera": visual["camera"],
            "post": visual["post"],
        }
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump(spec_payload, fh, indent=2)

        if on_progress:
            on_progress(10, "blender_render", f"Launching Blender ({blender_engine}, {fps_i}fps)")

        cmd = [
            blender_bin,
            "--background",
            "--factory-startup",
            "--python", BLENDER_WORKER_SCRIPT,
            "--",
            "--spec", spec_path,
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=max(30, int(timeout_sec)),
            )
        except subprocess.TimeoutExpired as exc:
            raise Blender3DError("BLENDER_TIMEOUT", f"Blender render exceeded {timeout_sec}s timeout.") from exc

        if proc.returncode != 0:
            raise _classify_blender_failure(proc.stderr or "", proc.stdout or "", proc.returncode)

        frames = sorted(f for f in os.listdir(frames_dir) if f.startswith("frame_") and f.endswith(".png"))
        if not frames:
            raise Blender3DError("BLENDER_RENDER_FAILED", "Blender produced no PNG frames.")

        if on_progress:
            on_progress(75, "encoding", f"Encoding {len(frames)} frames with FFmpeg")

        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        pattern = os.path.join(frames_dir, "frame_%04d.png")
        if transparent:
            ff_cmd = [
                ffmpeg, "-y",
                "-framerate", str(fps_i),
                "-i", pattern,
                "-c:v", "prores_ks",
                "-profile:v", "4444",
                "-pix_fmt", "yuva444p10le",
                "-vendor", "apl0",
                out_abs,
            ]
        else:
            ff_cmd = [
                ffmpeg, "-y",
                "-framerate", str(fps_i),
                "-i", pattern,
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-an",
                out_abs,
            ]
        ff = subprocess.run(ff_cmd, capture_output=True, text=True, timeout=180)
        if ff.returncode != 0 or not os.path.isfile(out_abs):
            raise Blender3DError("BLENDER_RENDER_FAILED", f"FFmpeg encode failed: {(ff.stderr or ff.stdout)[-500:]}")

        # Build a lightweight phone-size 4-panel still sheet for quick visual inspection
        still_sheet_out: Optional[str] = None
        try:
            n = len(frames)
            picks = [frames[min(n - 1, int(round(i * (n - 1) / 3.0)))] for i in range(4)]
            inputs: List[str] = []
            for p in picks:
                inputs.extend(["-i", os.path.join(frames_dir, p)])
            tile_w = 270
            filter_c = (
                f"[0:v]scale={tile_w}:-2[a];[1:v]scale={tile_w}:-2[b];"
                f"[2:v]scale={tile_w}:-2[c];[3:v]scale={tile_w}:-2[d];"
                f"[a][b][c][d]hstack=inputs=4[v]"
            )
            sh = subprocess.run(
                [ffmpeg, "-y", *inputs, "-filter_complex", filter_c, "-map", "[v]", "-frames:v", "1", still_sheet_path],
                capture_output=True, text=True, timeout=60,
            )
            if sh.returncode == 0 and os.path.isfile(still_sheet_path):
                still_sheet_out = still_sheet_path
        except Exception:
            still_sheet_out = None

    alpha_info: Optional[Dict[str, Any]] = None
    if transparent:
        alpha_info = overlay_renderer.verify_overlay_alpha(out_abs)

    if on_progress:
        on_progress(100, "done", "3D Blender render complete")

    return {
        "ok": True,
        "renderer": "blender",
        "blender_engine": blender_engine,
        "style": style,
        "camera_preset": camera_preset,
        "output_mode": mode,
        "model_path": model_path,
        "output_path": out_abs,
        "still_sheet_path": still_sheet_out,
        "width": int(width),
        "height": int(height),
        "fps": fps_i,
        "duration_sec": dur_f,
        "frames": len(frames),
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "alpha": alpha_info,
        "background": {k: v for k, v in visual["background"].items() if k != "texture_path"},
        "ground": visual["ground"],
        "materials": {k: v for k, v in visual["materials"].items() if k != "texture_path"},
        "lighting": visual["lighting"],
        "ink_edges": visual["ink_edges"],
        "camera": visual["camera"],
        "post": visual["post"],
    }


def get_3d_guide() -> Dict[str, Any]:
    """Return the complete agent/developer guide for the 3D Creations Lane (Sculta + Three.js + Blender)."""
    return {
        "ok": True,
        "name": "Reels Studio 3D Creations Lane",
        "default_fps": DEFAULT_FPS,
        "blender_bin": resolve_blender_bin(),
        "endpoints": {
            "guide": "GET /reels/api/3d/guide (MCP: get_3d_guide)",
            "list_assets": "GET /reels/api/3d/assets (MCP: list_3d_assets)",
            "register_asset": "POST /reels/api/3d/assets (MCP: register_3d_asset)",
            "validate": "POST /reels/api/3d/validate (MCP: validate_3d_spec)",
            "render": "POST /reels/api/3d/render (MCP: render_3d_scene)",
        },
        "two_tier_policy": {
            "default_fast": "engine='three' -> Sculta .glb -> chrome_lane Three.js (no GPU VRAM lock, transparent ProRes 4444 .mov or VP9 .webm alpha overlay).",
            "hero_opt_in": "engine='blender' -> Sculta .glb/.blend -> Blender 5.x headless (EEVEE default, CYCLES CUDA/OptiX opt-in), queued on 'gpu' lane holding gpu_vram_lock.",
            "failure_policy": "Fail loudly with structured Blender3DError codes — never silently fall back from Blender to Three.js.",
        },
        "valid_values": {
            "engines": list(VALID_ENGINES),
            "blender_engines": list(VALID_BLENDER_ENGINES),
            "styles": list(VALID_STYLES),
            "camera_presets": list(VALID_CAMERA_PRESETS),
            "output_modes": list(VALID_OUTPUT_MODES),
            "background_modes": list(VALID_BACKGROUND_MODES),
            "gradient_directions": list(VALID_GRADIENT_DIRECTIONS),
            "ground_modes": list(VALID_GROUND_MODES),
            "lighting_presets": list(VALID_LIGHTING_PRESETS),
            "light_types": list(VALID_LIGHT_TYPES),
            "easings": list(VALID_EASINGS),
            "formats": {"reel": "1080x1920 (9:16)", "long": "1920x1080 (16:9)"},
        },
        "render_options": {
            "design_freedom": "Presets are optional starting points. Every field is individually overridable and explicit agent values always win. style='none' renders with original GLB materials untouched, transparent background, neutral lighting, no outlines, and no grain/vignette unless explicitly requested.",
            "strict_validation": "Unknown top-level or nested fields, out-of-range values, invalid hex colors, and unknown texture_asset_id values are rejected loudly with INVALID_3D_SPEC naming the offending field.",
            "background": {
                "mode": {"enum": list(VALID_BACKGROUND_MODES), "default": "transparent (style='none'/overlay) | newsprint (paper-collage-3d broll)"},
                "color": {"type": "hex #RRGGBB", "default": "#121418 (none) | #E8DEC8 (paper-collage-3d)"},
                "color_end": {"type": "hex #RRGGBB", "default": "#1A1816", "note": "Used when mode='gradient'."},
                "gradient_direction": {"enum": list(VALID_GRADIENT_DIRECTIONS), "default": "vertical"},
                "texture_asset_id": {"type": "string | null", "default": None, "note": "Registered texture/HDRI ID under libraries/textures/<id>/ only; required for mode='image_asset' or 'hdri_asset'. No URLs or paths."},
                "environment_strength": {"range": [0.0, 10.0], "default": 0.15, "note": "Environment lighting intensity separate from background visibility."},
                "grain": {"range": [0.0, 1.0], "default": 0.0, "note": "Explicit opt-in only; never baked into a preset."},
                "vignette": {"range": [0.0, 1.0], "default": 0.0, "note": "Explicit opt-in only; never baked into a preset."},
            },
            "ground": {
                "enabled": {"type": "boolean", "default": True},
                "mode": {"enum": list(VALID_GROUND_MODES), "default": "none (style='none') | shadow_catcher (transparent) | paper_plane (opaque)"},
                "color": {"type": "hex #RRGGBB", "default": "#1C1E24 (none) | matches background.color (paper-collage-3d)"},
                "offset_z": {"range": [-5.0, 5.0], "default": 0.0},
                "roughness": {"range": [0.0, 1.0], "default": 0.92},
                "shadow_strength": {"range": [0.0, 1.0], "default": 0.45},
                "shadow_softness": {"range": [0.0, 1.0], "default": 0.6},
                "contact_shadow_strength": {"range": [0.0, 1.0], "default": 0.0},
            },
            "materials": {
                "keep_original": {"type": "boolean", "default": True, "note": "Default True — never silently recolor GLB materials."},
                "override_palette": {"type": "boolean", "default": False, "note": "Opt-in legacy palette harmonization."},
                "overrides": {"type": "list[object]", "default": [], "fields": sorted(ALLOWED_MAT_OVERRIDE_FIELDS), "note": "Per-part or per-material override matched by `target` name."},
                "roughness": {"range": [0.0, 1.0], "default": None},
                "texture_asset_id": {"type": "string | null", "default": None},
                "texture_scale": {"range": [0.05, 20.0], "default": 1.0},
                "repeat": {"type": "[rx, ry]", "default": [1.0, 1.0]},
                "offset": {"type": "[ox, oy]", "default": [0.0, 0.0]},
                "bump_strength": {"range": [0.0, 2.0], "default": 0.0},
            },
            "lighting": {
                "preset": {"enum": list(VALID_LIGHTING_PRESETS), "default": "neutral (style='none') | paper_collage_key (paper-collage-3d)"},
                "key": {"fields": sorted(ALLOWED_LIGHT_FIELDS), "note": "type: sun|point|spot|area, position/direction [x,y,z], intensity 0..50, color #RRGGBB, shadow bool, shadow_softness 0..1."},
                "fill": {"fields": sorted(ALLOWED_LIGHT_FIELDS)},
                "rim": {"fields": sorted(ALLOWED_LIGHT_FIELDS), "default_enabled": False},
                "ambient": {"fields": ["intensity", "color"]},
                "environment_intensity": {"range": [0.0, 10.0], "default": 0.15},
            },
            "ink_edges": {
                "enabled": {"type": "boolean", "default": "False (style='none') | True (paper-collage-3d)"},
                "thickness_px": {"range": [0.0, 20.0], "default": 2.0},
                "color": {"type": "hex #RRGGBB", "default": "#1A1816"},
            },
            "post": {
                "grain": {"range": [0.0, 1.0], "default": 0.0},
                "vignette": {"range": [0.0, 1.0], "default": 0.0},
            },
            "camera": {
                "preset": {"enum": list(VALID_CAMERA_PRESETS), "default": "turntable"},
                "start_angle_deg": {"range": [-720.0, 720.0], "default": None},
                "end_angle_deg": {"range": [-720.0, 720.0], "default": None},
                "radius": {"range": [0.1, 50.0], "default": None},
                "distance_scale": {"range": [0.15, 5.0], "default": 1.0},
                "height": {"range": [-10.0, 10.0], "default": None},
                "target": {"type": "[x, y, z] | null", "default": None},
                "focal_length_mm": {"range": [12.0, 200.0], "default": 50.0},
                "fov_deg": {"range": [5.0, 120.0], "default": None},
                "easing": {"enum": list(VALID_EASINGS), "default": "linear (turntable) | ease_in_out (others)"},
                "fit_margin": {"range": [0.0, 1.5], "default": None, "note": "Automatic framing margin so subject fills the frame cleanly."},
            },
        },
        "textures": list_texture_assets(),
        "paper_collage_palette": {
            "hex": dict(PAPER_COLLAGE_PALETTE),
            "sculta_rgb": {
                "newsprint": [0.91, 0.87, 0.78],
                "ink_black": [0.10, 0.09, 0.09],
                "halftone": [0.56, 0.54, 0.51],
                "hot_red": [0.85, 0.22, 0.16],
                "mustard": [0.83, 0.62, 0.16],
            },
            "material_rule": "Matte finish (roughness 0.88..0.94, metallic 0.0..0.12), flat documentary lighting, ink-edge outline (#1A1816).",
        },
        "asset_library": {
            "root": "libraries/models/",
            "manifest_layout": "libraries/models/<slug>/{manifest.json, <slug>.glb, optional <slug>.sculta, optional <slug>.blend, optional preview.png}",
            "legacy_flat_support": "Flat libraries/models/*.glb files (e.g. brass_astrolabe.glb) remain supported.",
        },
        "sculta_workflow": [
            "1. Author parametric geometry in Sculta-Pipe (Z-up, watertight, meters) via sculta MCP `eval` with `scene=true` and `out=['.../libraries/models/<slug>/<slug>.glb', '.../preview.png']`.",
            "2. Run `sculta.inspect(lint=true)` to check watertightness and part interpenetration warnings.",
            "3. Optional: set `BLENDER_BIN=/home/mohamed/.local/bin/blender` in the Sculta MCP env if exporting `.blend` directly from Sculta (otherwise export `.glb`; Blender imports `.glb` directly).",
            "4. Save the script as `<slug>.sculta` and register with `register_3d_asset` / `POST /reels/api/3d/assets`.",
            "5. Validate with `validate_3d_spec` / `POST /reels/api/3d/validate`.",
            "6. Render with `render_3d_scene` / `POST /reels/api/3d/render` (default `engine='three'`, 60fps overlay; opt-in `engine='blender'` for hero `broll` MP4 or alpha `.mov`).",
        ],
        "sculta_example": (
            'plinth = box(0.95, 0.95, 0.16) | bevel("top_rim", 0.025, 2) | align_z0(0.0) | mat("newsprint_stone", color=(0.91, 0.87, 0.78), roughness=0.94)\n'
            'shaft = loft([(0.16, [(-0.24,-0.24),(0.24,-0.24),(0.24,0.24),(-0.24,0.24)]), (1.85, [(-0.15,-0.15),(0.15,-0.15),(0.15,0.15),(-0.15,0.15)])]) | bevel("all", 0.012, 1) | mat("newsprint_shaft", color=(0.91, 0.87, 0.78), roughness=0.94)\n'
            'capstone = loft([(1.85, [(-0.155,-0.155),(0.155,-0.155),(0.155,0.155),(-0.155,0.155)]), (2.18, [(-0.004,-0.004),(0.004,-0.004),(0.004,0.004),(-0.004,0.004)])]) | mat("hot_red_apex", color=(0.85, 0.22, 0.16), roughness=0.88)\n'
            'plinth\nshaft\ncapstone'
        ),
        "error_codes": [
            "BLENDER_NOT_FOUND",
            "BLENDER_VRAM_OOM",
            "BLENDER_TIMEOUT",
            "BLENDER_RENDER_FAILED",
            "MODEL_NOT_FOUND",
            "INVALID_3D_SPEC",
        ],
    }
