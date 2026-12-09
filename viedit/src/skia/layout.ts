import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { FontLibrary, type CanvasRenderingContext2D, type Image } from "skia-canvas";
import type { CaptionSegment } from "../types.js";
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

export const clamp01 = (v: number): number => Math.max(0, Math.min(1, v));
export const easeOutCubic = (t: number): number => 1 - Math.pow(1 - clamp01(t), 3);
export const easeOutExpo = (t: number): number => {
  const x = clamp01(t);
  return x === 1 ? 1 : 1 - Math.pow(2, -10 * x);
};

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
  bgImage?: { img: Image; localT: number; durationSec: number }
): void {
  const g = ctx.createLinearGradient(0, 0, 0, h);
  g.addColorStop(0, brand.colors.bgTop);
  g.addColorStop(1, brand.colors.bgBottom);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);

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

export function drawProgressBar(
  ctx: CanvasRenderingContext2D,
  progress: number,
  w: number,
  brand: BrandKit
): void {
  if (!brand.progressBar.enabled) return;
  const h = brand.progressBar.heightPx;
  ctx.fillStyle = brand.colors.progressTrack;
  ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = brand.colors.progressBar;
  ctx.fillRect(0, 0, w * clamp01(progress), h);
}

export function drawCaptions(
  ctx: CanvasRenderingContext2D,
  t: number,
  captions: CaptionSegment[],
  w: number,
  h: number,
  brand: BrandKit
): void {
  const active = captions.find((c) => t >= c.startSec && t <= c.endSec);
  if (!active) return;

  const enterP = easeOutCubic((t - active.startSec) / 0.18);
  const exitP = easeOutCubic((active.endSec - t) / 0.15);
  const alpha = Math.min(enterP, exitP);
  const slideY = (1 - enterP) * 14;

  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.font = `700 ${brand.caption.fontSize}px ${brand.fonts.caption}, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = active.rtl ?? isRtlText(active.text) ? "rtl" : "ltr";

  const lines = wrapText(ctx, active.text, brand.caption.maxWidth);
  const lineH = brand.caption.fontSize * 1.18;
  const baseY = h - brand.caption.bottomOffset - ((lines.length - 1) * lineH) / 2 + slideY;

  const rawKw = (active as CaptionSegment & { highlightKeywords?: string[] }).highlightKeywords ?? [];
  const keywords = rawKw.map((k: string) => k.trim()).filter(Boolean);
  const hasKeyword = keywords.some((k: string) => active.text.includes(k));

  lines.forEach((line, i) => {
    const y = baseY + i * lineH;
    ctx.lineJoin = "round";
    ctx.lineWidth = brand.caption.strokeWidth * 2;
    ctx.strokeStyle = brand.caption.strokeColor;
    ctx.strokeText(line, w / 2, y);

    ctx.fillStyle = hasKeyword ? brand.colors.textPrimary : brand.colors.textPrimary;
    // Highlight lines containing keywords subtly if single-line or highlight color
    if (keywords.some((k: string) => line.includes(k)) && lines.length > 1 && i === 0) {
      ctx.fillStyle = brand.caption.highlightColor;
    }
    ctx.fillText(line, w / 2, y);
  });
  ctx.restore();
}
