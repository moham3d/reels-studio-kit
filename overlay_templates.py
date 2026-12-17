"""EffectCraft JSX generator for transparent local motion overlays (24 templates).

Core documentary & data templates (6):
  - lens:      lens ring, focus breathing, specimen drift, scale bar
  - water:     caustics, particles, depth haze, drifting silhouettes
  - strata:    bands stacking up over time, arrows
  - map:       coastline draw-on, region highlight, path
  - timeline:  rule advancing with a marker and a date
  - number:    figure that counts up

EffectCraft FX & motion-graphics templates (12):
  - radar:     Radio Waves sonar pulses + rotating sweep arm + Glow + Unmult
  - lightning: Advanced Lightning animated energy arc + Glow + Unmult
  - rain:      Rainfall atmospheric streaks with wind + Unmult
  - snow:      Snowfall / ash / dust particles with organic wiggle + Unmult
  - sparks:    Particle Emitter 2D rising embers / burst sparks + Glow + Unmult
  - spotlight: Radial Light Burst volumetric focal ring + Trim Paths + Glow
  - blueprint: Grid technical HUD + Trim Paths corner brackets + Drop Shadow
  - callout:   Trim Paths leader line + pulsing target dot + Light Sweep bar
  - gauge:     Trim Paths circular arc meter + Glow + counting-up expression
  - progress:  Animated horizontal metric bar + Light Sweep sheen + counter
  - frame:     Trim Paths ornamental border + Light Sweep / Roughen Edges
  - quote:     Editorial accent rule + Light Sweep + Drop Shadow quote reveal

Named Hero Preset Recipes (6):
  - glow-text:         Glowing title/headline text with native Outer Glow layer style + Glow + pulse
  - light-trail-orbit: Loopable A<->B orbiting light trails with Trim Paths + Echo decay + Glow
  - particle-burst:    Deterministic Particle Emitter 2D burst with count, gravity, lifespan, color ramp + Glow
  - gold-seal:         Metallic embossed seal stamp with Bevel & Emboss + Satin + Outer Glow + Light Sweep
  - formula-card:      Math/formula typesetting (fractions, roots, superscripts, subscripts, Greek) + Glow
  - camera-3d-orbit:   True 3D camera + Key/Rim lights + orbit rig around 3D centerpiece (budget-guarded)
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

OVERLAY_TEMPLATES: Tuple[str, ...] = (
    # Core 6
    "lens",
    "water",
    "strata",
    "map",
    "timeline",
    "number",
    # EffectCraft FX & Motion Graphics 12
    "radar",
    "lightning",
    "rain",
    "snow",
    "sparks",
    "spotlight",
    "blueprint",
    "callout",
    "gauge",
    "progress",
    "frame",
    "quote",
    # Named Hero Preset Recipes 6
    "glow-text",
    "light-trail-orbit",
    "particle-burst",
    "gold-seal",
    "formula-card",
    "camera-3d-orbit",
)

class OverlayTemplateValidationError(ValueError):
    """Named validation error raised when overlay template name or props are invalid."""

    def __init__(self, code: str, message: str, *, field: Optional[str] = None):
        self.code = code
        self.field = field
        super().__init__(f"{code}: {message}")

OVERLAY_TEMPLATE_PROPS: Dict[str, Dict[str, str]] = {
    "lens": {
        "label": "optional header label",
        "scale_text": "magnification / scale caption (default '×400')",
        "accent": "hex color (default '#F2C759')",
        "use": "Microscope/magnifying lens ring with focus breathing, reticle, drifting specimens, and scale bar",
    },
    "water": {
        "label": "optional title",
        "depth_text": "optional subtitle/depth label",
        "accent": "hex color (default '#F2C759')",
        "use": "Translucent depth haze bands, drifting caustic wave arcs, and rising water bubbles",
    },
    "strata": {
        "label": "optional title",
        "layers": "int 3..6 (default 4)",
        "accent": "hex color (default '#F2C759')",
        "use": "Geological strata bands stacking over time with deposition/uplift arrow",
    },
    "map": {
        "label": "optional region label",
        "region": "alias for label",
        "accent": "hex color (default '#F2C759')",
        "use": "Stylized coastline contour, pulsing region highlight, and animated route pin",
    },
    "timeline": {
        "date": "prominent date/era string (default '80M')",
        "label": "optional event label",
        "accent": "hex color (default '#F2C759')",
        "use": "Horizontal timeline rule with ticks, advancing marker, and date callout",
    },
    "number": {
        "value": "target numeric value (default 100)",
        "start_value": "starting numeric value (default 0)",
        "prefix": "optional prefix (e.g. '$', '+')",
        "suffix": "optional suffix/unit (e.g. '%', 'km')",
        "label": "optional caption",
        "accent": "hex color (default '#F2C759')",
        "use": "Animated counting-up statistic inside a glowing ring",
    },
    "radar": {
        "anchorX": "0..1 normalized X center (default 0.5)",
        "anchorY": "0..1 normalized Y center (default 0.45)",
        "frequency": "wave pulse frequency 0.4..4.0 (default 1.4)",
        "label": "optional sonar/radar telemetry label",
        "accent": "hex color (default '#38BDF8')",
        "use": "EffectCraft Radio Waves expanding sonar pulses, rotating sweep arm, and glowing reticle",
    },
    "lightning": {
        "originX": "0..1 start X (default 0.5)",
        "originY": "0..1 start Y (default 0.16)",
        "targetX": "0..1 end X (default 0.52)",
        "targetY": "0..1 end Y (default 0.78)",
        "forking": "branching amount 5..60 (default 30)",
        "accent": "hex color (default '#60A5FA')",
        "use": "EffectCraft Advanced Lightning animated electric arc / energy bolt with Glow & Unmult",
    },
    "rain": {
        "drops": "drop count 800..12000 (default 4500)",
        "wind": "wind slant -1500..1500 (default -320)",
        "speed": "fall speed 1000..7000 (default 3600)",
        "opacity": "rain opacity 10..85 (default 42)",
        "accent": "hex tint color (default '#CBD5E1')",
        "use": "EffectCraft Rainfall atmospheric rain streaks with wind slant and alpha transparency",
    },
    "snow": {
        "flakes": "flake count 500..12000 (default 3500)",
        "size": "flake size 1.5..8.0 (default 3.8)",
        "wind": "wind drift -300..300 (default 45)",
        "speed": "fall speed 30..400 (default 120)",
        "accent": "hex color (default '#F8FAFC'; use '#D6C7B2' for ash/dust)",
        "use": "EffectCraft Snowfall drifting snow, volcanic ash, or atmospheric dust with organic wiggle",
    },
    "sparks": {
        "anchorX": "0..1 emitter X (default 0.5)",
        "anchorY": "0..1 emitter Y (default 0.78)",
        "style": "'fire' | 'explosive' | 'twirly' | 'vortex' (default 'fire')",
        "birthRate": "particles/sec 1..16 (default 5.5)",
        "accent": "birth spark hex color (default '#FBBF24')",
        "accent2": "death ember hex color (default '#EA580C')",
        "use": "EffectCraft Particle Emitter 2D physics-driven rising fire embers, sparks, or magic burst",
    },
    "spotlight": {
        "anchorX": "0..1 focal point X (default 0.5)",
        "anchorY": "0..1 focal point Y (default 0.44)",
        "intensity": "ray intensity 40..200 (default 115)",
        "label": "optional focal caption",
        "accent": "hex color (default '#F2C759')",
        "use": "EffectCraft Radial Light Burst + Trim Paths glowing focal aperture ring",
    },
    "blueprint": {
        "label": "optional technical title",
        "subtitle": "optional spec / dimensions line",
        "gridSize": "grid cell px 40..140 (default 72)",
        "accent": "hex color (default '#38BDF8')",
        "use": "EffectCraft Grid technical blueprint HUD with Trim Paths corner brackets and Drop Shadow",
    },
    "callout": {
        "targetX": "0..1 pointer target X (default 0.52)",
        "targetY": "0..1 pointer target Y (default 0.48)",
        "label": "callout headline text",
        "subtitle": "optional detail line",
        "accent": "hex color (default '#F2C759')",
        "use": "Documentary pointer callout with Trim Paths leader line, pulsing node, and Light Sweep bar",
    },
    "gauge": {
        "value": "target percentage/value 0..100 (default 78)",
        "max_value": "maximum scale value (default 100)",
        "suffix": "unit suffix (default '%')",
        "label": "optional metric title",
        "accent": "hex color (default '#F2C759')",
        "use": "Trim Paths radial arc gauge meter with Glow and live counting-up expression",
    },
    "progress": {
        "value": "target percentage/value (default 75)",
        "max_value": "maximum value (default 100)",
        "suffix": "unit suffix (default '%')",
        "label": "optional bar title",
        "accent": "hex color (default '#F2C759')",
        "use": "Animated horizontal progress/metric bar with Light Sweep metallic sheen and Drop Shadow",
    },
    "frame": {
        "style": "'editorial' | 'parchment' | 'neon' (default 'editorial')",
        "label": "optional top/bottom frame header",
        "accent": "hex color (default '#F2C759')",
        "use": "Trim Paths animated ornamental frame border with corner ticks, Light Sweep, and optional Roughen Edges",
    },
    "quote": {
        "label": "quote or headline text",
        "author": "optional attribution / source line",
        "style": "'editorial' | 'parchment' (default 'editorial')",
        "accent": "hex color (default '#F2C759')",
        "seed": "int deterministic seed (default 42)",
        "determinism": "deterministic — same props + seed always produces identical frames",
        "use": "Editorial animated accent rule with Light Sweep, Drop Shadow, and typography reveal",
    },
    "glow-text": {
        "text": "primary glowing headline text (alias: label; default 'GLOW')",
        "subtitle": "optional smaller subtitle line beneath headline",
        "color": "hex glow/accent color (alias: accent; default '#F2C759')",
        "intensity": "glow intensity 0.2..4.0 (default 1.6)",
        "glowRadius": "glow spread radius px 4..120 (default 32)",
        "fontSize": "headline font size px 28..140 (default 74)",
        "anchorY": "0.15..0.85 normalized vertical center (default 0.48)",
        "duration": "optional duration hint seconds 0.2..30.0 (overrides comp duration if larger omitted)",
        "seed": "int deterministic seed (default 42)",
        "determinism": "deterministic — same props + seed always produces identical frames",
        "use": "Glowing title/formula headline with native Outer Glow layer style, Glow effect, and breathing pulse",
    },
    "light-trail-orbit": {
        "labelA": "left/start node label (default 'A')",
        "labelB": "right/end node label (default 'B')",
        "color": "primary trail hex color (alias: accent; default '#38BDF8')",
        "color2": "counter-orbit trail hex color (alias: accent2; default '#F59E0B')",
        "intensity": "glow intensity 0.2..4.0 (default 1.6)",
        "loops": "exact full orbit cycles over duration 1..6 (default 2, seamlessly loopable)",
        "echoCount": "Echo trail copies 2..18 (default 10)",
        "trailDecay": "Echo trail decay 0.4..0.95 (default 0.78)",
        "radiusX": "horizontal orbit radius fraction 0.18..0.44 (default 0.34)",
        "radiusY": "vertical orbit radius fraction 0.08..0.28 (default 0.15)",
        "duration": "optional duration hint seconds 0.2..30.0",
        "seed": "int deterministic seed (default 42)",
        "determinism": "deterministic & seamlessly loopable — same props + seed always produces identical frames",
        "use": "Orbiting A<->B light trails with elliptical orbit path, Trim Paths comet tail, Echo motion-blur decay, and Glow",
    },
    "particle-burst": {
        "anchorX": "0.1..0.9 normalized burst X center (default 0.5)",
        "anchorY": "0.1..0.9 normalized burst Y center (default 0.48)",
        "count": "burst particle birth rate 1.0..30.0 (alias: birthRate; default 14.0)",
        "gravity": "vertical gravity -2.0..2.0 (default 0.25; negative rises)",
        "lifespan": "particle longevity seconds 0.3..5.0 (alias: longevity; default 1.6)",
        "velocity": "initial burst velocity 0.2..5.0 (default 2.0)",
        "style": "'explosive' | 'fire' | 'twirly' | 'vortex' (default 'explosive')",
        "color": "birth spark hex color (alias: accent; default '#FDE047')",
        "color2": "death ember hex color (alias: accent2; default '#F97316')",
        "intensity": "glow intensity 0.2..4.0 (default 1.7)",
        "duration": "optional duration hint seconds 0.2..30.0",
        "seed": "int deterministic Random Seed passed to Particle Emitter 2D (default 42)",
        "determinism": "deterministic — Random Seed is pinned on Particle Emitter 2D; same props + seed produces identical frames",
        "use": "Physics-driven Particle Emitter 2D burst with shockwave ring, color ramp, Glow, and Unmult alpha",
    },
    "gold-seal": {
        "label": "central seal inscription (alias: text; default 'SEAL')",
        "subtitle": "optional lower arc / sub-inscription",
        "year": "optional top date / numeral (e.g. '1922')",
        "color": "metallic gold base hex color (alias: accent; default '#D4AF37')",
        "intensity": "metallic sheen & glow intensity 0.2..4.0 (default 1.3)",
        "bevelDepth": "Bevel & Emboss depth 20..400 (default 180)",
        "size": "seal diameter fraction of min(W,H) 0.22..0.55 (default 0.38)",
        "stampSlam": "bool stamp-slam overshoot entrance (default true)",
        "duration": "optional duration hint seconds 0.2..30.0",
        "seed": "int deterministic seed (default 42)",
        "determinism": "deterministic — same props + seed always produces identical frames",
        "use": "Metallic golden seal stamp with serrated medallion edge, native Bevel & Emboss + Satin + Outer Glow layer styles, and Light Sweep glint",
    },
    "formula-card": {
        "formula": "math expression supporting \\frac{a}{b}, \\sqrt{x}, x^2, x_0, \\pi, \\theta, \\sum, \\infty (default 'a^2 + b^2 = c^2')",
        "label": "optional caption above formula",
        "color": "glow & accent hex color (alias: accent; default '#38BDF8')",
        "intensity": "glow intensity 0.2..4.0 (default 1.5)",
        "fontSize": "base formula font size px 36..110 (default 68)",
        "anchorY": "0.2..0.8 normalized vertical center (default 0.48)",
        "showFrame": "bool show glowing editorial accent brackets (default true)",
        "duration": "optional duration hint seconds 0.2..30.0",
        "seed": "int deterministic seed (default 42)",
        "determinism": "deterministic — same props + seed always produces identical frames",
        "use": "Typeset mathematical formula (fractions, square roots, superscripts, subscripts, Greek) with native Outer Glow + Glow",
    },
    "camera-3d-orbit": {
        "label": "centerpiece 3D headline (default 'HERO')",
        "subtitle": "optional 3D subline",
        "color": "accent hex color (alias: accent; default '#F2C759')",
        "orbitDeg": "camera Y-orbit sweep degrees 15..360 (default 65)",
        "elevationDeg": "camera elevation tilt degrees -35..35 (default 12)",
        "dof": "bool enable camera Depth of Field (default false)",
        "intensity": "glow & key light intensity 0.2..4.0 (default 1.3)",
        "duration": "optional duration hint seconds 0.2..30.0",
        "seed": "int deterministic seed (default 42)",
        "determinism": "deterministic — same props + seed always produces identical frames",
        "use": "True 3D camera + Key/Rim lights + 3D orbit rig around a glowing 3D centerpiece medallion and floating orbital rings (with render-time budget guard)",
    },
}

for _tpl_key, _tpl_meta in OVERLAY_TEMPLATE_PROPS.items():
    _tpl_meta.setdefault("seed", "int deterministic seed (default 42)")
    _tpl_meta.setdefault("determinism", "deterministic — same props + seed always produces identical frames")

# Structured validation schemas: prop -> {type, min?, max?, enum?, alias_of?}
_COMMON_COLOR_PROP = {"type": "color"}
_COMMON_SEED_PROP = {"type": "int", "min": 0, "max": 2147483647}
_COMMON_DUR_PROP = {"type": "number", "min": 0.2, "max": 30.0}

OVERLAY_TEMPLATE_SCHEMAS: Dict[str, Dict[str, Dict[str, Any]]] = {
    "lens": {
        "label": {"type": "string"}, "title": {"type": "string"},
        "scale_text": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "water": {
        "label": {"type": "string"}, "title": {"type": "string"},
        "depth_text": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "strata": {
        "label": {"type": "string"}, "title": {"type": "string"},
        "layers": {"type": "int", "min": 3, "max": 6},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "map": {
        "label": {"type": "string"}, "region": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "timeline": {
        "date": {"type": "string"}, "year": {"type": "string"},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "number": {
        "value": {"type": "number", "min": -1e12, "max": 1e12},
        "start_value": {"type": "number", "min": -1e12, "max": 1e12},
        "prefix": {"type": "string"}, "suffix": {"type": "string"},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "radar": {
        "anchorX": {"type": "number", "min": 0.1, "max": 0.9},
        "anchorY": {"type": "number", "min": 0.1, "max": 0.9},
        "frequency": {"type": "number", "min": 0.4, "max": 4.0},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "lightning": {
        "originX": {"type": "number", "min": 0.05, "max": 0.95},
        "originY": {"type": "number", "min": 0.05, "max": 0.95},
        "targetX": {"type": "number", "min": 0.05, "max": 0.95},
        "targetY": {"type": "number", "min": 0.05, "max": 0.95},
        "forking": {"type": "number", "min": 5.0, "max": 60.0},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "rain": {
        "drops": {"type": "number", "min": 800, "max": 12000},
        "wind": {"type": "number", "min": -1500, "max": 1500},
        "speed": {"type": "number", "min": 1000, "max": 7000},
        "opacity": {"type": "number", "min": 10, "max": 85},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "snow": {
        "flakes": {"type": "number", "min": 500, "max": 12000},
        "size": {"type": "number", "min": 1.5, "max": 8.0},
        "wind": {"type": "number", "min": -300, "max": 300},
        "speed": {"type": "number", "min": 30, "max": 400},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "sparks": {
        "anchorX": {"type": "number", "min": 0.1, "max": 0.9},
        "anchorY": {"type": "number", "min": 0.1, "max": 0.95},
        "style": {"type": "enum", "enum": ["fire", "explosive", "twirly", "vortex"]},
        "birthRate": {"type": "number", "min": 1.0, "max": 16.0},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "accent2": _COMMON_COLOR_PROP, "color2": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "spotlight": {
        "anchorX": {"type": "number", "min": 0.15, "max": 0.85},
        "anchorY": {"type": "number", "min": 0.15, "max": 0.85},
        "intensity": {"type": "number", "min": 40.0, "max": 200.0},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "blueprint": {
        "label": {"type": "string"}, "title": {"type": "string"},
        "subtitle": {"type": "string"},
        "gridSize": {"type": "number", "min": 40.0, "max": 140.0},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "callout": {
        "targetX": {"type": "number", "min": 0.15, "max": 0.85},
        "targetY": {"type": "number", "min": 0.18, "max": 0.82},
        "label": {"type": "string"}, "title": {"type": "string"},
        "subtitle": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "gauge": {
        "value": {"type": "number", "min": 0.0, "max": 1e9},
        "max_value": {"type": "number", "min": 1.0, "max": 1e9},
        "suffix": {"type": "string"},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "progress": {
        "value": {"type": "number", "min": 0.0, "max": 1e9},
        "max_value": {"type": "number", "min": 1.0, "max": 1e9},
        "suffix": {"type": "string"},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "frame": {
        "style": {"type": "enum", "enum": ["editorial", "parchment", "neon"]},
        "label": {"type": "string"}, "title": {"type": "string"},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "quote": {
        "label": {"type": "string"}, "quote": {"type": "string"}, "title": {"type": "string"},
        "author": {"type": "string"}, "subtitle": {"type": "string"},
        "style": {"type": "enum", "enum": ["editorial", "parchment"]},
        "accent": _COMMON_COLOR_PROP, "color": _COMMON_COLOR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "glow-text": {
        "text": {"type": "string"}, "label": {"type": "string"}, "title": {"type": "string"},
        "subtitle": {"type": "string"},
        "color": _COMMON_COLOR_PROP, "accent": _COMMON_COLOR_PROP,
        "intensity": {"type": "number", "min": 0.2, "max": 4.0},
        "glowRadius": {"type": "number", "min": 4.0, "max": 120.0},
        "fontSize": {"type": "number", "min": 28.0, "max": 140.0},
        "anchorY": {"type": "number", "min": 0.15, "max": 0.85},
        "duration": _COMMON_DUR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "light-trail-orbit": {
        "labelA": {"type": "string"}, "labelB": {"type": "string"},
        "color": _COMMON_COLOR_PROP, "accent": _COMMON_COLOR_PROP,
        "color2": _COMMON_COLOR_PROP, "accent2": _COMMON_COLOR_PROP,
        "intensity": {"type": "number", "min": 0.2, "max": 4.0},
        "loops": {"type": "int", "min": 1, "max": 6},
        "echoCount": {"type": "int", "min": 2, "max": 18},
        "trailDecay": {"type": "number", "min": 0.4, "max": 0.95},
        "radiusX": {"type": "number", "min": 0.18, "max": 0.44},
        "radiusY": {"type": "number", "min": 0.08, "max": 0.28},
        "duration": _COMMON_DUR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "particle-burst": {
        "anchorX": {"type": "number", "min": 0.1, "max": 0.9},
        "anchorY": {"type": "number", "min": 0.1, "max": 0.9},
        "count": {"type": "number", "min": 1.0, "max": 30.0},
        "birthRate": {"type": "number", "min": 1.0, "max": 30.0},
        "gravity": {"type": "number", "min": -2.0, "max": 2.0},
        "lifespan": {"type": "number", "min": 0.3, "max": 5.0},
        "longevity": {"type": "number", "min": 0.3, "max": 5.0},
        "velocity": {"type": "number", "min": 0.2, "max": 5.0},
        "style": {"type": "enum", "enum": ["explosive", "fire", "twirly", "vortex"]},
        "color": _COMMON_COLOR_PROP, "accent": _COMMON_COLOR_PROP,
        "color2": _COMMON_COLOR_PROP, "accent2": _COMMON_COLOR_PROP,
        "intensity": {"type": "number", "min": 0.2, "max": 4.0},
        "duration": _COMMON_DUR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "gold-seal": {
        "label": {"type": "string"}, "text": {"type": "string"}, "title": {"type": "string"},
        "subtitle": {"type": "string"}, "year": {"type": "string"},
        "color": _COMMON_COLOR_PROP, "accent": _COMMON_COLOR_PROP,
        "intensity": {"type": "number", "min": 0.2, "max": 4.0},
        "bevelDepth": {"type": "number", "min": 20.0, "max": 400.0},
        "size": {"type": "number", "min": 0.22, "max": 0.55},
        "stampSlam": {"type": "bool"},
        "duration": _COMMON_DUR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "formula-card": {
        "formula": {"type": "string"},
        "label": {"type": "string"}, "title": {"type": "string"},
        "color": _COMMON_COLOR_PROP, "accent": _COMMON_COLOR_PROP,
        "intensity": {"type": "number", "min": 0.2, "max": 4.0},
        "fontSize": {"type": "number", "min": 36.0, "max": 110.0},
        "anchorY": {"type": "number", "min": 0.2, "max": 0.8},
        "showFrame": {"type": "bool"},
        "duration": _COMMON_DUR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
    "camera-3d-orbit": {
        "label": {"type": "string"}, "title": {"type": "string"},
        "subtitle": {"type": "string"},
        "color": _COMMON_COLOR_PROP, "accent": _COMMON_COLOR_PROP,
        "orbitDeg": {"type": "number", "min": 15.0, "max": 360.0},
        "elevationDeg": {"type": "number", "min": -35.0, "max": 35.0},
        "dof": {"type": "bool"},
        "intensity": {"type": "number", "min": 0.2, "max": 4.0},
        "duration": _COMMON_DUR_PROP,
        "seed": _COMMON_SEED_PROP,
    },
}


def validate_template_values(template: str, values: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Strictly validate overlay template name and props, raising OverlayTemplateValidationError on any mismatch."""
    tpl = str(template or "").strip().lower()
    if tpl not in OVERLAY_TEMPLATE_SCHEMAS:
        raise OverlayTemplateValidationError(
            "UNKNOWN_TEMPLATE",
            f"Unknown overlay template '{template}'. Expected one of: {', '.join(OVERLAY_TEMPLATES)}",
            field="template",
        )
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise OverlayTemplateValidationError(
            "INVALID_TYPE",
            f"Template 'values' must be an object/dict, got {type(values).__name__}.",
            field="values",
        )

    schema = OVERLAY_TEMPLATE_SCHEMAS[tpl]
    validated: Dict[str, Any] = {}
    for key, raw_val in values.items():
        if raw_val is None:
            continue
        if key not in schema:
            allowed = ", ".join(sorted(schema.keys()))
            raise OverlayTemplateValidationError(
                "UNKNOWN_PROP",
                f"Unknown prop '{key}' for template '{tpl}'. Allowed props: {allowed}",
                field=key,
            )
        rule = schema[key]
        ptype = rule["type"]

        if ptype == "string":
            if not isinstance(raw_val, (str, int, float)):
                raise OverlayTemplateValidationError(
                    "INVALID_TYPE",
                    f"Prop '{key}' for template '{tpl}' must be a string, got {type(raw_val).__name__}.",
                    field=key,
                )
            validated[key] = str(raw_val)
        elif ptype == "bool":
            if not isinstance(raw_val, bool):
                raise OverlayTemplateValidationError(
                    "INVALID_TYPE",
                    f"Prop '{key}' for template '{tpl}' must be a boolean, got {type(raw_val).__name__}.",
                    field=key,
                )
            validated[key] = raw_val
        elif ptype == "int":
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or (isinstance(raw_val, float) and not raw_val.is_integer()):
                raise OverlayTemplateValidationError(
                    "INVALID_TYPE",
                    f"Prop '{key}' for template '{tpl}' must be an integer, got {raw_val!r}.",
                    field=key,
                )
            iv = int(raw_val)
            lo = rule.get("min")
            hi = rule.get("max")
            if (lo is not None and iv < lo) or (hi is not None and iv > hi):
                raise OverlayTemplateValidationError(
                    "OUT_OF_RANGE",
                    f"Prop '{key}'={iv} for template '{tpl}' is out of range [{lo}, {hi}].",
                    field=key,
                )
            validated[key] = iv
        elif ptype == "number":
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                raise OverlayTemplateValidationError(
                    "INVALID_TYPE",
                    f"Prop '{key}' for template '{tpl}' must be a number, got {raw_val!r}.",
                    field=key,
                )
            fv = float(raw_val)
            if math.isnan(fv) or math.isinf(fv):
                raise OverlayTemplateValidationError(
                    "OUT_OF_RANGE",
                    f"Prop '{key}' for template '{tpl}' must be a finite number.",
                    field=key,
                )
            lo = rule.get("min")
            hi = rule.get("max")
            if (lo is not None and fv < lo) or (hi is not None and fv > hi):
                raise OverlayTemplateValidationError(
                    "OUT_OF_RANGE",
                    f"Prop '{key}'={fv} for template '{tpl}' is out of range [{lo}, {hi}].",
                    field=key,
                )
            validated[key] = fv
        elif ptype == "enum":
            sv = str(raw_val).strip().lower()
            allowed_vals = rule["enum"]
            if sv not in allowed_vals:
                raise OverlayTemplateValidationError(
                    "INVALID_ENUM",
                    f"Prop '{key}'='{raw_val}' for template '{tpl}' is invalid. Expected one of: {', '.join(allowed_vals)}.",
                    field=key,
                )
            validated[key] = sv
        elif ptype == "color":
            if not isinstance(raw_val, str):
                raise OverlayTemplateValidationError(
                    "INVALID_COLOR",
                    f"Prop '{key}' for template '{tpl}' must be a hex color string like '#F2C759'.",
                    field=key,
                )
            s = raw_val.strip().lstrip("#")
            if not (re.fullmatch(r"[0-9a-fA-F]{3}", s) or re.fullmatch(r"[0-9a-fA-F]{6}", s)):
                raise OverlayTemplateValidationError(
                    "INVALID_COLOR",
                    f"Prop '{key}'='{raw_val}' for template '{tpl}' is not a valid #RGB or #RRGGBB hex color.",
                    field=key,
                )
            validated[key] = "#" + s.upper()
    return validated


