import alea from "alea";
import { contours } from "d3-contour";
import { Delaunay } from "d3-delaunay";
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { sankey, sankeyLinkHorizontal } from "d3-sankey";
import Matter from "matter-js";
import rough from "roughjs";
import { createNoise2D } from "simplex-noise";
import { Path2D } from "skia-canvas";
import { drawShapedCalligraphy } from "./arabicGlyphs.js";
import {
  drawLucideIcon,
  drawSnippetBackdrop,
  fillRoundedRect,
  resolveAnchorPoint,
  resolvePlacementBox,
  type SnippetDrawContext,
} from "./drawEngine.js";
import { buildProjectedRegion, EGYPT_LANDMARKS, type GeoRegionPreset } from "./geoData.js";
import {
  clamp01,
  drawWrappedBlock,
  easeOutBack,
  easeOutCubic,
  easeOutExpo,
  isRtlText,
  skiaFont,
} from "./layout.js";
import { drawPartialSvgPath, morphSvgPath, sampleSvgPathAt } from "./pathEffects.js";

export type SnippetV2Renderer = (c: SnippetDrawContext) => void;

function str(v: unknown, fallback = ""): string {
  return v === undefined || v === null ? fallback : String(v);
}

function num(v: unknown, fallback: number): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.map((x) => String(x)) : [];
}

/**
 * 1. skia-arabic-calligraphy
 * Shaped Arabic/Latin title or quote drawing stroke-by-stroke or revealing glyph-by-glyph
 * using HarfBuzz + opentype.js + svg-path-properties.
 */
export const arabicCalligraphy: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 420, c.placement ?? "center");
  if (c.props.backdrop) {
    drawSnippetBackdrop(ctx, box, c.props.backdrop);
  }
  const text = str(c.props.text ?? c.props.title, "أسرار الحضارة المصرية");
  const subtitle = str(c.props.subtitle ?? c.props.kicker, "");
  const fontName = str(c.props.font ?? c.props.fontName, "Lalezar");
  const fScale = Math.max(0.4, Math.min(2.5, num(c.props.fontScale, 1)));
  const rawSize = num(c.props.titleFontSize ?? c.props.fontSize, text.length > 20 ? 74 : 96) * fScale;
  const fontSize = Math.max(36, Math.min(180, Math.round(rawSize)));
  const hasExplicitStroke = c.props.strokeWidth !== undefined && c.props.strokeWidth !== null;
  const strokeWidth = hasExplicitStroke ? Math.max(0, Number(c.props.strokeWidth)) : 0;
  const modeRaw = str(c.props.mode, "fill");
  const mode =
    modeRaw === "stroke-draw" ||
    modeRaw === "letter-reveal" ||
    modeRaw === "stroke-then-fill" ||
    modeRaw === "fill"
      ? modeRaw
      : "fill";
  const fillColor = str(
    c.props.fillColor ?? c.props.textColor ?? c.props.color,
    palette.ink
  );
  const strokeColor = str(c.props.strokeColor, palette.accent);

  const animDur = Math.min(Math.max(0.6, durationSec * 0.65), 2.4);
  const progress = easeOutCubic(clamp01(localT / animDur));

  const cx = brand.width / 2;
  const baselineY = box.y + box.h * (subtitle ? 0.46 : 0.54);
  const ruleOffset = Math.max(36, Math.round(fontSize * 0.44));

  // Subtle decorative ink underline drawing under the calligraphy
  const ruleW = Math.min(box.w * 0.72, 620) * easeOutExpo(clamp01((localT - 0.15) / 0.8));
  if (ruleW > 8) {
    ctx.save();
    ctx.strokeStyle = palette.accent;
    ctx.lineWidth = 4;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(cx - ruleW / 2, baselineY + ruleOffset);
    ctx.lineTo(cx + ruleW / 2, baselineY + ruleOffset);
    ctx.stroke();
    ctx.restore();
  }

  // Native Skia HarfBuzz shaping preserves seamless connected Arabic cursive ligatures
  // without per-glyph outline breaks. Use it for "fill", "letter-reveal", or strokeWidth=0.
  if (mode === "fill" || mode === "letter-reveal" || strokeWidth <= 0) {
    const rtl = isRtlText(text);
    const maxW = Math.max(260, box.w - 48);
    ctx.save();
    // Clip-wipe reveal in reading order (RTL right-to-left, LTR left-to-right)
    const revealW = box.w * progress;
    ctx.beginPath();
    if (rtl) {
      ctx.rect(box.x + box.w - revealW, box.y - 40, revealW, box.h + 80);
    } else {
      ctx.rect(box.x, box.y - 40, revealW, box.h + 80);
    }
    ctx.clip();
    ctx.font = `400 ${fontSize}px "${c.fontFamily}"`;
    ctx.fillStyle = fillColor;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.direction = rtl ? "rtl" : "ltr";
    if (strokeWidth > 0) {
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = strokeWidth;
      ctx.lineJoin = "round";
      ctx.strokeText(text, cx, baselineY, maxW);
    }
    ctx.fillText(text, cx, baselineY, maxW);
    ctx.restore();
  } else {
    drawShapedCalligraphy(ctx, {
      text,
      cx,
      baselineY,
      fontName,
      fontSize,
      progress,
      mode,
      fillColor,
      strokeColor,
      strokeWidth,
    });
  }

  if (subtitle) {
    const subP = easeOutCubic(clamp01((localT - animDur * 0.45) / 0.5));
    if (subP > 0.01) {
      ctx.save();
      ctx.globalAlpha *= subP;
      const subY = baselineY + ruleOffset + 22;
      const subMaxW = Math.max(260, Math.min(brand.width - 140, box.w - 60));
      drawWrappedBlock(ctx, subtitle, cx, subY, subMaxW, 34, c.fontFamily, palette.muted, 1.25);
      ctx.restore();
    }
  }
};

/**
 * 2. skia-route-trace
 * Animated SVG path route with moving arrowhead/marker sampled along exact arc length.
 */
