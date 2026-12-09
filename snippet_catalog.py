"""Skia-only snippet catalog for Reels Studio API & UI."""

from typing import Any, Dict, List, Optional

SKIA_SNIPPETS: List[Dict[str, Any]] = [
    {"id": "core-bar-chart", "name": "Bar Chart", "category": "charts", "aspect": "both"},
    {"id": "core-donut-chart", "name": "Donut Chart", "category": "charts", "aspect": "both"},
    {"id": "core-explainer-flow", "name": "Explainer Flow", "category": "diagrams", "aspect": "both"},
    {"id": "core-funnel-chart", "name": "Funnel Chart", "category": "charts", "aspect": "both"},
    {"id": "core-progress-steps", "name": "Progress Steps", "category": "lists", "aspect": "both"},
    {"id": "core-quote-highlight", "name": "Quote Highlight", "category": "quotes", "aspect": "both"},
    {"id": "core-stat-counter", "name": "Stat Counter", "category": "stats", "aspect": "both"},
    {"id": "core-timeline-era", "name": "Timeline Era", "category": "timelines", "aspect": "both"},
    {"id": "dataviz-donut-kpi", "name": "Donut KPI", "category": "charts", "aspect": "both"},
    {"id": "rve-animated-list", "name": "Animated List", "category": "lists", "aspect": "both"},
    {"id": "rve-animated-text", "name": "Animated Text", "category": "titles", "aspect": "both"},
    {"id": "rve-bokeh-circles", "name": "Bokeh Circles", "category": "backgrounds", "aspect": "both"},
    {"id": "rve-chapter-title", "name": "Chapter Title", "category": "titles", "aspect": "both"},
    {"id": "rve-chart-animation", "name": "Chart Animation", "category": "charts", "aspect": "both"},
    {"id": "rve-circular-progress", "name": "Circular Progress", "category": "stats", "aspect": "both"},
    {"id": "rve-comparison-chart", "name": "Comparison Chart", "category": "charts", "aspect": "both"},
    {"id": "rve-donut-chart", "name": "Donut Chart (RVE)", "category": "charts", "aspect": "both"},
    {"id": "rve-end-card", "name": "End Card CTA", "category": "outros", "aspect": "both"},
    {"id": "rve-grid-pulse", "name": "Grid Pulse", "category": "backgrounds", "aspect": "both"},
    {"id": "rve-progress-steps", "name": "Progress Steps (RVE)", "category": "lists", "aspect": "both"},
    {"id": "rve-quote-card", "name": "Quote Card", "category": "quotes", "aspect": "both"},
    {"id": "rve-sound-wave", "name": "Sound Wave", "category": "audio", "aspect": "both"},
    {"id": "rve-stat-counter", "name": "Stat Counter (RVE)", "category": "stats", "aspect": "both"},
    {"id": "rve-timeline-era", "name": "Timeline Era (RVE)", "category": "timelines", "aspect": "both"},
    {"id": "stories-interactive-emoji-slider", "name": "Emoji Slider", "category": "interactive", "aspect": "both"},
]

for _s in SKIA_SNIPPETS:
    _s["preview_url"] = f"/reels/templates-assets/skia-{_s['id']}.png"
    _s["engine"] = "skia"


def list_snippets(
    q: str = "",
    category: str = "",
    aspect: str = "",
    limit: int = 100,
    offset: int = 0,
) -> Dict[str, Any]:
    items = SKIA_SNIPPETS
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
    }


def get_snippet(snippet_id: str) -> Optional[Dict[str, Any]]:
    for s in SKIA_SNIPPETS:
        if s["id"] == snippet_id:
            return s
    return None


def list_categories() -> List[str]:
    return sorted({s["category"] for s in SKIA_SNIPPETS})
