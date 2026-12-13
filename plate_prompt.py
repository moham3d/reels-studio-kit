"""JSON plate prompt schema, builder, and validator for text-free scene plates.

Every scene plate prompt must be a JSON object (not prose) for a 1080x1920
canvas with three reserved bands (title, art, caption) plus a plain bottom
margin, explicit pixel centre/bbox object placement, and an explicit no-text
field stating there are no letters, ribbons, banners, or captions.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
# Mirrors PLATE_BANDS.maxLineWidth in viedit/src/skia/layout.ts; asserted equal by tests.
MAX_LINE_WIDTH_PX = 940.0

CANONICAL_BANDS: Dict[str, Dict[str, Any]] = {
    "title": {"y_min": 0, "y_max": 260, "plain": True},
    "art": {"y_min": 260, "y_max": 1450},
    "caption": {"y_min": 1450, "y_max": 1800, "plain": True},
    "bottom_margin": {"y_min": 1800, "y_max": 1920, "plain": True},
}

DEFAULT_NO_TEXT_CLAUSE = (
    "No text, no letters, no words, no numbers, no ribbons, "
    "no banners, no captions, no labels anywhere in the image."
)

_NO_TEXT_RE = re.compile(
    r"\bno[\s_-]*(text|letters|words|typography|writing)\b",
    re.IGNORECASE,
)


def parse_plate_prompt(prompt: Any) -> Optional[Dict[str, Any]]:
    """Return a dict if ``prompt`` is a JSON object (dict or JSON string), else None."""
    if isinstance(prompt, dict):
        return prompt
    if isinstance(prompt, str):
        raw = prompt.strip()
        if not raw.startswith("{"):
            return None
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _as_int(value: Any) -> Optional[int]:
    """Coerce a JSON number/string to int, returning None instead of raising."""
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _band_bounds(band_val: Any) -> Optional[Tuple[int, int]]:
    """Extract (y_min, y_max) from dict or [y_min, y_max] list."""
    if isinstance(band_val, (list, tuple)) and len(band_val) >= 2:
        try:
            return int(band_val[0]), int(band_val[1])
        except (TypeError, ValueError):
            return None
    if isinstance(band_val, dict):
        y_min = band_val.get("y_min", band_val.get("yMin", band_val.get("top")))
        y_max = band_val.get("y_max", band_val.get("yMax", band_val.get("bottom")))
        if y_min is not None and y_max is not None:
            try:
                return int(y_min), int(y_max)
            except (TypeError, ValueError):
                return None
        y_pair = band_val.get("y")
        if isinstance(y_pair, (list, tuple)) and len(y_pair) >= 2:
            try:
                return int(y_pair[0]), int(y_pair[1])
            except (TypeError, ValueError):
                return None
    return None


def has_no_text_clause(obj: Dict[str, Any]) -> bool:
    """Return True iff the JSON prompt has its own non-empty no-text field."""
    for key in ("no_text", "noText", "no_text_clause", "noTextClause"):
        if key not in obj:
            continue
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return bool(_NO_TEXT_RE.search(val)) or "no " in val.lower()
        if isinstance(val, dict):
            text = json.dumps(val, ensure_ascii=False)
            return bool(_NO_TEXT_RE.search(text)) or val.get("enabled") is True
        if isinstance(val, list) and val:
            text = " ".join(str(x) for x in val)
            return bool(_NO_TEXT_RE.search(text))
    return False


def validate_plate_prompt(prompt: Any) -> Dict[str, Any]:
    """Validate a scene plate prompt against the JSON + bands + no-text contract.

    Two contracts are accepted:
      * legacy band schema: canvas 1080x1920 + reserved bands + no_text field
      * Flow JSON (schema A sectioned / schema B coordinates): placement is
        explicit and typography is a declared field, so "no_text" is not
        required - intentional lettering satisfies the intent.
    """
    import flow_json_prompt as _fj

    fj = _fj.validate_flow_json_prompt(prompt)
    if fj.get("flow_json"):
        return {
            "valid": fj["valid"],
            "is_json": True,
            "has_no_text": fj["has_no_text"],
            "has_canvas": True,
            "has_bands": fj["text_boxes_in_bands"],
            "errors": fj["errors"],
            "flow_json": True,
            "flow_schema": fj["schema"],
            "text_out_of_band": fj["text_out_of_band"],
            "text_in_title_band": fj.get("text_in_title_band", False),
            "text_in_caption_band": fj.get("text_in_caption_band", False),
            "typography_empty": fj["typography_empty"],
            "missing_coordinate_system": fj["missing_coordinate_system"],
        }

    obj = parse_plate_prompt(prompt)
    if obj is None:
        return {
            "valid": False,
            "is_json": False,
            "has_no_text": False,
            "has_canvas": False,
            "has_bands": False,
            "errors": ["Scene prompt must be a JSON object, not prose."],
        }

    errors: List[str] = []
    no_text_ok = has_no_text_clause(obj)
    if not no_text_ok:
        errors.append("Scene prompt is missing the dedicated 'no_text' field.")

    canvas = obj.get("canvas")
    canvas_w = _as_int(canvas.get("width")) if isinstance(canvas, dict) else None
    canvas_h = _as_int(canvas.get("height")) if isinstance(canvas, dict) else None
    canvas_ok = canvas_w == CANVAS_WIDTH and canvas_h == CANVAS_HEIGHT
    if not canvas_ok:
        errors.append(f"Scene prompt 'canvas' must be {CANVAS_WIDTH}x{CANVAS_HEIGHT}.")

    bands = obj.get("bands") or obj.get("reserved_bands")
    bands_ok = True
    if not isinstance(bands, dict):
        bands_ok = False
        errors.append("Scene prompt is missing 'bands' with title, art, and caption bands.")
    else:
        expected = {
            "title": (0, 260),
            "art": (260, 1450),
            "caption": (1450, 1800),
        }
        for bname, exp_bounds in expected.items():
            got = _band_bounds(bands.get(bname))
            if got != exp_bounds:
                bands_ok = False
                errors.append(f"Band '{bname}' must be y {exp_bounds[0]}-{exp_bounds[1]}.")
        if "bottom_margin" in bands:
            got_bm = _band_bounds(bands.get("bottom_margin"))
            if got_bm != (1800, 1920):
                bands_ok = False
                errors.append("Band 'bottom_margin' must be y 1800-1920.")

    return {
        "valid": no_text_ok and canvas_ok and bands_ok,
        "is_json": True,
        "has_no_text": no_text_ok,
        "has_canvas": canvas_ok,
        "has_bands": bands_ok,
        "errors": errors,
    }


def build_plate_prompt(
    subject: str,
    *,
    objects: Optional[List[Dict[str, Any]]] = None,
    style: Optional[str] = None,
    background: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a compliant 1080x1920 JSON plate prompt with reserved bands and no-text clause."""
    clean_subject = re.sub(r"\s+", " ", str(subject or "")).strip() or "Scientific specimen illustration"
    return {
        "canvas": {"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT},
        "bands": {
            "title": {"y_min": 0, "y_max": 260, "plain": True},
            "art": {"y_min": 260, "y_max": 1450},
            "caption": {"y_min": 1450, "y_max": 1800, "plain": True},
            "bottom_margin": {"y_min": 1800, "y_max": 1920, "plain": True},
        },
        "no_text": DEFAULT_NO_TEXT_CLAUSE,
        "style": style or (
            "Pen-and-ink line art with warm watercolor washes on aged parchment, "
            "clean uncluttered title, caption, and bottom margin bands"
        ),
        "background": background or "Plain aged parchment paper in reserved title, caption, and bottom margin bands",
        "objects": objects if objects is not None else [
            {
                "name": clean_subject,
                "centre": [540, 855],
                "bbox": [140, 320, 940, 1390],
            }
        ],
    }


def serialize_plate_prompt(prompt: Any) -> str:
    """Serialize a dict or string prompt cleanly for Google Flow input."""
    obj = parse_plate_prompt(prompt)
    if obj is not None:
        return json.dumps(obj, ensure_ascii=False, indent=2)
    return str(prompt or "").strip()
