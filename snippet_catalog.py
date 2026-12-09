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
) -> Dict[str, Any]:
    data = _ensure_loaded()
    items = data.get("snippets") or []
    cat_f = str(category or "").strip().lower()
    lib_f = str(library or "").strip().lower()
    tag_f = [str(t).strip().lower() for t in (tags or []) if str(t).strip()]
    terms = _expand_query_terms(q)
    lim = max(1, min(100, int(limit or 24)))

    scored = []
    for item in items:
        if lib_f and item.get("library", "").lower() != lib_f:
            continue
        if cat_f and cat_f not in item.get("category", "").lower():
            continue
        item_tags = [str(t).lower() for t in (item.get("tags") or [])]
        if tag_f and not all(any(tf in it for it in item_tags) for tf in tag_f):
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

        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    results = []
    for sc, it in scored[:lim]:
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
            "score": round(sc, 2),
        })

    return {
        "query": q,
        "expanded_terms": terms,
        "filters": {"category": category, "library": library, "tags": tag_f},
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


def get_snippet_recipes(snippet_ids: List[str], brand_theme: str = "paper-3d-motion") -> Dict[str, Any]:
    _ensure_loaded()
    th = _theme_defaults(brand_theme)
    recipes = []
    not_found = []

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

        if rmode == "native_snippet":
            if item["library"] == "remotion_families":
                dprops["paletteName"] = th["palette"]
                st_mode = "parchment-card" if brand_theme == "paper-3d-motion" else "dark-card"
            else:
                dprops["transparent"] = True
                st_mode = "cutout-floating" if brand_theme == "paper-3d-motion" else "fullscreen"
            plan_fragment = {
                "target_array": "snippets[]",
                "example": {
                    "snippetId": sid,
                    "startSec": 0.0,
                    "endSec": 5.0,
                    "layer": "below-captions",
                    "placement": "center",
                    "stageMode": st_mode,
                    "palette": th["palette"],
                    "font": th["font"],
                    "stageKicker": "عنوان فرعي اختياري",
                    "stageTitle": "عنوان عربي اختياري فوق القصاصة",
                    "props": dprops,
                },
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

        recipes.append({
            **item,
            "brand_theme": brand_theme,
            "plan_usage": plan_fragment,
        })

    return {
        "brand_theme": brand_theme,
        "count": len(recipes),
        "not_found": not_found,
        "recipes": recipes,
    }