export const routeTrace: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 540, c.placement ?? "center");
  const title = str(c.props.title, "");
  const startLabel = str(c.props.startLabel, "البداية");
  const endLabel = str(c.props.endLabel, "الوجهة");
  const customPath = str(c.props.path ?? c.props.d, "");

  // Default S-curve route inside placement box
  const x0 = box.x + 90;
  const y0 = box.y + box.h - 110;
  const x1 = box.x + box.w - 90;
  const y1 = box.y + 120;
  const svgPath =
    customPath ||
    `M ${x0} ${y0} C ${x0 + 180} ${y0 - 20}, ${box.x + box.w * 0.35} ${box.y + box.h * 0.45}, ${box.x + box.w * 0.52} ${box.y + box.h * 0.5} S ${x1 - 160} ${y1 + 20}, ${x1} ${y1}`;

  const animDur = Math.min(Math.max(0.7, durationSec * 0.65), 2.2);
  const progress = easeOutCubic(clamp01(localT / animDur));

  // Faint dotted guide track
  ctx.save();
  ctx.strokeStyle = palette.muted;
  ctx.globalAlpha *= 0.32;
  ctx.lineWidth = 4;
  ctx.setLineDash([10, 12]);
  ctx.stroke(new Path2D(svgPath));
  ctx.restore();

  // Animated solid ink route
  const tip = drawPartialSvgPath(ctx, svgPath, progress, {
    strokeStyle: palette.accent,
    lineWidth: num(c.props.lineWidth, 8),
  });

  // Start node
  const p0 = sampleSvgPathAt(svgPath, 0);
  ctx.save();
  ctx.fillStyle = palette.accent2;
  ctx.beginPath();
  ctx.arc(p0.x, p0.y, 12, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // Moving directional arrowhead at tip
  if (tip) {
    const head = 22;
    ctx.save();
    ctx.translate(tip.x, tip.y);
    ctx.rotate(tip.angleRad);
    ctx.fillStyle = palette.accent2;
    ctx.beginPath();
    ctx.moveTo(head * 0.7, 0);
    ctx.lineTo(-head * 0.55, -head * 0.48);
    ctx.lineTo(-head * 0.3, 0);
    ctx.lineTo(-head * 0.55, head * 0.48);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  // Labels
  if (startLabel) {
    drawWrappedBlock(ctx, startLabel, p0.x, p0.y + 24, 240, 28, c.fontFamily, palette.ink, 1.15);
  }
  if (endLabel && progress > 0.75) {
    const p1 = sampleSvgPathAt(svgPath, 1);
    ctx.save();
    ctx.globalAlpha *= clamp01((progress - 0.75) / 0.25);
    drawWrappedBlock(ctx, endLabel, p1.x, p1.y - 54, 240, 28, c.fontFamily, palette.ink, 1.15);
    ctx.restore();
  }
  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 18, box.w - 60, 40, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 3. skia-shape-morph
 * Smooth SVG silhouette morph between `fromPath` and `toPath` using Flubber.
 */
export const shapeMorph: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 540, c.placement ?? "center");
  const cx = brand.width / 2;
  const cy = box.y + box.h * 0.5;
  const title = str(c.props.title, "");
  const fromLabel = str(c.props.fromLabel, "");
  const toLabel = str(c.props.toLabel, "");

  // Default: pyramid triangle morphing into a compass diamond/star
  const defaultFrom = `M ${cx} ${cy - 140} L ${cx + 150} ${cy + 120} L ${cx - 150} ${cy + 120} Z`;
  const defaultTo = `M ${cx} ${cy - 150} L ${cx + 52} ${cy - 52} L ${cx + 150} ${cy} L ${cx + 52} ${cy + 52} L ${cx} ${cy + 150} L ${cx - 52} ${cy + 52} L ${cx - 150} ${cy} L ${cx - 52} ${cy - 52} Z`;
  const fromPath = str(c.props.fromPath, defaultFrom);
  const toPath = str(c.props.toPath, defaultTo);

  // Hold briefly on start, morph across middle, hold on end
  const rawP = clamp01((localT - durationSec * 0.18) / Math.max(0.4, durationSec * 0.55));
  const morphT = easeOutCubic(rawP);
  const morphed = morphSvgPath(fromPath, toPath, morphT);

  ctx.save();
  ctx.fillStyle = palette.accent;
  ctx.globalAlpha *= 0.24;
  ctx.fill(morphed);
  ctx.restore();

  ctx.save();
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = num(c.props.lineWidth, 6);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.stroke(morphed);
  ctx.restore();

  if (title) {
    drawWrappedBlock(ctx, title, cx, box.y + 20, box.w - 60, 42, c.fontFamily, palette.ink, 1.2);
  }
  const activeLabel = morphT < 0.5 ? fromLabel : toLabel;
  if (activeLabel) {
    drawWrappedBlock(ctx, activeLabel, cx, box.y + box.h - 68, box.w - 80, 34, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 4. skia-geo-map
 * Egypt, Nile, MENA, Mediterranean, or World map using d3-geo + Natural Earth TopoJSON
 * styled with Rough.js hand-drawn coastlines, Nile river trace, and animated landmark pins.
 */
export const geoMap: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 680, c.placement ?? "center");
  const regionRaw = str(c.props.region, "egypt").toLowerCase();
  const region: GeoRegionPreset =
    regionRaw === "egypt" ||
    regionRaw === "nile" ||
    regionRaw === "mena" ||
    regionRaw === "mediterranean" ||
    regionRaw === "world"
      ? regionRaw
      : "egypt";

  const projected = buildProjectedRegion(region, box);
  const useRough = c.props.rough !== false;
  const title = str(c.props.title, "");

  ctx.save();
  ctx.beginPath();
  ctx.rect(box.x, box.y, box.w, box.h);
  ctx.clip();

  // Draw surrounding countries with subtle sepia ink lines
  const gen = (rough as unknown as { generator: () => any }).generator();
  for (let i = 0; i < projected.countries.length; i++) {
    const feat = projected.countries[i];
    const isEgypt = String(feat?.id) === "818";
    const d = projected.pathGenerator(feat);
    if (!d) continue;

    if (isEgypt) {
      ctx.save();
      ctx.fillStyle = palette.accent;
      ctx.globalAlpha *= 0.22;
      ctx.fill(new Path2D(d));
      ctx.restore();

      if (useRough) {
        const drawable = gen.path(d, {
          roughness: 1.2,
          stroke: palette.ink,
          strokeWidth: 3.2,
          seed: 42,
        });
        ctx.save();
        ctx.strokeStyle = palette.ink;
        ctx.lineWidth = 3.2;
        for (const set of drawable.sets) {
          const ops = gen.toPaths(drawable);
          for (const op of ops) {
            if (op.d) ctx.stroke(new Path2D(op.d));
          }
          break;
        }
        ctx.restore();
      } else {
        ctx.save();
        ctx.strokeStyle = palette.ink;
        ctx.lineWidth = 3.2;
        ctx.stroke(new Path2D(d));
        ctx.restore();
      }
    } else {
      ctx.save();
      ctx.strokeStyle = palette.muted;
      ctx.globalAlpha *= 0.55;
      ctx.lineWidth = 1.6;
      ctx.stroke(new Path2D(d));
      ctx.restore();
    }
  }

  // Animated Nile River trace
  if (projected.nilePathSvg) {
    const nileP = easeOutCubic(clamp01(localT / Math.min(1.4, Math.max(0.5, durationSec * 0.5))));
    drawPartialSvgPath(ctx, projected.nilePathSvg, nileP, {
      strokeStyle: palette.accent2,
      lineWidth: 5,
    });
  }

  // Landmarks / pins
  const rawPins = Array.isArray(c.props.pins) ? c.props.pins : [];
  const pins: Array<{ lon: number; lat: number; label: string }> = [];
  if (rawPins.length > 0) {
    for (const item of rawPins) {
      if (typeof item === "string") {
        const lm = EGYPT_LANDMARKS[item.toLowerCase()];
        if (lm) pins.push({ lon: lm.lon, lat: lm.lat, label: lm.ar });
      } else if (item && typeof item === "object") {
        const obj = item as Record<string, unknown>;
        const presetKey = str(obj.id ?? obj.key, "").toLowerCase();
        const lm = EGYPT_LANDMARKS[presetKey];
        const lon = num(obj.lon ?? obj.lng, lm?.lon ?? 31.2357);
        const lat = num(obj.lat, lm?.lat ?? 30.0444);
        const label = str(obj.label ?? obj.name, lm?.ar ?? "");
        pins.push({ lon, lat, label });
      }
    }
  } else if (region === "egypt" || region === "nile") {
    pins.push(
      { lon: EGYPT_LANDMARKS.cairo.lon, lat: EGYPT_LANDMARKS.cairo.lat, label: EGYPT_LANDMARKS.cairo.ar },
      { lon: EGYPT_LANDMARKS.luxor.lon, lat: EGYPT_LANDMARKS.luxor.lat, label: EGYPT_LANDMARKS.luxor.ar }
    );
  }

  // Optional route line connecting first two pins
  if (pins.length >= 2) {
    const pA = projected.projection([pins[0].lon, pins[0].lat]);
    const pB = projected.projection([pins[1].lon, pins[1].lat]);
    if (pA && pB) {
      const mx = (pA[0] + pB[0]) / 2;
      const my = (pA[1] + pB[1]) / 2 - 48;
      const routeSvg = `M ${pA[0]} ${pA[1]} Q ${mx} ${my} ${pB[0]} ${pB[1]}`;
      const routeP = easeOutCubic(clamp01((localT - 0.35) / 0.9));
      drawPartialSvgPath(ctx, routeSvg, routeP, {
        strokeStyle: palette.accent,
        lineWidth: 4,
      });
    }
  }

  pins.forEach((pin, idx) => {
    const xy = projected.projection([pin.lon, pin.lat]);
    if (!xy) return;
    const pop = easeOutBack(clamp01((localT - idx * 0.2) / 0.45));
    if (pop <= 0.01) return;
    const [px, py] = xy;

    // Radar pulse ring
    const pulse = (localT * 1.4 + idx * 0.4) % 1;
    ctx.save();
    ctx.strokeStyle = palette.accent;
    ctx.globalAlpha *= (1 - pulse) * 0.7;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.arc(px, py, 10 + pulse * 26, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    // Pin dot
    ctx.save();
    ctx.translate(px, py);
    ctx.scale(pop, pop);
    ctx.fillStyle = palette.accent;
    ctx.beginPath();
    ctx.arc(0, 0, 9, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = palette.paper;
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.restore();

    if (pin.label) {
      ctx.save();
      ctx.font = skiaFont(26, 400);
      ctx.fillStyle = palette.ink;
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.direction = isRtlText(pin.label) ? "rtl" : "ltr";
      ctx.fillText(pin.label, px, py - 18);
      ctx.restore();
    }
  });

  ctx.restore();

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y - 10, box.w - 60, 42, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 5. skia-topo-wash
 * Generative topographic contour lines + soft ink-wash layers combining d3-contour & simplex-noise.
 */
export const topoWash: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT } = c;
  const box = resolvePlacementBox(brand, 760, c.placement ?? "fullscreen");
  const seed = str(c.props.seed, "nile-topo-v2");
  const levels = Math.max(4, Math.min(16, Math.round(num(c.props.levels, 9))));
  const scale = num(c.props.scale, 0.085);
  const title = str(c.props.title, "");

  const prng = alea(seed);
  const noise2D = createNoise2D(prng);

  const gw = 44;
  const gh = Math.max(32, Math.round((box.h / Math.max(1, box.w)) * gw));
  const values = new Array<number>(gw * gh);
  const drift = localT * 0.14;

  for (let j = 0; j < gh; j++) {
    for (let i = 0; i < gw; i++) {
      const n1 = noise2D(i * scale + drift, j * scale + drift * 0.6);
      const n2 = 0.45 * noise2D(i * scale * 2.1 - drift * 0.4, j * scale * 2.1);
      values[j * gw + i] = n1 + n2;
    }
  }

  const thresholds: number[] = [];
  for (let k = 0; k < levels; k++) {
    thresholds.push(-1.1 + (k / (levels - 1)) * 2.2);
  }

  const polys = contours().size([gw, gh]).thresholds(thresholds)(values);
  const sx = box.w / gw;
  const sy = box.h / gh;

  ctx.save();
  ctx.translate(box.x, box.y);
  ctx.scale(sx, sy);

  polys.forEach((mp, idx) => {
    const ratio = idx / Math.max(1, polys.length - 1);
    ctx.beginPath();
    for (const poly of mp.coordinates) {
      for (const ring of poly) {
        if (ring.length < 2) continue;
        ctx.moveTo(ring[0][0], ring[0][1]);
        for (let k = 1; k < ring.length; k++) {
          ctx.lineTo(ring[k][0], ring[k][1]);
        }
        ctx.closePath();
      }
    }
    // Ink-wash fill on alternating elevation bands
    if (idx % 2 === 1) {
      ctx.fillStyle = idx > levels / 2 ? palette.accent : palette.accent2;
      ctx.globalAlpha = 0.06 + ratio * 0.06;
      ctx.fill();
    }
    ctx.strokeStyle = idx % 3 === 0 ? palette.accent : palette.ink;
    ctx.globalAlpha = 0.22 + ratio * 0.38;
    ctx.lineWidth = (idx % 3 === 0 ? 2.2 : 1.1) / Math.max(sx, sy);
    ctx.stroke();
  });
  ctx.restore();

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 44, box.w - 80, 46, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 6. skia-voronoi-mosaic
 * Organic Voronoi / Delaunay parchment cell texture with subtle animated cell highlights.
 */
export const voronoiMosaic: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT } = c;
  const box = resolvePlacementBox(brand, 640, c.placement ?? "center");
  const count = Math.max(12, Math.min(90, Math.round(num(c.props.count, 36))));
  const seed = str(c.props.seed, "voronoi-v2");
  const title = str(c.props.title, "");

  const prng = alea(seed);
  const pts: [number, number][] = [];
  for (let i = 0; i < count; i++) {
    const bx = box.x + prng() * box.w;
    const by = box.y + prng() * box.h;
    const phase = prng() * Math.PI * 2;
    const x = bx + Math.cos(localT * 0.7 + phase) * 14;
    const y = by + Math.sin(localT * 0.6 + phase) * 14;
    pts.push([x, y]);
  }

  const delaunay = Delaunay.from(pts);
  const voronoi = delaunay.voronoi([box.x, box.y, box.x + box.w, box.y + box.h]);

  ctx.save();
  for (let i = 0; i < count; i++) {
    const poly = voronoi.cellPolygon(i);
    if (!poly || poly.length < 3) continue;
    ctx.beginPath();
    ctx.moveTo(poly[0][0], poly[0][1]);
    for (let k = 1; k < poly.length; k++) {
      ctx.lineTo(poly[k][0], poly[k][1]);
    }
    ctx.closePath();

    const wave = 0.5 + 0.5 * Math.sin(localT * 2.2 + i * 0.7);
    if (i % 5 === 0) {
      ctx.fillStyle = palette.accent;
      ctx.globalAlpha = 0.08 + wave * 0.14;
      ctx.fill();
    } else if (i % 7 === 0) {
      ctx.fillStyle = palette.accent2;
      ctx.globalAlpha = 0.06 + wave * 0.1;
      ctx.fill();
    }
    ctx.strokeStyle = palette.ink;
    ctx.globalAlpha = 0.28;
    ctx.lineWidth = 1.6;
    ctx.stroke();
  }
  ctx.restore();

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 28, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 7. skia-sankey-flow
 * Multi-stage Sankey flow/allocation diagram using d3-sankey with RTL Arabic labels.
 */
export const sankeyFlow: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 560, c.placement ?? "center");
  const title = str(c.props.title, "");

  const rawNodes = Array.isArray(c.props.nodes) ? c.props.nodes : null;
  const rawLinks = Array.isArray(c.props.links) ? c.props.links : null;

  const nodes = (
    rawNodes && rawNodes.length >= 2
      ? rawNodes.map((n, idx) => ({
          name: typeof n === "string" ? n : str((n as Record<string, unknown>).name ?? (n as Record<string, unknown>).label, `Node ${idx + 1}`),
        }))
      : [
          { name: "النيل الأزرق" },
          { name: "النيل الأبيض" },
          { name: "نهر النيل" },
          { name: "الزراعة" },
          { name: "المدن" },
        ]
  );

  const links = (
    rawLinks && rawLinks.length >= 1
      ? rawLinks.map((l) => {
          const obj = l as Record<string, unknown>;
          return {
            source: Math.max(0, Math.min(nodes.length - 1, Math.round(num(obj.source, 0)))),
            target: Math.max(0, Math.min(nodes.length - 1, Math.round(num(obj.target, 1)))),
            value: Math.max(1, num(obj.value, 10)),
          };
        })
      : [
          { source: 0, target: 2, value: 85 },
          { source: 1, target: 2, value: 15 },
          { source: 2, target: 3, value: 78 },
          { source: 2, target: 4, value: 22 },
        ]
  );

  const topPad = title ? 92 : 32;
  const layout = sankey<{ name: string }, { source: number; target: number; value: number }>()
    .nodeWidth(26)
    .nodePadding(34)
    .extent([
      [box.x + 48, box.y + topPad],
      [box.x + box.w - 48, box.y + box.h - 40],
    ]);

  const graph = layout({
    nodes: nodes.map((n) => ({ ...n })),
    links: links.map((l) => ({ ...l })),
  });

  const linkGen = sankeyLinkHorizontal();
  const animP = easeOutExpo(clamp01(localT / Math.min(1.4, Math.max(0.5, durationSec * 0.55))));
  const nodeColors = [palette.accent, palette.accent2, palette.ink, palette.muted];

  // Draw links
  graph.links.forEach((lk, i) => {
    const d = linkGen(lk as any);
    if (!d) return;
    ctx.save();
    ctx.strokeStyle = nodeColors[i % nodeColors.length];
    ctx.globalAlpha *= 0.36 * animP;
    ctx.lineWidth = Math.max(4, (lk.width ?? 12) * animP);
    ctx.stroke(new Path2D(d));
    ctx.restore();
  });

  // Draw nodes and labels
  graph.nodes.forEach((nd, i) => {
    const x0 = nd.x0 ?? 0;
    const x1 = nd.x1 ?? x0 + 24;
    const y0 = nd.y0 ?? 0;
    const y1 = nd.y1 ?? y0 + 40;
    const h = Math.max(8, (y1 - y0) * animP);

    fillRoundedRect(ctx, x0, y0, x1 - x0, h, 6, nodeColors[i % nodeColors.length]);

    const label = nd.name;
    if (label) {
      const midX = (x0 + x1) / 2;
      const onLeft = midX < box.x + box.w / 2;
      ctx.save();
      ctx.font = skiaFont(26, 400);
      ctx.fillStyle = palette.ink;
      ctx.textAlign = onLeft ? "left" : "right";
      ctx.textBaseline = "middle";
      ctx.direction = isRtlText(label) ? "rtl" : "ltr";
      ctx.fillText(label, onLeft ? x1 + 12 : x0 - 12, y0 + h / 2);
      ctx.restore();
    }
  });

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 18, box.w - 60, 40, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 8. skia-force-network
 * Deterministic pre-settled force-directed concept cluster using d3-force (seeded with alea).
 */
export const forceNetwork: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 600, c.placement ?? "center");
  const title = str(c.props.title, "");
  const items = strings(c.props.items);
  const labels = items.length >= 3 ? items.slice(0, 8) : ["النيل", "الزراعة", "التجارة", "الكتابة", "الفلك", "العمارة"];
  const icons = strings(c.props.icons);

  const prng = alea(str(c.props.seed, "force-v2"));
  const cx = box.x + box.w / 2;
  const cy = box.y + box.h * 0.54;

  interface ForceNode extends SimulationNodeDatum {
    id: number;
    label: string;
    radius: number;
  }

  const nodes: ForceNode[] = labels.map((label, i) => ({
    id: i,
    label,
    radius: i === 0 ? 58 : 42,
    x: cx + (prng() - 0.5) * 180,
    y: cy + (prng() - 0.5) * 180,
  }));

  const links: SimulationLinkDatum<ForceNode>[] = [];
  for (let i = 1; i < nodes.length; i++) {
    links.push({ source: 0, target: i });
    if (i > 1 && i % 2 === 0) links.push({ source: i - 1, target: i });
  }

  const sim = forceSimulation(nodes)
    .force("link", forceLink<ForceNode, SimulationLinkDatum<ForceNode>>(links).distance(165))
    .force("charge", forceManyBody().strength(-360))
    .force("center", forceCenter(cx, cy))
    .force("collide", forceCollide<ForceNode>((d) => d.radius + 22))
    .stop();

  for (let step = 0; step < 90; step++) sim.tick();

  const reveal = easeOutExpo(clamp01(localT / Math.min(1.2, Math.max(0.5, durationSec * 0.5))));

  // Draw links
  ctx.save();
  ctx.strokeStyle = palette.muted;
  ctx.lineWidth = 3;
  ctx.globalAlpha *= 0.65 * reveal;
  for (const lk of links) {
    const s = lk.source as ForceNode;
    const t = lk.target as ForceNode;
    if (s.x === undefined || s.y === undefined || t.x === undefined || t.y === undefined) continue;
    ctx.beginPath();
    ctx.moveTo(s.x, s.y);
    ctx.lineTo(s.x + (t.x - s.x) * reveal, s.y + (t.y - s.y) * reveal);
    ctx.stroke();
  }
  ctx.restore();

  // Draw nodes
  nodes.forEach((nd, i) => {
    const pop = easeOutBack(clamp01((localT - i * 0.08) / 0.42));
    if (pop <= 0.01 || nd.x === undefined || nd.y === undefined) return;
    const nx = nd.x + Math.cos(localT * 1.3 + i) * 3;
    const ny = nd.y + Math.sin(localT * 1.1 + i * 1.7) * 3;

    ctx.save();
    ctx.translate(nx, ny);
    ctx.scale(pop, pop);
    ctx.fillStyle = i === 0 ? palette.accent : palette.paper;
    ctx.beginPath();
    ctx.arc(0, 0, nd.radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = i === 0 ? palette.ink : palette.accent;
    ctx.lineWidth = 3.5;
    ctx.stroke();

    if (icons[i]) {
      drawLucideIcon(ctx, icons[i], 0, -10, 28, i === 0 ? palette.paper : palette.accent, 2.2);
    }

    ctx.font = skiaFont(i === 0 ? 28 : 22, 400);
    ctx.fillStyle = i === 0 ? palette.paper : palette.ink;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(nd.label) ? "rtl" : "ltr";
    ctx.fillText(nd.label, 0, icons[i] ? 16 : 0);
    ctx.restore();
  });

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 16, box.w - 60, 40, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 9. skia-physics-drop
 * Deterministic fixed-timestep 2D physics simulation using Matter.js (falling sand grains,
 * golden coins, shells, or stacked tokens).
 */
export const physicsDrop: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT } = c;
  const box = resolvePlacementBox(brand, 600, c.placement ?? "center");
  const count = Math.max(8, Math.min(60, Math.round(num(c.props.count, 28))));
  const shapeKind = str(c.props.shape, "grain").toLowerCase(); // "grain" | "coin" | "block"
  const seed = str(c.props.seed, "physics-v2");
  const title = str(c.props.title, "");

  const prng = alea(seed);
  const engine = Matter.Engine.create({
    gravity: { x: 0, y: num(c.props.gravity, 1.4), scale: 0.001 },
  });

  const floorY = box.y + box.h - 24;
  const floor = Matter.Bodies.rectangle(box.x + box.w / 2, floorY + 20, box.w, 40, { isStatic: true });
  const wallL = Matter.Bodies.rectangle(box.x - 16, box.y + box.h / 2, 32, box.h, { isStatic: true });
  const wallR = Matter.Bodies.rectangle(box.x + box.w + 16, box.y + box.h / 2, 32, box.h, { isStatic: true });
  Matter.Composite.add(engine.world, [floor, wallL, wallR]);

  const bodies: Array<{ body: Matter.Body; radius: number; color: string }> = [];
  const colors = [palette.accent, palette.accent2, palette.muted, palette.ink];

  for (let i = 0; i < count; i++) {
    const r = shapeKind === "coin" ? 20 + prng() * 10 : shapeKind === "block" ? 18 + prng() * 12 : 8 + prng() * 8;
    const x = box.x + 80 + prng() * (box.w - 160);
    const y = box.y - 20 - i * 24 - prng() * 30;
    const body =
      shapeKind === "block"
        ? Matter.Bodies.rectangle(x, y, r * 1.9, r * 1.4, { restitution: 0.25, friction: 0.45 })
        : Matter.Bodies.circle(x, y, r, { restitution: shapeKind === "coin" ? 0.35 : 0.15, friction: 0.4 });
    bodies.push({ body, radius: r, color: colors[i % colors.length] });
    Matter.Composite.add(engine.world, body);
  }

  // Deterministic fixed-timestep integration at 60 Hz (<= 16.667ms per step)
  const subStepHz = 60;
  const dtMs = 1000 / subStepHz;
  const steps = Math.min(360, Math.max(0, Math.round(localT * subStepHz)));
  for (let s = 0; s < steps; s++) {
    Matter.Engine.update(engine, dtMs);
  }

  // Draw floor line
  ctx.save();
  ctx.strokeStyle = palette.muted;
  ctx.globalAlpha *= 0.45;
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(box.x + 40, floorY);
  ctx.lineTo(box.x + box.w - 40, floorY);
  ctx.stroke();
  ctx.restore();

  // Draw bodies
  for (const item of bodies) {
    const { x, y } = item.body.position;
    if (y < box.y - 60 || y > box.y + box.h + 40) continue;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(item.body.angle);
    ctx.fillStyle = item.color;
    ctx.strokeStyle = palette.ink;
    ctx.lineWidth = 2;

    if (shapeKind === "block") {
      const w = item.radius * 1.9;
      const h = item.radius * 1.4;
      ctx.fillRect(-w / 2, -h / 2, w, h);
      ctx.strokeRect(-w / 2, -h / 2, w, h);
    } else {
      ctx.beginPath();
      ctx.arc(0, 0, item.radius, 0, Math.PI * 2);
      ctx.fill();
      if (shapeKind === "coin") {
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(0, 0, item.radius * 0.62, 0, Math.PI * 2);
        ctx.strokeStyle = palette.paper;
        ctx.lineWidth = 1.6;
        ctx.stroke();
      }
    }
    ctx.restore();
  }

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 18, box.w - 60, 40, c.fontFamily, palette.ink, 1.2);
  }
};

