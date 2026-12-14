import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as hb from "harfbuzzjs";
import opentype from "opentype.js";
import { Path2D, type CanvasRenderingContext2D } from "skia-canvas";
import { isRtlText } from "./layout.js";
import { drawPartialSvgPath } from "./pathEffects.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export interface ShapedGlyphOutline {
  glyphId: number;
  cluster: number;
  /** Positioned SVG path in pixel coordinates relative to (0, 0) baseline origin. */
  svgPath: string;
  x: number;
  y: number;
  advanceX: number;
}

export interface ShapedTextOutlines {
  text: string;
  rtl: boolean;
  fontSize: number;
  totalWidth: number;
  ascender: number;
  descender: number;
  /** Ordered visually in reading order (right-to-left for Arabic, left-to-right for Latin). */
  glyphs: ShapedGlyphOutline[];
}

interface CachedFontHandle {
  blob: hb.Blob;
  face: hb.Face;
  hbFont: hb.Font;
  otFont: opentype.Font;
  unitsPerEm: number;
}

const FONT_FILE_ALIASES: Record<string, string> = {
  lalezar: "Lalezar-Regular.ttf",
  amiri: "Amiri-Bold.ttf",
  "ibm plex sans arabic": "IBMPlexSansArabic-Bold.ttf",
  tajawal: "Tajawal-Bold.ttf",
  changa: "Changa-Variable.ttf",
  markazi: "MarkaziText[wght].ttf",
  playpen: "PlaypenSansArabic[wght].ttf",
};

const fontCache = new Map<string, CachedFontHandle>();
const shapeCache = new Map<string, ShapedTextOutlines>();

function resolveBundledFontPath(fontNameOrPath?: string): string {
  const fontsDir = path.resolve(__dirname, "..", "..", "assets", "fonts");
  const raw = (fontNameOrPath || "Lalezar").trim();
  if (path.isAbsolute(raw) && fs.existsSync(raw)) return raw;

  const lower = raw.toLowerCase();
  const mapped = FONT_FILE_ALIASES[lower];
  if (mapped) {
    const p = path.join(fontsDir, mapped);
    if (fs.existsSync(p)) return p;
  }

  const direct = path.join(fontsDir, raw);
  if (fs.existsSync(direct)) return direct;

  if (fs.existsSync(fontsDir)) {
    const files = fs.readdirSync(fontsDir).filter((f) => /\.(ttf|otf)$/i.test(f));
    const match = files.find((f) => f.toLowerCase().includes(lower));
    if (match) return path.join(fontsDir, match);
  }

  return path.join(fontsDir, "Lalezar-Regular.ttf");
}

function loadFontHandle(fontNameOrPath?: string): CachedFontHandle {
  const filePath = resolveBundledFontPath(fontNameOrPath);
  const cached = fontCache.get(filePath);
  if (cached) return cached;

  const nodeBuf = fs.readFileSync(filePath);
  const bytes = new Uint8Array(nodeBuf.buffer, nodeBuf.byteOffset, nodeBuf.byteLength);
  const blob = new hb.Blob(bytes);
  const face = new hb.Face(blob, 0);
  const hbFont = new hb.Font(face);
  const otFont = opentype.parse(
    nodeBuf.buffer.slice(nodeBuf.byteOffset, nodeBuf.byteOffset + nodeBuf.byteLength)
  );
  const unitsPerEm = otFont.unitsPerEm || 1000;

  const handle: CachedFontHandle = { blob, face, hbFont, otFont, unitsPerEm };
  fontCache.set(filePath, handle);
  return handle;
}

/**
 * Shapes Arabic or Latin text using HarfBuzz (proper RTL ligatures, contextual forms,
 * and diacritics) and extracts per-glyph SVG outlines via opentype.js positioned at
 * exact HarfBuzz xOffset/yOffset/xAdvance coordinates.
 */
