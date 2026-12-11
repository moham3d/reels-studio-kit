import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { FontLibrary, type CanvasRenderingContext2D, type Image } from "skia-canvas";
import type { CaptionSegment, CaptionStyle } from "../types.js";
import type { BrandKit } from "./brandKit.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
let fontsRegistered = false;

export function registerBundledSkiaFonts(): void {
  if (fontsRegistered) return;
  const fontsDir = path.resolve(__dirname, "..", "..", "assets", "fonts");
  const mapping: Array<[string, string]> = [
    ["Tajawal", "Tajawal-Bold.ttf"],
    ["IBMPlex", "IBMPlexSansArabic-Bold.ttf"],
    ["Cairo", "Tajawal-Bold.ttf"],
    ["MarkaziText", "MarkaziText[wght].ttf"],
    ["Amiri", "Amiri-Bold.ttf"],
    ["Playpen", "PlaypenSansArabic[wght].ttf"],
    ["Changa", "Changa-Variable.ttf"],
    ["Lalezar", "Lalezar-Regular.ttf"],
  ];
  for (const [family, file] of mapping) {
    const full = path.join(fontsDir, file);
    if (fs.existsSync(full)) {
      try {
        FontLibrary.use(family, [full]);
      } catch {
        // Ignore individual font registration failures and fall back to system fonts.
      }
    }
  }
  fontsRegistered = true;
}

const SKIA_FONT_FAMILIES: Record<string, string> = {
  playpen: "Playpen",
  cairo: "Cairo",
  markazi: "MarkaziText",
  amiri: "Amiri",
  tajawal: "Tajawal",
  "ibm-plex": "IBMPlex",
  changa: "Changa",
  lalezar: "Lalezar",
  system: "sans-serif",
};

/** Maps plan caption font ids to the families registered by registerBundledSkiaFonts. */
export function resolveSkiaFontFamily(font: string | undefined, fallback = "MarkaziText"): string {
  if (!font) return fallback;
  return SKIA_FONT_FAMILIES[font.toLowerCase()] ?? font;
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

export function drawBackground(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  t: number,
  brand: BrandKit,
  bgImage?: { img: Image; localT: number; durationSec: number },
  backgroundColor?: string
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
    ctx.globalAlpha = 0.88;
    ctx.drawImage(img, dx, dy, dw, dh);
    ctx.restore();

    // Top & bottom cinematic scrim for readability
    const scrim = ctx.createLinearGradient(0, 0, 0, h);
    scrim.addColorStop(0, "rgba(2, 6, 13, 0.78)");
    scrim.addColorStop(0.32, "rgba(2, 6, 13, 0.28)");
    scrim.addColorStop(0.68, "rgba(2, 6, 13, 0.30)");
    scrim.addColorStop(1, "rgba(2, 6, 13, 0.88)");
    ctx.fillStyle = scrim;
    ctx.fillRect(0, 0, w, h);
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

export function drawKicker(
  ctx: CanvasRenderingContext2D,
  text: string,
  cx: number,
  y: number,
  brand: BrandKit
): void {
  if (!text.trim()) return;
  ctx.save();
  ctx.font = `600 22px ${brand.fonts.kicker}, sans-serif`;
  ctx.fillStyle = brand.colors.accentLight;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(text) ? "rtl" : "ltr";
  ctx.globalAlpha = 0.85;
  ctx.fillText(text.toUpperCase(), cx, y);
  ctx.restore();
}

export function drawWrappedBlock(
  ctx: CanvasRenderingContext2D,
  text: string,
  cx: number,
  startY: number,
  maxWidth: number,
  fontSize: number,
  fontFamily: string,
  color: string,
  lineHeight = 1.28
): number {
  ctx.save();
  ctx.font = `700 ${fontSize}px ${fontFamily}, sans-serif`;
  ctx.fillStyle = color;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.direction = isRtlText(text) ? "rtl" : "ltr";
  const lines = wrapText(ctx, text, maxWidth);
  const step = fontSize * lineHeight;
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

  const style = options?.style;
  const fontSize = style?.fontSize ?? brand.caption.fontSize;
  const fontFamily = options?.fontFamily ?? brand.fonts.caption;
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
  const slideY = anim === "slide-up" ? (1 - enterP) * 24 : anim === "fade" ? (1 - enterP) * 10 : 0;
  // Spring-like overshoot scale for "pop" animation (0.82 -> 1.05 -> 1.0)
  const popScale =
    anim === "pop"
      ? enterP < 0.7
        ? 0.82 + (enterP / 0.7) * 0.23
        : 1.05 - ((enterP - 0.7) / 0.3) * 0.05
      : 1;

  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.font = `700 ${fontSize}px ${fontFamily}, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = active.rtl ?? isRtlText(displayText) ? "rtl" : "ltr";

  const maxWidth = Math.min(brand.caption.maxWidth, w - brand.safeZone.side * 2);
  const lines = wrapText(ctx, displayText, maxWidth);
  const lineH = fontSize * 1.18;

  const position = style?.position ?? "bottom";
  const blockH = lines.length * lineH;
  let baseY: number;
  if (position === "top") {
    baseY = brand.safeZone.top + lineH / 2;
  } else if (position === "center") {
    baseY = h / 2 - blockH / 2 + lineH / 2;
  } else {
    baseY = h - brand.caption.bottomOffset - ((lines.length - 1) * lineH) / 2;
  }
  baseY += slideY;
  if (popScale !== 1) {
    const centerY = baseY + ((lines.length - 1) * lineH) / 2;
    ctx.translate(w / 2, centerY);
    ctx.scale(popScale, popScale);
    ctx.translate(-w / 2, -centerY);
  }

  const preset = style?.preset ?? "word-pill";
  const bgColor = style?.backgroundColor ?? "rgba(10, 12, 18, 0.78)";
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

    if (preset === "word-pill" || preset === "boxed") {
      const padX = 26;
      const padY = 12;
      const pillW = totalLineW + padX * 2;
      const pillH = fontSize * 1.18 + padY;
      ctx.save();
      ctx.fillStyle = bgColor;
      drawRoundedRect(ctx, w / 2 - pillW / 2, y - pillH / 2, pillW, pillH, 18);
      ctx.fill();
      ctx.restore();
    }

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