def _hex_to_rgb01(color: str, default: Tuple[float, float, float] = (0.95, 0.78, 0.35)) -> List[float]:
    raw = str(color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        return [
            round(int(raw[0:2], 16) / 255.0, 4),
            round(int(raw[2:4], 16) / 255.0, 4),
            round(int(raw[4:6], 16) / 255.0, 4),
        ]
    return list(default)


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
    except Exception:
        return default
    return max(lo, min(hi, v))


def _js(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False)


def _jsx_preamble(width: int, height: int, duration: float, fps: int, accent_rgb: List[float]) -> str:
    return f"""
var W = {int(width)};
var H = {int(height)};
var DUR = {max(0.2, float(duration)):.4f};
var FPS = {int(fps)};
var ACCENT = {_js(accent_rgb)};
var ACCENT_RGBA = [ACCENT[0], ACCENT[1], ACCENT[2], 1.0];
var WHITE_RGBA = [0.97, 0.96, 0.93, 0.92];
var SOFT_RGBA = [ACCENT[0], ACCENT[1], ACCENT[2], 0.35];

var comp = app.project.items.addComp("Overlay", W, H, 1.0, DUR, FPS);
comp.openInViewer();

function addCircle(parentComp, name, cx, cy, diam, strokeRgb, strokeW, fillRgb) {{
  var sh = parentComp.layers.addShape();
  sh.name = name;
  var g = sh.property("Contents").addProperty("ADBE Vector Group");
  var el = g.property("Contents").addProperty("ADBE Vector Shape - Ellipse");
  el.property("Size").setValue([diam, diam]);
  if (fillRgb) {{
    var fl = g.property("Contents").addProperty("ADBE Vector Graphic - Fill");
    fl.property("Color").setValue(fillRgb);
  }}
  if (strokeRgb && strokeW > 0) {{
    var st = g.property("Contents").addProperty("ADBE Vector Graphic - Stroke");
    st.property("Color").setValue(strokeRgb);
    st.property("Stroke Width").setValue(strokeW);
  }}
  sh.property("Position").setValue([cx - W * 0.5, cy - H * 0.5]);
  return sh;
}}

function addRect(parentComp, name, cx, cy, rw, rh, fillRgb, strokeRgb, strokeW) {{
  var sh = parentComp.layers.addShape();
  sh.name = name;
  var g = sh.property("Contents").addProperty("ADBE Vector Group");
  var rc = g.property("Contents").addProperty("ADBE Vector Shape - Rect");
  rc.property("Size").setValue([rw, rh]);
  if (fillRgb) {{
    var fl = g.property("Contents").addProperty("ADBE Vector Graphic - Fill");
    fl.property("Color").setValue(fillRgb);
  }}
  if (strokeRgb && strokeW > 0) {{
    var st = g.property("Contents").addProperty("ADBE Vector Graphic - Stroke");
    st.property("Color").setValue(strokeRgb);
    st.property("Stroke Width").setValue(strokeW);
  }}
  sh.property("Position").setValue([cx - W * 0.5, cy - H * 0.5]);
  return sh;
}}

function addPath(parentComp, name, vertices, closed, strokeRgb, strokeW, fillRgb) {{
  var sh = parentComp.layers.addShape();
  sh.name = name;
  var g = sh.property("Contents").addProperty("ADBE Vector Group");
  var pg = g.property("Contents").addProperty("ADBE Vector Shape - Group");
  var s = new Shape();
  s.vertices = vertices;
  s.closed = !!closed;
  pg.property("Path").setValue(s);
  if (fillRgb) {{
    var fl = g.property("Contents").addProperty("ADBE Vector Graphic - Fill");
    fl.property("Color").setValue(fillRgb);
  }}
  if (strokeRgb && strokeW > 0) {{
    var st = g.property("Contents").addProperty("ADBE Vector Graphic - Stroke");
    st.property("Color").setValue(strokeRgb);
    st.property("Stroke Width").setValue(strokeW);
  }}
  sh.property("Position").setValue([-W * 0.5, -H * 0.5]);
  return sh;
}}

function addTrimPath(shapeLayer, startEndPct, finalEndPct, t0, t1) {{
  var g = shapeLayer.property("Contents").property(1);
  var trim = g.property("Contents").addProperty("ADBE Vector Filter - Trim");
  trim.property("Start").setValue(0);
  trim.property("End").setValueAtTime(t0, startEndPct);
  trim.property("End").setValueAtTime(t1, finalEndPct);
  return trim;
}}

function addLabel(parentComp, textStr, x, y, sizePx, rgb) {{
  if (!textStr) return null;
  var tx = parentComp.layers.addText(String(textStr));
  var p = tx.property("Source Text");
  var td = p.value;
  td.fontSize = sizePx;
  td.fillColor = rgb || [1, 1, 1];
  p.setValue(td);
  tx.property("Position").setValue([x, y]);
  return tx;
}}

function addGlow(layer, radius, intensity, threshold) {{
  var fx = layer.property("Effects").addProperty("Glow");
  fx.property("Glow Radius").setValue(radius || 28);
  fx.property("Glow Intensity").setValue(intensity || 1.2);
  fx.property("Glow Threshold").setValue(threshold !== undefined ? threshold : 40);
  return fx;
}}

function addDropShadow(layer, opacity, distance, softness, direction) {{
  var fx = layer.property("Effects").addProperty("Drop Shadow");
  fx.property("Opacity").setValue(opacity !== undefined ? opacity : 65);
  fx.property("Distance").setValue(distance !== undefined ? distance : 8);
  fx.property("Softness").setValue(softness !== undefined ? softness : 18);
  fx.property("Direction").setValue(direction !== undefined ? direction : 135);
  return fx;
}}

function addLightSweep(layer, x0, y0, x1, y1, widthPx, intensity, colorRgba) {{
  var fx = layer.property("Effects").addProperty("Light Sweep");
  fx.property("Center").setValueAtTime(0, [x0, y0]);
  fx.property("Center").setValueAtTime(DUR, [x1, y1]);
  fx.property("Width").setValue(widthPx || 65);
  fx.property("Sweep Intensity").setValue(intensity || 75);
  fx.property("Edge Intensity").setValue(85);
  if (colorRgba) fx.property("Light Color").setValue(colorRgba);
  return fx;
}}

function addUnmult(layer) {{
  var fx = layer.property("Effects").addProperty("Unmult");
  fx.property("Background Color").setValue(1); // 1 = Black (1-based in JSX)
  return fx;
}}

function addFxSolid(parentComp, name) {{
  return parentComp.layers.addSolid([0, 0, 0], name, W, H, 1.0, DUR);
}}
"""


def _build_lens_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    label = str(values.get("label") or values.get("title") or "").strip()
    scale_text = str(values.get("scale_text") or values.get("magnification") or "×400").strip()
    return f"""
var cx = W * 0.5;
var cy = H * 0.44;
var baseD = Math.min(W, H) * 0.56;

var outer = addCircle(comp, "LensOuter", cx, cy, baseD, ACCENT_RGBA, 8, null);
outer.property("Scale").setValueAtTime(0, [94, 94]);
outer.property("Scale").setValueAtTime(DUR * 0.5, [103, 103]);
outer.property("Scale").setValueAtTime(DUR, [96, 96]);

var inner = addCircle(comp, "LensInner", cx, cy, baseD * 0.86, [1, 1, 1, 0.55], 3, [ACCENT[0], ACCENT[1], ACCENT[2], 0.08]);
inner.property("Scale").setValueAtTime(0, [102, 102]);
inner.property("Scale").setValueAtTime(DUR * 0.5, [96, 96]);
inner.property("Scale").setValueAtTime(DUR, [101, 101]);

// Reticle crosshairs
addPath(comp, "ReticleH", [[cx - baseD * 0.54, cy], [cx - baseD * 0.36, cy]], false, ACCENT_RGBA, 4, null);
addPath(comp, "ReticleH2", [[cx + baseD * 0.36, cy], [cx + baseD * 0.54, cy]], false, ACCENT_RGBA, 4, null);
addPath(comp, "ReticleV", [[cx, cy - baseD * 0.54], [cx, cy - baseD * 0.36]], false, ACCENT_RGBA, 4, null);
addPath(comp, "ReticleV2", [[cx, cy + baseD * 0.36], [cx, cy + baseD * 0.54]], false, ACCENT_RGBA, 4, null);

// Drifting microscopic specimens inside lens
var specs = [
  [-0.14, -0.10, 26, 0.10, 0.08],
  [0.12, 0.06, 18, -0.11, -0.07],
  [-0.06, 0.14, 22, 0.09, -0.09],
  [0.08, -0.15, 14, -0.08, 0.11]
];
for (var i = 0; i < specs.length; i++) {{
  var sp = specs[i];
  var sx = cx + baseD * sp[0];
  var sy = cy + baseD * sp[1];
  var ex = cx + baseD * sp[3];
  var ey = cy + baseD * sp[4];
  var cell = addCircle(comp, "Specimen_" + i, sx, sy, sp[2], WHITE_RGBA, 2.5, [ACCENT[0], ACCENT[1], ACCENT[2], 0.28]);
  cell.property("Position").setValueAtTime(0, [sx, sy]);
  cell.property("Position").setValueAtTime(DUR, [ex, ey]);
}}

// Scale bar
var barY = cy + baseD * 0.60;
var barW = baseD * 0.28;
addRect(comp, "ScaleBar", cx, barY, barW, 5, WHITE_RGBA, null, 0);
addRect(comp, "ScaleTickL", cx - barW * 0.5, barY - 8, 4, 16, WHITE_RGBA, null, 0);
addRect(comp, "ScaleTickR", cx + barW * 0.5, barY - 8, 4, 16, WHITE_RGBA, null, 0);
addLabel(comp, {_js(scale_text)}, cx - 45, barY + 48, 34, ACCENT);
if ({_js(label)}) {{
  addLabel(comp, {_js(label)}, cx - 180, cy - baseD * 0.62, 42, [1, 1, 1]);
}}
"""


def _build_water_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    label = str(values.get("label") or values.get("title") or "").strip()
    depth = str(values.get("depth_text") or values.get("subtitle") or "").strip()
    return f"""
// Depth haze bands
for (var b = 0; b < 3; b++) {{
  var hy = H * (0.28 + b * 0.22);
  var band = addRect(comp, "DepthHaze_" + b, W * 0.5, hy, W * 0.92, 46, [ACCENT[0], ACCENT[1], ACCENT[2], 0.10], null, 0);
  band.property("Position").setValueAtTime(0, [W * 0.46, hy]);
  band.property("Position").setValueAtTime(DUR, [W * 0.54, hy]);
}}

// Caustic wave arcs
for (var wv = 0; wv < 4; wv++) {{
  var wy = H * (0.22 + wv * 0.16);
  var pts = [
    [W * 0.10, wy],
    [W * 0.35, wy - 28],
    [W * 0.65, wy + 28],
    [W * 0.90, wy]
  ];
  var arc = addPath(comp, "Caustic_" + wv, pts, false, [ACCENT[0], ACCENT[1], ACCENT[2], 0.45], 4, null);
  arc.property("Position").setValueAtTime(0, [-40, 0]);
  arc.property("Position").setValueAtTime(DUR, [40, -18]);
}}

// Rising & drifting water particles
var parts = [
  [0.18, 0.78, 14, 0.22, 0.34],
  [0.34, 0.82, 20, 0.30, 0.26],
  [0.52, 0.75, 12, 0.56, 0.20],
  [0.70, 0.84, 18, 0.65, 0.30],
  [0.82, 0.72, 16, 0.78, 0.24],
  [0.44, 0.66, 24, 0.49, 0.18]
];
for (var i = 0; i < parts.length; i++) {{
  var pt = parts[i];
  var pLayer = addCircle(comp, "Bubble_" + i, W * pt[0], H * pt[1], pt[2], WHITE_RGBA, 2, [ACCENT[0], ACCENT[1], ACCENT[2], 0.22]);
  pLayer.property("Position").setValueAtTime(0, [W * pt[0], H * pt[1]]);
  pLayer.property("Position").setValueAtTime(DUR, [W * pt[3], H * pt[4]]);
}}

if ({_js(label)}) {{
  addLabel(comp, {_js(label)}, W * 0.16, H * 0.18, 44, [1, 1, 1]);
}}
if ({_js(depth)}) {{
  addLabel(comp, {_js(depth)}, W * 0.16, H * 0.24, 34, ACCENT);
}}
"""


def _build_strata_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    label = str(values.get("label") or values.get("title") or "").strip()
    count = max(3, min(6, int(values.get("layers") or 4)))
    return f"""
var count = {count};
var bandW = W * 0.68;
var bandH = 38;
var gap = 18;
var baseY = H * 0.66;
var cx = W * 0.5;

for (var i = 0; i < count; i++) {{
  var ty = baseY - i * (bandH + gap);
  var tStart = (DUR * 0.75) * (i / count);
  var tEnd = Math.min(DUR, tStart + DUR * 0.22);
  var alpha = 0.22 + (i / count) * 0.45;
  var layer = addRect(comp, "Strata_" + i, cx, ty, bandW * (1 - i * 0.05), bandH, [ACCENT[0], ACCENT[1], ACCENT[2], alpha], WHITE_RGBA, 2);
  layer.property("Opacity").setValueAtTime(0, 0);
  layer.property("Opacity").setValueAtTime(tStart, 0);
  layer.property("Opacity").setValueAtTime(tEnd, 100);
  layer.property("Position").setValueAtTime(tStart, [cx, ty - 45]);
  layer.property("Position").setValueAtTime(tEnd, [cx, ty]);
}}

// Deposition / uplift arrow on the right
var ax = cx + bandW * 0.56;
var arrow = addPath(comp, "StrataArrow", [[ax, baseY + 20], [ax, baseY - count * (bandH + gap)]], false, ACCENT_RGBA, 6, null);
var head = addPath(comp, "StrataArrowHead", [[ax - 16, baseY - count * (bandH + gap) + 22], [ax, baseY - count * (bandH + gap)], [ax + 16, baseY - count * (bandH + gap) + 22]], false, ACCENT_RGBA, 6, null);

if ({_js(label)}) {{
  addLabel(comp, {_js(label)}, W * 0.18, baseY - count * (bandH + gap) - 50, 40, [1, 1, 1]);
}}
"""


def _build_map_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    label = str(values.get("label") or values.get("region") or "").strip()
    return f"""
var cx = W * 0.5;
var cy = H * 0.45;
var mw = W * 0.62;
var mh = H * 0.34;

// Stylized coastline / region contour
var coast = [
  [cx - mw * 0.45, cy - mh * 0.25],
  [cx - mw * 0.20, cy - mh * 0.42],
  [cx + mw * 0.12, cy - mh * 0.30],
  [cx + mw * 0.38, cy - mh * 0.10],
  [cx + mw * 0.28, cy + mh * 0.25],
  [cx - mw * 0.05, cy + mh * 0.38],
  [cx - mw * 0.36, cy + mh * 0.18]
];
addPath(comp, "Coastline", coast, true, WHITE_RGBA, 5, [ACCENT[0], ACCENT[1], ACCENT[2], 0.14]);

// Region highlight pulse
var ring = addCircle(comp, "RegionHighlight", cx + mw * 0.05, cy - mh * 0.04, 150, ACCENT_RGBA, 6, [ACCENT[0], ACCENT[1], ACCENT[2], 0.22]);
ring.property("Scale").setValueAtTime(0, [85, 85]);
ring.property("Scale").setValueAtTime(DUR * 0.5, [115, 115]);
ring.property("Scale").setValueAtTime(DUR, [95, 95]);

// Animated path marker
var route = [
  [cx - mw * 0.35, cy + mh * 0.10],
  [cx - mw * 0.08, cy - mh * 0.12],
  [cx + mw * 0.18, cy + mh * 0.02]
];
addPath(comp, "RoutePath", route, false, ACCENT_RGBA, 5, null);
var pin = addCircle(comp, "Pin", route[0][0], route[0][1], 24, WHITE_RGBA, 3, ACCENT_RGBA);
pin.property("Position").setValueAtTime(0, route[0]);
pin.property("Position").setValueAtTime(DUR * 0.5, route[1]);
pin.property("Position").setValueAtTime(DUR, route[2]);

if ({_js(label)}) {{
  addLabel(comp, {_js(label)}, cx - mw * 0.32, cy + mh * 0.52, 42, [1, 1, 1]);
}}
"""


def _build_timeline_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    date_text = str(values.get("date") or values.get("year") or values.get("value") or "80M").strip()
    label = str(values.get("label") or values.get("title") or "").strip()
    return f"""
var ry = H * 0.52;
var x0 = W * 0.14;
var x1 = W * 0.86;

// Main rule + ticks
addPath(comp, "TimelineRule", [[x0, ry], [x1, ry]], false, WHITE_RGBA, 5, null);
for (var t = 0; t <= 4; t++) {{
  var tx = x0 + (x1 - x0) * (t / 4);
  addPath(comp, "Tick_" + t, [[tx, ry - 14], [tx, ry + 14]], false, WHITE_RGBA, 3, null);
}}

// Advancing marker
var marker = addCircle(comp, "TimelineMarker", x0, ry, 30, WHITE_RGBA, 4, ACCENT_RGBA);
marker.property("Position").setValueAtTime(0, [x0, ry]);
marker.property("Position").setValueAtTime(DUR, [x1, ry]);

// Date & label
addLabel(comp, {_js(date_text)}, x0, ry - 68, 72, ACCENT);
if ({_js(label)}) {{
  addLabel(comp, {_js(label)}, x0, ry + 78, 38, [1, 1, 1]);
}}
"""


def _build_number_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    try:
        start_val = float(values.get("start_value") or 0)
    except Exception:
        start_val = 0.0
    try:
        target_val = float(values.get("value") if values.get("value") is not None else (values.get("target_value") or 100))
    except Exception:
        target_val = 100.0
    suffix = str(values.get("suffix") or values.get("unit") or "").strip()
    prefix = str(values.get("prefix") or "").strip()
    label = str(values.get("label") or values.get("title") or "").strip()
    expr_str = (
        f"var s = {start_val}; var e = {target_val}; "
        f"var t = Math.min(1, time / Math.max(0.1, {max(0.2, float(dur)):.4f})); "
        f"var v = Math.round(s + (e - s) * t); "
        f"{_js(prefix)} + v + {_js(suffix)};"
    )
    return f"""
var cx = W * 0.5;
var cy = H * 0.45;

addCircle(comp, "CounterRing", cx, cy, Math.min(W, H) * 0.42, ACCENT_RGBA, 6, [ACCENT[0], ACCENT[1], ACCENT[2], 0.12]);
var bar = addRect(comp, "Underline", cx, cy + 90, 260, 6, ACCENT_RGBA, null, 0);

var numTx = comp.layers.addText({_js(f"{prefix}{int(target_val)}{suffix}")});
var p = numTx.property("Source Text");
var td = p.value;
td.fontSize = 112;
td.fillColor = ACCENT;
p.setValue(td);
numTx.property("Position").setValue([cx - 120, cy + 28]);
p.expression = {_js(expr_str)};

if ({_js(label)}) {{
  addLabel(comp, {_js(label)}, cx - 180, cy + 165, 40, [1, 1, 1]);
}}
"""


# =============================================================================
# 12 NEW EFFECTCRAFT FX & MOTION-GRAPHICS TEMPLATES
# =============================================================================


def _build_radar_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    ax = _clamp(values.get("anchorX"), 0.15, 0.85, 0.5)
    ay = _clamp(values.get("anchorY"), 0.15, 0.85, 0.45)
    freq = _clamp(values.get("frequency"), 0.4, 4.0, 1.4)
    label = str(values.get("label") or values.get("title") or "").strip()
    return f"""
var cx = W * {ax:.4f};
var cy = H * {ay:.4f};
var rad = Math.min(W, H) * 0.30;

// Radio Waves expanding sonar pulses on black solid + Unmult for pure RGBA alpha
var rwLayer = addFxSolid(comp, "RadarWaves");
var rw = rwLayer.property("Effects").addProperty("Radio Waves");
rw.property("Producer Point").setValue([cx, cy]);
rw.property("Wave Motion").property("Frequency").setValue({freq:.3f});
rw.property("Wave Motion").property("Expansion").setValue(140);
rw.property("Wave Motion").property("Lifespan (sec)").setValue(Math.min(DUR, 2.2));
rw.property("Stroke").property("Color").setValue(ACCENT_RGBA);
rw.property("Stroke").property("Start Width").setValue(7);
rw.property("Stroke").property("End Width").setValue(2);
rw.property("Stroke").property("Fade-out Time").setValue(0.8);
addGlow(rwLayer, 26, 1.3, 35);
addUnmult(rwLayer);

// Static concentric reticle rings + crosshairs (ensures crisp frame-1 anchor)
addCircle(comp, "RadarRingOuter", cx, cy, rad * 2.0, [ACCENT[0], ACCENT[1], ACCENT[2], 0.55], 3, null);
addCircle(comp, "RadarRingInner", cx, cy, rad * 1.1, [1, 1, 1, 0.35], 2, null);
addCircle(comp, "RadarCore", cx, cy, 18, WHITE_RGBA, 3, ACCENT_RGBA);
addPath(comp, "CrossH", [[cx - rad * 1.15, cy], [cx + rad * 1.15, cy]], false, [ACCENT[0], ACCENT[1], ACCENT[2], 0.35], 2, null);
addPath(comp, "CrossV", [[cx, cy - rad * 1.15], [cx, cy + rad * 1.15]], false, [ACCENT[0], ACCENT[1], ACCENT[2], 0.35], 2, null);

// Rotating radar sweep arm
var arm = comp.layers.addShape();
arm.name = "SweepArm";
var ag = arm.property("Contents").addProperty("ADBE Vector Group");
var ap = ag.property("Contents").addProperty("ADBE Vector Shape - Group");
var sp = new Shape();
sp.vertices = [[0, 0], [0, -rad]];
sp.closed = false;
ap.property("Path").setValue(sp);
var ast = ag.property("Contents").addProperty("ADBE Vector Graphic - Stroke");
ast.property("Color").setValue(ACCENT_RGBA);
ast.property("Stroke Width").setValue(5);
arm.property("Position").setValue([cx - W * 0.5, cy - H * 0.5]);
arm.property("Rotation").setValueAtTime(0, 0);
arm.property("Rotation").setValueAtTime(DUR, 360 * Math.max(1, Math.round(DUR / 2.5)));
addGlow(arm, 22, 1.4, 30);

if ({_js(label)}) {{
  var lbl = addLabel(comp, {_js(label)}, cx - rad * 0.75, cy + rad * 1.28, 38, [1, 1, 1]);
  addDropShadow(lbl, 75, 4, 10, 135);
}}
"""


def _build_lightning_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    ox = _clamp(values.get("originX"), 0.1, 0.9, 0.5)
    oy = _clamp(values.get("originY"), 0.08, 0.9, 0.16)
    tx = _clamp(values.get("targetX"), 0.1, 0.9, 0.52)
    ty = _clamp(values.get("targetY"), 0.1, 0.92, 0.78)
    forking = _clamp(values.get("forking"), 5.0, 60.0, 30.0)
    return f"""
var bolt = addFxSolid(comp, "LightningBolt");
var fx = bolt.property("Effects").addProperty("Advanced Lightning");
fx.property("Lightning Type").setValue(2); // Strike (1-based)
fx.property("Origin").setValue([W * {ox:.4f}, H * {oy:.4f}]);
fx.property("Direction").setValue([W * {tx:.4f}, H * {ty:.4f}]);
fx.property("Conductivity State").setValueAtTime(0, 1.0);
fx.property("Conductivity State").setValueAtTime(DUR, 1.0 + DUR * 7.5);
fx.property("Forking").setValue({forking:.2f});
fx.property("Turbulence").setValue(1.4);
fx.property("Core Settings").property("Core Radius").setValue(4.0);
fx.property("Core Settings").property("Core Opacity").setValue(95.0);
fx.property("Core Settings").property("Core Color").setValue([1.0, 1.0, 1.0, 1.0]);
fx.property("Glow Settings").property("Glow Radius").setValue(65.0);
fx.property("Glow Settings").property("Glow Opacity").setValue(80.0);
fx.property("Glow Settings").property("Glow Color").setValue(ACCENT_RGBA);
fx.property("Composite On Original").setValue(false);
addGlow(bolt, 32, 1.4, 30);
addUnmult(bolt);
"""


def _build_rain_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    drops = _clamp(values.get("drops"), 800.0, 12000.0, 4500.0)
    wind = _clamp(values.get("wind"), -1500.0, 1500.0, -320.0)
    speed = _clamp(values.get("speed"), 1000.0, 7000.0, 3600.0)
    opacity = _clamp(values.get("opacity"), 10.0, 85.0, 45.0)
    return f"""
var rainLayer = addFxSolid(comp, "RainfallFX");
var fx = rainLayer.property("Effects").addProperty("Rainfall");
fx.property("Drops").setValue({drops:.1f});
fx.property("Size").setValue(1.4);
fx.property("Speed").setValue({speed:.1f});
fx.property("Wind").setValue({wind:.1f});
fx.property("Color").setValue(ACCENT_RGBA);
fx.property("Opacity").setValue({opacity:.1f});
fx.property("Composite With Original").setValue(false);
addUnmult(rainLayer);
"""


def _build_snow_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    flakes = _clamp(values.get("flakes"), 500.0, 12000.0, 3500.0)
    size = _clamp(values.get("size"), 1.5, 8.0, 3.8)
    wind = _clamp(values.get("wind"), -300.0, 300.0, 45.0)
    speed = _clamp(values.get("speed"), 30.0, 400.0, 120.0)
    return f"""
var snowLayer = addFxSolid(comp, "SnowfallFX");
var fx = snowLayer.property("Effects").addProperty("Snowfall");
fx.property("Flakes").setValue({flakes:.1f});
fx.property("Size").setValue({size:.2f});
fx.property("Speed").setValue({speed:.1f});
fx.property("Wind").setValue({wind:.1f});
fx.property("Color").setValue(ACCENT_RGBA);
fx.property("Opacity").setValue(85.0);
fx.property("Composite With Original").setValue(false);
addUnmult(snowLayer);
"""


def _build_sparks_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    ax = _clamp(values.get("anchorX"), 0.1, 0.9, 0.5)
    ay = _clamp(values.get("anchorY"), 0.15, 0.92, 0.76)
    birth_rate = _clamp(values.get("birthRate"), 1.0, 16.0, 5.5)
    style = str(values.get("style") or "fire").strip().lower()
    # 1-based enum for Particle Emitter 2D -> Physics -> Animation:
    # 1=Explosive, 2=Direction Axis, 3=Cone Axis, 4=Viscouse, 5=Twirly, 6=Vortex, 7=Fire
    anim_map = {"explosive": 1, "twirly": 5, "vortex": 6, "fire": 7}
    anim_idx = anim_map.get(style, 7)
    accent2_rgb = _hex_to_rgb01(str(values.get("accent2") or values.get("color2") or "#EA580C"), (0.92, 0.35, 0.05))
    seed = int(values.get("seed", 42))
    return f"""
var accent2 = {_js(accent2_rgb)};
var accent2Rgba = [accent2[0], accent2[1], accent2[2], 1.0];

var spLayer = comp.layers.addSolid([0, 0, 0], "SparksEmitter", W, H, 1.0, DUR + 2.0);
// Pre-roll startTime so particles are already visible and active at frame 0
spLayer.startTime = -1.4;
var pe = spLayer.property("Effects").addProperty("Particle Emitter 2D");
pe.property("Birth Rate").setValue({birth_rate:.2f});
pe.property("Longevity (sec)").setValue(2.4);
pe.property("Producer").property("Position").setValue([W * {ax:.4f}, H * {ay:.4f}]);
pe.property("Producer").property("Radius X").setValue(Math.round(W * 0.22));
pe.property("Producer").property("Radius Y").setValue(Math.round(H * 0.04));
pe.property("Physics").property("Animation").setValue({anim_idx});
pe.property("Physics").property("Velocity").setValue(1.4);
pe.property("Physics").property("Gravity").setValue({-0.35 if style == 'fire' else 0.25});
pe.property("Particle").property("Particle Type").setValue(3); // Faded Sphere (1-based)
pe.property("Particle").property("Birth Size").setValue(0.32);
pe.property("Particle").property("Death Size").setValue(0.06);
pe.property("Particle").property("Max Opacity").setValue(90.0);
pe.property("Particle").property("Birth Color").setValue(ACCENT_RGBA);
pe.property("Particle").property("Death Color").setValue(accent2Rgba);
pe.property("Random Seed").setValue({seed});
addGlow(spLayer, 28, 1.5, 30);
addUnmult(spLayer);
"""


def _build_spotlight_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    ax = _clamp(values.get("anchorX"), 0.15, 0.85, 0.5)
    ay = _clamp(values.get("anchorY"), 0.15, 0.85, 0.44)
    intensity = _clamp(values.get("intensity"), 40.0, 200.0, 115.0)
    label = str(values.get("label") or values.get("title") or "").strip()
    return f"""
var cx = W * {ax:.4f};
var cy = H * {ay:.4f};
var diam = Math.min(W, H) * 0.44;

// Glowing focal aperture ring with Radial Light Burst
var burstRing = addCircle(comp, "SpotlightRing", cx, cy, diam, ACCENT_RGBA, 9, [ACCENT[0], ACCENT[1], ACCENT[2], 0.08]);
addTrimPath(burstRing, 18, 100, 0, Math.min(DUR * 0.55, 1.2));
var lb = burstRing.property("Effects").addProperty("Radial Light Burst");
lb.property("Center").setValue([cx, cy]);
lb.property("Intensity").setValue({intensity:.1f});
lb.property("Ray Length").setValue(45.0);
lb.property("Set Color").setValue(true);
lb.property("Color").setValue(ACCENT_RGBA);
addGlow(burstRing, 30, 1.35, 35);

// Inner breathing ring
var inner = addCircle(comp, "SpotlightInner", cx, cy, diam * 0.78, WHITE_RGBA, 3, null);
inner.property("Scale").setValueAtTime(0, [94, 94]);
inner.property("Scale").setValueAtTime(DUR * 0.5, [104, 104]);
inner.property("Scale").setValueAtTime(DUR, [96, 96]);

// Subtle corner ticks around focal circle
var r = diam * 0.56;
addPath(comp, "TickNW", [[cx - r, cy - r + 24], [cx - r, cy - r], [cx - r + 24, cy - r]], false, ACCENT_RGBA, 4, null);
addPath(comp, "TickNE", [[cx + r - 24, cy - r], [cx + r, cy - r], [cx + r, cy - r + 24]], false, ACCENT_RGBA, 4, null);
addPath(comp, "TickSW", [[cx - r, cy + r - 24], [cx - r, cy + r], [cx - r + 24, cy + r]], false, ACCENT_RGBA, 4, null);
addPath(comp, "TickSE", [[cx + r - 24, cy + r], [cx + r, cy + r], [cx + r, cy + r - 24]], false, ACCENT_RGBA, 4, null);

if ({_js(label)}) {{
  var lbl = addLabel(comp, {_js(label)}, cx - diam * 0.45, cy + r + 56, 40, [1, 1, 1]);
  addDropShadow(lbl, 80, 4, 12, 135);
}}
"""


def _build_blueprint_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    label = str(values.get("label") or values.get("title") or "").strip()
    subtitle = str(values.get("subtitle") or "").strip()
    grid_size = _clamp(values.get("gridSize"), 40.0, 140.0, 72.0)
    return f"""
// Subtle technical blueprint grid masked to central band so top-left (0,0) stays 100% transparent
var gx0 = W * 0.08;
var gx1 = W * 0.92;
var gy0 = H * 0.16;
var gy1 = H * 0.78;
var bw = gx1 - gx0;
var bh = gy1 - gy0;

var gridLayer = comp.layers.addSolid([0, 0, 0], "BlueprintGrid", Math.round(bw), Math.round(bh), 1.0, DUR);
gridLayer.property("Position").setValue([W * 0.5, (gy0 + gy1) * 0.5]);
var gf = gridLayer.property("Effects").addProperty("Grid");
gf.property("Size From").setValue(2); // Width Slider (1-based)
gf.property("Width").setValue({grid_size:.1f});
gf.property("Border").setValue(1.5);
gf.property("Color").setValue([ACCENT[0], ACCENT[1], ACCENT[2], 0.35]);
gf.property("Opacity").setValue(32.0);
addUnmult(gridLayer);

// Animated HUD frame via Trim Paths
var hud = addPath(comp, "HudFrame", [[gx0, gy0], [gx1, gy0], [gx1, gy1], [gx0, gy1]], true, ACCENT_RGBA, 4, null);
addTrimPath(hud, 12, 100, 0, Math.min(DUR * 0.5, 1.2));
addGlow(hud, 18, 1.1, 45);

// Reinforced corner brackets
var ck = 42;
addPath(comp, "BrTL", [[gx0, gy0 + ck], [gx0, gy0], [gx0 + ck, gy0]], false, WHITE_RGBA, 7, null);
addPath(comp, "BrTR", [[gx1 - ck, gy0], [gx1, gy0], [gx1, gy0 + ck]], false, WHITE_RGBA, 7, null);
addPath(comp, "BrBL", [[gx0, gy1 - ck], [gx0, gy1], [gx0 + ck, gy1]], false, WHITE_RGBA, 7, null);
addPath(comp, "BrBR", [[gx1 - ck, gy1], [gx1, gy1], [gx1, gy1 - ck]], false, WHITE_RGBA, 7, null);

// Animated scanning measurement line
var scan = addPath(comp, "ScanLine", [[gx0 + 14, gy0 + 20], [gx1 - 14, gy0 + 20]], false, [ACCENT[0], ACCENT[1], ACCENT[2], 0.75], 3, null);
scan.property("Position").setValueAtTime(0, [-W * 0.5, -H * 0.5]);
scan.property("Position").setValueAtTime(DUR, [-W * 0.5, -H * 0.5 + bh - 40]);
addGlow(scan, 16, 1.4, 30);

if ({_js(label)}) {{
  var lbl = addLabel(comp, {_js(label)}, gx0 + 28, gy0 - 24, 42, [1, 1, 1]);
  addDropShadow(lbl, 75, 4, 10, 135);
}}
if ({_js(subtitle)}) {{
  var sub = addLabel(comp, {_js(subtitle)}, gx0 + 28, gy1 + 52, 30, ACCENT);
  addDropShadow(sub, 75, 4, 10, 135);
}}
"""


def _build_callout_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    tx = _clamp(values.get("targetX"), 0.18, 0.82, 0.52)
    ty = _clamp(values.get("targetY"), 0.22, 0.78, 0.48)
    label = str(values.get("label") or values.get("title") or "DETAIL").strip()
    subtitle = str(values.get("subtitle") or "").strip()
    return f"""
var tx = W * {tx:.4f};
var ty = H * {ty:.4f};
var dirX = (tx > W * 0.5) ? -1 : 1;
var elbowX = tx + dirX * Math.min(W, H) * 0.14;
var elbowY = ty - Math.min(W, H) * 0.12;
var endX = elbowX + dirX * Math.min(W, H) * 0.24;

// Pulsing target anchor
var ring = addCircle(comp, "CalloutPulse", tx, ty, 54, ACCENT_RGBA, 4, [ACCENT[0], ACCENT[1], ACCENT[2], 0.18]);
ring.property("Scale").setValueAtTime(0, [85, 85]);
ring.property("Scale").setValueAtTime(DUR * 0.5, [120, 120]);
ring.property("Scale").setValueAtTime(DUR, [92, 92]);
addCircle(comp, "CalloutDot", tx, ty, 18, WHITE_RGBA, 3, ACCENT_RGBA);

// Trim Paths animated leader line
var leader = addPath(comp, "LeaderLine", [[tx, ty], [elbowX, elbowY], [endX, elbowY]], false, ACCENT_RGBA, 5, null);
addTrimPath(leader, 15, 100, 0, Math.min(DUR * 0.4, 0.85));
addDropShadow(leader, 70, 5, 12, 135);

// Accent bar with Light Sweep sheen
var barCx = (elbowX + endX) * 0.5;
var barW = Math.abs(endX - elbowX);
var bar = addRect(comp, "AccentBar", barCx, elbowY + 8, barW, 8, ACCENT_RGBA, null, 0);
addLightSweep(bar, barCx - barW * 0.6, elbowY, barCx + barW * 0.6, elbowY, 45, 90, [1, 1, 1, 1]);

var textX = Math.min(elbowX, endX) + 8;
var lbl = addLabel(comp, {_js(label)}, textX, elbowY - 18, 42, [1, 1, 1]);
addDropShadow(lbl, 80, 4, 12, 135);
if ({_js(subtitle)}) {{
  var sub = addLabel(comp, {_js(subtitle)}, textX, elbowY + 46, 30, ACCENT);
  addDropShadow(sub, 80, 4, 10, 135);
}}
"""


def _build_gauge_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    max_val = max(1.0, _clamp(values.get("max_value"), 1.0, 1e9, 100.0))
    target_val = _clamp(values.get("value"), 0.0, max_val, min(78.0, max_val))
    pct = max(5.0, min(100.0, (target_val / max_val) * 100.0))
    suffix = str(values.get("suffix") if values.get("suffix") is not None else "%").strip()
    label = str(values.get("label") or values.get("title") or "").strip()
    expr_str = (
        f"var e = {target_val:.4f}; "
        f"var t = Math.min(1, time / Math.max(0.15, {min(dur * 0.72, 2.2):.4f})); "
        f"var u = 1 - t; "
        f"Math.round(e * (1 - u * u * u)) + {_js(suffix)};"
    )
    return f"""
var cx = W * 0.5;
var cy = H * 0.44;
var diam = Math.min(W, H) * 0.44;

// Track ring
addCircle(comp, "GaugeTrack", cx, cy, diam, [1, 1, 1, 0.22], 18, [0, 0, 0, 0.25]);

// Animated active arc via Trim Paths
var arc = addCircle(comp, "GaugeArc", cx, cy, diam, ACCENT_RGBA, 20, null);
addTrimPath(arc, 6, {pct:.2f}, 0, Math.min(DUR * 0.72, 2.2));
addGlow(arc, 24, 1.3, 35);

// Live counting readout
var readout = comp.layers.addText({_js(f"{int(round(target_val))}{suffix}")});
var rp = readout.property("Source Text");
var rtd = rp.value;
rtd.fontSize = 96;
rtd.fillColor = ACCENT;
rp.setValue(rtd);
readout.property("Position").setValue([cx - 95, cy + 32]);
rp.expression = {_js(expr_str)};
addDropShadow(readout, 75, 4, 12, 135);

if ({_js(label)}) {{
  var lbl = addLabel(comp, {_js(label)}, cx - diam * 0.46, cy + diam * 0.66, 38, [1, 1, 1]);
  addDropShadow(lbl, 75, 4, 10, 135);
}}
"""


def _build_progress_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    max_val = max(1.0, _clamp(values.get("max_value"), 1.0, 1e9, 100.0))
    target_val = _clamp(values.get("value"), 0.0, max_val, min(75.0, max_val))
    pct = max(5.0, min(100.0, (target_val / max_val) * 100.0))
    suffix = str(values.get("suffix") if values.get("suffix") is not None else "%").strip()
    label = str(values.get("label") or values.get("title") or "").strip()
    expr_str = (
        f"var e = {target_val:.4f}; "
        f"var t = Math.min(1, time / Math.max(0.15, {min(dur * 0.7, 2.0):.4f})); "
        f"var u = 1 - t; "
        f"Math.round(e * (1 - u * u * u)) + {_js(suffix)};"
    )
    return f"""
var x0 = W * 0.14;
var x1 = W * 0.86;
var barW = x1 - x0;
var by = H * 0.52;

// Track bar
var track = addPath(comp, "ProgressTrack", [[x0, by], [x1, by]], false, [1, 1, 1, 0.25], 24, null);
addDropShadow(track, 65, 5, 12, 135);

// Animated fill bar via Trim Paths + Light Sweep metallic sheen
var fillBar = addPath(comp, "ProgressFill", [[x0, by], [x1, by]], false, ACCENT_RGBA, 24, null);
addTrimPath(fillBar, 8, {pct:.2f}, 0, Math.min(DUR * 0.7, 2.0));
addLightSweep(fillBar, x0, by, x1, by, 70, 95, [1, 1, 1, 1]);
addGlow(fillBar, 18, 1.1, 45);

// Live percentage readout
var valTx = comp.layers.addText({_js(f"{int(round(target_val))}{suffix}")});
var vp = valTx.property("Source Text");
var vtd = vp.value;
vtd.fontSize = 64;
vtd.fillColor = ACCENT;
vp.setValue(vtd);
valTx.property("Position").setValue([x1 - 150, by - 42]);
vp.expression = {_js(expr_str)};
addDropShadow(valTx, 75, 4, 10, 135);

if ({_js(label)}) {{
  var lbl = addLabel(comp, {_js(label)}, x0, by - 44, 40, [1, 1, 1]);
  addDropShadow(lbl, 75, 4, 10, 135);
}}
"""


def _build_frame_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    style = str(values.get("style") or "editorial").strip().lower()
    label = str(values.get("label") or values.get("title") or "").strip()
    use_rough = style == "parchment"
    use_neon = style == "neon"
    return f"""
var mx = W * 0.06;
var my = H * 0.06;
var x0 = mx;
var x1 = W - mx;
var y0 = my;
var y1 = H - my;

var border = addPath(comp, "FrameBorder", [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], true, ACCENT_RGBA, {7 if use_neon else 5}, null);
addTrimPath(border, 14, 100, 0, Math.min(DUR * 0.65, 1.6));
{"var re = border.property('Effects').addProperty('Roughen Edges'); re.property('Border').setValue(5); re.property('Scale').setValue(45);" if use_rough else ""}
{"addGlow(border, 30, 1.6, 25);" if use_neon else "addLightSweep(border, x0, y0, x1, y1, 90, 85, [1, 1, 1, 1]);"}

// Inner hairline accent
var inset = 16;
addPath(comp, "InnerLineTop", [[x0 + inset, y0 + inset], [x0 + inset + 120, y0 + inset]], false, WHITE_RGBA, 2.5, null);
addPath(comp, "InnerLineBot", [[x1 - inset - 120, y1 - inset], [x1 - inset, y1 - inset]], false, WHITE_RGBA, 2.5, null);

// Corner ornaments
var ck = 36;
addPath(comp, "CornerTL", [[x0 - 8, y0 + ck], [x0 - 8, y0 - 8], [x0 + ck, y0 - 8]], false, WHITE_RGBA, 4, null);
addPath(comp, "CornerBR", [[x1 - ck, y1 + 8], [x1 + 8, y1 + 8], [x1 + 8, y1 - ck]], false, WHITE_RGBA, 4, null);

if ({_js(label)}) {{
  var lbl = addLabel(comp, {_js(label)}, x0 + 32, y0 + 64, 38, [1, 1, 1]);
  addDropShadow(lbl, 80, 4, 10, 135);
}}
"""


def _build_quote_jsx(values: Dict[str, Any], w: int, h: int, dur: float) -> str:
    label = str(values.get("label") or values.get("quote") or values.get("title") or "“”").strip()
    author = str(values.get("author") or values.get("subtitle") or "").strip()
    style = str(values.get("style") or "editorial").strip().lower()
    use_rough = style == "parchment"
    return f"""
var x0 = W * 0.14;
var y0 = H * 0.36;
var ruleH = 190;

// Vertical animated accent rule with Light Sweep (and optional Roughen Edges)
var rule = addPath(comp, "QuoteRule", [[x0, y0], [x0, y0 + ruleH]], false, ACCENT_RGBA, 9, null);
addTrimPath(rule, 20, 100, 0, Math.min(DUR * 0.4, 0.8));
{"var re = rule.property('Effects').addProperty('Roughen Edges'); re.property('Border').setValue(4); re.property('Scale').setValue(35);" if use_rough else ""}
addLightSweep(rule, x0, y0, x0, y0 + ruleH, 55, 95, [1, 1, 1, 1]);
addDropShadow(rule, 75, 4, 12, 135);

// Horizontal top flourish
var topRule = addPath(comp, "TopFlourish", [[x0 + 24, y0 + 4], [x0 + 180, y0 + 4]], false, WHITE_RGBA, 3, null);
addTrimPath(topRule, 15, 100, 0, Math.min(DUR * 0.45, 0.9));

// Quote text fade-in & slight slide
var qTx = addLabel(comp, {_js(label)}, x0 + 34, y0 + 78, 48, [1, 1, 1]);
qTx.property("Opacity").setValueAtTime(0, 25);
qTx.property("Opacity").setValueAtTime(Math.min(DUR * 0.35, 0.65), 100);
qTx.property("Position").setValueAtTime(0, [x0 + 54, y0 + 78]);
qTx.property("Position").setValueAtTime(Math.min(DUR * 0.35, 0.65), [x0 + 34, y0 + 78]);
addDropShadow(qTx, 85, 5, 14, 135);

if ({_js(author)}) {{
  var aTx = addLabel(comp, {_js(author)}, x0 + 34, y0 + 150, 32, ACCENT);
  aTx.property("Opacity").setValueAtTime(0, 0);
  aTx.property("Opacity").setValueAtTime(Math.min(DUR * 0.5, 0.9), 100);
  addDropShadow(aTx, 80, 4, 10, 135);
}}
"""


def _build_glow_text_spec(values: Dict[str, Any], w: int, h: int, dur: float, accent_rgb: List[float]) -> Tuple[str, List[Dict[str, Any]]]:
    text = str(values.get("text") or values.get("label") or values.get("title") or "GLOW").strip()
    subtitle = str(values.get("subtitle") or "").strip()
    intensity = _clamp(values.get("intensity"), 0.2, 4.0, 1.6)
    glow_radius = _clamp(values.get("glowRadius"), 4.0, 120.0, 32.0)
    font_size = _clamp(values.get("fontSize"), 28.0, 140.0, 74.0)
    ay = _clamp(values.get("anchorY"), 0.15, 0.85, 0.48)
    seed = int(values.get("seed", 42))
    phase = round(((seed % 997) / 997.0) * 6.2831, 4)

    est_w = min(w * 0.78, max(220.0, len(text) * font_size * 0.56))
    jsx = f"""
var cx = W * 0.5;
var cy = H * {ay:.4f};
var ruleHalf = {est_w * 0.5:.1f};

// Glowing accent rule beneath headline
var bar = addPath(comp, "GlowRule", [[cx - ruleHalf, cy + {font_size * 0.42:.1f}], [cx + ruleHalf, cy + {font_size * 0.42:.1f}]], false, ACCENT_RGBA, 5, null);
addTrimPath(bar, 15, 100, 0, Math.min(DUR * 0.4, 0.7));
addGlow(bar, {glow_radius * 0.85:.1f}, {intensity:.2f}, 25);

// Main glowing headline (EffectCraft text layers are center-anchored at Position)
var mainTx = addLabel(comp, {_js(text)}, cx, cy, {font_size:.1f}, [1, 1, 1]);
mainTx.name = "GlowHeadline";
mainTx.property("Opacity").setValueAtTime(0, 30);
mainTx.property("Opacity").setValueAtTime(Math.min(DUR * 0.28, 0.55), 100);
mainTx.property("Scale").setValueAtTime(0, [92, 92]);
mainTx.property("Scale").setValueAtTime(Math.min(DUR * 0.28, 0.55), [103, 103]);
mainTx.property("Scale").setValueAtTime(Math.min(DUR * 0.42, 0.80), [100, 100]);
var fxGlow = addGlow(mainTx, {glow_radius:.1f}, {intensity:.2f}, 22);
fxGlow.property("Glow Intensity").expression = "{intensity:.2f} + 0.25 * Math.sin(time * 3.14159 + {phase})";
addDropShadow(mainTx, 75, 4, 14, 135);

if ({_js(subtitle)}) {{
  var subTx = addLabel(comp, {_js(subtitle)}, cx, cy + {font_size * 0.98:.1f}, {max(24.0, font_size * 0.46):.1f}, ACCENT);
  subTx.name = "GlowSubtitle";
  subTx.property("Opacity").setValueAtTime(0, 0);
  subTx.property("Opacity").setValueAtTime(Math.min(DUR * 0.45, 0.85), 95);
  addGlow(subTx, {glow_radius * 0.55:.1f}, {intensity * 0.75:.2f}, 30);
}}
"""
    glow_rgba = [accent_rgb[0], accent_rgb[1], accent_rgb[2], 1.0]
    post_commands = [
        {"command": "layer.style.add", "params": {"style": "outerGlow", "layers": ["GlowHeadline"]}},
        {"command": "prop.set", "params": {"layer": "GlowHeadline", "path": "layerStyles/outerGlow/color", "value": glow_rgba}},
        {"command": "prop.set", "params": {"layer": "GlowHeadline", "path": "layerStyles/outerGlow/size", "value": round(glow_radius * 0.65, 1)}},
        {"command": "prop.set", "params": {"layer": "GlowHeadline", "path": "layerStyles/outerGlow/opacity", "value": min(100.0, round(55.0 + intensity * 18.0, 1))}},
        {"command": "prop.set", "params": {"layer": "GlowHeadline", "path": "layerStyles/outerGlow/spread", "value": 12.0}},
    ]
    return jsx, post_commands


def _build_light_trail_orbit_spec(values: Dict[str, Any], w: int, h: int, dur: float, accent_rgb: List[float]) -> Tuple[str, List[Dict[str, Any]]]:
    label_a = str(values.get("labelA") or "A").strip()
    label_b = str(values.get("labelB") or "B").strip()
    accent2_rgb = _hex_to_rgb01(str(values.get("color2") or values.get("accent2") or "#F59E0B"), (0.96, 0.62, 0.04))
    intensity = _clamp(values.get("intensity"), 0.2, 4.0, 1.6)
    loops = int(_clamp(values.get("loops"), 1, 6, 2))
    echo_count = int(_clamp(values.get("echoCount"), 2, 18, 10))
    trail_decay = _clamp(values.get("trailDecay"), 0.4, 0.95, 0.78)
    rx_frac = _clamp(values.get("radiusX"), 0.18, 0.44, 0.34)
    ry_frac = _clamp(values.get("radiusY"), 0.08, 0.28, 0.15)
    seed = int(values.get("seed", 42))
    phase_offset = round(((seed % 360) / 360.0) * 6.2831853, 5)

    jsx = f"""
var cx = W * 0.5;
var cy = H * 0.48;
var rx = W * {rx_frac:.4f};
var ry = H * {ry_frac:.4f};
var accent2 = {_js(accent2_rgb)};
var accent2Rgba = [accent2[0], accent2[1], accent2[2], 1.0];

// Subtle orbital guide ellipse (A <-> B loop track)
var trackPts = [];
var segs = 48;
for (var i = 0; i < segs; i++) {{
  var ang = (i / segs) * Math.PI * 2;
  trackPts.push([cx + Math.cos(ang) * rx, cy + Math.sin(ang) * ry]);
}}
var guide = addPath(comp, "OrbitGuide", trackPts, true, [ACCENT[0], ACCENT[1], ACCENT[2], 0.32], 3, null);
addGlow(guide, 16, {intensity * 0.6:.2f}, 35);

// Focal Node A (left) and Node B (right)
var ax = cx - rx;
var bx = cx + rx;
var nodeA = addCircle(comp, "NodeA", ax, cy, 42, ACCENT_RGBA, 4, [ACCENT[0], ACCENT[1], ACCENT[2], 0.22]);
addGlow(nodeA, 22, {intensity * 0.9:.2f}, 30);
var nodeB = addCircle(comp, "NodeB", bx, cy, 42, accent2Rgba, 4, [accent2[0], accent2[1], accent2[2], 0.22]);
addGlow(nodeB, 22, {intensity * 0.9:.2f}, 30);

if ({_js(label_a)}) {{
  var tA = addLabel(comp, {_js(label_a)}, ax - 18, cy + 56, 34, [1, 1, 1]);
  addDropShadow(tA, 80, 3, 10, 135);
}}
if ({_js(label_b)}) {{
  var tB = addLabel(comp, {_js(label_b)}, bx - 18, cy + 56, 34, [1, 1, 1]);
  addDropShadow(tB, 80, 3, 10, 135);
}}

// Comet arc trail (Trim Paths rotating around the ellipse — use literal duration in expression)
var comet = addPath(comp, "CometArc", trackPts, true, ACCENT_RGBA, 8, null);
var cg = comet.property("Contents").property(1);
var cTrim = cg.property("Contents").addProperty("ADBE Vector Filter - Trim");
cTrim.property("Start").setValue(0);
cTrim.property("End").setValue(24);
cTrim.property("Offset").expression = "({loops} * 360.0 * (time / {dur:.4f})) + {(phase_offset * 180.0 / math.pi):.2f}";
addGlow(comet, 26, {intensity:.2f}, 20);

// Counter-orbiting comet arc
var comet2 = addPath(comp, "CometArcB", trackPts, true, accent2Rgba, 7, null);
var cg2 = comet2.property("Contents").property(1);
var cTrim2 = cg2.property("Contents").addProperty("ADBE Vector Filter - Trim");
cTrim2.property("Start").setValue(0);
cTrim2.property("End").setValue(22);
cTrim2.property("Offset").expression = "({loops} * 360.0 * (time / {dur:.4f})) + {(phase_offset * 180.0 / math.pi + 180.0):.2f}";
addGlow(comet2, 26, {intensity:.2f}, 20);

// Luminous orb A -> B with native Echo motion-blur trail
var orb1 = addCircle(comp, "OrbitOrbA", cx, cy, 26, [1, 1, 1, 1], 3, ACCENT_RGBA);
orb1.property("Position").expression =
  "var a = ({loops} * Math.PI * 2 * (time / {dur:.4f})) + {phase_offset};" +
  "[Math.cos(a) * " + rx + ", Math.sin(a) * " + ry + "]";
var echo1 = orb1.property("Effects").addProperty("Echo");
echo1.property("Echo Time (seconds)").setValue(-0.025);
echo1.property("Number Of Echoes").setValue({echo_count});
echo1.property("Starting Intensity").setValue(0.95);
echo1.property("Decay").setValue({trail_decay:.3f});
echo1.property("Echo Operator").setValue(1);
addGlow(orb1, 32, {intensity * 1.15:.2f}, 18);

// Counter-orbiting luminous orb B -> A with native Echo motion-blur trail
var orb2 = addCircle(comp, "OrbitOrbB", cx, cy, 24, [1, 1, 1, 1], 3, accent2Rgba);
orb2.property("Position").expression =
  "var a = ({loops} * Math.PI * 2 * (time / {dur:.4f})) + {phase_offset} + Math.PI;" +
  "[Math.cos(a) * " + rx + ", Math.sin(a) * " + ry + "]";
var echo2 = orb2.property("Effects").addProperty("Echo");
echo2.property("Echo Time (seconds)").setValue(-0.025);
echo2.property("Number Of Echoes").setValue({echo_count});
echo2.property("Starting Intensity").setValue(0.95);
echo2.property("Decay").setValue({trail_decay:.3f});
echo2.property("Echo Operator").setValue(1);
addGlow(orb2, 32, {intensity * 1.15:.2f}, 18);
"""
    return jsx, []


def _build_particle_burst_spec(values: Dict[str, Any], w: int, h: int, dur: float, accent_rgb: List[float]) -> Tuple[str, List[Dict[str, Any]]]:
    ax = _clamp(values.get("anchorX"), 0.1, 0.9, 0.5)
    ay = _clamp(values.get("anchorY"), 0.1, 0.9, 0.48)
    count = _clamp(values.get("count") if "count" in values else values.get("birthRate"), 1.0, 30.0, 14.0)
    gravity = _clamp(values.get("gravity"), -2.0, 2.0, 0.25)
    lifespan = _clamp(values.get("lifespan") if "lifespan" in values else values.get("longevity"), 0.3, 5.0, 1.6)
    velocity = _clamp(values.get("velocity"), 0.2, 5.0, 2.0)
    style = str(values.get("style") or "explosive").strip().lower()
    anim_map = {"explosive": 1, "twirly": 5, "vortex": 6, "fire": 7}
    anim_idx = anim_map.get(style, 1)
    accent2_rgb = _hex_to_rgb01(str(values.get("color2") or values.get("accent2") or "#F97316"), (0.98, 0.45, 0.09))
    intensity = _clamp(values.get("intensity"), 0.2, 4.0, 1.7)
    seed = int(values.get("seed", 42))

    jsx = f"""
var cx = W * {ax:.4f};
var cy = H * {ay:.4f};
var accent2 = {_js(accent2_rgb)};
var accent2Rgba = [accent2[0], accent2[1], accent2[2], 1.0];

// Expanding radial flash ring at burst center
var shock = addCircle(comp, "BurstShockwave", cx, cy, 48, ACCENT_RGBA, 7, [ACCENT[0], ACCENT[1], ACCENT[2], 0.15]);
shock.property("Scale").setValueAtTime(0, [25, 25]);
shock.property("Scale").setValueAtTime(Math.min(DUR * 0.35, 0.65), [460, 460]);
shock.property("Opacity").setValueAtTime(0, 95);
shock.property("Opacity").setValueAtTime(Math.min(DUR * 0.38, 0.72), 0);
addGlow(shock, 28, {intensity:.2f}, 20);

// Deterministic Particle Emitter 2D burst with color ramp + Unmult alpha
var burstLayer = comp.layers.addSolid([0, 0, 0], "ParticleBurstEmitter", W, H, 1.0, DUR + 1.0);
burstLayer.startTime = -0.25;
var pe = burstLayer.property("Effects").addProperty("Particle Emitter 2D");
pe.property("Birth Rate").setValueAtTime(-0.25, {count:.2f});
pe.property("Birth Rate").setValueAtTime(0.18, {count * 1.15:.2f});
pe.property("Birth Rate").setValueAtTime(Math.min(DUR * 0.45, 0.75), {max(0.5, count * 0.15):.2f});
pe.property("Longevity (sec)").setValue({lifespan:.2f});
pe.property("Producer").property("Position").setValue([cx, cy]);
pe.property("Producer").property("Radius X").setValue(24);
pe.property("Producer").property("Radius Y").setValue(24);
pe.property("Physics").property("Animation").setValue({anim_idx});
pe.property("Physics").property("Velocity").setValue({velocity:.2f});
pe.property("Physics").property("Gravity").setValue({gravity:.2f});
pe.property("Particle").property("Particle Type").setValue(3); // Faded Sphere (1-based)
pe.property("Particle").property("Birth Size").setValue(0.38);
pe.property("Particle").property("Death Size").setValue(0.04);
pe.property("Particle").property("Max Opacity").setValue(96.0);
pe.property("Particle").property("Birth Color").setValue(ACCENT_RGBA);
pe.property("Particle").property("Death Color").setValue(accent2Rgba);
pe.property("Random Seed").setValue({seed});
addGlow(burstLayer, 30, {intensity:.2f}, 25);
addUnmult(burstLayer);
"""
    return jsx, []


def _build_gold_seal_spec(values: Dict[str, Any], w: int, h: int, dur: float, accent_rgb: List[float]) -> Tuple[str, List[Dict[str, Any]]]:
    label = str(values.get("label") or values.get("text") or values.get("title") or "SEAL").strip()
    subtitle = str(values.get("subtitle") or "").strip()
    year = str(values.get("year") or "").strip()
    intensity = _clamp(values.get("intensity"), 0.2, 4.0, 1.3)
    bevel_depth = _clamp(values.get("bevelDepth"), 20.0, 400.0, 180.0)
    size_frac = _clamp(values.get("size"), 0.22, 0.55, 0.38)
    stamp_slam = bool(values.get("stampSlam", True))

    # Metallic palette derived from accent_rgb
    hi_gold = [min(1.0, round(accent_rgb[0] * 1.18 + 0.08, 4)), min(1.0, round(accent_rgb[1] * 1.15 + 0.06, 4)), min(1.0, round(accent_rgb[2] * 1.05 + 0.04, 4)), 1.0]
    deep_bronze = [round(accent_rgb[0] * 0.42, 4), round(accent_rgb[1] * 0.36, 4), round(accent_rgb[2] * 0.18, 4), 1.0]
    dark_engrave = [round(accent_rgb[0] * 0.25, 4), round(accent_rgb[1] * 0.20, 4), round(accent_rgb[2] * 0.08, 4)]

    jsx = f"""
var cx = W * 0.5;
var cy = H * 0.46;
var diam = Math.min(W, H) * {size_frac:.4f};
var rOuter = diam * 0.52;
var rInner = diam * 0.465;
var HI_GOLD = {_js(hi_gold)};
var DEEP_BRONZE = {_js(deep_bronze)};
var DARK_ENGRAVE = {_js(dark_engrave)};

// 36-tooth serrated medallion perimeter (centered at layer origin so Scale pivots around (cx, cy))
var teethPts = [];
var teeth = 36;
for (var i = 0; i < teeth * 2; i++) {{
  var ang = (i / (teeth * 2)) * Math.PI * 2;
  var rad = (i % 2 === 0) ? rOuter : rInner;
  teethPts.push([Math.cos(ang) * rad, Math.sin(ang) * rad]);
}}
var sealBase = comp.layers.addShape();
sealBase.name = "GoldSealBase";
var sbg = sealBase.property("Contents").addProperty("ADBE Vector Group");
var sbpg = sbg.property("Contents").addProperty("ADBE Vector Shape - Group");
var sbs = new Shape();
sbs.vertices = teethPts;
sbs.closed = true;
sbpg.property("Path").setValue(sbs);
var sbfl = sbg.property("Contents").addProperty("ADBE Vector Graphic - Fill");
sbfl.property("Color").setValue(ACCENT_RGBA);
var sbst = sbg.property("Contents").addProperty("ADBE Vector Graphic - Stroke");
sbst.property("Color").setValue(HI_GOLD);
sbst.property("Stroke Width").setValue(5);
sealBase.property("Position").setValue([cx - W * 0.5, cy - H * 0.5]);
addLightSweep(sealBase, cx - rOuter, cy - rOuter * 0.6, cx + rOuter, cy + rOuter * 0.6, 85, {min(160.0, 90.0 * intensity):.1f}, [1, 0.96, 0.82, 1]);
addDropShadow(sealBase, 85, 8, 22, 135);

// Recessed dark-bronze contrast ring
var recess = addCircle(comp, "GoldSealRecess", cx, cy, diam * 0.82, DEEP_BRONZE, 10, DEEP_BRONZE);
// Raised brushed-gold inner face
var face = addCircle(comp, "GoldSealFace", cx, cy, diam * 0.72, HI_GOLD, 6, ACCENT_RGBA);
addLightSweep(face, cx - rOuter * 0.8, cy - rOuter * 0.5, cx + rOuter * 0.8, cy + rOuter * 0.5, 65, {min(150.0, 80.0 * intensity):.1f}, [1, 0.98, 0.88, 1]);

// Inner filigree hairline ring
var innerLine = addCircle(comp, "GoldSealFiligree", cx, cy, diam * 0.60, HI_GOLD, 2.5, null);

// Stamp-slam overshoot entrance
var slamLayers = [sealBase, recess, face, innerLine];
if ({'true' if stamp_slam else 'false'}) {{
  for (var k = 0; k < slamLayers.length; k++) {{
    var ly = slamLayers[k];
    ly.property("Scale").setValueAtTime(0, [145, 145]);
    ly.property("Scale").setValueAtTime(Math.min(DUR * 0.18, 0.30), [94, 94]);
    ly.property("Scale").setValueAtTime(Math.min(DUR * 0.28, 0.48), [100, 100]);
  }}
}}

// Engraved central label (center-anchored at cx)
var lblSize = Math.max(24, Math.round(diam * 0.115));
var lblTx = addLabel(comp, {_js(label)}, cx, cy + lblSize * 0.28, lblSize, DARK_ENGRAVE);
lblTx.name = "GoldSealLabel";
addDropShadow(lblTx, 60, 2, 3, 315);

if ({_js(year)}) {{
  var yrSize = Math.max(20, Math.round(diam * 0.085));
  var yrTx = addLabel(comp, {_js(year)}, cx, cy - diam * 0.15, yrSize, [1, 0.96, 0.82]);
  yrTx.name = "GoldSealYear";
  addDropShadow(yrTx, 75, 2, 4, 135);
}}
if ({_js(subtitle)}) {{
  var subSize = Math.max(18, Math.round(diam * 0.075));
  var subTx = addLabel(comp, {_js(subtitle)}, cx, cy + diam * 0.20, subSize, [1, 0.96, 0.82]);
  subTx.name = "GoldSealSubtitle";
  addDropShadow(subTx, 75, 2, 4, 135);
}}
"""
    post_commands = [
        {"command": "layer.style.add", "params": {"style": "bevelEmboss", "layers": ["GoldSealBase", "GoldSealFace"]}},
        {"command": "layer.style.add", "params": {"style": "satin", "layers": ["GoldSealFace"]}},
        {"command": "layer.style.add", "params": {"style": "outerGlow", "layers": ["GoldSealBase"]}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/bevelEmboss/depth", "value": round(bevel_depth, 1)}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/bevelEmboss/size", "value": 12.0}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/bevelEmboss/highlightColor", "value": [1.0, 0.97, 0.84, 1.0]}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/bevelEmboss/highlightOpacity", "value": 88.0}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/bevelEmboss/shadowColor", "value": [0.22, 0.14, 0.03, 1.0]}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/bevelEmboss/shadowOpacity", "value": 82.0}},
        {"command": "prop.set", "params": {"layer": "GoldSealFace", "path": "layerStyles/bevelEmboss/depth", "value": round(bevel_depth * 0.85, 1)}},
        {"command": "prop.set", "params": {"layer": "GoldSealFace", "path": "layerStyles/bevelEmboss/size", "value": 9.0}},
        {"command": "prop.set", "params": {"layer": "GoldSealFace", "path": "layerStyles/satin/color", "value": [0.42, 0.28, 0.06, 1.0]}},
        {"command": "prop.set", "params": {"layer": "GoldSealFace", "path": "layerStyles/satin/opacity", "value": 42.0}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/outerGlow/color", "value": hi_gold}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/outerGlow/size", "value": round(18.0 * intensity, 1)}},
        {"command": "prop.set", "params": {"layer": "GoldSealBase", "path": "layerStyles/outerGlow/opacity", "value": min(100.0, round(58.0 * intensity, 1))}},
    ]
    return jsx, post_commands


