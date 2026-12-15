"""EffectCraft JSX generator for transparent local motion overlays (18 templates).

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
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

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
)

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
        "use": "Editorial animated accent rule with Light Sweep, Drop Shadow, and typography reveal",
    },
}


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
    accent2_rgb = _hex_to_rgb01(str(values.get("accent2") or "#EA580C"), (0.92, 0.35, 0.05))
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


_DEFAULT_ACCENTS: Dict[str, str] = {
    "radar": "#38BDF8",
    "lightning": "#60A5FA",
    "rain": "#CBD5E1",
    "snow": "#F8FAFC",
    "sparks": "#FBBF24",
    "blueprint": "#38BDF8",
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


def build_overlay_jsx(
    template: str,
    values: Dict[str, Any] | None,
    *,
    duration_sec: float,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> str:
    """Build a complete EffectCraft JSX script for one overlay template."""
    tpl = str(template or "").strip().lower()
    if tpl not in _BUILDERS:
        raise ValueError(f"Unknown overlay template '{template}'. Expected one of: {', '.join(OVERLAY_TEMPLATES)}")
    vals = dict(values or {})
    default_hex = _DEFAULT_ACCENTS.get(tpl, "#F2C759")
    accent_rgb = _hex_to_rgb01(str(vals.get("accent") or vals.get("color") or default_hex))
    preamble = _jsx_preamble(width, height, duration_sec, fps, accent_rgb)
    body = _BUILDERS[tpl](vals, width, height, duration_sec)
    return preamble + "\n" + body + '\n"ok";\n'
