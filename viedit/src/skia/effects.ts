import { Canvas, type CanvasRenderingContext2D } from "skia-canvas";
import type { VisualEffectsConfig } from "../types.js";
import { clamp01 } from "./layout.js";

// Deterministic pseudo-random so film grain & particles are reproducible frame to frame.
function hashNoise(x: number, y: number, seed: number): number {
  let h = (x * 374761393 + y * 668265263 + seed * 1442695040888963407) | 0;
  h = (h ^ (h >>> 13)) * 1274126177;
  h = h ^ (h >>> 16);
  return ((h >>> 0) % 1000) / 1000;
}

function isEnabled(cfg: unknown): boolean {
  if (cfg === true) return true;
  if (cfg && typeof cfg === "object") return (cfg as { enabled?: boolean }).enabled !== false;
  return false;
}

function cfgValue<T>(cfg: unknown, key: string, fallback: T): T {
  if (cfg && typeof cfg === "object" && key in (cfg as Record<string, unknown>)) {
    const val = (cfg as Record<string, unknown>)[key];
    if (val !== undefined) return val as T;
  }
  return fallback;
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.trim().replace(/^#/, "");
  if (clean.length === 6 && /^[0-9a-f]{6}$/i.test(clean)) {
    const r = Number.parseInt(clean.slice(0, 2), 16);
    const g = Number.parseInt(clean.slice(2, 4), 16);
    const b = Number.parseInt(clean.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${clamp01(alpha).toFixed(3)})`;
  }
  return `rgba(30, 20, 10, ${clamp01(alpha).toFixed(3)})`;
}

// Cached seamless organic grain tile (256x256) so filmGrain is fast & truly filmic.
let cachedGrainTile: Canvas | null = null;
function getGrainTile(): Canvas {
  if (cachedGrainTile) return cachedGrainTile;
  const size = 256;
  const tile = new Canvas(size, size, { gpu: false });
  const tctx = tile.getContext("2d");
  for (let y = 0; y < size; y += 2) {
    for (let x = 0; x < size; x += 2) {
      const n = hashNoise(x, y, 101);
      if (n > 0.62) {
        tctx.fillStyle = `rgba(255, 248, 232, ${((n - 0.62) * 1.1).toFixed(3)})`;
        tctx.fillRect(x, y, 2, 2);
      } else if (n < 0.36) {
        tctx.fillStyle = `rgba(28, 18, 10, ${((0.36 - n) * 1.35).toFixed(3)})`;
        tctx.fillRect(x, y, 2, 2);
      }
    }
  }
  cachedGrainTile = tile;
  return tile;
}

export interface DrawVisualEffectsOptions {
  /** Normalized audio RMS level at current frame (0..1) for audioPulse. */
  audioLevel?: number;
  /** Optional plan backgroundColor (helps choose warm sepia vignette over parchment). */
  backgroundColor?: string;
}

/**
 * Draws the plan's visualEffects (vignette, film grain, scanlines, light leak,
 * paperTexture, lensStreak, vignettePulse, atmosphericHaze, waterCaustics,
 * warmHalation, audioPulse, particles) over the finished frame.
 * Returns true when at least one effect painted.
 */
export function drawVisualEffects(
  ctx: CanvasRenderingContext2D,
  effects: VisualEffectsConfig | undefined,
  w: number,
  h: number,
  t: number,
  frame: number,
  options?: DrawVisualEffectsOptions
): boolean {
  if (!effects) return false;
  let drew = false;

  if (isEnabled(effects.vignette)) {
    const rawAmount =
      cfgValue<number | undefined>(effects.vignette, "amount", undefined) ??
      cfgValue<number | undefined>(effects.vignette, "strength", undefined) ??
      0.45;
    const amount = clamp01(rawAmount);
    const radius = clamp01(cfgValue(effects.vignette, "radius", 0.62));
    const isParchment =
      typeof options?.backgroundColor === "string" &&
      /^#(ea|ef|f5|f2|e8|de)/i.test(options.backgroundColor.trim());
    const vigColor = cfgValue<string | undefined>(
      effects.vignette,
      "color",
      isParchment ? "#2A1A0E" : "#000000"
    );
    const g = ctx.createRadialGradient(
      w / 2,
      h / 2,
      Math.max(10, Math.min(w, h) * radius * 0.5),
      w / 2,
      h / 2,
      Math.max(w, h) * 0.74
    );
    g.addColorStop(0, "rgba(0, 0, 0, 0)");
    g.addColorStop(1, hexToRgba(vigColor || "#000000", amount));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    drew = true;
  }

  if (isEnabled(effects.filmGrain)) {
    const amount = clamp01(cfgValue(effects.filmGrain, "amount", 0.08));
    if (amount > 0.001) {
      const tile = getGrainTile();
      const ox = -Math.floor(hashNoise(frame, 1, 17) * 256);
      const oy = -Math.floor(hashNoise(frame, 2, 23) * 256);
      ctx.save();
      ctx.globalAlpha = clamp01(amount * 1.45);
      for (let y = oy; y < h; y += 256) {
        for (let x = ox; x < w; x += 256) {
          ctx.drawImage(tile, x, y);
        }
      }
      ctx.restore();
      drew = true;
    }
  }

  if (isEnabled(effects.scanlines)) {
    const opacity = clamp01(cfgValue(effects.scanlines, "opacity", 0.22));
    ctx.save();
    ctx.fillStyle = `rgba(0, 0, 0, ${(opacity * 0.6).toFixed(3)})`;
    for (let y = 0; y < h; y += 4) ctx.fillRect(0, y, w, 2);
    ctx.restore();
    drew = true;
  }

  if (isEnabled(effects.lightLeak)) {
    const opacity = clamp01(cfgValue(effects.lightLeak, "opacity", 0.42));
    const hue = (cfgValue(effects.lightLeak, "hueShift", 0) + t * 12) % 360;
    const atSec = cfgValue<number | undefined>(effects.lightLeak, "atSec", undefined);
    const dur = cfgValue(effects.lightLeak, "durationSec", 1.2);
    const windowP = atSec === undefined ? 1 : clamp01(1 - Math.abs(t - atSec) / Math.max(0.1, dur));
    if (windowP > 0) {
      const x = w * (0.15 + 0.7 * clamp01(0.5 + 0.5 * Math.sin(t * 0.7)));
      const g = ctx.createRadialGradient(x, h * 0.2, 20, x, h * 0.2, w * 0.9);
      g.addColorStop(0, `hsla(${hue}, 90%, 65%, ${(opacity * windowP).toFixed(3)})`);
      g.addColorStop(1, `hsla(${hue}, 90%, 65%, 0)`);
      ctx.save();
      ctx.globalCompositeOperation = "screen";
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      ctx.restore();
      drew = true;
    }
  }

  if (isEnabled(effects.paperTexture)) {
    const opacity = clamp01(cfgValue(effects.paperTexture, "opacity", 0.14));
    ctx.save();
    ctx.globalCompositeOperation = "multiply";
    ctx.fillStyle = `rgba(214, 192, 152, ${(opacity * 0.65).toFixed(3)})`;
    ctx.fillRect(0, 0, w, h);
    const fiberCount = Math.round((w + h) * 0.09);
    ctx.strokeStyle = `rgba(92, 68, 42, ${(opacity * 0.45).toFixed(3)})`;
    ctx.lineWidth = 1;
    for (let i = 0; i < fiberCount; i++) {
      const x = hashNoise(i, 1, 31) * w;
      const y = hashNoise(i, 2, 37) * h;
      const len = 18 + hashNoise(i, 3, 41) * 54;
      const ang = (hashNoise(i, 4, 43) - 0.5) * Math.PI;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + Math.cos(ang) * len, y + Math.sin(ang) * len);
      ctx.stroke();
    }
    ctx.restore();
    drew = true;
  }

  if (isEnabled(effects.lensStreak)) {
    const opacity = clamp01(cfgValue(effects.lensStreak, "opacity", 0.35));
    const color = cfgValue(effects.lensStreak, "color", "#FDE68A");
    const atSec = cfgValue<number | undefined>(effects.lensStreak, "atSec", undefined);
    const dur = cfgValue(effects.lensStreak, "durationSec", 0.9);
    const windowP =
      atSec === undefined
        ? 0.55 + 0.45 * Math.sin(t * 1.1)
        : clamp01(1 - Math.abs(t - atSec) / Math.max(0.1, dur));
    if (windowP > 0.01) {
      const cy = h * (0.28 + 0.12 * Math.sin(t * 0.5));
      const cx =
        w *
        (atSec === undefined
          ? 0.5 + 0.32 * Math.sin(t * 0.8)
          : clamp01((t - (atSec - dur)) / (dur * 2)));
      const streakH = Math.max(18, Math.round(h * 0.025));
      const g = ctx.createLinearGradient(0, cy, w, cy);
      g.addColorStop(0, "rgba(255,255,255,0)");
      g.addColorStop(Math.max(0.05, Math.min(0.95, cx / w)), color);
      g.addColorStop(1, "rgba(255,255,255,0)");
      ctx.save();
      ctx.globalCompositeOperation = "screen";
      ctx.globalAlpha = clamp01(opacity * windowP);
      ctx.fillStyle = g;
      ctx.fillRect(0, cy - streakH / 2, w, streakH);
      const core = ctx.createRadialGradient(cx, cy, 4, cx, cy, w * 0.24);
      core.addColorStop(0, "#FFFFFF");
      core.addColorStop(0.35, color);
      core.addColorStop(1, "rgba(255,255,255,0)");
      ctx.fillStyle = core;
      ctx.fillRect(0, cy - w * 0.24, w, w * 0.48);
      ctx.restore();
      drew = true;
    }
  }

  if (isEnabled(effects.vignettePulse)) {
    const bpm = Math.max(30, Math.min(220, cfgValue(effects.vignettePulse, "bpm", 90)));
    const amount = clamp01(cfgValue(effects.vignettePulse, "amount", 0.22));
    const color = cfgValue(effects.vignettePulse, "color", "#F59E0B");
    const beatPhase = (t * (bpm / 60)) % 1;
    const pulse = Math.pow(Math.max(0, 1 - beatPhase * 2.4), 2);
    if (pulse > 0.01) {
      const g = ctx.createRadialGradient(
        w / 2,
        h / 2,
        Math.min(w, h) * 0.36,
        w / 2,
        h / 2,
        Math.max(w, h) * 0.72
      );
      g.addColorStop(0, "rgba(0,0,0,0)");
      g.addColorStop(1, color);
      ctx.save();
      ctx.globalCompositeOperation = "screen";
      ctx.globalAlpha = clamp01(amount * pulse);
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      ctx.restore();
      drew = true;
    }
  }

  if (isEnabled(effects.atmosphericHaze)) {
    const opacity = clamp01(cfgValue(effects.atmosphericHaze, "opacity", 0.24));
    const color = cfgValue(effects.atmosphericHaze, "color", "#F5E6CC");
    const speed = cfgValue(effects.atmosphericHaze, "speed", 0.7);
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    for (let i = 0; i < 4; i++) {
      const driftX = w * (0.2 + 0.6 * (0.5 + 0.5 * Math.sin(t * 0.35 * speed + i * 1.9)));
      const driftY = h * (0.62 + i * 0.08 + 0.03 * Math.cos(t * 0.28 * speed + i));
      const rad = Math.max(w, h) * (0.38 + i * 0.06);
      const g = ctx.createRadialGradient(driftX, driftY, 12, driftX, driftY, rad);
      g.addColorStop(0, hexToRgba(color, opacity * 0.55));
      g.addColorStop(0.55, hexToRgba(color, opacity * 0.22));
      g.addColorStop(1, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
    }
    ctx.restore();
    drew = true;
  }

  if (isEnabled(effects.waterCaustics)) {
    const opacity = clamp01(cfgValue(effects.waterCaustics, "opacity", 0.2));
    const color = cfgValue(effects.waterCaustics, "color", "#BAE6FD");
    const speed = cfgValue(effects.waterCaustics, "speed", 1.0);
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    ctx.strokeStyle = hexToRgba(color, opacity * 0.7);
    ctx.lineCap = "round";
    for (let ribbon = 0; ribbon < 7; ribbon++) {
      const baseY = h * (0.14 + ribbon * 0.11);
      ctx.lineWidth = 3 + (ribbon % 3) * 2.5;
      ctx.beginPath();
      for (let x = 0; x <= w; x += 36) {
        const wave =
          Math.sin(x * 0.012 + t * 1.6 * speed + ribbon * 1.3) * 24 +
          Math.cos(x * 0.023 - t * 1.1 * speed + ribbon * 2.1) * 14;
        if (x === 0) ctx.moveTo(x, baseY + wave);
        else ctx.lineTo(x, baseY + wave);
      }
      ctx.stroke();
    }
    ctx.restore();
    drew = true;
  }

  if (isEnabled(effects.warmHalation)) {
    const opacity = clamp01(cfgValue(effects.warmHalation, "opacity", 0.22));
    const color = cfgValue(effects.warmHalation, "color", "#EA580C");
    const breathe = 0.85 + 0.15 * Math.sin(t * 1.1);
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    const corners: Array<[number, number]> = [
      [w * 0.08, h * 0.12],
      [w * 0.92, h * 0.78],
    ];
    for (const [cx, cy] of corners) {
      const g = ctx.createRadialGradient(cx, cy, 10, cx, cy, Math.min(w, h) * 0.52);
      g.addColorStop(0, hexToRgba(color, opacity * 0.65 * breathe));
      g.addColorStop(0.5, hexToRgba(color, opacity * 0.22 * breathe));
      g.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
    }
    ctx.restore();
    drew = true;
  }

  if (isEnabled(effects.audioPulse)) {
    const amount = clamp01(cfgValue(effects.audioPulse, "amount", 0.24));
    const color = cfgValue(effects.audioPulse, "color", "#F59E0B");
    const mode = cfgValue<"vignette" | "glow" | "border">(effects.audioPulse, "mode", "vignette");
    const level =
      typeof options?.audioLevel === "number"
        ? clamp01(options.audioLevel)
        : 0.35 + 0.35 * Math.abs(Math.sin(t * 3.8));
    if (level > 0.02) {
      ctx.save();
      ctx.globalCompositeOperation = "screen";
      if (mode === "border") {
        const pad = Math.round(Math.min(w, h) * 0.018);
        ctx.strokeStyle = hexToRgba(color, amount * level);
        ctx.lineWidth = 4 + level * 8;
        ctx.strokeRect(pad, pad, w - pad * 2, h - pad * 2);
      } else if (mode === "glow") {
        const g = ctx.createRadialGradient(
          w / 2,
          h * 0.48,
          10,
          w / 2,
          h * 0.48,
          Math.min(w, h) * (0.42 + level * 0.18)
        );
        g.addColorStop(0, hexToRgba(color, amount * level * 0.55));
        g.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      } else {
        const g = ctx.createRadialGradient(
          w / 2,
          h / 2,
          Math.min(w, h) * 0.38,
          w / 2,
          h / 2,
          Math.max(w, h) * 0.74
        );
        g.addColorStop(0, "rgba(0,0,0,0)");
        g.addColorStop(1, hexToRgba(color, amount * level));
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      }
      ctx.restore();
      drew = true;
    }
  }

  if (effects.particles && effects.particles !== "none") {
    const isDust = effects.particles === "dust";
    const isEmbers = effects.particles === "embers";
    const count = effects.particles === "starburst" ? 40 : isDust || isEmbers ? 65 : 90;
    ctx.save();
    for (let i = 0; i < count; i++) {
      if (isDust) {
        const sway = Math.sin(t * (0.6 + hashNoise(i, 0, 23) * 0.9) + i) * 28;
        const speed = 14 + hashNoise(i, 0, 3) * 26;
        const x = (hashNoise(i, 0, 5) * w + sway + w) % w;
        const y = (hashNoise(i, 0, 9) * h - (t * speed) % h + h) % h;
        const r = 1.6 + hashNoise(i, 0, 17) * 3.4;
        const alpha = 0.22 + 0.32 * (0.5 + 0.5 * Math.sin(t * 2.1 + i));
        ctx.fillStyle = `rgba(254, 240, 199, ${alpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      if (isEmbers) {
        const sway = Math.sin(t * (1.8 + hashNoise(i, 0, 29) * 1.4) + i * 1.7) * 36;
        const speed = 75 + hashNoise(i, 0, 3) * 130;
        const x = (hashNoise(i, 0, 5) * w + sway + w) % w;
        const y = (hashNoise(i, 0, 9) * h - (t * speed) % h + h) % h;
        const r = 1.5 + hashNoise(i, 0, 17) * 3.2;
        const flicker = 0.45 + 0.55 * Math.abs(Math.sin(t * 7 + i * 2.3));
        ctx.fillStyle =
          i % 3 === 0
            ? `rgba(253, 224, 71, ${(0.75 * flicker).toFixed(3)})`
            : `rgba(249, 115, 22, ${(0.82 * flicker).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      const speed = effects.particles === "rain" ? 620 : 90 + hashNoise(i, 0, 3) * 120;
      const x =
        effects.particles === "starburst"
          ? w / 2 + (hashNoise(i, 0, 5) - 0.5) * w * clamp01(t / 2.5) * 2
          : hashNoise(i, 0, 5) * w;
      const yBase = hashNoise(i, 0, 9) * h;
      const y =
        effects.particles === "starburst"
          ? h / 2 + (hashNoise(i, 0, 7) - 0.5) * h * clamp01(t / 2.5) * 2
          : (yBase + t * speed) % h;
      const r = effects.particles === "rain" ? 1 : 1.5 + hashNoise(i, 0, 17) * 2;
      ctx.fillStyle = "rgba(255, 255, 255, 0.55)";
      ctx.beginPath();
      if (effects.particles === "rain") {
        ctx.fillRect(x, y, 1.5, 14);
      } else {
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();
    drew = true;
  }

  return drew;
}