_MATH_SYMBOLS = {
    r"\pi": "π",
    r"\theta": "θ",
    r"\alpha": "α",
    r"\beta": "β",
    r"\gamma": "γ",
    r"\Delta": "Δ",
    r"\delta": "δ",
    r"\lambda": "λ",
    r"\sigma": "σ",
    r"\Omega": "Ω",
    r"\omega": "ω",
    r"\sum": "∑",
    r"\int": "∫",
    r"\infty": "∞",
    r"\pm": "±",
    r"\times": "×",
    r"\cdot": "·",
    r"\div": "÷",
    r"\approx": "≈",
    r"\neq": "≠",
    r"\le": "≤",
    r"\ge": "≥",
    r"\to": "→",
}


_SUP_MAP = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB_MAP = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")


def _format_inline_math(expr: str) -> str:
    """Format nested \\sqrt{}, ^sup, _sub inside fraction numerators/denominators cleanly as Unicode math."""
    s = _replace_math_symbols(expr)
    s = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", s)
    s = re.sub(r"\^\{([^{}]+)\}", lambda m: m.group(1).translate(_SUP_MAP), s)
    s = re.sub(r"\^([0-9n])", lambda m: m.group(1).translate(_SUP_MAP), s)
    s = re.sub(r"_\{([^{}]+)\}", lambda m: m.group(1).translate(_SUB_MAP), s)
    s = re.sub(r"_([0-9])", lambda m: m.group(1).translate(_SUB_MAP), s)
    return s


