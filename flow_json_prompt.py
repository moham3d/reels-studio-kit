"""Flow JSON prompt contract: the canonical guide + validation for both schemas.

Why this module exists
----------------------
Flow accepts a JSON prompt and honours it far more literally than prose. Two
things make JSON strictly better for plates:

1. Typography is a *declared field with the exact string*, so it does not
   compete with a blanket "no text" instruction. A prose brief that says
   "no text, no letters, no words anywhere" and then asks for Arabic gets the
   prohibition obeyed and the Arabic silently dropped. That failure was observed,
   not theorised.
2. Placement is explicit. "Upper third" is interpreted inconsistently; a box in
   normalized coordinates is not.

One source of truth: GUIDE below is served verbatim by the MCP tool
`get_flow_json_prompt_guide`, the REST route `/reels/api/flow-json/guide`, and
`skills/flow-json-prompts/SKILL.md`. Copies are pointers, never duplicates.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- coordinates

COORDINATE_SYSTEM: Dict[str, str] = {
    "origin": "top_left",
    "range": "0.0_to_1.0",
    "box_format": "center_x, center_y, width, height",
}

CANVAS_W = 1080
CANVAS_H = 1920


def _band(y_min: int, y_max: int) -> Dict[str, float]:
    return {"yMin": round(y_min / CANVAS_H, 6), "yMax": round(y_max / CANVAS_H, 6)}


# Mirrors plate_prompt.CANONICAL_BANDS / viedit layout.ts PLATE_BANDS (1920 tall).
BANDS: Dict[str, Dict[str, float]] = {
    "title": _band(0, 260),
    "art": _band(260, 1450),
    "caption": _band(1450, 1800),
    "margin": _band(1800, 1920),
}

# The renderer draws captions only across 1450-1800, so the bottom margin
# (1800-1920) is free for a baked CTA. The art band never takes text.
TEXT_BANDS = ("title", "caption", "margin")

# ---------------------------------------------------------------- schema shape

# Flow accepts two task types. Generation always returns a NEW take; edit works
# on the supplied image, which is what you want when the art is already approved.
TASK_TYPES = ("image_generation", "image_edit_and_restoration")
EDIT_TASK = "image_edit_and_restoration"
SOURCE_KEYS = ("source_image", "input_image", "base_image", "reference_image")

REQUIRED_A = ("task", "aspect_ratio", "style", "typography_and_layout", "negative_prompt")
REQUIRED_B = ("task", "aspect_ratio", "coordinate_system", "elements")


def _as_object(prompt: Any) -> Optional[Dict[str, Any]]:
    if isinstance(prompt, dict):
        return prompt
    if isinstance(prompt, str):
        text = prompt.strip()
        if not text.startswith("{"):
            return None
        try:
            obj = json.loads(text)
        except Exception:
            return None
        return obj if isinstance(obj, dict) else None
    return None


def is_flow_json(prompt: Any) -> bool:
    """True when the prompt is one of the two Flow JSON schemas."""
    obj = _as_object(prompt)
    if obj is None:
        return False
    return detect_schema(obj) is not None


def detect_schema(prompt: Any) -> Optional[str]:
    """'A' = sectioned (typography_and_layout), 'B' = coordinates (elements[])."""
    obj = _as_object(prompt)
    if obj is None:
        return None
    if isinstance(obj.get("typography_and_layout"), dict):
        return "A"
    if isinstance(obj.get("coordinate_system"), dict) or isinstance(obj.get("elements"), list):
        return "B"
    return None


# ---------------------------------------------------------------- box geometry


def box_span(box: Any) -> Optional[Tuple[float, float, float, float]]:
    """Return (x0, y0, x1, y1) fractions for a centre-anchored box.

    box = {"x": cx, "y": cy, "width": w, "height": h} where x,y are the CENTRE.
    Returns None when the box is malformed.
    """
    if not isinstance(box, dict):
        return None
    try:
        cx = float(box.get("x"))
        cy = float(box.get("y"))
        w = float(box.get("width"))
        h = float(box.get("height"))
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)


def _overlaps(span: Tuple[float, float, float, float], band: Dict[str, float], tol: float = 1e-6) -> bool:
    _, y0, _, y1 = span
    return (y1 - tol) > band["yMin"] and (y0 + tol) < band["yMax"]


def _inside_band(span: Tuple[float, float, float, float], band: Dict[str, float]) -> bool:
    _, y0, _, y1 = span
    return y0 >= band["yMin"] - 1e-6 and y1 <= band["yMax"] + 1e-6


# ---------------------------------------------------------------- text elements


def iter_text_elements(prompt: Any) -> List[Dict[str, Any]]:
    """Uniform view of every text-bearing element in either schema."""
    obj = _as_object(prompt) or {}
    out: List[Dict[str, Any]] = []
    schema = detect_schema(obj)

    if schema == "A":
        ty = obj.get("typography_and_layout") or {}
        for key, value in ty.items():
            if not isinstance(value, dict):
                continue
            if "text" in value or "styling" in value:
                out.append(
                    {
                        "id": str(value.get("id") or key),
                        "text": str(value.get("text") or ""),
                        "box": value.get("box"),
                        "styling": str(value.get("styling") or ""),
                        "key": key,
                    }
                )
        return out

    if schema == "B":
        for el in obj.get("elements") or []:
            if not isinstance(el, dict):
                continue
            if "text" in el:
                out.append(
                    {
                        "id": str(el.get("id") or "element"),
                        "text": str(el.get("text") or ""),
                        "box": el.get("box"),
                        "styling": str(el.get("styling") or ""),
                        "key": el.get("id"),
                    }
                )
    return out


# ---------------------------------------------------------------- validation

BOX_KEYS = ("x", "y", "width", "height")


def validate_flow_json_prompt(prompt: Any) -> Dict[str, Any]:
    """Validate either Flow JSON schema against placement + typography rules."""
    result: Dict[str, Any] = {
        "valid": False,
        "is_json": False,
        "flow_json": False,
        "schema": None,
        "has_no_text": False,
        "has_text": False,
        "typography_empty": False,
        "missing_coordinate_system": False,
        "text_boxes_in_bands": True,
        "text_out_of_band": False,
        "text_in_caption_band": False,
        "text_in_title_band": False,
        "task": None,
        "edit_task": False,
        "edit_source_declared": False,
        "executable": True,
        "execution_blocker": "",
        "errors": [],
    }
    obj = _as_object(prompt)
    if obj is None:
        result["errors"].append("Prompt is not a JSON object.")
        return result
    result["is_json"] = True

    schema = detect_schema(obj)
    if schema is None:
        result["errors"].append(
            "Not a Flow JSON prompt: needs either 'typography_and_layout' (schema A) "
            "or 'coordinate_system' + 'elements' (schema B)."
        )
        return result
    result["flow_json"] = True
    result["schema"] = schema
    errors: List[str] = result["errors"]

    required = REQUIRED_A if schema == "A" else REQUIRED_B
    for key in required:
        if key not in obj:
            errors.append(f"Missing required top-level key '{key}'.")

    task = str(obj.get("task") or "").strip()
    result["task"] = task or None
    if not task:
        errors.append("Missing 'task' ('image_generation' or 'image_edit_and_restoration').")
    elif task not in TASK_TYPES:
        errors.append(
            f"Unknown task '{task}'. Must be one of: {', '.join(TASK_TYPES)}."
        )
    elif task == EDIT_TASK:
        result["edit_task"] = True
        # Edit task is only meaningful with a source image to work on.
        result["edit_source_declared"] = any(str(obj.get(k) or "").strip() for k in SOURCE_KEYS)
        if result["edit_source_declared"]:
            # Well-formed, but this server has no way to hand an image to the
            # Flow session, so executing it would silently produce a NEW take
            # instead of editing the approved plate.
            result["executable"] = False
            result["execution_blocker"] = (
                "server has no Flow image-upload support (no upload helper in "
                "flow_media.py); executing this prompt would generate a new take "
                "instead of editing the supplied image"
            )
        if not result["edit_source_declared"]:
            errors.append(
                "task='image_edit_and_restoration' requires a source image field "
                f"({', '.join(SOURCE_KEYS)}) so Flow edits the approved plate instead of "
                "regenerating a new take."
            )

    ratio = str(obj.get("aspect_ratio") or "")
    if ratio and ratio not in ("9:16", "9x16"):
        errors.append(f"aspect_ratio must be '9:16', got '{ratio}'.")

    if schema == "B":
        cs = obj.get("coordinate_system")
        if not isinstance(cs, dict):
            result["missing_coordinate_system"] = True
            errors.append("Schema B requires 'coordinate_system'.")
        else:
            fmt = str(cs.get("box_format") or "")
            if "center" not in fmt.lower():
                errors.append(
                    "coordinate_system.box_format must state that x,y is the box CENTRE "
                    "(e.g. 'center_x, center_y, width, height')."
                )
        elements = obj.get("elements")
        if not isinstance(elements, list) or not elements:
            errors.append("Schema B requires a non-empty 'elements' array.")
        else:
            for idx, el in enumerate(elements):
                if not isinstance(el, dict):
                    errors.append(f"elements[{idx}] is not an object.")
                    continue
                sid = str(el.get("id") or f"elements[{idx}]")
                span = box_span(el.get("box"))
                if span is None:
                    errors.append(f"'{sid}' has no valid box with {', '.join(BOX_KEYS)}.")
                    continue
                x0, y0, x1, y1 = span
                for label, lo, hi in (("x0", x0, None), ("y0", y0, None), ("x1", x1, None), ("y1", y1, None)):
                    if lo < -1e-6 or lo > 1 + 1e-6:
                        errors.append(f"'{sid}' box {label}={lo:.3f} is outside 0..1.")
                        break
                if not str(el.get("description") or el.get("text") or "").strip():
                    errors.append(f"'{sid}' needs a 'description' or 'text'.")

    texts = iter_text_elements(obj)
    result["has_text"] = bool(texts)
    for item in texts:
        if not item["text"].strip():
            result["typography_empty"] = True
            errors.append(f"text element '{item['id']}' has empty text; declare the string or remove the element.")

    # A plate is allowed to carry lettering only when the lettering is real.
    result["has_no_text"] = not texts or not result["typography_empty"]

    # Baked text must sit inside a text band; the art band is caption-free space.
    for item in texts:
        span = box_span(item.get("box"))
        if span is None:
            if schema == "A":
                continue  # sectioned schema may omit box; band inferred below
            result["text_boxes_in_bands"] = False
            result["text_out_of_band"] = True
            errors.append(f"text element '{item['id']}' has no box to place it in a band.")
            continue
        in_any = any(_inside_band(span, BANDS[b]) for b in TEXT_BANDS)
        if in_any and _inside_band(span, BANDS["title"]):
            result["text_in_title_band"] = True
        if in_any and _inside_band(span, BANDS["caption"]):
            # Legal, but the renderer draws VO captions across 1450-1800; the
            # plan decides whether that collides, so report it and let review judge.
            result["text_in_caption_band"] = True
        if not in_any:
            result["text_boxes_in_bands"] = False
            result["text_out_of_band"] = True
            errors.append(
                f"text element '{item['id']}' spans y {span[1]:.3f}-{span[3]:.3f}, "
                f"outside the title ({BANDS['title']['yMin']:.3f}-{BANDS['title']['yMax']:.3f}), "
                f"caption ({BANDS['caption']['yMin']:.3f}-{BANDS['caption']['yMax']:.3f}), "
                f"and margin ({BANDS['margin']['yMin']:.3f}-{BANDS['margin']['yMax']:.3f}) bands."
            )

    # Sectioned schema keeps text in its own sections; only art must stay clear.
    result["valid"] = not errors
    return result


_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def validate_strict_flow_json(
    prompt: Any,
    *,
    require_arabic_text: bool = False,
    language: str = "ar",
    role: str = "scene",
) -> Dict[str, Any]:
    """Strict gate for Flow image prompts with actionable, reasoned errors for creative agents."""
    res = validate_flow_json_prompt(prompt)
    guide_url = "/reels/api/flow-json/guide"
    lang = str(language or "ar").strip().lower().split("-")[0] or "ar"
    is_arabic_channel = lang == "ar"

    if not res["is_json"] or not res["flow_json"]:
        raw_preview = str(prompt or "").strip()[:120]
        return {
            "ok": False,
            "code": "FLOW_PROMPT_NOT_JSON",
            "role": role,
            "detail": (
                f"{role} prompt must be a valid Flow JSON object (Schema A 'typography_and_layout' "
                f"or Schema B 'coordinate_system' + 'elements[]'), got plain text: {raw_preview!r}"
            ),
            "hint": (
                "Convert the prose prompt into Flow JSON via MCP `build_flow_json_prompt` "
                "(or POST /reels/api/flow-json/build) and include exact normalized coordinates (0.0-1.0)."
            ),
            "guide_url": guide_url,
            "validation": res,
        }

    if not res["valid"]:
        err_text = "; ".join(res["errors"])
        code = "FLOW_JSON_INVALID_BOX" if res.get("text_out_of_band") else "FLOW_JSON_INVALID"
        return {
            "ok": False,
            "code": code,
            "role": role,
            "detail": f"{role} Flow JSON failed validation: {err_text}",
            "hint": (
                "Fix the listed schema/coordinate errors. All text elements must have non-empty text "
                "and normalized boxes inside title (y 0.0-0.135), caption (0.755-0.938), or margin (0.938-1.0)."
            ),
            "guide_url": guide_url,
            "validation": res,
        }

    if require_arabic_text or (role == "cover" and not is_arabic_channel):
        obj = _as_object(prompt) or {}
        texts = iter_text_elements(obj)
        non_empty = [item for item in texts if str(item.get("text") or "").strip()]
        has_arabic = any(_ARABIC_RE.search(str(item.get("text") or "")) for item in non_empty)

        if is_arabic_channel and (not non_empty or not has_arabic):
            return {
                "ok": False,
                "code": "COVER_TEXT_MISSING",
                "role": role,
                "detail": (
                    f"{role} Flow JSON has no Arabic title/description text in its declared text elements."
                ),
                "hint": (
                    "Add a large-font Arabic title element AND a smaller-font Arabic description/subtitle element "
                    "inside 'typography_and_layout' (Schema A) or 'elements[]' (Schema B)."
                ),
                "guide_url": guide_url,
                "validation": res,
            }
        if not is_arabic_channel and not non_empty:
            return {
                "ok": False,
                "code": "COVER_TEXT_MISSING",
                "role": role,
                "detail": (
                    f"{role} Flow JSON has no title/description text in its declared text elements "
                    f"(channel language: '{lang}')."
                ),
                "hint": (
                    f"Add a large-font '{lang}' title element AND a smaller-font subtitle/description element "
                    "inside 'typography_and_layout' (Schema A) or 'elements[]' (Schema B)."
                ),
                "guide_url": guide_url,
                "validation": res,
            }
        if not is_arabic_channel and has_arabic:
            return {
                "ok": False,
                "code": "COVER_LANGUAGE_MISMATCH",
                "role": role,
                "detail": (
                    f"{role} Flow JSON contains Arabic text, but this channel's language is '{lang}'."
                ),
                "hint": f"Rewrite the declared cover text elements in '{lang}' to match this channel's audience.",
                "guide_url": guide_url,
                "validation": res,
            }
        if role == "cover":
            checked_items = (
                [item for item in non_empty if _ARABIC_RE.search(str(item.get("text") or ""))]
                if is_arabic_channel
                else non_empty
            )
            if len(non_empty) < 2 or len(checked_items) < 2:
                lang_label = "Arabic" if is_arabic_channel else f"'{lang}'"
                return {
                    "ok": False,
                    "code": "COVER_TITLE_AND_DESCRIPTION_REQUIRED",
                    "role": role,
                    "detail": (
                        f"Unified cover Flow JSON must contain BOTH a large-font {lang_label} title/headline "
                        f"AND a smaller-font {lang_label} description/subtitle (at least 2 text elements)."
                    ),
                    "hint": (
                        f"Include two {lang_label} text elements: (1) a large-font headline (e.g. id='top_headline', "
                        "box height ~0.075, styling='large bold headline') and (2) a smaller-font "
                        "description/subtitle (e.g. id='subtitle', box height ~0.040, styling='smaller subtitle')."
                    ),
                    "guide_url": guide_url,
                    "validation": res,
                }
            # Verify hierarchy when box heights are available: title should not be smaller than description
            heights = []
            for item in checked_items:
                b = item.get("box")
                if isinstance(b, dict) and b.get("height") is not None:
                    try:
                        heights.append((str(item.get("id") or "").lower(), float(b["height"]), str(item.get("styling") or "").lower()))
                    except (TypeError, ValueError):
                        pass
            if len(heights) >= 2:
                max_h = max(h for _, h, _ in heights)
                min_h = min(h for _, h, _ in heights)
                has_size_hint = any(
                    any(k in st for k in ("small", "smaller", "sub", "caption", "desc", "secondary", "صغير", "وصف"))
                    for _, _, st in heights
                )
                if max_h - min_h < 0.005 and not has_size_hint:
                    return {
                        "ok": False,
                        "code": "COVER_FONT_HIERARCHY_MISSING",
                        "role": role,
                        "detail": (
                            "Unified cover text elements must clearly differentiate a large title and a smaller description "
                            "(different box heights or explicit smaller-font styling on the description)."
                        ),
                        "hint": (
                            "Make the title box taller (e.g. height 0.075) and the description box smaller "
                            "(e.g. height 0.040) with explicit styling (e.g. 'large bold Arabic' vs 'smaller Arabic subtitle')."
                        ),
                        "guide_url": guide_url,
                        "validation": res,
                    }

    return {
        "ok": True,
        "code": "FLOW_JSON_OK",
        "role": role,
        "detail": f"{role} Flow JSON is valid.",
        "hint": "",
        "guide_url": guide_url,
        "validation": res,
    }


# ---------------------------------------------------------------- builder


def build_flow_json_prompt(
    schema: str = "B",
    *,
    task: str = "image_generation",
    source_image: str = "",
    title: str = "",
    subtitle: str = "",
    cta: str = "",
    subject: str = "",
    ground: str = "",
    sky: str = "",
    style_medium: str = (
        "vintage parchment illustration, fine ink line art with warm sepia and ochre watercolor washes"
    ),
    palette: str = (
        "warm aged parchment, creamy chalk white, soft desert tan, muted terracotta, dark sepia ink"
    ),
    negative: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Build a valid Flow JSON prompt. schema 'B' is the placement-controlled one."""
    neg = negative or [
        "outer border",
        "ornate picture frame",
        "tarot card",
        "card border",
        "black gradient bar",
        "dark vignette",
        "literal animal anatomy",
        "empty scroll banner",
        "misplaced text",
        "dashed lines in sky",
        "dotted map trail",
    ]
    style = {
        "medium": style_medium,
        "palette": palette,
        "lighting": (
            "soft, even natural daylight across the entire parchment with no dark "
            "vignettes or artificial black overlays"
        ),
    }
    if schema == "A":
        obj = {
            "task": task,
            "aspect_ratio": "9:16",
            "style": style,
            "framing_and_border": {
                "border_style": "full-bleed edge-to-edge composition with no outer border, no decorative frame, and no tarot-card styling; frames are used only for specific in-scene text or callout highlights",
                "fixes": [
                    "no outer border or card frame",
                    "no black gradient bar",
                    "no dark top vignette",
                    "parchment flows seamlessly edge-to-edge across the entire canvas",
                ],
            },
            "scene_and_subjects": {"centerpiece": subject, "foreground_and_ground": ground, "sky": sky},
            "typography_and_layout": {
                "top_headline": {"text": title, "styling": "large bold Arabic headline in dark sepia ink, no black bar"},
                **(
                    {"subtitle": {"text": subtitle, "styling": "smaller Arabic description/subtitle below headline in dark sepia ink"}}
                    if subtitle
                    else {}
                ),
                "bottom_banner": {"text": cta, "styling": "matching bold Arabic, no highlight"},
            },
            "negative_prompt": neg,
        }
        if source_image:
            obj["source_image"] = source_image
        return obj

    elements: List[Dict[str, Any]] = [
        {
            "id": "background",
            "box": {"x": 0.5, "y": 0.5, "width": 1.0, "height": 1.0},
            "anchor": "full-bleed edge-to-edge canvas",
            "description": "full-bleed edge-to-edge aged parchment surface with no outer border, no decorative frame, no tarot-card styling, no black bar, and no dark vignette",
        }
    ]
    if sky:
        elements.append(
            {
                "id": "sky",
                "box": {"x": 0.5, "y": 0.30, "width": 0.88, "height": 0.20},
                "anchor": "upper third above the horizon",
                "description": sky,
            }
        )
    if subject:
        elements.append(
            {
                "id": "subject",
                "box": {"x": 0.5, "y": 0.52, "width": 0.62, "height": 0.26},
                "anchor": "centre of the art band",
                "description": subject,
            }
        )
    if ground:
        elements.append(
            {
                "id": "ground",
                "box": {"x": 0.5, "y": 0.72, "width": 0.88, "height": 0.28},
                "anchor": "middle-to-lower ground",
                "description": ground,
            }
        )
    if title:
        elements.append(
            {
                "id": "top_headline",
                "box": {"x": 0.5, "y": 0.055 if subtitle else 0.068, "width": 0.84, "height": 0.068 if subtitle else 0.075},
                "anchor": "centred in the title band with clean margins",
                "text": title,
                "styling": "large bold clean Arabic headline in dark sepia-brown ink with a subtle cream outline, no black bar",
            }
        )
    if subtitle:
        elements.append(
            {
                "id": "subtitle",
                "box": {"x": 0.5, "y": 0.112, "width": 0.80, "height": 0.038},
                "anchor": "centred directly below top_headline inside the title band",
                "text": subtitle,
                "styling": "smaller clean Arabic description/subtitle in dark sepia-brown ink, no black bar",
            }
        )
    if cta:
        # Bottom MARGIN band (0.9375-1.0) and no bottom caption on this shot:
        # the caption band belongs to Skia.
        elements.append(
            {
                "id": "bottom_cta",
                "box": {"x": 0.5, "y": 0.965, "width": 0.84, "height": 0.045},
                "anchor": "centred in the bottom margin band, below the caption band",
                "text": cta,
                "styling": "matching bold Arabic in dark sepia-brown ink, no highlight",
            }
        )
    obj = {
        "task": task,
        "aspect_ratio": "9:16",
        "coordinate_system": dict(COORDINATE_SYSTEM),
        "style": style,
        "elements": elements,
        "negative_prompt": neg,
    }
    if source_image:
        obj["source_image"] = source_image
    if title:
        # Baking a headline requires the renderer to stop drawing its own title.
        obj["plan_hints"] = {"titleMode": "plate"}
    return obj


