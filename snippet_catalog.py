"""
Fast in-memory Agent Snippet Catalog loader, Arabic/English semantic search engine,
and theme-ready recipe builder across all 1,135+ modular visual snippets.
"""

import copy
import json
import os
import re
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_PATH = os.path.join(BASE_DIR, "catalog", "agent-catalog.json")

_CACHE: Optional[Dict[str, Any]] = None
_BY_ID: Dict[str, Dict[str, Any]] = {}

# Arabic -> English visual concept expansion so Arabic queries match Remotion & Stickman tags cleanly
AR_CONCEPT_MAP: Dict[str, List[str]] = {
    "مخ": ["brain", "neuron", "network", "node", "science", "mind"],
    "دماغ": ["brain", "neuron", "network", "science", "mind", "cell"],
    "عقل": ["brain", "thinking", "mind", "overthinking", "science"],
    "خلايا": ["cell", "biology", "science", "microscope", "molecule", "network"],
    "خلية": ["cell", "biology", "science", "zoom"],
    "تثاؤب": ["yawn", "mirror", "contagion", "empathy", "brain", "crowd", "reaction"],
    "عدوى": ["contagion", "network", "spread", "mirror", "crowd", "ripple"],
    "مرآة": ["mirror", "reflection", "empathy", "neuron"],
    "أعصاب": ["neuron", "network", "signal", "graph", "pulse"],
    "جسم": ["anatomy", "biology", "health", "science", "cell"],
    "طب": ["medical", "health", "science", "protocol", "lab"],
    "ماء": ["water", "liquid", "wave", "ocean", "rain", "weather"],
    "محيط": ["ocean", "wave", "water", "liquid", "map"],
    "بحر": ["ocean", "wave", "water", "liquid"],
    "موج": ["wave", "liquid", "interference", "oscillation"],
    "تاريخ": ["timeline", "history", "era", "historical", "archive", "documentary"],
    "عصور": ["timeline", "era", "history", "ancient"],
    "زمن": ["timeline", "clock", "countdown", "timer"],
    "مقارنة": ["comparison", "versus", "split", "contrast", "scale"],
    "فرق": ["comparison", "split", "diff", "versus"],
    "نسبة": ["percent", "pie", "donut", "survey", "stat", "proportion", "ratio"],
    "إحصائية": ["stat", "data", "chart", "counter", "survey", "kpi"],
    "رسم": ["chart", "diagram", "infographic", "svg", "graph"],
    "بياني": ["chart", "area", "line", "bar", "pie", "donut"],
    "خريطة": ["map", "journey", "route", "travel", "geo"],
    "رحلة": ["journey", "map", "route", "path", "node"],
    "خطوات": ["steps", "process", "flow", "progress", "sequence"],
    "عملية": ["process", "flow", "pipeline", "explainer", "energy"],
    "تفاعل": ["reaction", "empathy", "teamwork", "social", "interaction"],
    "شخصية": ["stickman", "character", "person", "actor", "presenter"],
    "ستيكمان": ["stickman", "character", "whiteboard", "story"],
    "تفكير": ["thinking", "mind", "confused", "overthinking", "eureka"],
    "حيرة": ["confused", "crossroads", "question", "choice"],
    "اكتشاف": ["discovery", "eureka", "spotlight", "science"],
    "سؤال": ["hook", "question", "curiosity", "headline"],
    "هوك": ["hook", "intro", "headline", "title", "whip", "spotlight"],
    "بداية": ["intro", "opener", "hook", "title", "chapter"],
    "خاتمة": ["outro", "end", "cta", "subscribe", "endcard"],
    "اشتراك": ["subscribe", "cta", "endcard", "bell"],
    "نهاية": ["outro", "endcard", "credits"],
    "فلك": ["orbit", "planet", "starfield", "space", "astronomy"],
    "فضاء": ["space", "orbit", "starfield", "particle"],
    "كيمياء": ["molecule", "atom", "bond", "chemistry", "science"],
    "فيزياء": ["particle", "wave", "energy", "collision", "physics"],
    "طاقة": ["energy", "transfer", "wave", "pulse"],
    "حرارة": ["temperature", "heat", "gauge", "energy", "rock"],
    "صوت": ["sound", "audio", "wave", "waveform", "podcast"],
    "تقنية": ["tech", "code", "device", "dashboard", "matrix", "glitch"],
    "مال": ["money", "finance", "wealth", "growth", "pricing"],
    "اقتباس": ["quote", "testimonial", "editorial", "highlight"],
    "صور": ["photo", "gallery", "polaroid", "carousel", "stack"],
    "مؤثرات": ["vfx", "glitch", "particle", "light", "film", "bokeh"],
    "ثلاثي": ["3d", "isometric", "turntable", "card", "flip", "device"],
}


