"""Six-template EffectCraft JSX generator for transparent local motion overlays.

Templates:
  - lens:     lens ring, focus breathing, specimen drift, scale bar
  - water:    caustics, particles, depth haze, drifting silhouettes
  - strata:   bands stacking up over time, arrows
  - map:      coastline draw-on, region highlight, path
  - timeline: rule advancing with a marker and a date
  - number:   figure that counts up
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

OVERLAY_TEMPLATES: Tuple[str, ...] = (
    "lens",
    "water",
    "strata",
    "map",
    "timeline",
    "number",
)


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
  sh.property("Position").setValue([cx, cy]);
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
  sh.property("Position").setValue([cx, cy]);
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
  sh.property("Position").setValue([0, 0]);
  return sh;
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


_BUILDERS = {
    "lens": _build_lens_jsx,
    "water": _build_water_jsx,
    "strata": _build_strata_jsx,
    "map": _build_map_jsx,
    "timeline": _build_timeline_jsx,
    "number": _build_number_jsx,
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
    accent_rgb = _hex_to_rgb01(str(vals.get("accent") or vals.get("color") or "#F2C759"))
    preamble = _jsx_preamble(width, height, duration_sec, fps, accent_rgb)
    body = _BUILDERS[tpl](vals, width, height, duration_sec)
    return preamble + "\n" + body + '\n"ok";\n'
