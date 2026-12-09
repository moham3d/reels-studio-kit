import type { CanvasRenderingContext2D } from "skia-canvas";
import type { VisualEffectsConfig } from "../types.js";
import { clamp01 } from "./layout.js";

// Deterministic pseudo-random so film grain is reproducible frame to frame.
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
    return (cfg as Record<string, unknown>)[key] as T;
  }
  return fallback;
}

/**
 * Draws the plan's visualEffects (vignette, film grain, scanlines, light leak,
 * particles) over the finished frame. Returns true when at least one effect
 * painted, so the renderer can verify requested effects actually rendered.
 */
export function drawVisualEffects(
  ctx: CanvasRenderingContext2D,
  effects: VisualEffectsConfig | undefined,
  w: number,
  h: number,
  t: number,
  frame: number
): boolean {
  if (!effects) return false;
  let drew = false;

  if (isEnabled(effects.vignette)) {
    const amount = clamp01(cfgValue(effects.vignette, "amount", 0.45));
    const radius = clamp01(cfgValue(effects.vignette, "radius", 0.62));
    const g = ctx.createRadialGradient(
      w / 2,
      h / 2,
      Math.max(10, Math.min(w, h) * radius * 0.5),
      w / 2,
      h / 2,
      Math.max(w, h) * 0.72
    );
    g.addColorStop(0, "rgba(0, 0, 0, 0)");
    g.addColorStop(1, `rgba(0, 0, 0, ${amount.toFixed(3)})`);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    drew = true;
  }

  if (isEnabled(effects.filmGrain)) {
    const amount = clamp01(cfgValue(effects.filmGrain, "amount", 0.08));
    // Sparse stippled grain: cheap and deterministic per frame.
    const count = Math.round(w * h * 0.0016);
    ctx.save();
    for (let i = 0; i < count; i++) {
      const n = hashNoise(i, frame, 7);
      const x = Math.floor(hashNoise(i, frame, 11) * w);
      const y = Math.floor(hashNoise(i, frame, 13) * h);
      const light = n > 0.5;
      ctx.fillStyle = light
        ? `rgba(255, 255, 255, ${(amount * 0.35).toFixed(3)})`
        : `rgba(0, 0, 0, ${(amount * 0.55).toFixed(3)})`;
      ctx.fillRect(x, y, 2, 2);
    }
    ctx.restore();
    drew = true;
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

  if (effects.particles && effects.particles !== "none") {
    const count = effects.particles === "starburst" ? 40 : 90;
    ctx.save();
    for (let i = 0; i < count; i++) {
      const speed = effects.particles === "rain" ? 620 : 90 + hashNoise(i, 0, 3) * 120;
      const x =
        effects.particles === "starburst"
          ? (w / 2 + (hashNoise(i, 0, 5) - 0.5) * w * clamp01(t / 2.5) * 2)
          : hashNoise(i, 0, 5) * w;
      const yBase = hashNoise(i, 0, 9) * h;
      const y =
        effects.particles === "starburst"
          ? (h / 2 + (hashNoise(i, 0, 7) - 0.5) * h * clamp01(t / 2.5) * 2)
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