def _ensure_loaded() -> Dict[str, Any]:
    global _CACHE, _BY_ID
    if _CACHE is not None:
        return _CACHE
    if not os.path.isfile(CATALOG_PATH):
        raise FileNotFoundError(f"Catalog missing at {CATALOG_PATH}; run build_unified_catalog.py first.")
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    _CACHE = data
    _BY_ID = {item["id"]: item for item in (data.get("snippets") or [])}
    return _CACHE


def reload_catalog() -> Dict[str, Any]:
    global _CACHE
    _CACHE = None
    return _ensure_loaded()


def get_snippet(snippet_id: str) -> Optional[Dict[str, Any]]:
    _ensure_loaded()
    return _BY_ID.get(str(snippet_id or "").strip())


def has_snippet(snippet_id: str) -> bool:
    _ensure_loaded()
    return str(snippet_id or "").strip() in _BY_ID


def get_categories_summary(library: Optional[str] = None) -> Dict[str, Any]:
    data = _ensure_loaded()
    lib_filter = str(library or "").strip()
    cats = data.get("categories") or []
    if lib_filter:
        cats = [c for c in cats if c.get("library") == lib_filter]
    return {
        "total_snippets": data.get("total_snippets", 0),
        "libraries": data.get("libraries", {}),
        "categories": cats,
        "stickman_meta": data.get("stickman_meta", {}),
    }


ASPECT_ALIASES: Dict[str, str] = {
    "9:16": "vertical",
    "9x16": "vertical",
    "vertical": "vertical",
    "portrait": "vertical",
    "reel": "vertical",
    "reels": "vertical",
    "shorts": "vertical",
    "short": "vertical",
    "16:9": "wide",
    "16x9": "wide",
    "horizontal": "wide",
    "landscape": "wide",
    "wide": "wide",
    "long": "wide",
    "video": "wide",
}


def normalize_aspect(aspect: str) -> str:
    """Map 9:16/reel/shorts -> 'vertical' and 16:9/long/landscape -> 'wide'."""
    return ASPECT_ALIASES.get(str(aspect or "").strip().lower(), "")


def snippet_aspect_class(item: Any) -> str:
    """Classify a catalog item by the aspect it was authored for.

    Mirrors viedit/scripts/generate-snippet-aspect-map.mjs:
    responsive and unknown snippets are usable in either render.
    """
    if isinstance(item, str):
        _ensure_loaded()
        item = _BY_ID.get(item.strip())
    if not isinstance(item, dict):
        return "unknown"
    raw = str(item.get("native_resolution") or "").strip().lower()
    if not raw:
        return "unknown"
    if "responsive" in raw or " or " in raw:
        return "responsive"
    if raw.startswith("1080x1920"):
        return "vertical"
    if raw.startswith("1920x1080"):
        return "wide"
    return "unknown"


def aspect_compatible_class(aspect_class: str, aspect: str) -> bool:
    target = normalize_aspect(aspect)
    if not target:
        return True
    if aspect_class in ("responsive", "unknown"):
        return True
    return aspect_class == target


def is_aspect_compatible(item: Any, aspect: str) -> bool:
    return aspect_compatible_class(snippet_aspect_class(item), aspect)


def aspect_guidance(aspect: str) -> str:
    target = normalize_aspect(aspect)
    if target == "vertical":
        return (
            "9:16 reels may only use snippets authored at 1080x1920 or responsive "
            "templates. Use a vertical-native family (e.g. social-reels-*, ad-vertical-*, "
            "stories-interactive-*) or a responsive rve-* template, or render a "
            "Stickman-Studio / Motion-Copy scene as a brolls[]/hyperframes[] entry."
        )
    if target == "wide":
        return (
            "16:9 long videos may only use snippets authored at 1920x1080 or responsive "
            "templates. Use a wide-native Remotion family or a responsive rve-* template."
        )
    return "Aspect is not constrained; prefer snippets whose native_resolution matches the edit plan."


def find_aspect_mismatches(snippets: Any, aspect: str) -> List[Dict[str, Any]]:
    """Return snippets whose native aspect does not match the target aspect."""
    target = normalize_aspect(aspect)
    if not target or not isinstance(snippets, list):
        return []
    mismatches: List[Dict[str, Any]] = []
    for snippet in snippets:
        if not isinstance(snippet, dict):
            continue
        sid = str(snippet.get("snippetId") or "").strip()
        if not sid:
            continue
        item = get_snippet(sid)
        if not item:
            continue
        aspect_class = snippet_aspect_class(item)
        if aspect_compatible_class(aspect_class, target):
            continue
        mismatches.append({
            "snippetId": sid,
            "native_resolution": item.get("native_resolution"),
            "aspect_class": aspect_class,
        })
    return mismatches


