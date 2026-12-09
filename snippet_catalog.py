"""Skia-only snippet catalog for Reels Studio API, MCP & /reels/catalog UI."""

from collections import Counter
from typing import Any, Dict, List, Optional, Set

SKIA_SNIPPETS: List[Dict[str, Any]] = [
    {"id": "core-bar-chart", "name": "Bar Chart", "category": "charts", "library": "core", "aspect": "both"},
    {"id": "core-donut-chart", "name": "Donut Chart", "category": "charts", "library": "core", "aspect": "both"},
    {"id": "core-explainer-flow", "name": "Explainer Flow", "category": "diagrams", "library": "core", "aspect": "both"},
    {"id": "core-funnel-chart", "name": "Funnel Chart", "category": "charts", "library": "core", "aspect": "both"},
    {"id": "core-progress-steps", "name": "Progress Steps", "category": "lists", "library": "core", "aspect": "both"},
    {"id": "core-quote-highlight", "name": "Quote Highlight", "category": "quotes", "library": "core", "aspect": "both"},
    {"id": "core-stat-counter", "name": "Stat Counter", "category": "stats", "library": "core", "aspect": "both"},
    {"id": "core-timeline-era", "name": "Timeline Era", "category": "timelines", "library": "core", "aspect": "both"},
    {"id": "dataviz-donut-kpi", "name": "Donut KPI", "category": "charts", "library": "dataviz", "aspect": "both"},
    {"id": "rve-animated-list", "name": "Animated List", "category": "lists", "library": "rve", "aspect": "both"},
    {"id": "rve-animated-text", "name": "Animated Text", "category": "titles", "library": "rve", "aspect": "both"},
    {"id": "rve-bokeh-circles", "name": "Bokeh Circles", "category": "backgrounds", "library": "rve", "aspect": "both"},
    {"id": "rve-chapter-title", "name": "Chapter Title", "category": "titles", "library": "rve", "aspect": "both"},
    {"id": "rve-chart-animation", "name": "Chart Animation", "category": "charts", "library": "rve", "aspect": "both"},
    {"id": "rve-circular-progress", "name": "Circular Progress", "category": "stats", "library": "rve", "aspect": "both"},
    {"id": "rve-comparison-chart", "name": "Comparison Chart", "category": "charts", "library": "rve", "aspect": "both"},
    {"id": "rve-donut-chart", "name": "Donut Chart (RVE)", "category": "charts", "library": "rve", "aspect": "both"},
    {"id": "rve-end-card", "name": "End Card CTA", "category": "outros", "library": "rve", "aspect": "both"},
    {"id": "rve-grid-pulse", "name": "Grid Pulse", "category": "backgrounds", "library": "rve", "aspect": "both"},
    {"id": "rve-progress-steps", "name": "Progress Steps (RVE)", "category": "lists", "library": "rve", "aspect": "both"},
    {"id": "rve-quote-card", "name": "Quote Card", "category": "quotes", "library": "rve", "aspect": "both"},
    {"id": "rve-sound-wave", "name": "Sound Wave", "category": "audio", "library": "rve", "aspect": "both"},
    {"id": "rve-stat-counter", "name": "Stat Counter (RVE)", "category": "stats", "library": "rve", "aspect": "both"},
    {"id": "rve-timeline-era", "name": "Timeline Era (RVE)", "category": "timelines", "library": "rve", "aspect": "both"},
    {"id": "stories-interactive-emoji-slider", "name": "Emoji Slider", "category": "interactive", "library": "stories", "aspect": "both"},
]

for _s in SKIA_SNIPPETS:
    _s["preview_url"] = f"/reels/templates-assets/skia-{_s['id']}.png"
    _s["engine"] = "skia"

_BY_ID: Dict[str, Dict[str, Any]] = {s["id"]: s for s in SKIA_SNIPPETS}


def supported_snippet_ids() -> Set[str]:
    return set(_BY_ID.keys())


def find_unsupported_snippets(snippets: List[Dict[str, Any]]) -> List[str]:
    out: List[str] = []
    for item in snippets or []:
        sid = str(item.get("snippetId") or item.get("id") or "").strip()
        if sid and sid not in _BY_ID:
            out.append(sid)
    return out


def engine_guidance() -> str:
    return (
        "Only the 25 Skia-supported snippets are available. "
        "Call GET /reels/api/snippets to list them."
    )


def find_aspect_mismatches(snippets: List[Dict[str, Any]], target: str) -> List[Dict[str, Any]]:
    return []


def aspect_guidance(target: str) -> str:
    return f"All 25 Skia snippets adapt cleanly to {target}."


def get_categories_summary(library: Optional[str] = None) -> Dict[str, Any]:
    items = SKIA_SNIPPETS
    if library:
        lib = library.strip().lower()
        items = [s for s in items if s["library"].lower() == lib]
    cats = Counter(s["category"] for s in items)
    libs = Counter(s["library"] for s in SKIA_SNIPPETS)
    return {
        "total_snippets": len(items),
        "categories": [{"category": k, "count": v} for k, v in sorted(cats.items())],
        "libraries": dict(libs),
    }


def search_snippets(
    q: str = "",
    category: str = "",
    library: str = "",
    aspect: str = "",
    limit: int = 100,
    offset: int = 0,
    **_: Any,
) -> Dict[str, Any]:
    items = SKIA_SNIPPETS
    if library:
        lib = library.strip().lower()
        items = [s for s in items if s["library"].lower() == lib]
    if category:
        c = category.strip().lower()
        items = [s for s in items if s["category"].lower() == c]
    if q:
        ql = q.strip().lower()
        items = [s for s in items if ql in s["id"].lower() or ql in s["name"].lower()]
    total = len(items)
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": items[offset : offset + limit],
        "snippets": items[offset : offset + limit],
    }


def get_snippet_recipes(
    ids: List[str],
    brand_theme: str = "taaraf-octopus",
    aspect: str = "9:16",
) -> Dict[str, Any]:
    recipes = []
    for sid in ids or []:
        s = _BY_ID.get(sid)
        if not s:
            continue
        recipes.append({
            "snippetId": s["id"],
            "name": s["name"],
            "category": s["category"],
            "preview_url": s["preview_url"],
            "brand_theme": brand_theme,
            "aspect": aspect,
            "example": {
                "snippetId": s["id"],
                "startSec": 0,
                "endSec": 4,
                "props": {"title": "عنوان المشهد", "subtitle": "وصف قصير"},
            },
        })
    return {"recipes": recipes, "count": len(recipes)}