def _replace_math_symbols(expr: str) -> str:
    out = expr
    for k, v in sorted(_MATH_SYMBOLS.items(), key=lambda kv: -len(kv[0])):
        out = out.replace(k, v)
    return out


def _parse_formula_tokens(formula: str) -> List[Dict[str, Any]]:
    """Parse a math expression into drawable tokens (text, sup, sub, frac, sqrt)."""
    s = _replace_math_symbols(formula.strip())
    tokens: List[Dict[str, Any]] = []
    i = 0
    n = len(s)

    def _read_group(pos: int) -> Tuple[str, int]:
        if pos < n and s[pos] == "{":
            depth = 1
            j = pos + 1
            while j < n and depth > 0:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                j += 1
            return s[pos + 1 : j - 1], j
        if pos < n:
            return s[pos], pos + 1
        return "", pos

    buf: List[str] = []

    def _flush_buf() -> None:
        if buf:
            tokens.append({"kind": "text", "value": "".join(buf)})
            buf.clear()

    while i < n:
        if s.startswith(r"\frac", i):
            _flush_buf()
            num, i2 = _read_group(i + 5)
            den, i3 = _read_group(i2)
            tokens.append({"kind": "frac", "num": _format_inline_math(num.strip()), "den": _format_inline_math(den.strip())})
            i = i3
        elif s.startswith(r"\sqrt", i):
            _flush_buf()
            body, i2 = _read_group(i + 5)
            tokens.append({"kind": "sqrt", "value": _format_inline_math(body.strip())})
            i = i2
        elif s[i] == "^":
            _flush_buf()
            sup, i2 = _read_group(i + 1)
            tokens.append({"kind": "sup", "value": sup.strip()})
            i = i2
        elif s[i] == "_":
            _flush_buf()
            sub, i2 = _read_group(i + 1)
            tokens.append({"kind": "sub", "value": sub.strip()})
            i = i2
        else:
            buf.append(s[i])
            i += 1
    _flush_buf()
    return tokens


