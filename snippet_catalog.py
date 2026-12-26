"""Skia-only snippet catalog for Reels Studio API, MCP & /reels/catalog UI."""

from collections import Counter
from datetime import datetime, timezone
import glob
import json
import os
import re
import shutil
import subprocess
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
    {"id": "skia-anatomy-callout", "title": "Anatomy Callout", "category": "diagrams", "library": "skia", "description": "Central Lucide icon hub with animated pointer lines and 4 leader-dot labels.", "modifiable_props": ["title", "icon", "items", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-bar-race", "title": "Ranked Bar Race", "category": "charts", "library": "skia", "description": "Horizontal ranked leaderboard bars with rank badges and animated counts.", "modifiable_props": ["title", "items", "values", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-canvas-draw", "title": "Canvas Draw Engine (Agentic)", "category": "diagrams", "library": "skia", "description": "Declarative Skia drawing engine: draw anything using commands[] (rect, circle, ellipse, line, arrow, path, polygon, polyline, arc, text, icon, badge, grid, group) with Rough.js, Lucide, D3 curves, and animations.", "modifiable_props": ["title", "kicker", "commands", "coordSpace", "fullscreen", "showCard", "cardHeight", "palette", "accent", "accent2", "ink", "paper", "bgColor"]},
    {"id": "skia-cycle-loop", "title": "Cycle Feedback Loop", "category": "diagrams", "library": "skia", "description": "Circular cause-and-effect loop with 3-5 numbered nodes and curved directional arcs.", "modifiable_props": ["title", "items", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-gauge-meter", "title": "Gauge Speedometer", "category": "stats", "library": "skia", "description": "Semi-circular gauge arc with animated needle, percentage readout, and label.", "modifiable_props": ["title", "value", "suffix", "subtitle", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-icon-grid", "title": "Icon Grid (Lucide)", "category": "diagrams", "library": "skia", "description": "2x2 crisp Lucide vector icon cards with staggered entrance.", "modifiable_props": ["title", "items", "icons", "palette", "accent", "bgColor"]},
    {"id": "skia-line-area", "title": "Line & Area Trend (D3)", "category": "charts", "library": "skia", "description": "Smooth D3 Catmull-Rom area & glowing trend line with peak dot.", "modifiable_props": ["kicker", "title", "values", "palette", "accent", "bgColor"]},
    {"id": "skia-matrix-quadrant", "title": "2x2 Matrix Quadrant", "category": "diagrams", "library": "skia", "description": "Labeled 2x2 impact/effort matrix with X/Y axes and 4 plotted quadrant nodes.", "modifiable_props": ["title", "xLabel", "yLabel", "quadrants", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-mind-map", "title": "Mind Map Web", "category": "diagrams", "library": "skia", "description": "Radial concept web with central hub, curved branches, and optional Lucide icons.", "modifiable_props": ["center", "items", "icons", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-pyramid-tiers", "title": "Pyramid Hierarchy", "category": "diagrams", "library": "skia", "description": "Stacked trapezoid pyramid tiers building bottom-up with labels.", "modifiable_props": ["title", "items", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-qr-cta", "title": "QR Code CTA", "category": "outros", "library": "skia", "description": "Scannable QR code card with channel handle and CTA.", "modifiable_props": ["title", "url", "palette", "accent"]},
    {"id": "skia-rough-callout", "title": "Sketch Callout (Rough.js)", "category": "quotes", "library": "skia", "description": "Hand-drawn Rough.js highlight frame around a quote or key tip.", "modifiable_props": ["kicker", "quote", "palette", "accent", "bgColor"]},
    {"id": "skia-starfield-particles", "title": "Starfield Particles (Simplex)", "category": "backgrounds", "library": "skia", "description": "Deterministic Simplex-noise deep-space starfield & optional headline.", "modifiable_props": ["title", "count", "palette", "accent"]},
    {"id": "skia-venn-diagram", "title": "Venn Diagram", "category": "diagrams", "library": "skia", "description": "2- or 3-circle overlapping Venn diagram with highlighted intersection insight.", "modifiable_props": ["title", "items", "center", "palette", "accent", "accent2", "bgColor"]},
    {"id": "skia-wave-ribbon", "title": "Wave Ribbon Backdrop (D3)", "category": "backgrounds", "library": "skia", "description": "Multi-layered smooth D3 Catmull-Rom animated wave/aurora backdrop.", "modifiable_props": ["title", "palette", "accent", "accent2"]},
    # Pack A: Editorial & Documentary Overlays
    {"id": "skia-spotlight-loupe", "title": "Spotlight / Magnifier Loupe", "category": "editorial", "library": "skia", "description": "Dims the plate except an animated glowing circular/rounded spotlight focused on normalized (anchorX, anchorY) with optional drift.", "modifiable_props": ["kicker", "title", "anchorX", "anchorY", "fromX", "fromY", "radius", "dimOpacity", "shape", "palette", "accent"]},
    {"id": "skia-date-stamp", "title": "Archival Date / Era Flip Counter", "category": "editorial", "library": "skia", "description": "Split-flap archival date badge or mechanical counter transitioning between eras (e.g. 40M BC -> TODAY).", "modifiable_props": ["era", "fromDate", "toDate", "date", "subtitle", "palette", "accent"]},
    {"id": "skia-map-pin", "title": "Location Pin & Coordinate Ticker", "category": "editorial", "library": "skia", "description": "Dropping map pin with radar ripples, optional dotted route arc from (fromX, fromY) to (anchorX, anchorY), place label, and coordinate ticker.", "modifiable_props": ["label", "coords", "anchorX", "anchorY", "fromX", "fromY", "icon", "palette", "accent", "accent2"]},
    {"id": "skia-highlighter-card", "title": "Document / Highlighter Sweep", "category": "editorial", "library": "skia", "description": "Archival excerpt card with an RTL/LTR direction-aware animated glowing highlighter sweep over the key phrase.", "modifiable_props": ["kicker", "text", "highlight", "source", "palette", "accent"]},
    {"id": "skia-scale-compare", "title": "Visual Scale / Size Bar", "category": "editorial", "library": "skia", "description": "Animated graduated ruler and proportional size comparison bars with ratio multiplier badge (e.g. 10.3x).", "modifiable_props": ["title", "leftLabel", "leftValue", "rightLabel", "rightValue", "unit", "leftIcon", "rightIcon", "palette", "accent", "accent2"]},
    # Pack B: Multi-Visual & PiP Compositing
    {"id": "skia-split-frame", "title": "Before / After Split Frame", "category": "compositing", "library": "skia", "description": "Animated vertical or diagonal wipe divider with drag handle comparing beforeImage and afterImage plates simultaneously.", "modifiable_props": ["beforeImage", "afterImage", "beforeLabel", "afterLabel", "orientation", "splitPos", "palette", "accent", "accent2"]},
    {"id": "skia-pip-card", "title": "Floating PiP / Polaroid Inset", "category": "compositing", "library": "skia", "description": "Framed secondary image inset popping in with spring physics, drop shadow, slight tilt, and caption at (anchorX, anchorY).", "modifiable_props": ["image", "kicker", "caption", "tiltDeg", "width", "height", "anchorX", "anchorY", "icon", "palette", "accent"]},
    {"id": "skia-sticker-pop", "title": "Transparent Sticker / Prop Pop", "category": "compositing", "library": "skia", "description": "Transparent PNG/WebP prop or die-cut vector icon sticker popping in with squash-and-stretch bounce and wiggle at (anchorX, anchorY).", "modifiable_props": ["stickerImage", "image", "icon", "label", "size", "tiltDeg", "anchorX", "anchorY", "palette", "accent"]},
    # Pack C: Diegetic UI & Viral Hook Elements
    {"id": "skia-chat-thread", "title": "Diegetic Chat Thread", "category": "ui", "library": "skia", "description": "2-4 staggered animated chat message bubbles with spring pop-in, sender tags, and full RTL/LTR support.", "modifiable_props": ["title", "messages", "items", "palette", "accent"]},
    {"id": "skia-verdict-stamp", "title": "Verdict Rubber Stamp", "category": "ui", "library": "skia", "description": "Dramatic rubber-stamp impact (FACT / MYTH / BUSTED / Arabic) slamming down with distressed double border and ink speckles.", "modifiable_props": ["verdict", "subtitle", "variant", "tiltDeg", "anchorX", "anchorY", "palette", "accent"]},
    {"id": "skia-alert-toast", "title": "Breaking / Fact-Check Toast", "category": "ui", "library": "skia", "description": "Sleek top-safe-zone notification pill sliding down with pulsing live dot, icon, and live progress hairline.", "modifiable_props": ["kicker", "title", "subtitle", "variant", "icon", "palette", "accent"]},
    {"id": "skia-pointer-callout", "title": "Curved Pointer Callout", "category": "ui", "library": "skia", "description": "Hand-drawn (Rough.js) or clean curved arrow + floating label anchored to normalized (anchorX, anchorY) on the plate.", "modifiable_props": ["label", "subtitle", "anchorX", "anchorY", "side", "rough", "palette", "accent"]},
    # Pack D: v2 Typography, Path, Geo, Data-Viz & Physics
    {"id": "skia-arabic-calligraphy", "title": "Arabic Calligraphy Draw-On", "category": "titles", "library": "skia", "description": "HarfBuzz-shaped Arabic/Latin glyph outlines drawing stroke-by-stroke or revealing glyph-by-glyph with ink fill.", "modifiable_props": ["text", "subtitle", "font", "fontSize", "mode", "strokeWidth", "palette", "accent"]},
    {"id": "skia-route-trace", "title": "Animated Route & Arrow Trace", "category": "editorial", "library": "skia", "description": "Arc-length sampled SVG path draw-on with moving directional arrowhead and start/end labels.", "modifiable_props": ["title", "path", "startLabel", "endLabel", "lineWidth", "palette", "accent", "accent2"]},
    {"id": "skia-shape-morph", "title": "Silhouette Shape Morph (Flubber)", "category": "diagrams", "library": "skia", "description": "Smooth geometric outline morph between two SVG shapes using Flubber.", "modifiable_props": ["title", "fromPath", "toPath", "fromLabel", "toLabel", "lineWidth", "palette", "accent"]},
    {"id": "skia-geo-map", "title": "Egypt & Nile Geo Map (Rough.js)", "category": "editorial", "library": "skia", "description": "Natural Earth d3-geo map (egypt, nile, mena, mediterranean, world) with Rough.js hand-drawn coastlines, animated Nile trace, and landmark pins.", "modifiable_props": ["title", "region", "pins", "rough", "palette", "accent", "accent2"]},
    {"id": "skia-topo-wash", "title": "Topographic Ink-Wash Contours", "category": "backgrounds", "library": "skia", "description": "Generative d3-contour + Simplex-noise topographic elevation lines with soft watercolor ink-wash bands.", "modifiable_props": ["title", "seed", "levels", "scale", "palette", "accent", "accent2"]},
    {"id": "skia-voronoi-mosaic", "title": "Voronoi Parchment Mosaic", "category": "backgrounds", "library": "skia", "description": "Organic animated d3-delaunay Voronoi cell mosaic texture with subtle accent highlights.", "modifiable_props": ["title", "count", "seed", "palette", "accent", "accent2"]},
    {"id": "skia-sankey-flow", "title": "Sankey Allocation Flow (D3)", "category": "charts", "library": "skia", "description": "Multi-stage proportional Sankey flow diagram with RTL Arabic node labels.", "modifiable_props": ["title", "nodes", "links", "palette", "accent", "accent2"]},
    {"id": "skia-force-network", "title": "Force-Directed Concept Network", "category": "diagrams", "library": "skia", "description": "Seeded d3-force concept cluster with optional Iconify/Lucide icons and animated entrance.", "modifiable_props": ["title", "items", "icons", "seed", "palette", "accent"]},
    {"id": "skia-physics-drop", "title": "2D Physics Drop (Matter.js)", "category": "editorial", "library": "skia", "description": "Deterministic fixed-timestep 2D rigid-body simulation for falling sand grains, coins, or blocks.", "modifiable_props": ["title", "count", "shape", "gravity", "seed", "palette", "accent", "accent2"]},
    {"id": "skia-live-magnifier", "title": "Live Brass Magnifier Loupe", "category": "editorial", "library": "skia", "description": "Optical brass documentary loupe that magnifies a circular region of the live active background plate (or explicit image) with crosshairs, lens glare, and Arabic label.", "modifiable_props": ["label", "subtitle", "image", "anchorX", "anchorY", "zoomFactor", "radius", "palette", "accent"]},
    {"id": "skia-before-after-wipe", "title": "Before / After Documentary Wipe", "category": "compositing", "library": "skia", "description": "Animated vertical brass divider sweeping across beforeImage and afterImage plates with RTL pill labels.", "modifiable_props": ["title", "beforeImage", "afterImage", "beforeLabel", "afterLabel", "palette", "accent"]},
    {"id": "skia-chapter-ribbon", "title": "RTL Parchment Chapter Ribbon", "category": "titles", "library": "skia", "description": "Unrolling parchment scroll ribbon with wax-seal badge and double ink rule for numbered beats and suspects/theories.", "modifiable_props": ["badge", "number", "title", "subtitle", "palette", "accent"]},
    {"id": "skia-manuscript-quote", "title": "Aged Manuscript Highlighter Quote", "category": "quotes", "library": "skia", "description": "Deckled papyrus strip with ruled manuscript lines, Arabic quotation flourish, and RTL amber highlighter sweep.", "modifiable_props": ["quote", "source", "author", "palette", "accent"]},
    {"id": "stories-interactive-emoji-slider", "title": "Emoji Slider", "category": "interactive", "library": "stories", "description": "Interactive-style reaction slider card.", "modifiable_props": ["title", "emoji"]},
]

# Intent-based storytelling tags so creative agents can pick elements by narrative beat
# and safe zone instead of guessing snippet IDs.
_INTENT_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "skia-spotlight-loupe": {"narrative_role": ["reveal", "proof"], "safe_zone": "anchored"},
    "skia-date-stamp": {"narrative_role": ["time-jump", "hook"], "safe_zone": "center"},
    "skia-map-pin": {"narrative_role": ["location", "proof"], "safe_zone": "anchored"},
    "skia-highlighter-card": {"narrative_role": ["proof", "reveal"], "safe_zone": "center"},
    "skia-scale-compare": {"narrative_role": ["compare", "proof"], "safe_zone": "center"},
    "skia-split-frame": {"narrative_role": ["compare", "reveal"], "safe_zone": "fullscreen"},
    "skia-pip-card": {"narrative_role": ["proof", "reveal"], "safe_zone": "anchored"},
    "skia-sticker-pop": {"narrative_role": ["hook", "reveal"], "safe_zone": "anchored"},
    "skia-chat-thread": {"narrative_role": ["hook", "compare"], "safe_zone": "center"},
    "skia-verdict-stamp": {"narrative_role": ["reveal", "proof"], "safe_zone": "anchored"},
    "skia-alert-toast": {"narrative_role": ["hook", "reveal"], "safe_zone": "top"},
    "skia-pointer-callout": {"narrative_role": ["reveal", "proof"], "safe_zone": "anchored"},
    "skia-arabic-calligraphy": {"narrative_role": ["hook", "reveal"], "safe_zone": "center"},
    "skia-route-trace": {"narrative_role": ["location", "reveal"], "safe_zone": "center"},
    "skia-shape-morph": {"narrative_role": ["compare", "reveal"], "safe_zone": "center"},
    "skia-geo-map": {"narrative_role": ["location", "proof"], "safe_zone": "center"},
    "skia-topo-wash": {"narrative_role": ["atmosphere", "transition"], "safe_zone": "fullscreen"},
    "skia-voronoi-mosaic": {"narrative_role": ["atmosphere", "reveal"], "safe_zone": "center"},
    "skia-sankey-flow": {"narrative_role": ["data", "compare"], "safe_zone": "center"},
    "skia-force-network": {"narrative_role": ["compare", "proof"], "safe_zone": "center"},
    "skia-physics-drop": {"narrative_role": ["hook", "atmosphere"], "safe_zone": "center"},
    "skia-live-magnifier": {"narrative_role": ["reveal", "proof"], "safe_zone": "anchored"},
    "skia-before-after-wipe": {"narrative_role": ["compare", "reveal"], "safe_zone": "center"},
    "skia-chapter-ribbon": {"narrative_role": ["hook", "time-jump"], "safe_zone": "top"},
    "skia-manuscript-quote": {"narrative_role": ["proof", "reveal"], "safe_zone": "center"},
    "rve-comparison-chart": {"narrative_role": ["compare", "data"], "safe_zone": "center"},
    "core-timeline-era": {"narrative_role": ["time-jump"], "safe_zone": "center"},
    "rve-timeline-era": {"narrative_role": ["time-jump"], "safe_zone": "center"},
    "rve-chapter-title": {"narrative_role": ["hook", "time-jump"], "safe_zone": "top"},
    "rve-animated-text": {"narrative_role": ["hook"], "safe_zone": "center"},
    "rve-end-card": {"narrative_role": ["cta"], "safe_zone": "center"},
    "skia-qr-cta": {"narrative_role": ["cta"], "safe_zone": "center"},
    "stories-interactive-emoji-slider": {"narrative_role": ["hook", "cta"], "safe_zone": "lower-third"},
    "skia-rough-callout": {"narrative_role": ["proof", "reveal"], "safe_zone": "center"},
    "core-quote-highlight": {"narrative_role": ["proof"], "safe_zone": "center"},
    "rve-quote-card": {"narrative_role": ["proof"], "safe_zone": "center"},
}

_CATEGORY_DEFAULT_INTENT: Dict[str, Dict[str, Any]] = {
    "charts": {"narrative_role": ["data", "compare"], "safe_zone": "center"},
    "stats": {"narrative_role": ["data", "proof"], "safe_zone": "center"},
    "diagrams": {"narrative_role": ["reveal", "proof"], "safe_zone": "center"},
    "lists": {"narrative_role": ["proof"], "safe_zone": "center"},
    "quotes": {"narrative_role": ["proof"], "safe_zone": "center"},
    "timelines": {"narrative_role": ["time-jump"], "safe_zone": "center"},
    "titles": {"narrative_role": ["hook"], "safe_zone": "top"},
    "backgrounds": {"narrative_role": ["atmosphere"], "safe_zone": "fullscreen"},
    "outros": {"narrative_role": ["cta"], "safe_zone": "center"},
    "audio": {"narrative_role": ["atmosphere"], "safe_zone": "lower-third"},
    "interactive": {"narrative_role": ["hook", "cta"], "safe_zone": "lower-third"},
    "editorial": {"narrative_role": ["proof", "reveal"], "safe_zone": "center"},
    "compositing": {"narrative_role": ["compare", "reveal"], "safe_zone": "anchored"},
    "ui": {"narrative_role": ["hook", "reveal"], "safe_zone": "center"},
}

for _s in SKIA_SNIPPETS:
    _s["name"] = _s["title"]
    _s["render_mode"] = "skia"
    _s["aspect"] = "both"
    _s["aspect_class"] = "responsive"
    _s["native_resolution"] = "1080x1920"
    _s["preview_url"] = f"/reels/templates-assets/skia-{_s['id']}.png"
    _s["engine"] = "skia"
    _intent = _INTENT_OVERRIDES.get(_s["id"]) or _CATEGORY_DEFAULT_INTENT.get(_s["category"], {"narrative_role": ["reveal"], "safe_zone": "center"})
    _s["narrative_role"] = list(_intent["narrative_role"])
    _s["safe_zone"] = _intent["safe_zone"]
    _s["rtl_ready"] = True

_BY_ID: Dict[str, Dict[str, Any]] = {s["id"]: s for s in SKIA_SNIPPETS}
_BUILTIN_IDS: Set[str] = set(_BY_ID.keys())
_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
_CUSTOM_SNIPPETS_PATH = os.environ.get(
    "REELS_CUSTOM_SNIPPETS_PATH",
    os.path.join(_ROOT_DIR, "data", "custom_snippets.json"),
)
_LIBRARY_OVERRIDES_PATH = os.environ.get(
    "REELS_LIBRARY_OVERRIDES_PATH",
    os.path.join(_ROOT_DIR, "data", "library_overrides.json"),
)
_CUSTOM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def _normalize_entry(raw: Dict[str, Any]) -> Dict[str, Any]:
    s = dict(raw)
    s.setdefault("category", "diagrams")
    s["library"] = "custom"
    s["name"] = s["title"]
    s["render_mode"] = "skia"
    s["aspect"] = "both"
    s["aspect_class"] = "responsive"
    s["native_resolution"] = "1080x1920"
    s["preview_url"] = f"/reels/templates-assets/skia-{s['id']}.png"
    s["engine"] = "skia"
    s.setdefault("modifiable_props", ["title", "kicker", "commands", "palette", "accent", "accent2", "bgColor"])
    s.setdefault("narrative_role", ["reveal"])
    s.setdefault("safe_zone", "center")
    s["rtl_ready"] = True
    return s


def _is_archived(entry: Any) -> bool:
    return isinstance(entry, dict) and bool(entry.get("archived") is True)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_raw_custom_snippets() -> Any:
    if not os.path.isfile(_CUSTOM_SNIPPETS_PATH):
        return []
    with open(_CUSTOM_SNIPPETS_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_raw_custom_snippets(data: Any) -> None:
    os.makedirs(os.path.dirname(_CUSTOM_SNIPPETS_PATH), exist_ok=True)
    tmp = f"{_CUSTOM_SNIPPETS_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, _CUSTOM_SNIPPETS_PATH)


def _load_custom_snippets(include_archived: bool = True) -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(_CUSTOM_SNIPPETS_PATH):
        return {}
    try:
        with open(_CUSTOM_SNIPPETS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = list(data.values())
        else:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for item in items:
            if isinstance(item, dict) and item.get("id") and item["id"] not in _BUILTIN_IDS:
                if not include_archived and _is_archived(item):
                    continue
                norm = _normalize_entry(item)
                out[norm["id"]] = norm
        return out
    except Exception:
        return {}


def _save_custom_snippets(custom: Dict[str, Dict[str, Any]]) -> None:
    _write_raw_custom_snippets(list(custom.values()))


def _find_node_bin() -> Optional[str]:
    node = shutil.which("node")
    if node:
        return node
    candidates = sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")))
    return candidates[-1] if candidates else None


def load_library_overrides() -> Dict[str, Dict[str, Dict[str, Any]]]:
    if not os.path.isfile(_LIBRARY_OVERRIDES_PATH):
        return {}
    try:
        with open(_LIBRARY_OVERRIDES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_library_overrides(data: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    os.makedirs(os.path.dirname(_LIBRARY_OVERRIDES_PATH), exist_ok=True)
    tmp = f"{_LIBRARY_OVERRIDES_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, _LIBRARY_OVERRIDES_PATH)


def archive_override_item(kind: str, item_id: str, reason: str = "") -> Dict[str, Any]:
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("id is required")
    now = _utc_now_iso()
    clean_reason = str(reason or "").strip()
    data = load_library_overrides()
    bucket = data.setdefault(k, {})
    bucket[iid] = {"archived": True, "archived_at": now, "archive_reason": clean_reason}
    save_library_overrides(data)
    return {"kind": k, "id": iid, "archived": True, "archived_at": now, "archive_reason": clean_reason}


def restore_override_item(kind: str, item_id: str) -> Dict[str, Any]:
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("id is required")
    data = load_library_overrides()
    bucket = data.get(k) or {}
    was_archived = iid in bucket and _is_archived(bucket[iid])
    if iid in bucket:
        del bucket[iid]
    save_library_overrides(data)
    return {"kind": k, "id": iid, "archived": False, "was_archived": was_archived}


def all_snippets(include_archived: bool = False) -> List[Dict[str, Any]]:
    custom = _load_custom_snippets(include_archived=include_archived)
    builtin_ov = load_library_overrides().get("builtin_snippet") or {}
    builtins_out: List[Dict[str, Any]] = []
    for s in SKIA_SNIPPETS:
        ov = builtin_ov.get(s["id"])
        if _is_archived(ov):
            if not include_archived:
                continue
            item = dict(s)
            item["archived"] = True
            item["archived_at"] = ov.get("archived_at")
            item["archive_reason"] = ov.get("archive_reason") or ""
            builtins_out.append(item)
        else:
            builtins_out.append(s)
    return builtins_out + [custom[k] for k in sorted(custom.keys())]


def _by_id_map(include_archived: bool = True) -> Dict[str, Dict[str, Any]]:
    merged = dict(_BY_ID)
    merged.update(_load_custom_snippets(include_archived=include_archived))
    return merged


def supported_snippet_ids(include_archived: bool = False) -> Set[str]:
    return set(_by_id_map(include_archived=include_archived).keys())


def has_snippet(snippet_id: str, include_archived: bool = True) -> bool:
    return str(snippet_id or "").strip() in _by_id_map(include_archived=include_archived)


def get_snippet(snippet_id: str, include_archived: bool = True) -> Optional[Dict[str, Any]]:
    return _by_id_map(include_archived=include_archived).get(str(snippet_id or "").strip())


def find_archived_snippets(snippets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return any archived custom or built-in snippet references found in a candidate edit_plan snippets[] list."""
    custom = _load_custom_snippets(include_archived=True)
    builtin_ov = load_library_overrides().get("builtin_snippet") or {}
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for item in snippets or []:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("snippetId") or item.get("id") or "").strip()
        if not sid or sid in seen:
            continue
        entry = custom.get(sid)
        if entry and _is_archived(entry):
            seen.add(sid)
            out.append({
                "id": sid,
                "kind": "custom_snippet",
                "archived_at": entry.get("archived_at"),
                "archive_reason": entry.get("archive_reason") or "",
            })
            continue
        bov = builtin_ov.get(sid)
        if sid in _BUILTIN_IDS and _is_archived(bov):
            seen.add(sid)
            out.append({
                "id": sid,
                "kind": "builtin_snippet",
                "archived_at": bov.get("archived_at"),
                "archive_reason": bov.get("archive_reason") or "",
            })
    return out


def find_unsupported_snippets(snippets: List[Dict[str, Any]]) -> List[str]:
    by_id = _by_id_map(include_archived=True)
    out: List[str] = []
    for item in snippets or []:
        sid = str(item.get("snippetId") or item.get("id") or "").strip()
        if sid and sid not in by_id:
            out.append(sid)
    return out


def register_custom_snippet(payload: Dict[str, Any], render_preview: bool = True) -> Dict[str, Any]:
    sid = str(payload.get("id") or payload.get("snippetId") or "").strip().lower()
    if not _CUSTOM_ID_RE.match(sid):
        raise ValueError("Invalid snippet id: must match ^[a-z0-9][a-z0-9-]{1,63}$")
    if sid in _BUILTIN_IDS:
        raise ValueError(f"Cannot overwrite built-in snippet '{sid}'")

    title = str(payload.get("title") or sid).strip()
    description = str(payload.get("description") or f"Custom agentic Skia drawing: {title}").strip()
    category = str(payload.get("category") or "diagrams").strip().lower()

    default_props = dict(payload.get("defaultProps") or payload.get("props") or {})
    if "commands" in payload and isinstance(payload["commands"], list):
        default_props["commands"] = payload["commands"]
    if not isinstance(default_props.get("commands"), list) or not default_props["commands"]:
        raise ValueError("Custom snippet requires non-empty commands[] (DrawCommand list for skia-canvas-draw)")
    if payload.get("palette"):
        default_props.setdefault("palette", str(payload["palette"]))

    entry = _normalize_entry({
        "id": sid,
        "title": title,
        "category": category,
        "description": description,
        "palette": payload.get("palette"),
        "defaultProps": default_props,
    })

    custom = _load_custom_snippets()
    custom[sid] = entry
    _save_custom_snippets(custom)

    preview_rendered = False
    if render_preview:
        node = _find_node_bin()
        script = os.path.join(_ROOT_DIR, "viedit", "scripts", "render-snippet-previews.mjs")
        if node and os.path.isfile(script):
            res = subprocess.run(
                [node, script, "--custom-id", sid],
                cwd=_ROOT_DIR,
                env={**os.environ, "REELS_CUSTOM_SNIPPETS_PATH": _CUSTOM_SNIPPETS_PATH},
                capture_output=True,
                text=True,
                timeout=30,
            )
            preview_rendered = res.returncode == 0

    return {"snippet": entry, "preview_rendered": preview_rendered}


def delete_custom_snippet(snippet_id: str) -> bool:
    sid = str(snippet_id or "").strip()
    if sid in _BUILTIN_IDS:
        raise ValueError(f"Cannot delete built-in snippet '{sid}'")
    custom = _load_custom_snippets(include_archived=True)
    if sid not in custom:
        return False
    del custom[sid]
    _save_custom_snippets(custom)
    preview_path = os.path.join(_ROOT_DIR, "static", "templates", f"skia-{sid}.png")
    if os.path.isfile(preview_path):
        try:
            os.remove(preview_path)
        except OSError:
            pass
    return True


def archive_custom_snippet(snippet_id: str, reason: str = "") -> Dict[str, Any]:
    sid = str(snippet_id or "").strip()
    if sid in _BUILTIN_IDS:
        raise ValueError(f"Built-in snippet '{sid}' is not a custom_snippet")
    raw = _read_raw_custom_snippets()
    items = raw if isinstance(raw, list) else list(raw.values()) if isinstance(raw, dict) else []
    target = None
    for item in items:
        if isinstance(item, dict) and str(item.get("id") or "").strip() == sid:
            target = item
            break
    if target is None:
        raise KeyError(f"Custom snippet '{sid}' not found")
    now = _utc_now_iso()
    clean_reason = str(reason or "").strip()
    target["archived"] = True
    target["archived_at"] = now
    target["archive_reason"] = clean_reason
    _write_raw_custom_snippets(raw)
    return {
        "kind": "custom_snippet",
        "id": sid,
        "archived": True,
        "archived_at": now,
        "archive_reason": clean_reason,
    }


def restore_custom_snippet(snippet_id: str) -> Dict[str, Any]:
    sid = str(snippet_id or "").strip()
    if sid in _BUILTIN_IDS:
        raise ValueError(f"Built-in snippet '{sid}' is not a custom_snippet")
    raw = _read_raw_custom_snippets()
    items = raw if isinstance(raw, list) else list(raw.values()) if isinstance(raw, dict) else []
    target = None
    for item in items:
        if isinstance(item, dict) and str(item.get("id") or "").strip() == sid:
            target = item
            break
    if target is None:
        raise KeyError(f"Custom snippet '{sid}' not found")
    was_archived = _is_archived(target)
    target.pop("archived", None)
    target.pop("archived_at", None)
    target.pop("archive_reason", None)
    _write_raw_custom_snippets(raw)
    return {
        "kind": "custom_snippet",
        "id": sid,
        "archived": False,
        "was_archived": was_archived,
        "snippet": _normalize_entry(target),
    }


def list_custom_snippets(include_archived: bool = False) -> Dict[str, Any]:
    custom = _load_custom_snippets(include_archived=include_archived)
    items = sorted(custom.values(), key=lambda x: str(x.get("id") or ""))
    return {"snippets": items, "count": len(items)}


def engine_guidance() -> str:
    return (
        f"{len(SKIA_SNIPPETS)} Skia-supported snippets are available across editorial/documentary overlays "
        "(skia-spotlight-loupe, skia-date-stamp, skia-map-pin, skia-highlighter-card, skia-scale-compare), "
        "multi-visual compositing (skia-split-frame, skia-pip-card, skia-sticker-pop), "
        "diegetic UI & hooks (skia-chat-thread, skia-verdict-stamp, skia-alert-toast, skia-pointer-callout), "
        "data-viz, diagrams, and the skia-canvas-draw declarative drawing engine. "
        "Every snippet includes narrative_role, safe_zone, and rtl_ready metadata. "
        "Call GET /reels/api/catalog/search to filter by category or narrative_role."
    )


DARK_INK_PALETTES = frozenset({
    "parchment", "parchment-ink", "parchment-nile", "parchment-ochre",
    "parchment-indigo", "editorial", "minimal", "light", "cream",
    "ivory", "paper", "white",
})
LIGHT_INK_PALETTES = frozenset({"dark", "cyber", "emerald", "sunset"})

DRAWING_GUIDANCE: Dict[str, Any] = {
    "engine": "skia-canvas + FFmpeg NVENC",
    "draw_engine": {
        "snippetId": "skia-canvas-draw",
        "description": "Declarative vector + icon + text + Rough.js drawing engine for arbitrary agent-authored visuals.",
        "coordSpace": "normalized (0..1000 inside card or fullscreen) | pixel (0..width, 0..height)",
        "primitives": [
            "rect", "circle", "ellipse", "line", "arrow", "path (SVG d + partial draw-on + morphTo via flubber)",
            "polygon (smooth/rough)", "polyline (smooth/rough)", "arc",
            "text (RTL/LTR)", "icon (lucide-static + Iconify tabler:<name> & ph:<name>)", "badge", "grid", "group",
        ],
        "animations": [
            "fade", "pop", "squash-pop", "anticipation", "arc-in",
            "slide-up", "slide-left", "slide-right", "draw", "pulse", "float", "none",
        ],
        "easings": ["cubic", "in-out", "back", "elastic", "anticipate", "expo"],
        "motionTones": {
            "joy-delight": "Bouncy easeOutBack + squash-pop + 80ms stagger (celebrations, wins, hooks)",
            "elegance-editorial": "Smooth easeInOutCubic + arc-in + 550ms slow-in/out (quotes, stories)",
            "urgency-action": "Snappy 280ms anticipation + pulse (CTAs, alerts, hooks)",
            "trust-clarity": "Disciplined easeOutCubic + slide-up + staged reveals (charts, explainers)",
        },
        "timing": "enterAt (0..1), exitAt (0..1), delaySec (follow-through stagger in seconds)",
        "color_tokens": ["accent", "accent2", "ink", "paper", "muted", "glow", "cardBg", "cardBorder", "or any hex/css color"],
    },
    "palettes": ["parchment", "dark", "editorial", "cyber", "emerald", "sunset", "minimal"],
    "palette_polarity": (
        "Light-ground palettes (parchment, parchment-ink, parchment-nile, parchment-ochre, parchment-indigo, "
        "editorial, minimal, light, cream, ivory, paper, white) render DARK ink. Dark-ground palettes "
        "(dark, cyber, emerald, sunset) render LIGHT ink. Unknown/omitted palette defaults to light ink. "
        "Explicit props.ink or color overrides the palette. TEXT_CONTRAST_LOW compares that ink against "
        "the plate under the snippet (or backgroundColor); add backdrop=true or backdrop={color,paddingPx,radiusPx} to fix it."
    ),
    "color_overrides": "Set snippet.palette or pass props.palette, props.accent, props.accent2, props.ink, props.paper, props.bgColor, props.muted.",
    "libraries": {
        "skia-canvas-draw": "Pass props.commands: DrawCommand[] to draw custom diagrams, anatomy, routes, or scenes.",
        "d3-shape + d3-scale": "Use skia-line-area (props.values[]) and skia-wave-ribbon (props.title).",
        "roughjs": "Use skia-rough-callout or set rough: true on commands in skia-canvas-draw.",
        "lucide-static": "Use skia-icon-grid, skia-mind-map, skia-anatomy-callout, or {type:'icon', name:'Brain'} in skia-canvas-draw.",
        "simplex-noise + alea": "Use skia-starfield-particles with props.count and optional props.title.",
        "qrcode": "Use skia-qr-cta with props.url and props.title for scannable end cards.",
    },
    "custom_snippet_howto": "Use skia-canvas-draw directly in edit_plan.json for one-off visuals, or add a reusable renderer in viedit/src/skia/snippets.ts.",
    "subject_anchoring": "Set anchorX (0..1) and anchorY (0..1) on snippets (clamped above the caption lift zone y <= 0.76) for skia-spotlight-loupe, skia-map-pin, skia-pointer-callout, skia-pip-card, skia-sticker-pop, and skia-verdict-stamp.",
    "atmospheric_effects": "visualEffects supports vignette, filmGrain, scanlines, lightLeak, paperTexture, lensStreak, vignettePulse, and particles: snow|rain|starburst|dust|embers.",
    "story_icon_aliases": ["pin", "compass", "clock", "crown", "warning", "check", "fact", "myth", "search", "loupe", "flame", "eye", "book", "scroll", "bolt", "shield", "star", "sparkles", "heart", "skull", "award", "camera", "globe", "history", "chat", "ruler", "stamp", "target", "landmark"],
    "narrative_roles": ["hook", "time-jump", "location", "proof", "compare", "reveal", "data", "atmosphere", "cta"],
}


def find_aspect_mismatches(snippets: List[Dict[str, Any]], target: str) -> List[Dict[str, Any]]:
    return []


def aspect_guidance(target: str) -> str:
    return f"All {len(all_snippets())} Skia snippets adapt cleanly to {target}."


def get_categories_summary(library: Optional[str] = None, include_archived: bool = False) -> Dict[str, Any]:
    all_items = all_snippets(include_archived=include_archived)
    items = all_items
    if library:
        lib = library.strip().lower()
        items = [s for s in items if s["library"].lower() == lib]
    cats = Counter(s["category"] for s in items)
    libs = Counter(s["library"] for s in all_items)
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
    narrative_role: str = "",
    limit: int = 100,
    offset: int = 0,
    include_archived: bool = False,
    **_: Any,
) -> Dict[str, Any]:
    items = all_snippets(include_archived=include_archived)
    if library:
        lib = library.strip().lower()
        items = [s for s in items if s["library"].lower() == lib]
    if category:
        c = category.strip().lower()
        items = [s for s in items if s["category"].lower() == c]
    if narrative_role:
        nr = narrative_role.strip().lower()
        items = [s for s in items if nr in [r.lower() for r in (s.get("narrative_role") or [])]]
    if q:
        def _norm_tok(text: str) -> str:
            return re.sub(r"[-_/.,:;!?()\[\]]+", " ", str(text or "").lower()).strip()

        ql = q.strip().lower()
        q_norm = _norm_tok(ql)
        tokens = [t for t in q_norm.split() if t]

        def _matches(s: Dict[str, Any]) -> bool:
            raw_hay = " ".join([
                str(s.get("id") or ""),
                str(s.get("title") or ""),
                str(s.get("description") or ""),
                str(s.get("category") or ""),
                " ".join(str(r) for r in (s.get("narrative_role") or [])),
            ]).lower()
            if ql in raw_hay:
                return True
            norm_hay = _norm_tok(raw_hay)
            if q_norm and q_norm in norm_hay:
                return True
            return bool(tokens) and all(tok in norm_hay for tok in tokens)

        items = [s for s in items if _matches(s)]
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


_PROP_SAMPLE_VALUES: Dict[str, Any] = {
    "title": "عنوان المشهد",
    "subtitle": "وصف قصير",
    "kicker": "حقيقة سريعة",
    "quote": "اقتباس ملهم يوضح الفكرة الأساسية.",
    "value": 85,
    "suffix": "%",
    "items": ["الخطوة الأولى", "الخطوة الثانية", "الخطوة الثالثة"],
    "values": [35, 65, 90],
    "leftLabel": "قبل",
    "leftValue": 24,
    "rightLabel": "بعد",
    "rightValue": 88,
    "icon": "Sparkles",
    "icons": ["Sparkles", "Brain", "Compass", "Layers"],
    "palette": "dark",
    "accent": "#FACC15",
    "accent2": "#38BDF8",
    "ink": "#FFFFFF",
    "paper": "transparent",
    "bgColor": "transparent",
    "coordSpace": "normalized",
    "fullscreen": False,
    "showCard": False,
    "cardHeight": 620,
    "commands": [
        {"type": "circle", "cx": 500, "cy": 420, "r": 140, "stroke": "accent", "animate": "pop"},
        {"type": "text", "x": 500, "y": 420, "text": "مثال", "size": 52, "color": "ink"},
    ],
    "url": "https://taaraf.eg",
    "count": 48,
    "emoji": "🔥",
    "question": "ما رأيك؟",
    "anchorX": 0.52,
    "anchorY": 0.44,
    "radius": 175,
    "era": "أرشيف التاريخ",
    "fromDate": "40M BC",
    "toDate": "TODAY",
    "label": "وادي الحيتان",
    "coords": "29.26° N, 30.04° E",
    "text": "تحت رمال الصحراء كان هناك محيط كامل منذ ملايين السنين.",
    "highlight": "محيط كامل منذ ملايين السنين",
    "source": "سجلات الجيولوجيا",
    "unit": "m",
    "beforeLabel": "قديماً",
    "afterLabel": "اليوم",
    "caption": "دليل بصري من الموقع",
    "verdict": "حقيقة",
    "variant": "fact",
    "messages": [
        {"sender": "سؤال", "text": "هل كانت الصحراء محيطاً فعلاً؟", "side": "left"},
        {"sender": "حقيقة", "text": "نعم، منذ ٤٠ مليون سنة كانت تسبح هنا الحيتان.", "side": "right"},
    ],
}


def get_snippet_recipes(
    ids: List[str],
    brand_theme: str = "flow-images",
    aspect: str = "9:16",
) -> Dict[str, Any]:
    by_id = _by_id_map()
    recipes = []
    not_found = []
    for sid in ids or []:
        s = by_id.get(sid)
        if not s:
            not_found.append(sid)
            continue
        mod_props = list(s.get("modifiable_props") or [])
        if s.get("defaultProps"):
            example_props = dict(s["defaultProps"])
        elif mod_props:
            example_props = {
                k: _PROP_SAMPLE_VALUES[k]
                for k in mod_props
                if k in _PROP_SAMPLE_VALUES and k not in ("palette", "accent", "accent2", "ink", "paper", "bgColor")
            }
            if not example_props:
                example_props = {"title": s["title"]}
        else:
            example_props = {"title": s["title"]}
        recipes.append({
            "snippetId": s["id"],
            "title": s["title"],
            "description": s.get("description", ""),
            "category": s["category"],
            "library": s.get("library", "core"),
            "narrative_role": s.get("narrative_role", []),
            "safe_zone": s.get("safe_zone", "center"),
            "rtl_ready": bool(s.get("rtl_ready", True)),
            "modifiable_props": mod_props,
            "preview_url": s["preview_url"],
            "brand_theme": brand_theme,
            "aspect": aspect,
            "example": {
                "snippetId": s["id"],
                "startSec": 0,
                "endSec": 4,
                "placement": "center",
                "transparent": True,
                "props": example_props,
            },
        })
    return {"recipes": recipes, "count": len(recipes), "not_found": not_found}