/**
 * 10. skia-live-magnifier
 * Brass documentary loupe that magnifies a circular region of the live background
 * plate (or explicit `image` prop) with optical lens glare, crosshairs, and label.
 */
export const liveMagnifier: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const anchor = resolveAnchorPoint(brand, c.anchor, 0.5, 0.44);
  const label = str(c.props.label ?? c.props.title, "");
  const subtitle = str(c.props.subtitle ?? c.props.kicker, "");
  const zoom = Math.max(1.2, Math.min(4.0, num(c.props.zoomFactor ?? c.props.zoom, 1.85)));
  const radius = Math.max(95, Math.min(280, num(c.props.radius, Math.round(Math.min(brand.width, brand.height) * 0.19))));

  const enter = easeOutBack(clamp01(localT / Math.min(0.6, Math.max(0.25, durationSec * 0.28))), 1.35);
  const driftX = Math.sin(localT * 1.15) * 14;
  const driftY = Math.cos(localT * 0.95) * 10;
  const cx = anchor.x + driftX;
  const cy = anchor.y + driftY;
  const r = Math.max(8, radius * Math.max(0.1, enter));

  const imgKey = str(c.props.image, "");
  const srcImg = (imgKey && c.mediaImages?.get(imgKey)) || c.activeBgImage;

  ctx.save();
  // Drop shadow beneath brass loupe
  ctx.save();
  ctx.shadowColor = "rgba(18, 12, 6, 0.55)";
  ctx.shadowBlur = 28;
  ctx.shadowOffsetY = 10;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(234, 219, 192, 0.92)";
  ctx.fill();
  ctx.restore();

  // Clip interior to draw magnified background or parchment map reticle
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, r - 6, 0, Math.PI * 2);
  ctx.clip();
  if (srcImg) {
    const iw = srcImg.width || brand.width;
    const ih = srcImg.height || brand.height;
    const coverScale = Math.max(brand.width / iw, brand.height / ih);
    const dw = iw * coverScale * zoom;
    const dh = ih * coverScale * zoom;
    const normX = cx / brand.width;
    const normY = cy / brand.height;
    const dx = cx - dw * normX;
    const dy = cy - dh * normY;
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(srcImg, dx, dy, dw, dh);
  } else {
    const bgG = ctx.createRadialGradient(cx, cy, 8, cx, cy, r);
    bgG.addColorStop(0, "#FAF3E0");
    bgG.addColorStop(1, "#D6C19B");
    ctx.fillStyle = bgG;
    ctx.fillRect(cx - r, cy - r, r * 2, r * 2);
    // Subtle engraved reticle lines when no bg plate is supplied
    ctx.strokeStyle = "rgba(60, 42, 24, 0.25)";
    ctx.lineWidth = 1.5;
    for (let ring = 0.35; ring <= 0.85; ring += 0.25) {
      ctx.beginPath();
      ctx.arc(cx, cy, r * ring, 0, Math.PI * 2);
      ctx.stroke();
    }
  }

  // Optical glass sheen + subtle vignette inside lens
  const sheen = ctx.createLinearGradient(cx - r, cy - r, cx + r * 0.6, cy + r * 0.6);
  sheen.addColorStop(0, "rgba(255, 255, 255, 0.32)");
  sheen.addColorStop(0.35, "rgba(255, 255, 255, 0.04)");
  sheen.addColorStop(1, "rgba(20, 14, 8, 0.18)");
  ctx.fillStyle = sheen;
  ctx.fillRect(cx - r, cy - r, r * 2, r * 2);

  // Fine cartographic crosshairs
  ctx.strokeStyle = palette.accent;
  ctx.globalAlpha = 0.65;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(cx - r * 0.72, cy);
  ctx.lineTo(cx - 18, cy);
  ctx.moveTo(cx + 18, cy);
  ctx.lineTo(cx + r * 0.72, cy);
  ctx.moveTo(cx, cy - r * 0.72);
  ctx.lineTo(cx, cy - 18);
  ctx.moveTo(cx, cy + 18);
  ctx.lineTo(cx, cy + r * 0.72);
  ctx.stroke();
  ctx.restore();

  // Graduated brass bezel & handle
  const rimG = ctx.createLinearGradient(cx - r, cy - r, cx + r, cy + r);
  rimG.addColorStop(0, "#FEF3C7");
  rimG.addColorStop(0.4, palette.accent);
  rimG.addColorStop(0.85, "#78350F");
  rimG.addColorStop(1, "#F59E0B");
  ctx.strokeStyle = rimG;
  ctx.lineWidth = 12;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.stroke();

  // Outer engraved tick ring
  ctx.strokeStyle = palette.ink;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(cx, cy, r + 9, 0, Math.PI * 2);
  ctx.stroke();
  for (let i = 0; i < 24; i++) {
    const a = (i / 24) * Math.PI * 2 + localT * 0.25;
    const inner = r + 5;
    const outer = i % 3 === 0 ? r + 15 : r + 10;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * inner, cy + Math.sin(a) * inner);
    ctx.lineTo(cx + Math.cos(a) * outer, cy + Math.sin(a) * outer);
    ctx.stroke();
  }

  // Handle extending diagonally bottom-right
  const hAng = Math.PI * 0.26;
  ctx.strokeStyle = "#5C3A1E";
  ctx.lineWidth = 18;
  ctx.lineCap = "round";
  ctx.beginPath();
  ctx.moveTo(cx + Math.cos(hAng) * (r + 12), cy + Math.sin(hAng) * (r + 12));
  ctx.lineTo(cx + Math.cos(hAng) * (r + 92), cy + Math.sin(hAng) * (r + 92));
  ctx.stroke();
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(cx + Math.cos(hAng) * (r + 18), cy + Math.sin(hAng) * (r + 18));
  ctx.lineTo(cx + Math.cos(hAng) * (r + 84), cy + Math.sin(hAng) * (r + 84));
  ctx.stroke();

  if (label) {
    const labelY = Math.min(brand.height * 0.72, cy + r + 34);
    drawWrappedBlock(ctx, label, cx, labelY, 540, 40, c.fontFamily, palette.ink, 1.2);
    if (subtitle) {
      drawWrappedBlock(ctx, subtitle, cx, labelY + 48, 520, 28, c.fontFamily, palette.accent, 1.2);
    }
  }
  ctx.restore();
};