def _build_formula_card_spec(values: Dict[str, Any], w: int, h: int, dur: float, accent_rgb: List[float]) -> Tuple[str, List[Dict[str, Any]]]:
    formula = str(values.get("formula") or "a^2 + b^2 = c^2").strip()
    label = str(values.get("label") or values.get("title") or "").strip()
    intensity = _clamp(values.get("intensity"), 0.2, 4.0, 1.5)
    font_size = _clamp(values.get("fontSize"), 36.0, 110.0, 68.0)
    ay = _clamp(values.get("anchorY"), 0.2, 0.8, 0.48)
    show_frame = bool(values.get("showFrame", True))

    tokens = _parse_formula_tokens(formula)
    char_w = font_size * 0.56
    sub_size = round(font_size * 0.56, 1)
    frac_size = round(font_size * 0.72, 1)

    # Measure total width so we can center the entire typeset formula cleanly
    measured: List[Tuple[Dict[str, Any], float]] = []
    total_w = 0.0
    for tok in tokens:
        k = tok["kind"]
        if k == "text":
            tw = max(char_w * 0.5, len(tok["value"]) * char_w)
        elif k in ("sup", "sub"):
            tw = max(sub_size * 0.6, len(tok["value"]) * sub_size * 0.58) + 6.0
        elif k == "frac":
            tw = max(len(tok["num"]), len(tok["den"]), 2) * (frac_size * 0.62) + 34.0
        elif k == "sqrt":
            tw = font_size * 0.65 + max(1, len(tok["value"])) * char_w + 18.0
        else:
            tw = char_w
        measured.append((tok, tw))
        total_w += tw

    # Fit inside 84% of canvas width if formula is long
    max_w = w * 0.84
    scale_f = min(1.0, max_w / max(1.0, total_w))
    fs = round(font_size * scale_f, 1)
    ss = round(sub_size * scale_f, 1)
    frs = round(frac_size * scale_f, 1)
    total_w_scaled = total_w * scale_f
    x_cursor = (w - total_w_scaled) * 0.5
    cy = h * ay

    lines: List[str] = [
        f"var cx = W * 0.5;",
        f"var cy = {cy:.1f};",
        f"var cardW = Math.min(W * 0.88, Math.max(420, {total_w_scaled + 110:.1f}));",
        f"var cardH = {max(190.0, fs * 3.1):.1f};",
    ]
    if show_frame:
        lines.append(
            f"""
var fx0 = cx - cardW * 0.5;
var fx1 = cx + cardW * 0.5;
var fy0 = cy - cardH * 0.5;
var fy1 = cy + cardH * 0.5;
var bk = 34;
var bTL = addPath(comp, "FormulaBracketTL", [[fx0, fy0 + bk], [fx0, fy0], [fx0 + bk, fy0]], false, ACCENT_RGBA, 4.5, null);
var bBR = addPath(comp, "FormulaBracketBR", [[fx1 - bk, fy1], [fx1, fy1], [fx1, fy1 - bk]], false, ACCENT_RGBA, 4.5, null);
addTrimPath(bTL, 10, 100, 0, Math.min(DUR * 0.4, 0.7));
addTrimPath(bBR, 10, 100, 0, Math.min(DUR * 0.4, 0.7));
addGlow(bTL, 18, {intensity * 0.85:.2f}, 25);
addGlow(bBR, 18, {intensity * 0.85:.2f}, 25);
"""
        )

    if label:
        lines.append(
            f"""
var capTx = addLabel(comp, {_js(label)}, cx, cy - cardH * 0.5 - 26, 34, ACCENT);
addDropShadow(capTx, 80, 3, 10, 135);
"""
        )

    glow_layers: List[str] = []
    for idx, (tok, raw_tw) in enumerate(measured):
        tw = raw_tw * scale_f
        tx_mid = x_cursor + tw * 0.5
        k = tok["kind"]
        lname = f"FormulaTok{idx}"
        if k == "text":
            lines.append(
                f"""
var {lname} = addLabel(comp, {_js(tok['value'])}, {tx_mid:.1f}, {cy + fs * 0.30:.1f}, {fs:.1f}, [1, 1, 1]);
{lname}.name = "{lname}";
addGlow({lname}, 24, {intensity:.2f}, 22);
"""
            )
            glow_layers.append(lname)
        elif k == "sup":
            lines.append(
                f"""
var {lname} = addLabel(comp, {_js(tok['value'])}, {tx_mid:.1f}, {cy - fs * 0.24:.1f}, {ss:.1f}, ACCENT);
{lname}.name = "{lname}";
addGlow({lname}, 20, {intensity * 1.1:.2f}, 22);
"""
            )
            glow_layers.append(lname)
        elif k == "sub":
            lines.append(
                f"""
var {lname} = addLabel(comp, {_js(tok['value'])}, {tx_mid:.1f}, {cy + fs * 0.55:.1f}, {ss:.1f}, ACCENT);
{lname}.name = "{lname}";
addGlow({lname}, 20, {intensity * 1.1:.2f}, 22);
"""
            )
            glow_layers.append(lname)
        elif k == "frac":
            bar_x0 = x_cursor + 8.0
            bar_x1 = x_cursor + tw - 8.0
            bar_y = cy + fs * 0.04
            bar_mid = (bar_x0 + bar_x1) * 0.5
            lines.append(
                f"""
var {lname}Bar = addPath(comp, "{lname}Bar", [[{bar_x0:.1f}, {bar_y:.1f}], [{bar_x1:.1f}, {bar_y:.1f}]], false, ACCENT_RGBA, 4.5, null);
addTrimPath({lname}Bar, 10, 100, 0, Math.min(DUR * 0.4, 0.7));
addGlow({lname}Bar, 20, {intensity:.2f}, 20);
var {lname}Num = addLabel(comp, {_js(tok['num'])}, {bar_mid:.1f}, {bar_y - frs * 0.36:.1f}, {frs:.1f}, [1, 1, 1]);
{lname}Num.name = "{lname}Num";
addGlow({lname}Num, 22, {intensity:.2f}, 22);
var {lname}Den = addLabel(comp, {_js(tok['den'])}, {bar_mid:.1f}, {bar_y + frs * 1.05:.1f}, {frs:.1f}, [1, 1, 1]);
{lname}Den.name = "{lname}Den";
addGlow({lname}Den, 22, {intensity:.2f}, 22);
"""
            )
            glow_layers.append(f"{lname}Num")
        elif k == "sqrt":
            rx0 = x_cursor + 4.0
            rad_w = fs * 0.58
            top_y = cy - fs * 0.52
            bot_y = cy + fs * 0.36
            rx1 = x_cursor + tw - 6.0
            body_mid = (rx0 + rad_w + rx1) * 0.5
            lines.append(
                f"""
var {lname}Rad = addPath(comp, "{lname}Rad", [[{rx0:.1f}, {cy + fs * 0.02:.1f}], [{rx0 + rad_w * 0.38:.1f}, {bot_y:.1f}], [{rx0 + rad_w:.1f}, {top_y:.1f}], [{rx1:.1f}, {top_y:.1f}]], false, ACCENT_RGBA, 4.5, null);
addTrimPath({lname}Rad, 15, 100, 0, Math.min(DUR * 0.45, 0.75));
addGlow({lname}Rad, 22, {intensity:.2f}, 20);
var {lname}Body = addLabel(comp, {_js(tok['value'])}, {body_mid:.1f}, {cy + fs * 0.30:.1f}, {fs:.1f}, [1, 1, 1]);
{lname}Body.name = "{lname}Body";
addGlow({lname}Body, 24, {intensity:.2f}, 22);
"""
            )
            glow_layers.append(f"{lname}Body")
        x_cursor += tw

    post_commands: List[Dict[str, Any]] = []
    if glow_layers:
        glow_rgba = [accent_rgb[0], accent_rgb[1], accent_rgb[2], 1.0]
        target_first = glow_layers[0]
        post_commands = [
            {"command": "layer.style.add", "params": {"style": "outerGlow", "layers": [target_first]}},
            {"command": "prop.set", "params": {"layer": target_first, "path": "layerStyles/outerGlow/color", "value": glow_rgba}},
            {"command": "prop.set", "params": {"layer": target_first, "path": "layerStyles/outerGlow/size", "value": 16.0}},
            {"command": "prop.set", "params": {"layer": target_first, "path": "layerStyles/outerGlow/opacity", "value": min(100.0, round(60.0 * intensity, 1))}},
        ]
    return "\n".join(lines), post_commands


