import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { FontLibrary, type CanvasRenderingContext2D, type Image } from "skia-canvas";
import type { CaptionSegment, CaptionStyle } from "../types.js";
import type { BrandKit } from "./brandKit.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
let fontsRegistered = false;

export const BUNDLED_FONT_FAMILY = "Lalezar";
export const BUNDLED_FONT_FILE = "Lalezar-Regular.ttf";

export const PLATE_BANDS = {
  width: 1080,
  height: 1920,
  maxLineWidth: 940,
  title: { yMin: 0, yMax: 260 },
  art: { yMin: 260, yMax: 1450 },
  caption: { yMin: 1450, yMax: 1800 },
  bottomMargin: { yMin: 1800, yMax: 1920 },
} as const;

export function getScaledBands(w: number, h: number) {
  if (w === PLATE_BANDS.width && h === PLATE_BANDS.height) {
    return {
      title: { ...PLATE_BANDS.title },
      art: { ...PLATE_BANDS.art },
      caption: { ...PLATE_BANDS.caption },
      bottomMargin: { ...PLATE_BANDS.bottomMargin },
      maxLineWidth: PLATE_BANDS.maxLineWidth,
    };
  }
  const sy = h / PLATE_BANDS.height;
  return {
    title: { yMin: 0, yMax: Math.round(PLATE_BANDS.title.yMax * sy) },
    art: { yMin: Math.round(PLATE_BANDS.art.yMin * sy), yMax: Math.round(PLATE_BANDS.art.yMax * sy) },
    caption: { yMin: Math.round(PLATE_BANDS.caption.yMin * sy), yMax: Math.round(PLATE_BANDS.caption.yMax * sy) },
    bottomMargin: { yMin: Math.round(PLATE_BANDS.bottomMargin.yMin * sy), yMax: h },
    maxLineWidth: Math.min(PLATE_BANDS.maxLineWidth, Math.max(240, w - 140)),
  };
}

function findBundledFontPath(): string | null {
  const candidates = [
    path.resolve(__dirname, "..", "..", "assets", "fonts", BUNDLED_FONT_FILE),
    path.resolve(__dirname, "..", "..", "..", "assets", "fonts", BUNDLED_FONT_FILE),
    path.resolve(process.cwd(), "assets", "fonts", BUNDLED_FONT_FILE),
    path.resolve(process.cwd(), "viedit", "assets", "fonts", BUNDLED_FONT_FILE),
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return null;
}

export function registerBundledSkiaFonts(): void {
  if (fontsRegistered) return;
  const lalezarPath = findBundledFontPath();
  if (!lalezarPath) {
    throw new Error(
      `Bundled font '${BUNDLED_FONT_FILE}' not found. Refusing to fall back to system fonts.`
    );
  }
  FontLibrary.use(BUNDLED_FONT_FAMILY, [lalezarPath]);
  fontsRegistered = true;
}

/** Font is strictly bundled Lalezar only; never falls back to system fonts. */
export function resolveSkiaFontFamily(_font?: string, _fallback = BUNDLED_FONT_FAMILY): string {
  return BUNDLED_FONT_FAMILY;
}

export interface SnippetFontOverride {
  fontScale?: number;
  fontSize?: number;
  titleFontSize?: number;
  bodyFontSize?: number;
}

let activeSnippetFontOverride: SnippetFontOverride | null = null;

export function setActiveSnippetFontOverride(ov: SnippetFontOverride | null): void {
  activeSnippetFontOverride = ov;
}

export function clearActiveSnippetFontOverride(): void {
  activeSnippetFontOverride = null;
}

export function skiaFont(sizePx: number, weight: number | string = 400): string {
  let effective = sizePx;
  const ov = activeSnippetFontOverride;
  if (ov) {
    if (ov.titleFontSize && sizePx >= 44) {
      effective = ov.titleFontSize;
    } else if (ov.bodyFontSize && sizePx < 44) {
      effective = ov.bodyFontSize;
    } else if (ov.fontSize) {
      effective = sizePx * (ov.fontSize / 42);
    }
    if (ov.fontScale) {
      effective *= ov.fontScale;
    }
  }
  return `${weight} ${Math.max(10, Math.min(240, Math.round(effective)))}px "${BUNDLED_FONT_FAMILY}"`;
}

export const clamp01 = (v: number): number => Math.max(0, Math.min(1, v));
export const easeOutCubic = (t: number): number => 1 - Math.pow(1 - clamp01(t), 3);
export const easeInOutCubic = (t: number): number => {
  const x = clamp01(t);
  return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
};
export const easeOutBack = (t: number, overshoot = 1.70158): number => {
  const x = clamp01(t) - 1;
  return 1 + (overshoot + 1) * x * x * x + overshoot * x * x;
};
export const easeOutElastic = (t: number): number => {
  const x = clamp01(t);
  if (x === 0 || x === 1) return x;
  return Math.pow(2, -10 * x) * Math.sin((x * 10 - 0.75) * ((2 * Math.PI) / 3)) + 1;
};
export const easeAnticipate = (t: number): number => {
  const x = clamp01(t);
  // Brief wind-up dip (-0.12) in first 22% before accelerating forward
  if (x < 0.22) {
    const p = x / 0.22;
    return -0.12 * Math.sin(p * Math.PI);
  }
  const rest = (x - 0.22) / 0.78;
  return 1 - Math.pow(1 - rest, 3);
};
export const easeOutExpo = (t: number): number => {
  const x = clamp01(t);
  return x === 1 ? 1 : 1 - Math.pow(2, -10 * x);
};

export type SkiaEasing = "cubic" | "in-out" | "back" | "elastic" | "anticipate" | "expo";

export function applyEasing(t: number, easing: SkiaEasing = "cubic"): number {
  switch (easing) {
    case "in-out":
      return easeInOutCubic(t);
    case "back":
      return easeOutBack(t);
    case "elastic":
      return easeOutElastic(t);
    case "anticipate":
      return easeAnticipate(t);
    case "expo":
      return easeOutExpo(t);
    default:
      return easeOutCubic(t);
  }
}

export function isRtlText(text: string): boolean {
  return /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/.test(text);
}

export function wrapText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number
): string[] {
  const paragraphs = text.split(/\r?\n/);
  const lines: string[] = [];
  for (const para of paragraphs) {
    const words = para.trim().split(/\s+/).filter(Boolean);
    if (words.length === 0) continue;
    let current = words[0];
    for (let i = 1; i < words.length; i++) {
      const next = `${current} ${words[i]}`;
      if (ctx.measureText(next).width <= maxWidth) {
        current = next;
      } else {
        lines.push(current);
        current = words[i];
      }
    }
    lines.push(current);
  }
  return lines;
}