/**
 * 11. skia-before-after-wipe
 * Animated vertical/diagonal documentary comparison divider sweeping between
 * `beforeImage` and `afterImage` (or stylized before/after plates).
 */
export const beforeAfterWipe: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 540, c.placement ?? "center");
  const title = str(c.props.title, "");
  const beforeLabel = str(c.props.beforeLabel ?? c.props.leftLabel, "قبل");
  const afterLabel = str(c.props.afterLabel ?? c.props.rightLabel, "بعد");
  const beforeKey = str(c.props.beforeImage, "");
  const afterKey = str(c.props.afterImage, "");
  const beforeImg = beforeKey ? c.mediaImages?.get(beforeKey) : undefined;
  const afterImg = afterKey ? c.mediaImages?.get(afterKey) : undefined;

  const frameX = box.x + 28;
  const frameY = box.y + (title ? 72 : 24);
  const frameW = box.w - 56;
  const frameH = Math.max(220, box.h - (title ? 104 : 48));

  // Smooth sweeping divider: enters at 0.82 -> sweeps to 0.22 -> settles around 0.5
  const norm = clamp01(localT / Math.max(0.4, durationSec));
  const splitRatio =
    norm < 0.55
      ? 0.82 - 0.60 * easeOutCubic(norm / 0.55)
      : 0.22 + 0.28 * easeOutCubic((norm - 0.55) / 0.45);
  const splitX = frameX + frameW * splitRatio;

  const drawPanel = (img: any, fallbackA: string, fallbackB: string) => {
    if (img) {
      const iw = img.width || frameW;
      const ih = img.height || frameH;
      const sc = Math.max(frameW / iw, frameH / ih);
      const dw = iw * sc;
      const dh = ih * sc;
      ctx.drawImage(img, frameX + (frameW - dw) / 2, frameY + (frameH - dh) / 2, dw, dh);
    } else {
      const g = ctx.createLinearGradient(frameX, frameY, frameX + frameW, frameY + frameH);
      g.addColorStop(0, fallbackA);
      g.addColorStop(1, fallbackB);
      ctx.fillStyle = g;
      ctx.fillRect(frameX, frameY, frameW, frameH);
    }
  };

  ctx.save();
  // Outer rounded frame clip
  ctx.save();
  fillRoundedRect(ctx, frameX, frameY, frameW, frameH, 24);
  ctx.clip();

  // Right / Before side
  drawPanel(beforeImg, "#443627", "#786042");

  // Left / After side clipped up to splitX
  ctx.save();
  ctx.beginPath();
  ctx.rect(frameX, frameY, Math.max(0, splitX - frameX), frameH);
  ctx.clip();
  drawPanel(afterImg, "#B45309", "#F59E0B");
  ctx.restore();

  // Divider bar + brass handle
  ctx.strokeStyle = "#FFFBEB";
  ctx.lineWidth = 5;
  ctx.shadowColor = "rgba(0,0,0,0.6)";
  ctx.shadowBlur = 10;
  ctx.beginPath();
  ctx.moveTo(splitX, frameY);
  ctx.lineTo(splitX, frameY + frameH);
  ctx.stroke();

  const handleY = frameY + frameH / 2;
  ctx.fillStyle = palette.accent;
  ctx.beginPath();
  ctx.arc(splitX, handleY, 24, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = "#FFFBEB";
  ctx.lineWidth = 3;
  ctx.stroke();
  // Left/right arrows inside handle
  ctx.fillStyle = "#FFFBEB";
  ctx.beginPath();
  ctx.moveTo(splitX - 12, handleY);
  ctx.lineTo(splitX - 4, handleY - 7);
  ctx.lineTo(splitX - 4, handleY + 7);
  ctx.closePath();
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(splitX + 12, handleY);
  ctx.lineTo(splitX + 4, handleY - 7);
  ctx.lineTo(splitX + 4, handleY + 7);
  ctx.closePath();
  ctx.fill();

  // Corner labels
  const drawPill = (txt: string, px: number, alignRight: boolean) => {
    if (!txt) return;
    ctx.save();
    ctx.font = skiaFont(28, 400);
    const tw = Math.min(240, ctx.measureText(txt).width + 34);
    const rx = alignRight ? px - tw : px;
    const ry = frameY + 18;
    fillRoundedRect(ctx, rx, ry, tw, 44, 22);
    ctx.fillStyle = "rgba(18, 12, 8, 0.72)";
    ctx.fill();
    ctx.fillStyle = "#FFFBEB";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(txt) ? "rtl" : "ltr";
    ctx.fillText(txt, rx + tw / 2, ry + 23);
    ctx.restore();
  };
  drawPill(afterLabel, frameX + 18, false);
  drawPill(beforeLabel, frameX + frameW - 18, true);
  ctx.restore();

  // Engraved frame border
  ctx.strokeStyle = palette.ink;
  ctx.lineWidth = 3;
  fillRoundedRect(ctx, frameX, frameY, frameW, frameH, 24);
  ctx.stroke();

  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, box.y + 8, box.w - 40, 42, c.fontFamily, palette.ink, 1.2);
  }
  ctx.restore();
};