def _build_camera_3d_orbit_spec(values: Dict[str, Any], w: int, h: int, dur: float, accent_rgb: List[float]) -> Tuple[str, List[Dict[str, Any]]]:
    label = str(values.get("label") or values.get("title") or "HERO").strip()
    subtitle = str(values.get("subtitle") or "").strip()
    orbit_deg = _clamp(values.get("orbitDeg"), 15.0, 360.0, 65.0)
    elev_deg = _clamp(values.get("elevationDeg"), -35.0, 35.0, 12.0)
    use_dof = bool(values.get("dof", False))
    intensity = _clamp(values.get("intensity"), 0.2, 4.0, 1.3)

    jsx = f"""
var cx = W * 0.5;
var cy = H * 0.48;
var diam = Math.min(W, H) * 0.40;

// 3D Orbit Null rig at composition center
var orbitNull = comp.layers.addNull();
orbitNull.name = "OrbitRig";
orbitNull.threeDLayer = true;
orbitNull.property("Position").setValue([cx, cy, 0]);
orbitNull.property("X Rotation").setValue({elev_deg:.2f});
orbitNull.property("Y Rotation").setValueAtTime(0, {-orbit_deg * 0.5:.2f});
orbitNull.property("Y Rotation").setValueAtTime(DUR, {orbit_deg * 0.5:.2f});

// 3D Camera parented to OrbitRig
var cam = comp.layers.addCamera("HeroCam", [cx, cy]);
cam.property("Position").setValue([cx, cy, -1600]);
cam.property("Point of Interest").setValue([cx, cy, 0]);
cam.parent = orbitNull;
if ({'true' if use_dof else 'false'}) {{
  try {{
    cam.property("Camera Options").property("Depth of Field").setValue(1);
    cam.property("Camera Options").property("Focus Distance").setValue(1600);
    cam.property("Camera Options").property("Aperture").setValue(40);
  }} catch (e) {{}}
}}

// Key Light & Rim Light
var keyLight = comp.layers.addLight("KeyLight", [cx - 340, cy - 380]);
keyLight.property("Position").setValue([cx - 340, cy - 380, -900]);
try {{
  keyLight.property("Light Options").property("Intensity").setValue({min(200.0, 110.0 * intensity):.1f});
}} catch (e) {{}}

// 3D Centerpiece medallion & tilted orbital rings (centered at [cx, cy, z])
var ringMain = addCircle(comp, "Hero3DRing", cx, cy, diam * 1.18, ACCENT_RGBA, 9, null);
ringMain.threeDLayer = true;
ringMain.property("Transform").property("Position").setValue([cx, cy, 0]);
addGlow(ringMain, 24, {intensity:.2f}, 25);

var ringTiltA = addCircle(comp, "Hero3DOrbitA", cx, cy, diam * 1.24, WHITE_RGBA, 4, null);
ringTiltA.threeDLayer = true;
ringTiltA.property("Transform").property("Position").setValue([cx, cy, -40]);
ringTiltA.property("X Rotation").setValue(62);
ringTiltA.property("Z Rotation").setValueAtTime(0, 0);
ringTiltA.property("Z Rotation").setValueAtTime(DUR, 180);
addGlow(ringTiltA, 18, {intensity * 0.85:.2f}, 30);

var ringTiltB = addCircle(comp, "Hero3DOrbitB", cx, cy, diam * 1.12, ACCENT_RGBA, 4, null);
ringTiltB.threeDLayer = true;
ringTiltB.property("Transform").property("Position").setValue([cx, cy, 40]);
ringTiltB.property("Y Rotation").setValue(55);
ringTiltB.property("Z Rotation").setValueAtTime(0, 180);
ringTiltB.property("Z Rotation").setValueAtTime(DUR, 0);
addGlow(ringTiltB, 18, {intensity * 0.85:.2f}, 30);

// 3D Headline & Subtitle floating in Z depth
var lbl3d = addLabel(comp, {_js(label)}, cx, cy + 12, 62, [1, 1, 1]);
lbl3d.name = "Hero3DLabel";
lbl3d.threeDLayer = true;
lbl3d.property("Transform").property("Position").setValue([cx, cy + 12, -65]);
addGlow(lbl3d, 22, {intensity:.2f}, 25);

if ({_js(subtitle)}) {{
  var sub3d = addLabel(comp, {_js(subtitle)}, cx, cy + 78, 32, ACCENT);
  sub3d.name = "Hero3DSubtitle";
  sub3d.threeDLayer = true;
  sub3d.property("Transform").property("Position").setValue([cx, cy + 78, -35]);
}}
"""
    return jsx, []