export function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
): void {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.lineTo(x + w - radius, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
  ctx.lineTo(x + w, y + h - radius);
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
  ctx.lineTo(x + radius, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
  ctx.lineTo(x, y + radius);
  ctx.quadraticCurveTo(x, y, x + radius, y);
  ctx.closePath();
}

export function drawGlassCard(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  brand: BrandKit,
  options?: { borderColor?: string; bgColor?: string; radius?: number; glowColor?: string }
): void {
  const r = options?.radius ?? 28;
  ctx.save();
  if (options?.glowColor) {
    ctx.shadowColor = options.glowColor;
    ctx.shadowBlur = 36;
  }
  drawRoundedRect(ctx, x, y, w, h, r);
  ctx.fillStyle = options?.bgColor ?? brand.colors.cardBg;
  ctx.fill();
  ctx.shadowBlur = 0;
  ctx.lineWidth = 2;
  ctx.strokeStyle = options?.borderColor ?? brand.colors.cardBorder;
  ctx.stroke();
  ctx.restore();
}

export interface FitTextOptions {
  maxWidth?: number;
  maxLines?: number;
  startFontSize: number;
  minFontSize?: number;
  weight?: number | string;
}

/**
 * Measures text before drawing and fits it within maxWidth (default 940 px) and
 * maxLines by wrapping or reducing font size. Never crops and never lets a line
 * run off the canvas.
 */
export function fitTextToWidth(
  ctx: CanvasRenderingContext2D,
  text: string,
  options: FitTextOptions
): { lines: string[]; fontSize: number } {
  const maxWidth = Math.min(PLATE_BANDS.maxLineWidth, options.maxWidth ?? PLATE_BANDS.maxLineWidth);
  const maxLines = Math.max(1, options.maxLines ?? 2);
  const weight = options.weight ?? 400;
  // Never shrink below the caller's legibility floor (default 12 px) during normal fitting.
  const floorSize = Math.max(12, Math.round(options.minFontSize ?? 12));
  let fontSize = Math.max(floorSize, Math.round(options.startFontSize));

  if (maxLines === 1) {
    const single = text.replace(/\s+/g, " ").trim();
    if (!single) return { lines: [], fontSize };
    while (fontSize > floorSize) {
      ctx.font = skiaFont(fontSize, weight);
      if (ctx.measureText(single).width <= maxWidth) break;
      fontSize -= 2;
    }
    fontSize = Math.max(floorSize, fontSize);
    return { lines: [single], fontSize };
  }

  let lines: string[] = [];
  while (fontSize >= floorSize) {
    ctx.font = skiaFont(fontSize, weight);
    lines = wrapText(ctx, text, maxWidth);
    const allFit =
      lines.length <= maxLines &&
      lines.every((line) => ctx.measureText(line).width <= maxWidth);
    if (allFit) {
      return { lines, fontSize };
    }
    fontSize -= 2;
  }
  // Still too long at the legibility floor: keep all words (never crop) by joining
  // the excess lines and shrinking only as far as the hard 10 px render floor.
  fontSize = floorSize;
  ctx.font = skiaFont(fontSize, weight);
  lines = wrapText(ctx, text, maxWidth);
  if (lines.length > maxLines) {
    const head = lines.slice(0, maxLines - 1);
    const tail = lines.slice(maxLines - 1).join(" ");
    lines = [...head, tail];
    let s = fontSize;
    while (s > 10) {
      ctx.font = skiaFont(s, weight);
      if (lines.every((l) => ctx.measureText(l).width <= maxWidth)) break;
      s -= 2;
    }
    fontSize = Math.max(10, s);
  }
  return { lines, fontSize };
}

/**
 * Soft vertical gradient scrim applied ONLY in the title and caption bands:
 * fully transparent at the text/inner edge, darkening toward the frame edge.
 * Leaves the art band (260..1450) and the bottom margin (1800..1920) untouched.
 */
/**
 * Geometry for the caption/header scrims, exported so tests can assert it.
 *
 * Bands govern where *text* may sit. A gradient is not text: if its last colour
 * stop lands on a band edge instead of the frame edge, the fade terminates in
 * mid-air and reads as a pasted-on bar with untouched artwork stranded beneath
 * it. Both scrims therefore run to their frame edge (top: y=0, bottom: y=h).
 */
export interface ScrimPocket {
  y0: number;
  y1: number;
  insetX: number;
  peak: number;
}

/**
 * Pocket scrim geometry: zero at both ends, peaking under the text it supports.
 *
 * A scrim anchored to a band edge is a slab: it starts at full strength on the
 * first pixel (a visible horizontal seam), runs edge to edge over the ornate
 * border, and lands near-opaque on the bottom frame. A pocket instead fades in
 * from nothing, peaks inside the caption/headline band, and returns to nothing
 * before the decorative border - and it is clipped horizontally so the side
 * ornaments and scroll banner keep their own colour.
 */
export function scrimRects(w: number, h: number): { top: ScrimPocket; bottom: ScrimPocket } {
  const bands = getScaledBands(w, h);
  const insetX = Math.round(w * 0.055);
  return {
    top: {
      y0: Math.round(h * 0.02),
      y1: Math.round(bands.title.yMax + h * 0.02),
      insetX,
      peak: 0.3,
    },
    bottom: {
      y0: Math.round(bands.caption.yMin - h * 0.03),
      y1: Math.min(h, Math.round(bands.bottomMargin.yMin + h * 0.02)),
      insetX,
      peak: 0.5,
    },
  };
}

const smoothstep01 = (p: number): number => p * p * (3 - 2 * p);

/** Strictly increasing offsets; a duplicate offset lets the later stop win. */
const SCRIM_STOPS = [0, 0.2, 0.45, 0.7, 0.9, 1] as const;

/** Warm sepia, never neutral black over ochre parchment. */
const SCRIM_TINT = "45, 30, 15";

export function drawPocketScrim(
  _ctx: CanvasRenderingContext2D,
  _w: number,
  _rect: ScrimPocket,
  _tint: string = SCRIM_TINT
): void {
  // Scrims disabled globally per design policy.
  return;
}

export function drawBandScrims(
  _ctx: CanvasRenderingContext2D,
  _w: number,
  _h: number,
  _options?: { title?: boolean; caption?: boolean }
): void {
  // Scrims disabled globally per design policy.
  return;
}

export function drawBackground(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  brand: BrandKit,
  bgImage?: { img: Image; localT: number; durationSec: number },
  backgroundColor?: string,
  scrimBands?: { title?: boolean; caption?: boolean }
): void {
  if (backgroundColor) {
    // The plan's backgroundColor is the canvas fill; the brand gradient is
    // only a default when the plan does not specify one.
    ctx.fillStyle = backgroundColor;
    ctx.fillRect(0, 0, w, h);
  } else {
    const g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, brand.colors.bgTop);
    g.addColorStop(1, brand.colors.bgBottom);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  }

  if (bgImage) {
    const { img, localT, durationSec } = bgImage;
    const prog = clamp01(localT / Math.max(0.1, durationSec));
    const zoom = 1.04 + 0.08 * prog;
    const iw = img.width || w;
    const ih = img.height || h;
    const scale = Math.max(w / iw, h / ih) * zoom;
    const dw = iw * scale;
    const dh = ih * scale;
    const dx = (w - dw) / 2;
    const dy = (h - dh) / 2 - prog * 18;
    ctx.save();
    ctx.globalAlpha = 1;
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, dx, dy, dw, dh);
    ctx.restore();

    // Scrims exist only to make Skia-drawn text legible. With typography baked
    // into the plate (Flow JSON) there is no Skia text, so a scrim has nothing
    // to back and only muddies the illustration. Opt in via scrimBands.
    if (scrimBands && (scrimBands.title || scrimBands.caption)) {
      drawBandScrims(ctx, w, h, scrimBands);
    }
  } else {
    // Subtle Octopus-style radial cyan ambient glow
    const pulse = 0.9 + 0.1 * Math.sin(t * 1.4);
    const rad = ctx.createRadialGradient(
      w * 0.5,
      h * 0.44,
      20,
      w * 0.5,
      h * 0.44,
      540 * pulse
    );
    rad.addColorStop(0, brand.colors.glowPrimary);
    rad.addColorStop(0.55, brand.colors.glowSecondary);
    rad.addColorStop(1, "rgba(2, 6, 13, 0)");
    ctx.fillStyle = rad;
    ctx.fillRect(0, 0, w, h);
  }
}