/**
 * 12. skia-chapter-ribbon
 * Animated RTL parchment scroll ribbon for multi-beat/numbered storytelling
 * ("المتهم الأول", "الرواية الثانية", "السر الخفي").
 */
export const chapterRibbon: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 260, c.placement ?? "top");
  const badge = str(c.props.badge ?? c.props.number ?? c.props.kicker, "٠١");
  const title = str(c.props.title ?? c.props.text, "الفصل الأول");
  const subtitle = str(c.props.subtitle, "");

  const unroll = easeOutExpo(clamp01(localT / Math.min(0.65, Math.max(0.25, durationSec * 0.3))));
  const cx = brand.width / 2;
  const cy = box.y + box.h * 0.5;
  const fullW = Math.min(box.w - 60, 820);
  const ribW = Math.max(120, fullW * unroll);
  const ribH = subtitle ? 132 : 96;
  const x0 = cx - ribW / 2;
  const y0 = cy - ribH / 2;
  const notch = 26;

  ctx.save();
  // Ribbon banner shape with notched swallowtail ends
  ctx.shadowColor = "rgba(25, 16, 8, 0.35)";
  ctx.shadowBlur = 18;
  ctx.shadowOffsetY = 6;
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  ctx.lineTo(x0 + ribW, y0);
  ctx.lineTo(x0 + ribW - notch, cy);
  ctx.lineTo(x0 + ribW, y0 + ribH);
  ctx.lineTo(x0, y0 + ribH);
  ctx.lineTo(x0 + notch, cy);
  ctx.closePath();

  const fillG = ctx.createLinearGradient(x0, y0, x0, y0 + ribH);
  fillG.addColorStop(0, "#FAF2DE");
  fillG.addColorStop(1, "#E8D5B0");
  ctx.fillStyle = fillG;
  ctx.fill();
  ctx.shadowBlur = 0;

  ctx.strokeStyle = palette.ink;
  ctx.lineWidth = 3;
  ctx.stroke();

  // Inner accent double-rule
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(x0 + notch + 14, y0 + 10);
  ctx.lineTo(x0 + ribW - notch - 14, y0 + 10);
  ctx.moveTo(x0 + notch + 14, y0 + ribH - 10);
  ctx.lineTo(x0 + ribW - notch - 14, y0 + ribH - 10);
  ctx.stroke();

  // Wax-seal / chapter medallion on right side (RTL lead)
  if (badge && unroll > 0.35) {
    const sealX = x0 + ribW - notch - 46;
    ctx.fillStyle = palette.accent;
    ctx.beginPath();
    ctx.arc(sealX, cy, 30, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#FFFBEB";
    ctx.lineWidth = 2.5;
    ctx.stroke();
    ctx.fillStyle = "#FFFBEB";
    ctx.font = skiaFont(30, 400);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(badge) ? "rtl" : "ltr";
    ctx.fillText(badge, sealX, cy + 2);
  }

  // Title & subtitle inside unrolled ribbon
  if (unroll > 0.4) {
    ctx.globalAlpha *= clamp01((unroll - 0.4) / 0.4);
    const textCenterX = badge ? cx - 22 : cx;
    const textMaxW = Math.max(180, ribW - notch * 2 - (badge ? 110 : 40));
    drawWrappedBlock(
      ctx,
      title,
      textCenterX,
      subtitle ? y0 + 22 : y0 + ribH * 0.28,
      textMaxW,
      44,
      c.fontFamily,
      palette.ink,
      1.15
    );
    if (subtitle) {
      drawWrappedBlock(
        ctx,
        subtitle,
        textCenterX,
        y0 + 76,
        textMaxW,
        28,
        c.fontFamily,
        palette.muted,
        1.15
      );
    }
  }
  ctx.restore();
};