def _expand_query_terms(q: str) -> List[str]:
    raw_tokens = [t for t in re.split(r"[\s,،+._/-]+", (q or "").strip().lower()) if len(t) >= 2]
    expanded: List[str] = []
    for tok in raw_tokens:
        expanded.append(tok)
        # Strip Arabic definite prefix "ال"
        bare = tok[2:] if tok.startswith("ال") and len(tok) > 3 else tok
        if bare != tok:
            expanded.append(bare)
        for ar_key, en_list in AR_CONCEPT_MAP.items():
            if tok == ar_key or bare == ar_key or ar_key in bare:
                expanded.extend(en_list)
    # Deduplicate preserving order
    out = []
    seen = set()
    for t in expanded:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def search_snippets(
    q: str = "",
    category: str = "",
    library: str = "",
    tags: Optional[List[str]] = None,
    limit: int = 24,
    aspect: str = "",
    include_incompatible: bool = False,
) -> Dict[str, Any]:
    data = _ensure_loaded()
    items = data.get("snippets") or []
    cat_f = str(category or "").strip().lower()
    lib_f = str(library or "").strip().lower()
    tag_f = [str(t).strip().lower() for t in (tags or []) if str(t).strip()]
    terms = _expand_query_terms(q)
    lim = max(1, min(100, int(limit or 24)))
    target = normalize_aspect(aspect)
    excluded_incompatible = 0

    scored = []
    for item in items:
        if lib_f and item.get("library", "").lower() != lib_f:
            continue
        if cat_f and cat_f not in item.get("category", "").lower():
            continue
        item_tags = [str(t).lower() for t in (item.get("tags") or [])]
        if tag_f and not all(any(tf in it for it in item_tags) for tf in tag_f):
            continue

        item_aspect = snippet_aspect_class(item)
        item_compatible = aspect_compatible_class(item_aspect, target)
        if target and not include_incompatible and not item_compatible:
            excluded_incompatible += 1
            continue

        if not terms:
            score = 1.0
        else:
            id_s = item["id"].lower()
            title_s = item.get("title", "").lower()
            cat_s = item.get("category", "").lower()
            desc_s = (item.get("description", "") + " " + item.get("visual_role", "")).lower()
            uses_s = " ".join(item.get("best_uses") or []).lower()
            tags_s = " ".join(item_tags)
            score = 0.0
            for term in terms:
                if term == id_s or term in id_s:
                    score += 8.0
                if term in title_s:
                    score += 6.0
                if term in cat_s:
                    score += 5.0
                if term in item_tags:
                    score += 5.5
                elif term in tags_s:
                    score += 3.0
                if term in desc_s:
                    score += 2.0
                if term in uses_s:
                    score += 1.5
            if score <= 0:
                continue
            # Slight diversification boost for RVE/Stickman when matching strongly
            if item.get("library") in ("rve_templates", "stickman_studio"):
                score += 0.35

        scored.append((score, item, item_aspect, item_compatible))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    results = []
    for sc, it, item_aspect, item_compatible in scored[:lim]:
        results.append({
            "id": it["id"],
            "library": it["library"],
            "render_mode": it["render_mode"],
            "title": it["title"],
            "category": it["category"],
            "tags": it.get("tags", []),
            "description": it.get("description", ""),
            "visual_role": it.get("visual_role", ""),
            "best_uses": it.get("best_uses", []),
            "modifiable_props": it.get("modifiable_props", []),
            "native_resolution": it.get("native_resolution"),
            "aspect_class": item_aspect,
            "aspect_compatible": item_compatible,
            "score": round(sc, 2),
        })

    return {
        "query": q,
        "expanded_terms": terms,
        "aspect": target or "any",
        "filters": {
            "category": category,
            "library": library,
            "tags": tag_f,
            "aspect": aspect or "",
            "include_incompatible": include_incompatible,
        },
        "excluded_incompatible": excluded_incompatible,
        "guidance": aspect_guidance(target) if target else "",
        "total_matches": len(scored),
        "returned": len(results),
        "results": results,
    }


def _theme_defaults(brand_theme: str) -> Dict[str, Any]:
    if brand_theme == "flow-cinematic":
        return {
            "stageMode": "dark-card",
            "palette": "dark-cinema",
            "font": "cairo",
            "stickman_style_pack": "s12_cinematic_noir",
            "motion_overlay_theme": "dark",
        }
    return {
        "stageMode": "parchment-card",
        "palette": "parchment",
        "font": "tajawal",
        "stickman_style_pack": "parchment_ink",
        "motion_overlay_theme": "editorial",
    }