export function drawTitle(
  ctx: CanvasRenderingContext2D,
  title: string | undefined,
  w: number,
  h: number,
  brand: BrandKit,
  options?: { fontSize?: number; textColor?: string }
): boolean {
  const clean = (title ?? "").replace(/\s+/g, " ").trim();
  if (!clean) return false;
  registerBundledSkiaFonts();
  const bands = getScaledBands(w, h);
  const startSize = options?.fontSize ?? 64;
  const { lines, fontSize } = fitTextToWidth(ctx, clean, {
    maxWidth: bands.maxLineWidth,
    maxLines: 1,
    startFontSize: startSize,
    minFontSize: 22,
    weight: 400,
  });
  if (lines.length === 0) return false;

  const centerY = (bands.title.yMin + bands.title.yMax) / 2;
  ctx.save();
  ctx.font = skiaFont(fontSize, 400);
  ctx.fillStyle = options?.textColor ?? brand.colors.textPrimary;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(lines[0]) ? "rtl" : "ltr";
  ctx.shadowColor = "rgba(0, 0, 0, 0.72)";
  ctx.shadowBlur = 12;
  ctx.shadowOffsetX = 0;
  ctx.shadowOffsetY = 3;
  ctx.fillText(lines[0], w / 2, centerY);
  ctx.restore();
  return true;
}