/**
 * 13. skia-manuscript-quote
 * Aged papyrus manuscript strip with ink flourish quotes and an animated
 * amber-gold highlighter sweep across the focal phrase.
 */
export const manuscriptQuote: SnippetV2Renderer = (c) => {
  const { ctx, brand, palette, localT, durationSec } = c;
  const box = resolvePlacementBox(brand, 380, c.placement ?? "center");
  const quote = str(c.props.quote ?? c.props.text ?? c.props.title, "الحقيقة محفوظة بين سطور البردي");
  const source = str(c.props.source ?? c.props.author ?? c.props.subtitle, "");
  const highlightProgress = easeOutExpo(
    clamp01((localT - 0.25) / Math.min(1.1, Math.max(0.35, durationSec * 0.45)))
  );

  const px = box.x + 36;
  const pw = box.w - 72;
  const ph = Math.min(340, box.h - 24);
  const py = box.y + (box.h - ph) / 2;

  ctx.save();
  // Deckled aged papyrus strip
  ctx.shadowColor = "rgba(24, 16, 8, 0.32)";
  ctx.shadowBlur = 22;
  ctx.shadowOffsetY = 8;
  ctx.beginPath();
  const topSteps = 18;
  ctx.moveTo(px, py);
  for (let i = 1; i <= topSteps; i++) {
    const x = px + (pw * i) / topSteps;
    const y = py + Math.sin(i * 3.1) * 4;
    ctx.lineTo(x, y);
  }
  for (let i = 1; i <= 10; i++) {
    const y = py + (ph * i) / 10;
    ctx.lineTo(px + pw + Math.cos(i * 4.3) * 4, y);
  }
  for (let i = topSteps - 1; i >= 0; i--) {
    const x = px + (pw * i) / topSteps;
    const y = py + ph + Math.cos(i * 2.9) * 4;
    ctx.lineTo(x, y);
  }
  ctx.closePath();

  const papyrusG = ctx.createLinearGradient(px, py, px + pw, py + ph);
  papyrusG.addColorStop(0, "#FBF3E0");
  papyrusG.addColorStop(0.5, "#EFE0BE");
  papyrusG.addColorStop(1, "#E2CCA0");
  ctx.fillStyle = papyrusG;
  ctx.fill();
  ctx.shadowBlur = 0;

  ctx.strokeStyle = "#6B4E2E";
  ctx.lineWidth = 2.5;
  ctx.stroke();

  // Subtle horizontal manuscript ruled lines
  ctx.strokeStyle = "rgba(107, 78, 46, 0.14)";
  ctx.lineWidth = 1.5;
  for (let ly = py + 58; ly < py + ph - 36; ly += 48) {
    ctx.beginPath();
    ctx.moveTo(px + 28, ly);
    ctx.lineTo(px + pw - 28, ly);
    ctx.stroke();
  }

  // Animated amber highlighter brush sweep behind quote (RTL sweep right -> left)
  if (highlightProgress > 0.02) {
    const hlW = (pw - 110) * highlightProgress;
    const hlX = px + pw - 55 - hlW;
    const hlY = py + ph * 0.34;
    ctx.save();
    ctx.fillStyle = "rgba(250, 204, 21, 0.42)";
    fillRoundedRect(ctx, hlX, hlY, hlW, 56, 10);
    ctx.fill();
    ctx.restore();
  }

  // Ornamental quotation glyph
  ctx.fillStyle = palette.accent;
  ctx.font = skiaFont(86, 400);
  ctx.textAlign = "right";
  ctx.textBaseline = "top";
  ctx.fillText("«", px + pw - 22, py + 8);

  drawWrappedBlock(
    ctx,
    quote,
    brand.width / 2,
    py + ph * 0.28,
    pw - 110,
    46,
    c.fontFamily,
    "#1F1812",
    1.3
  );

  if (source) {
    drawWrappedBlock(
      ctx,
      `— ${source}`,
      brand.width / 2,
      py + ph - 58,
      pw - 120,
      28,
      c.fontFamily,
      palette.accent,
      1.2
    );
  }
  ctx.restore();
};

export const SNIPPET_V2_REGISTRY: Record<string, SnippetV2Renderer> = {
  "skia-arabic-calligraphy": arabicCalligraphy,
  "skia-route-trace": routeTrace,
  "skia-shape-morph": shapeMorph,
  "skia-geo-map": geoMap,
  "skia-topo-wash": topoWash,
  "skia-voronoi-mosaic": voronoiMosaic,
  "skia-sankey-flow": sankeyFlow,
  "skia-force-network": forceNetwork,
  "skia-physics-drop": physicsDrop,
  "skia-live-magnifier": liveMagnifier,
  "skia-before-after-wipe": beforeAfterWipe,
  "skia-chapter-ribbon": chapterRibbon,
  "skia-manuscript-quote": manuscriptQuote,
};