_DEFAULT_ACCENTS: Dict[str, str] = {
    "radar": "#38BDF8",
    "lightning": "#60A5FA",
    "rain": "#CBD5E1",
    "snow": "#F8FAFC",
    "sparks": "#FBBF24",
    "blueprint": "#38BDF8",
    "glow-text": "#F2C759",
    "light-trail-orbit": "#38BDF8",
    "particle-burst": "#FDE047",
    "gold-seal": "#D4AF37",
    "formula-card": "#38BDF8",
    "camera-3d-orbit": "#F2C759",
}

_BUILDERS = {
    "lens": _build_lens_jsx,
    "water": _build_water_jsx,
    "strata": _build_strata_jsx,
    "map": _build_map_jsx,
    "timeline": _build_timeline_jsx,
    "number": _build_number_jsx,
    "radar": _build_radar_jsx,
    "lightning": _build_lightning_jsx,
    "rain": _build_rain_jsx,
    "snow": _build_snow_jsx,
    "sparks": _build_sparks_jsx,
    "spotlight": _build_spotlight_jsx,
    "blueprint": _build_blueprint_jsx,
    "callout": _build_callout_jsx,
    "gauge": _build_gauge_jsx,
    "progress": _build_progress_jsx,
    "frame": _build_frame_jsx,
    "quote": _build_quote_jsx,
}