def get_snippet_recipes(snippet_ids: List[str], brand_theme: str = "paper-3d-motion",
                        aspect: str = "") -> Dict[str, Any]:
    _ensure_loaded()
    th = _theme_defaults(brand_theme)
    target = normalize_aspect(aspect)
    recipes = []
    not_found = []
    incompatible = []

    for raw_id in snippet_ids:
        sid = str(raw_id or "").strip()
        if not sid:
            continue
        item = _BY_ID.get(sid)
        if not item:
            not_found.append(sid)
            continue

        dprops = copy.deepcopy(item.get("defaultProps") or {})
        rmode = item["render_mode"]
        aspect_class = snippet_aspect_class(item)
        compatible = aspect_compatible_class(aspect_class, target)
        if target and not compatible:
            incompatible.append(sid)

        if rmode == "native_snippet":
            if target and compatible:
                # Aspect-matched snippets fill the frame; no 16:9 card in a reel.
                st_mode = "fullscreen"
            elif item["library"] == "remotion_families":
                st_mode = "parchment-card" if brand_theme == "paper-3d-motion" else "dark-card"
            else:
                st_mode = "cutout-floating" if brand_theme == "paper-3d-motion" else "fullscreen"

            if item["library"] == "remotion_families":
                dprops["paletteName"] = th["palette"]
            elif st_mode == "fullscreen":
                # Responsive templates sit on the parchment instead of a dark plate.
                dprops.setdefault("transparent", brand_theme == "paper-3d-motion")

            example: Dict[str, Any] = {
                "snippetId": sid,
                "startSec": 0.0,
                "endSec": 5.0,
                "layer": "below-captions",
                "placement": "center",
                "stageMode": st_mode,
                "palette": th["palette"],
                "font": th["font"],
                "props": dprops,
            }
            if st_mode == "fullscreen":
                example["content_note"] = (
                    "Fullscreen snippets take copy through props "
                    "(headline/subline/title). stageKicker/stageTitle are card-only."
                )
            else:
                example["stageKicker"] = "عنوان فرعي اختياري"
                example["stageTitle"] = "عنوان عربي اختياري فوق القصاصة"

            plan_fragment = {
                "target_array": "snippets[]",
                "example": example,
            }
        elif rmode == "procedural_scene":
            eng = item.get("engine") or item["library"]
            preset = (
                dprops.get("template_key")
                if eng == "stickman_studio"
                else sid[3:] if sid.startswith("mc-")
                else sid[4:] if sid.startswith("vfx-")
                else sid
            )
            plan_fragment = {
                "target_array": "brolls[]" if eng == "stickman_studio" else "hyperframes[]",
                "render_call": {
                    "endpoint": "POST /reels/api/{reel_id}/scenes/render (or MCP render_procedural_scene)",
                    "body": {
                        "scene_id": f"{sid.replace('-', '_')}_scene",
                        "engine": eng,
                        "preset_or_template": preset,
                        "duration_sec": 5.0,
                        "params": {
                            **dprops,
                            **({"style_pack": th["stickman_style_pack"]} if eng == "stickman_studio" else {}),
                        },
                    },
                },
            }
        else:
            # viedit_core motionOverlays[]
            plan_fragment = {
                "target_array": "motionOverlays[]",
                "example": {
                    "template": dprops.get("template", sid.replace("core-", "")),
                    "startSec": 0.0,
                    "endSec": 5.0,
                    "layer": "background" if sid in ("core-grid-bg", "core-bokeh-bg") else "below-captions",
                    "placement": "center",
                    "theme": th["motion_overlay_theme"],
                    "font": th["font"],
                    "title": "عنوان المشهد",
                },
            }

        recipe = {
            **item,
            "brand_theme": brand_theme,
            "aspect": target or "any",
            "aspect_class": aspect_class,
            "aspect_compatible": compatible,
            "plan_usage": plan_fragment,
        }
        if target and not compatible:
            recipe["aspect_warning"] = (
                f"{sid} is {item.get('native_resolution')} and cannot be rendered in a "
                f"{'9:16' if target == 'vertical' else '16:9'} output. "
                + aspect_guidance(target)
            )
        recipes.append(recipe)

    return {
        "brand_theme": brand_theme,
        "aspect": target or "any",
        "count": len(recipes),
        "not_found": not_found,
        "incompatible": incompatible,
        "guidance": aspect_guidance(target) if target else "",
        "recipes": recipes,
    }
