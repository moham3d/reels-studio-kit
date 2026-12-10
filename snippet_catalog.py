"""Skia-only snippet catalog for Reels Studio API, MCP & /reels/catalog UI."""

from collections import Counter
from typing import Any, Dict, List, Optional, Set

SKIA_SNIPPETS: List[Dict[str, Any]] = [
    {"id": "core-bar-chart", "title": "Bar Chart", "category": "charts", "library": "core", "description": "Staggered vertical bar chart with animated counts.", "modifiable_props": ["title", "items", "value"]},
    {"id": "core-donut-chart", "title": "Donut Chart", "category": "charts", "library": "core", "description": "Animated arc donut chart with centered metric.", "modifiable_props": ["title", "value", "suffix"]},
    {"id": "core-explainer-flow", "title": "Explainer Flow", "category": "diagrams", "library": "core", "description": "Sequential node flow diagram with directional arrows.", "modifiable_props": ["title", "items"]},
    {"id": "core-funnel-chart", "title": "Funnel Chart", "category": "charts", "library": "core", "description": "Stepped conversion/drop-off funnel bars.", "modifiable_props": ["title", "items"]},
    {"id": "core-progress-steps", "title": "Progress Steps", "category": "lists", "library": "core", "description": "Numbered action cards sliding in with stagger.", "modifiable_props": ["title", "items"]},
    {"id": "core-quote-highlight", "title": "Quote Highlight", "category": "quotes", "library": "core", "description": "Glass quote card with highlighted key insight.", "modifiable_props": ["kicker", "quote"]},
    {"id": "core-stat-counter", "title": "Stat Counter", "category": "stats", "library": "core", "description": "EaseOutExpo animated numeric counter card.", "modifiable_props": ["kicker", "value", "suffix", "title"]},
    {"id": "core-timeline-era", "title": "Timeline Era", "category": "timelines", "library": "core", "description": "Milestone timeline with growing progress track.", "modifiable_props": ["title", "items"]},
    {"id": "dataviz-donut-kpi", "title": "Donut KPI", "category": "charts", "library": "dataviz", "description": "High-contrast KPI donut ring with label.", "modifiable_props": ["title", "value", "suffix"]},
    {"id": "rve-animated-list", "title": "Animated List", "category": "lists", "library": "rve", "description": "Staggered glowing bullet list.", "modifiable_props": ["kicker", "title", "items"]},
    {"id": "rve-animated-text", "title": "Animated Text", "category": "titles", "library": "rve", "description": "RTL-aware kinetic headline reveal.", "modifiable_props": ["kicker", "title", "subtitle"]},
    {"id": "rve-bokeh-circles", "title": "Bokeh Circles", "category": "backgrounds", "library": "rve", "description": "Ambient glowing cyan bokeh backdrop.", "modifiable_props": ["title"]},
    {"id": "rve-chapter-title", "title": "Chapter Title", "category": "titles", "library": "rve", "description": "Section divider with kicker and subtitle.", "modifiable_props": ["kicker", "title", "subtitle"]},
    {"id": "rve-chart-animation", "title": "Chart Animation", "category": "charts", "library": "rve", "description": "Animated multi-bar data comparison.", "modifiable_props": ["title", "items"]},
    {"id": "rve-circular-progress", "title": "Circular Progress", "category": "stats", "library": "rve", "description": "Circular progress gauge with percentage.", "modifiable_props": ["title", "value", "suffix"]},
    {"id": "rve-comparison-chart", "title": "Comparison Chart", "category": "charts", "library": "rve", "description": "Side-by-side 2-card contrast (e.g. Fe vs Cu).", "modifiable_props": ["title", "leftLabel", "leftValue", "rightLabel", "rightValue"]},
    {"id": "rve-donut-chart", "title": "Donut Chart (RVE)", "category": "charts", "library": "rve", "description": "Segmented donut visualization.", "modifiable_props": ["title", "value"]},
    {"id": "rve-end-card", "title": "End Card CTA", "category": "outros", "library": "rve", "description": "Channel handle + comment/follow CTA card.", "modifiable_props": ["title", "subtitle"]},
    {"id": "rve-grid-pulse", "title": "Grid Pulse", "category": "backgrounds", "library": "rve", "description": "Pulsing dark-navy technical grid backdrop.", "modifiable_props": ["title"]},
    {"id": "rve-progress-steps", "title": "Progress Steps (RVE)", "category": "lists", "library": "rve", "description": "Numbered step cards with cyan accents.", "modifiable_props": ["title", "items"]},
    {"id": "rve-quote-card", "title": "Quote Card", "category": "quotes", "library": "rve", "description": "Editorial quote card with clean border.", "modifiable_props": ["kicker", "quote"]},
    {"id": "rve-sound-wave", "title": "Sound Wave", "category": "audio", "library": "rve", "description": "Animated audio spectrum bars.", "modifiable_props": ["title"]},
    {"id": "rve-stat-counter", "title": "Stat Counter (RVE)", "category": "stats", "library": "rve", "description": "Big animated stat counter with subtitle.", "modifiable_props": ["kicker", "value", "suffix", "title"]},
    {"id": "rve-timeline-era", "title": "Timeline Era (RVE)", "category": "timelines", "library": "rve", "description": "Vertical milestone progression.", "modifiable_props": ["title", "items"]},
    {"id": "skia-icon-grid", "title": "Icon Grid (Lucide)", "category": "diagrams", "library": "skia", "description": "2x2 crisp Lucide vector icon cards with staggered entrance.", "modifiable_props": ["title", "items", "icons"]},
    {"id": "skia-line-area", "title": "Line & Area Trend (D3)", "category": "charts", "library": "skia", "description": "Smooth D3 Catmull-Rom area & glowing trend line with peak dot.", "modifiable_props": ["kicker", "title", "values"]},
    {"id": "skia-qr-cta", "title": "QR Code CTA", "category": "outros", "library": "skia", "description": "Scannable QR code card with channel handle and CTA.", "modifiable_props": ["title", "url"]},
    {"id": "skia-rough-callout", "title": "Sketch Callout (Rough.js)", "category": "quotes", "library": "skia", "description": "Hand-drawn Rough.js highlight frame around a quote or key tip.", "modifiable_props": ["kicker", "quote"]},
    {"id": "skia-starfield-particles", "title": "Starfield Particles (Simplex)", "category": "backgrounds", "library": "skia", "description": "Deterministic Simplex-noise deep-space starfield & optional headline.", "modifiable_props": ["title", "count"]},
    {"id": "stories-interactive-emoji-slider", "title": "Emoji Slider", "category": "interactive", "library": "stories", "description": "Interactive-style reaction slider card.", "modifiable_props": ["title", "emoji"]},
]