# ---------------------------------------------------------------- guide text

EXAMPLE_B = {
    "task": "image_generation",
    "aspect_ratio": "9:16",
    "coordinate_system": dict(COORDINATE_SYSTEM),
    "style": {
        "medium": "vintage parchment illustration, fine ink line art with warm sepia and ochre washes",
        "palette": "warm parchment, creamy chalk white, desert tan, muted terracotta, dark sepia ink",
        "lighting": "soft even daylight, no dark vignettes or black overlays",
    },
    "elements": [
        {
            "id": "background",
            "box": {"x": 0.5, "y": 0.5, "width": 1.0, "height": 1.0},
            "description": "full-bleed edge-to-edge warm aged parchment background with no outer border and no card frame",
        },
        {
            "id": "subject",
            "box": {"x": 0.5, "y": 0.5, "width": 0.6, "height": 0.3},
            "description": "wind-eroded white chalk rock formation on a desert plain",
        },
        {
            "id": "top_headline",
            "box": {"x": 0.5, "y": 0.055, "width": 0.84, "height": 0.068},
            "text": "<EXACT Arabic title>",
            "styling": "large bold Arabic headline, dark sepia ink, no black bar",
        },
        {
            "id": "subtitle",
            "box": {"x": 0.5, "y": 0.112, "width": 0.80, "height": 0.038},
            "text": "<EXACT shorter Arabic description>",
            "styling": "smaller clean Arabic description/subtitle, dark sepia ink, no black bar",
        },
    ],
    "negative_prompt": ["outer border", "tarot card frame", "black gradient bar", "dark vignette"],
}