_SPEC_BUILDERS = {
    "glow-text": _build_glow_text_spec,
    "light-trail-orbit": _build_light_trail_orbit_spec,
    "particle-burst": _build_particle_burst_spec,
    "gold-seal": _build_gold_seal_spec,
    "formula-card": _build_formula_card_spec,
    "camera-3d-orbit": _build_camera_3d_orbit_spec,
}


def build_overlay_spec(
    template: str,
    values: Dict[str, Any] | None,
    *,
    duration_sec: float,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> Dict[str, Any]:
    """Validate props and build a complete EffectCraft spec (JSX + optional post_commands + seed)."""
    tpl = str(template or "").strip().lower()
    vals = validate_template_values(tpl, values)
    eff_dur = float(vals.get("duration") or duration_sec)
    seed = int(vals.get("seed", 42))
    default_hex = _DEFAULT_ACCENTS.get(tpl, "#F2C759")
    accent_rgb = _hex_to_rgb01(str(vals.get("accent") or vals.get("color") or default_hex))
    preamble = _jsx_preamble(width, height, eff_dur, fps, accent_rgb)
    post_commands: List[Dict[str, Any]] = []
    if tpl in _SPEC_BUILDERS:
        body, post_commands = _SPEC_BUILDERS[tpl](vals, width, height, eff_dur, accent_rgb)
    else:
        body = _BUILDERS[tpl](vals, width, height, eff_dur)
    return {
        "template": tpl,
        "jsx": preamble + "\n" + body + '\n"ok";\n',
        "post_commands": post_commands,
        "seed": seed,
        "deterministic": True,
        "duration_sec": eff_dur,
    }


def build_overlay_jsx(
    template: str,
    values: Dict[str, Any] | None,
    *,
    duration_sec: float,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> str:
    """Build a complete EffectCraft JSX script for one overlay template (validates props)."""
    return build_overlay_spec(
        template,
        values,
        duration_sec=duration_sec,
        width=width,
        height=height,
        fps=fps,
    )["jsx"]