for _s in SKIA_SNIPPETS:
    _s["name"] = _s["title"]
    _s["render_mode"] = "skia"
    _s["aspect"] = "both"
    _s["aspect_class"] = "responsive"
    _s["native_resolution"] = "1080x1920"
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
        "30 Skia-supported snippets are available (including d3-shape/d3-scale line-area charts, "
        "roughjs callouts, lucide-static icon grids, simplex-noise starfields, and QR CTAs). "
        "Call GET /reels/api/catalog/search to list them."
    )


DRAWING_GUIDANCE: Dict[str, Any] = {
    "engine": "skia-canvas + FFmpeg NVENC",
    "libraries": {
        "d3-shape + d3-scale": "Use skia-line-area with props.values: number[] for smooth trend charts.",
        "roughjs": "Use skia-rough-callout with props.quote / props.kicker for hand-drawn callout boxes.",
        "lucide-static": "Use skia-icon-grid with props.items[] and props.icons[] (e.g. Zap, Sparkles, ShieldCheck, Rocket).",
        "simplex-noise + alea": "Use skia-starfield-particles with props.count and optional props.title for deterministic space backdrops.",
        "qrcode": "Use skia-qr-cta with props.url and props.title for scannable end cards.",
    },
    "custom_snippet_howto": "Add a pure draw(ctx) function in viedit/src/skia/snippets.ts, register in SNIPPET_REGISTRY, and run npm run build.",
}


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
        "drawing_guidance": DRAWING_GUIDANCE,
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
        items = [
            s for s in items
            if ql in s["id"].lower() or ql in s["title"].lower() or ql in s["description"].lower()
        ]
    total = len(items)
    sliced = items[offset : offset + limit]
    return {
        "total": total,
        "total_matches": total,
        "returned": len(sliced),
        "offset": offset,
        "limit": limit,
        "results": sliced,
        "items": sliced,
        "snippets": sliced,
    }


def get_snippet_recipes(
    ids: List[str],
    brand_theme: str = "taaraf-octopus",
    aspect: str = "9:16",
) -> Dict[str, Any]:
    recipes = []
    not_found = []
    for sid in ids or []:
        s = _BY_ID.get(sid)
        if not s:
            not_found.append(sid)
            continue
        recipes.append({
            "snippetId": s["id"],
            "title": s["title"],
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
    return {"recipes": recipes, "count": len(recipes), "not_found": not_found}