export function drawKicker(
  ctx: CanvasRenderingContext2D,
  text: string,
  cx: number,
  y: number,
  brand: BrandKit
): void {
  if (!text.trim()) return;
  ctx.save();
  const { lines, fontSize } = fitTextToWidth(ctx, text.toUpperCase(), {
    maxWidth: PLATE_BANDS.maxLineWidth,
    maxLines: 1,
    startFontSize: 22,
    minFontSize: 14,
    weight: 400,
  });
  ctx.font = skiaFont(fontSize, 400);
  ctx.fillStyle = brand.colors.accentLight;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(text) ? "rtl" : "ltr";
  ctx.globalAlpha = 0.85;
  ctx.shadowColor = "rgba(0, 0, 0, 0.65)";
  ctx.shadowBlur = 8;
  ctx.fillText(lines[0] ?? "", cx, y);
  ctx.restore();
}

export function drawWrappedBlock(
  ctx: CanvasRenderingContext2D,
  text: string,
  cx: number,
  startY: number,
  maxWidth: number,
  fontSize: number,
  _fontFamily: string,
  color: string,
  lineHeight = 1.28
): number {
  ctx.save();
  const { lines, fontSize: fittedSize } = fitTextToWidth(ctx, text, {
    maxWidth: Math.min(PLATE_BANDS.maxLineWidth, maxWidth),
    maxLines: 4,
    startFontSize: fontSize,
    minFontSize: 16,
    weight: 400,
  });
  ctx.font = skiaFont(fittedSize, 400);
  ctx.fillStyle = color;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.direction = isRtlText(text) ? "rtl" : "ltr";
  ctx.shadowColor = "rgba(0, 0, 0, 0.65)";
  ctx.shadowBlur = 8;
  ctx.shadowOffsetY = 2;
  const step = fittedSize * lineHeight;
  lines.forEach((line, idx) => {
    ctx.fillText(line, cx, startY + idx * step);
  });
  ctx.restore();
  return startY + lines.length * step;
}