export function shapeTextToOutlines(
  text: string,
  fontNameOrPath: string = "Lalezar",
  fontSize: number = 96
): ShapedTextOutlines {
  const clean = String(text || "").trim();
  const cacheKey = `${fontNameOrPath}|${fontSize}|${clean}`;
  const hit = shapeCache.get(cacheKey);
  if (hit) return hit;

  const rtl = isRtlText(clean);
  if (!clean) {
    return {
      text: clean,
      rtl,
      fontSize,
      totalWidth: 0,
      ascender: fontSize * 0.8,
      descender: -fontSize * 0.2,
      glyphs: [],
    };
  }

  const { hbFont, otFont, unitsPerEm } = loadFontHandle(fontNameOrPath);
  const scale = fontSize / unitsPerEm;

  const buf = new hb.Buffer();
  buf.addText(clean);
  buf.guessSegmentProperties();
  if (rtl) {
    buf.setDirection(hb.Direction.RTL);
  }
  hb.shape(hbFont, buf);

  const infos = buf.getGlyphInfos();
  const positions = buf.getGlyphPositions();

  let cursorX = 0;
  let cursorY = 0;
  const rawGlyphs: ShapedGlyphOutline[] = [];

  for (let i = 0; i < infos.length; i++) {
    const info = infos[i];
    const pos = positions[i];
    const gx = (cursorX + pos.xOffset) * scale;
    const gy = -(cursorY + pos.yOffset) * scale;
    const advX = pos.xAdvance * scale;

    const glyph = otFont.glyphs.get(info.codepoint);
    let svgPath = "";
    if (glyph) {
      const otPath = glyph.getPath(gx, gy, fontSize);
      svgPath = otPath.toPathData(2);
    }

    rawGlyphs.push({
      glyphId: info.codepoint,
      cluster: info.cluster,
      svgPath,
      x: gx,
      y: gy,
      advanceX: advX,
    });

    cursorX += pos.xAdvance;
    cursorY += pos.yAdvance;
  }

  // HarfBuzz returns RTL glyphs visually left-to-right; reverse for reading-order animation
  const ordered = rtl ? [...rawGlyphs].reverse() : rawGlyphs;
  const result: ShapedTextOutlines = {
    text: clean,
    rtl,
    fontSize,
    totalWidth: cursorX * scale,
    ascender: (otFont.ascender || unitsPerEm * 0.8) * scale,
    descender: (otFont.descender || -unitsPerEm * 0.2) * scale,
    glyphs: ordered,
  };

  if (shapeCache.size > 200) {
    const firstKey = shapeCache.keys().next().value;
    if (firstKey) shapeCache.delete(firstKey);
  }
  shapeCache.set(cacheKey, result);
  return result;
}

export interface DrawShapedTextOptions {
  text: string;
  cx: number;
  baselineY: number;
  fontName?: string;
  fontSize?: number;
  /** Animation progress 0..1 */
  progress: number;
  mode?: "stroke-draw" | "letter-reveal" | "stroke-then-fill";
  fillColor: string;
  strokeColor: string;
  strokeWidth?: number;
}

/**
 * Renders shaped Arabic/Latin text outlines centered horizontally at `cx` with
 * either stroke-by-stroke draw-on, letter-by-letter reveal, or stroke-then-fill.
 */
export function drawShapedCalligraphy(
  ctx: CanvasRenderingContext2D,
  opts: DrawShapedTextOptions
): ShapedTextOutlines {
  const outlines = shapeTextToOutlines(opts.text, opts.fontName ?? "Lalezar", opts.fontSize ?? 96);
  const visibleGlyphs = outlines.glyphs.filter((g) => g.svgPath.length > 0);
  if (visibleGlyphs.length === 0) return outlines;

  const p = Math.max(0, Math.min(1, opts.progress));
  const mode = opts.mode ?? "stroke-then-fill";
  const strokeW = opts.strokeWidth ?? Math.max(2, (opts.fontSize ?? 96) * 0.035);
  const originX = opts.cx - outlines.totalWidth / 2;

  ctx.save();
  ctx.translate(originX, opts.baselineY);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";

  const count = visibleGlyphs.length;
  for (let i = 0; i < count; i++) {
    const g = visibleGlyphs[i];
    // Staggered window per glyph in reading order
    const start = (i / Math.max(1, count)) * 0.72;
    const span = Math.max(0.18, 0.28 + 0.5 / Math.max(1, count));
    const localP = Math.max(0, Math.min(1, (p - start) / span));
    if (localP <= 0.001) continue;

    if (mode === "letter-reveal") {
      ctx.save();
      ctx.globalAlpha *= localP;
      const path2d = new Path2D(g.svgPath);
      ctx.fillStyle = opts.fillColor;
      ctx.fill(path2d);
      if (strokeW > 0) {
        ctx.strokeStyle = opts.strokeColor;
        ctx.lineWidth = strokeW * 0.65;
        ctx.stroke(path2d);
      }
      ctx.restore();
    } else if (mode === "stroke-draw") {
      drawPartialSvgPath(ctx, g.svgPath, localP, {
        strokeStyle: opts.strokeColor,
        lineWidth: strokeW,
      });
    } else {
      // stroke-then-fill: 0..0.7 draws the calligraphy stroke, 0.55..1.0 fades in solid ink fill
      const strokeP = Math.min(1, localP / 0.72);
      const fillP = Math.max(0, Math.min(1, (localP - 0.45) / 0.55));
      if (fillP > 0.01) {
        ctx.save();
        ctx.globalAlpha *= fillP;
        ctx.fillStyle = opts.fillColor;
        ctx.fill(new Path2D(g.svgPath));
        ctx.restore();
      }
      drawPartialSvgPath(ctx, g.svgPath, strokeP, {
        strokeStyle: opts.strokeColor,
        lineWidth: strokeW,
      });
    }
  }

  ctx.restore();
  return outlines;
}