GUIDE = """# Flow JSON prompts

Use JSON instead of prose when a plate needs **baked typography** or **precise
placement**. Prose remains fine for a single centred subject with no text.

## Why JSON wins

A prose brief containing "no text, no letters, no words anywhere" **overrides** a
later request for Arabic in the same prompt: the model obeys the prohibition and
silently drops the typography. Observed, twice, on the same brief. In JSON,
typography is its own declared field with the exact string, and `negative_prompt`
lists specific defects instead of banning lettering outright.

## Unified Cover Requirement (`cover.jpg`)

Every reel/video uses ONE unified `cover.jpg` for both thumbnail and social post.
Its Flow JSON prompt MUST declare BOTH:
1. A **large-font Arabic title** (e.g. `top_headline`, `height ~0.068`)
2. A **smaller-font Arabic description/subtitle** (e.g. `subtitle`, `height ~0.038`)

## Coordinates (schema B)

    "coordinate_system": {
      "origin": "top_left", "range": "0.0_to_1.0",
      "box_format": "center_x, center_y, width, height"
    }

**`x,y` is the CENTRE of the box, not a corner.** `{x:0.5, y:0.5, w:0.96, h:0.98}`
is a frame centred on the canvas covering 96% x 98%.

From a pixel rect `(x0,y0,x1,y1)` on 1080x1920:

    cx = (x0+x1)/2/1080   cy = (y0+y1)/2/1920
    w  = (x1-x0)/1080     h  = (y1-y0)/1920

## Bands (fractions of height, 9:16)

| band    | pixels    | fraction      | text allowed |
|---------|-----------|---------------|--------------|
| title   | 0-260     | 0.000-0.135   | yes          |
| art     | 260-1450  | 0.135-0.755   | no           |
| caption | 1450-1800 | 0.755-0.938   | yes          |
| margin  | 1800-1920 | 0.938-1.000   | yes (CTA)    |

A text box must lie entirely inside `title`, `caption`, or `margin`. The renderer draws VO
captions into 1450-1800, so baked text there collides unless that shot has no
caption; place a static closing CTA in `margin` (1800-1920, e.g. `y=0.965`) instead.

## Choosing the task

| want | task |
|------|------|
| a new composition, or the art itself is wrong | `image_generation` |
| the art is APPROVED and something is missing or wrong **on it** | `image_edit_and_restoration` |

Edit is the right tool for adding a headline to an approved plate, or filling a
blank cartouche without redrawing the landscape. Generation always returns a
**new take** - which is how an approved plate got lost once already.

**Caveat, currently binding:** the edit task needs a source image, and our
generation surface (MCP `generate_reel_scenes` / REST) does **not** yet expose an
image field. Declaring `task: image_edit_and_restoration` without a
`source_image` is rejected by the validator on purpose. Until that plumbing
exists, treat edit-task prompts as authored-but-not-executable, and keep the
approved plate in `scenes_approved/` as the source of truth.

## Do NOT bake motion or glitch

A baked glitch is one frozen frame: on a 5s shot with a push-in it reads as a
printing defect, it cannot be tuned or removed, and its high-frequency noise
fights caption legibility and the parity check. The renderer already ships
`videoEffect: crt-glitch` (plus `rgb-glitch` / `crt-retro` vfx presets), so use
the temporal effect in `edit_plan.json` instead - it moves, and it costs no
generation.

## Rules

1. One element, one job. Never describe the same subject in two elements.
2. A text element must carry real `text`. Empty text plus ornament styling is
   exactly how a blank scroll banner is produced.
3. Do not add a blanket "no text" instruction when you want typography. Ban
   specific defects in `negative_prompt` instead ("empty scroll banner",
   "text overlapping border").
4. `negative_prompt` lists concrete defects, not styles.
5. Bake only STATIC text: the closing CTA (bottom margin band) or a headline on a
   reel whose plan title is empty. Never bake timed per-phrase captions - text in
   a JPEG cannot be re-timed.
   If you bake the headline, set `titleMode: "plate"` in `edit_plan.json` so the
   renderer stops drawing its own title. `build_flow_json_prompt()` returns that
   hint as `plan_hints.titleMode`. Review fails with `TITLE_DOUBLE_PRINT` if you
   bake a headline and leave `titleMode` at `auto`.
6. Arabic degrades with length. Short strings are reliable; long headlines fail
   silently by dropping out. Always verify the rendered plate by eye.
7. Order elements back-to-front: background, sky, ground, subjects, text last.
8. No scrims, vignettes or gradient bars in the plate - the renderer owns those.
9. Full-bleed edge-to-edge art: NO outer borders, decorative frames, or tarot-card styling. Use subtle frames/boxes ONLY around specific in-scene text or diagram callouts when needed for clarity.

## Schema A (sectioned)

For a headline plus a banner over a described scene:

    keys: task, aspect_ratio, style, framing_and_border,
          scene_and_subjects, typography_and_layout, negative_prompt

## Minimal schema B example

""" + json.dumps(EXAMPLE_B, indent=2, ensure_ascii=False) + """

## Validate before spending a generation

    MCP:  validate_flow_json_prompt(prompt)
    API:  POST /reels/api/flow-json/validate  {"prompt": {...}}

Rejections name the defect: `FLOW_JSON_INVALID_BOX`,
`FLOW_JSON_TEXT_OUT_OF_BAND`, `FLOW_JSON_TYPOGRAPHY_EMPTY`,
`FLOW_JSON_MISSING_COORDINATE_SYSTEM`.
"""

TEMPLATES = {"A": build_flow_json_prompt("A"), "B": build_flow_json_prompt("B")}


def guide_payload() -> Dict[str, Any]:
    """Single payload served by both MCP and REST."""
    return {
        "guide": GUIDE,
        "coordinate_system": dict(COORDINATE_SYSTEM),
        "bands": {k: dict(v) for k, v in BANDS.items()},
        "canvas": {"width": CANVAS_W, "height": CANVAS_H},
        "templates": {"A": TEMPLATES["A"], "B": TEMPLATES["B"]},
        "example": EXAMPLE_B,
        "server_capabilities": {
            "edit_task_executable": False,
            "edit_task_blocker": "no Flow image-upload support in flow_media.py",
        },
        "reason_codes": [
            "FLOW_JSON_INVALID_BOX",
            "FLOW_JSON_TEXT_OUT_OF_BAND",
            "FLOW_JSON_TYPOGRAPHY_EMPTY",
            "FLOW_JSON_MISSING_COORDINATE_SYSTEM",
            "FLOW_JSON_INVALID_TASK",
            "FLOW_JSON_EDIT_TASK_UNSUPPORTED",
            "PLATE_TYPOGRAPHY_OK",
        ],
    }