/**
 * Draws the progress bar only when the plan requests it. The brand kit is a
 * style source here, never an enabler: a plan without progressBar must render
 * no bar at all.
 */
export function drawProgressBar(
  ctx: CanvasRenderingContext2D,
  progress: number,
  w: number,
  h: number,
  brand: BrandKit,
  config?: { enabled: boolean; position: "top" | "bottom"; color: string; trackColor: string; heightPx: number }
): boolean {
  if (!config || !config.enabled) return false;
  const barH = config.heightPx;
  const y = config.position === "bottom" ? h - barH : 0;
  ctx.fillStyle = config.trackColor;
  ctx.fillRect(0, y, w, barH);
  ctx.fillStyle = config.color || brand.colors.progressBar;
  ctx.fillRect(0, y, w * clamp01(progress), barH);
  return true;
}

export interface CaptionDrawOptions {
  style?: CaptionStyle;
  fontFamily?: string;
  /** Pixels to lift the caption block above its band baseline. */
  offsetY?: number;
}

/**
 * Draws the active caption for time t. The plan's captionStyle wins over the
 * brand kit defaults for font, size, colors, stroke, position and keyword
 * highlighting. Returns true when a caption was painted.
 */
export function drawCaptions(
  ctx: CanvasRenderingContext2D,
  t: number,
  captions: CaptionSegment[],
  w: number,
  h: number,
  brand: BrandKit,
  options?: CaptionDrawOptions
): boolean {
  const active = captions.find((c) => t >= c.startSec && t <= c.endSec);
  if (!active) return false;

  registerBundledSkiaFonts();

  const style = options?.style;
  const requestedFontSize = style?.fontSize ?? brand.caption.fontSize;
  const textColor = style?.textColor ?? brand.colors.textPrimary;
  const strokeColor = style?.strokeColor ?? brand.caption.strokeColor;
  const strokeWidth = style?.strokeWidth ?? brand.caption.strokeWidth;
  const highlightColor = style?.highlightColor ?? brand.caption.highlightColor;
  const keywordColor = style?.keywordColor ?? highlightColor;
  const keywords = (style?.highlightKeywords ?? []).map((k) => k.trim()).filter(Boolean);
  const displayText = style?.uppercase ? active.text.toUpperCase() : active.text;

  const anim = style?.animation ?? "pop";
  const enterP = anim === "none" ? 1 : easeOutCubic((t - active.startSec) / 0.18);
  const exitP = anim === "none" ? 1 : easeOutCubic((active.endSec - t) / 0.15);
  const alpha = anim === "none" ? 1 : Math.min(enterP, exitP);
  const slideY = anim === "slide-up" ? (1 - enterP) * 18 : anim === "fade" ? (1 - enterP) * 8 : 0;
  // Spring-like overshoot scale for "pop" animation (0.82 -> 1.05 -> 1.0)
  const popScale =
    anim === "pop"
      ? enterP < 0.7
        ? 0.82 + (enterP / 0.7) * 0.23
        : 1.05 - ((enterP - 0.7) / 0.3) * 0.05
      : 1;

  const bands = getScaledBands(w, h);
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = active.rtl ?? isRtlText(displayText) ? "rtl" : "ltr";

  const { lines, fontSize } = fitTextToWidth(ctx, displayText, {
    maxWidth: bands.maxLineWidth,
    maxLines: 2,
    startFontSize: requestedFontSize,
    minFontSize: 20,
    weight: 400,
  });
  if (lines.length === 0) {
    ctx.restore();
    return false;
  }

  ctx.font = skiaFont(fontSize, 400);
  const lineH = fontSize * 1.18;
  const totalBlockH = lines.length * lineH;
  const bottomPad = Math.round(45 * (h / PLATE_BANDS.height));
  const minBaseY = bands.caption.yMin + lineH / 2 + 8;
  const maxBaseY = bands.caption.yMax - totalBlockH + lineH / 2 - bottomPad;
  const baseY = Math.max(minBaseY, maxBaseY + slideY) - (options?.offsetY ?? 0);

  if (popScale !== 1) {
    const centerY = baseY + ((lines.length - 1) * lineH) / 2;
    ctx.translate(w / 2, centerY);
    ctx.scale(popScale, popScale);
    ctx.translate(-w / 2, -centerY);
  }

  const rtl = ctx.direction === "rtl";

  // Build per-word timing table (from active.words or proportional interpolation)
  const rawTokens = displayText.split(/\s+/).filter(Boolean);
  const segSpan = Math.max(0.05, active.endSec - active.startSec);
  const timedWords: Array<{ text: string; startSec: number; endSec: number }> = [];
  if (Array.isArray(active.words) && active.words.length > 0) {
    for (const wt of active.words) {
      timedWords.push({
        text: style?.uppercase ? wt.text.toUpperCase() : wt.text,
        startSec: wt.startSec,
        endSec: wt.endSec,
      });
    }
  } else if (rawTokens.length > 0) {
    const weights = rawTokens.map((tok) => Math.max(1, tok.length));
    const totalW = weights.reduce((a, b) => a + b, 0);
    let cursor = active.startSec;
    rawTokens.forEach((tok, idx) => {
      const dur = (weights[idx] / totalW) * segSpan;
      timedWords.push({ text: tok, startSec: cursor, endSec: cursor + dur });
      cursor += dur;
    });
  }

  let activeWordIdx = -1;
  for (let wi = 0; wi < timedWords.length; wi++) {
    if (t >= timedWords[wi].startSec && t <= timedWords[wi].endSec) {
      activeWordIdx = wi;
      break;
    }
    if (t > timedWords[wi].endSec) {
      activeWordIdx = wi;
    }
  }

  let globalWordCursor = 0;

  lines.forEach((line, i) => {
    const y = baseY + i * lineH;
    const lineTokens = line.split(/(\s+)/).filter((part) => part.length > 0);
    const lineWidths = lineTokens.map((part) => ctx.measureText(part).width);
    const totalLineW = lineWidths.reduce((a, b) => a + b, 0);

    // No boxes, no cards, no rectangles behind text.
    // Legibility is provided by the caption band vertical gradient scrim + gentle drop shadow.
    ctx.lineJoin = "round";
    let x = w / 2 - totalLineW / 2;
    lineTokens.forEach((part, idx) => {
      const isSpace = /^\s+$/.test(part);
      let isSpoken = false;
      if (!isSpace) {
        isSpoken = globalWordCursor === activeWordIdx;
        globalWordCursor += 1;
      }
      const isKeyword = !isSpace && keywords.some((k) => part.includes(k));
      const wordColor = isSpoken ? highlightColor : isKeyword ? keywordColor : textColor;

      if (rtl) {
        x = w / 2 + totalLineW / 2 - lineWidths.slice(0, idx + 1).reduce((a, b) => a + b, 0);
      }

      if (!isSpace) {
        ctx.save();
        ctx.textAlign = "left";
        ctx.shadowColor = "rgba(0, 0, 0, 0.78)";
        ctx.shadowBlur = 12;
        ctx.shadowOffsetX = 0;
        ctx.shadowOffsetY = 3;
        if (isSpoken && (anim === "pop" || anim === "karaoke-pill")) {
          const cx = x + lineWidths[idx] / 2;
          ctx.translate(cx, y);
          ctx.scale(1.06, 1.06);
          ctx.translate(-cx, -y);
        }
        if (strokeWidth > 0) {
          ctx.lineWidth = strokeWidth * 2;
          ctx.strokeStyle = strokeColor;
          ctx.strokeText(part, x, y);
        }
        ctx.fillStyle = wordColor;
        ctx.fillText(part, x, y);
        ctx.restore();
      }

      if (!rtl) x += lineWidths[idx];
    });
    ctx.textAlign = "center";
  });
  ctx.restore();
  return true;
}
