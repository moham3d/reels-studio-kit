import type { Canvas, CanvasRenderingContext2D } from "skia-canvas";
import type {
  BrollTransitionType,
  CameraImpact,
  CameraMotionType,
} from "../types.js";
import { clamp01, easeInOutCubic, easeOutCubic } from "./layout.js";

export interface CameraTransform {
  scale: number;
  dx: number;
  dy: number;
  rotRad: number;
  flashAlpha: number;
}

/**
 * Computes combined global/per-shot camera motion + timed cameraImpacts at time `t`.
 */
export function computeCameraTransform(
  t: number,
  localT: number,
  durationSec: number,
  w: number,
  h: number,
  cameraMotion: CameraMotionType = "none",
  impacts: CameraImpact[] = []
): CameraTransform {
  let scale = 1;
  let dx = 0;
  let dy = 0;
  let rotRad = 0;
  let flashAlpha = 0;

  const prog = clamp01(localT / Math.max(0.1, durationSec));
  switch (cameraMotion) {
    case "handheld": {
      // Smooth multi-octave organic breathing (no jarring jitter)
      scale *= 1.032;
      dx += (Math.sin(t * 1.15) * 0.6 + Math.sin(t * 2.45 + 1.3) * 0.4) * (w * 0.008);
      dy += (Math.cos(t * 0.92 + 0.7) * 0.65 + Math.sin(t * 2.05 + 2.1) * 0.35) * (h * 0.006);
      rotRad += Math.sin(t * 0.8 + 0.4) * 0.0055;
      break;
    }
    case "slow-zoom-in": {
      scale *= 1 + 0.07 * easeInOutCubic(prog);
      break;
    }
    case "slow-zoom-out": {
      scale *= 1.07 - 0.07 * easeInOutCubic(prog);
      break;
    }
    case "punch-in": {
      const p = easeOutCubic(clamp01(localT / 0.35));
      scale *= 1 + 0.09 * p;
      break;
    }
    case "impact-shake": {
      const decay = Math.exp(-localT * 6.5);
      if (decay > 0.01) {
        scale *= 1.04;
        dx += Math.sin(localT * 62) * w * 0.014 * decay;
        dy += Math.cos(localT * 54 + 0.9) * h * 0.01 * decay;
        rotRad += Math.sin(localT * 48) * 0.01 * decay;
      }
      break;
    }
    default:
      break;
  }

  for (const imp of impacts) {
    const dt = t - imp.atSec;
    const dur = Math.max(0.08, imp.durationSec ?? 0.35);
    if (dt < 0 || dt > dur) continue;
    const p = dt / dur;
    const env = Math.sin(p * Math.PI); // 0 -> 1 -> 0
    const decay = (1 - p) * (1 - p);
    const k = Math.max(0.05, Math.min(2.0, imp.intensity ?? 0.6));

    switch (imp.type) {
      case "punch": {
        scale *= 1 + 0.085 * k * env;
        break;
      }
      case "zoom-pulse": {
        scale *= 1 + 0.06 * k * Math.sin(p * Math.PI);
        dy -= h * 0.006 * k * env;
        break;
      }
      case "shake": {
        scale *= 1 + 0.03 * k * decay;
        dx += Math.sin(dt * 74) * w * 0.015 * k * decay;
        dy += Math.cos(dt * 63 + 1.1) * h * 0.011 * k * decay;
        rotRad += Math.sin(dt * 57) * 0.012 * k * decay;
        break;
      }
      case "flash": {
        flashAlpha = Math.max(flashAlpha, clamp01(0.55 * k * Math.pow(1 - p, 1.5)));
        scale *= 1 + 0.03 * k * env;
        break;
      }
    }
  }

  return { scale, dx, dy, rotRad, flashAlpha };
}

/**
 * Composites outgoing (`fromCanvas`) and incoming (`toCanvas`) scene frames onto `ctx`
 * at normalized progress `p` in `[0, 1]` using the requested `BrollTransitionType`.
 */
export function compositeBrollTransition(
  ctx: CanvasRenderingContext2D,
  fromCanvas: Canvas,
  toCanvas: Canvas,
  w: number,
  h: number,
  type: BrollTransitionType,
  rawProgress: number
): void {
  const p = clamp01(rawProgress);
  const ep = easeInOutCubic(p);

  ctx.save();
  ctx.clearRect(0, 0, w, h);

  switch (type) {
    case "fade":
    case "crossfade": {
      ctx.globalAlpha = 1;
      ctx.drawImage(fromCanvas, 0, 0, w, h);
      ctx.globalAlpha = ep;
      ctx.drawImage(toCanvas, 0, 0, w, h);
      break;
    }

    case "ink-wash": {
      // Organic radial/organic ink-bleed reveal from center + subtle watercolor edge glow
      ctx.drawImage(fromCanvas, 0, 0, w, h);
      const maxR = Math.hypot(w, h) * 0.62;
      const r = maxR * ep;
      ctx.save();
      ctx.beginPath();
      const lobes = 28;
      for (let i = 0; i <= lobes; i++) {
        const ang = (i / lobes) * Math.PI * 2;
        const wobble =
          1 +
          0.12 * Math.sin(ang * 5 + ep * 4.2) +
          0.07 * Math.cos(ang * 9 - ep * 3.1);
        const rr = r * wobble;
        const px = w * 0.5 + Math.cos(ang) * rr;
        const py = h * 0.48 + Math.sin(ang) * rr;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.clip();
      ctx.globalAlpha = clamp01(0.35 + 0.65 * ep);
      ctx.drawImage(toCanvas, 0, 0, w, h);
      ctx.restore();

      // Subtle warm burnt-ochre ink edge feather along transition front
      const ringAlpha = Math.sin(p * Math.PI) * 0.32;
      if (ringAlpha > 0.01) {
        const g = ctx.createRadialGradient(
          w * 0.5,
          h * 0.48,
          Math.max(2, r * 0.82),
          w * 0.5,
          h * 0.48,
          Math.max(8, r * 1.16)
        );
        g.addColorStop(0, "rgba(180, 83, 9, 0)");
        g.addColorStop(0.5, `rgba(120, 53, 15, ${ringAlpha.toFixed(3)})`);
        g.addColorStop(1, "rgba(180, 83, 9, 0)");
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      }
      break;
    }

    case "whip-pan-left":
    case "whip-pan-right":
    case "whip-pan-up":
    case "whip-pan-down": {
      const horiz = type === "whip-pan-left" || type === "whip-pan-right";
      const sign = type === "whip-pan-left" || type === "whip-pan-up" ? -1 : 1;
      const dist = horiz ? w : h;
      const offset = ep * dist * sign;
      // Subtle velocity stretch/ghosting at midpoint to emulate whip-blur without expensive blur filter
      const blurStrength = Math.sin(p * Math.PI);
      const streakPx = Math.round(blurStrength * 28) * sign;

      const drawShifted = (src: Canvas, baseOff: number) => {
        const x = horiz ? baseOff : 0;
        const y = horiz ? 0 : baseOff;
        ctx.drawImage(src, x, y, w, h);
        if (Math.abs(streakPx) > 3) {
          ctx.save();
          ctx.globalAlpha = 0.22 * blurStrength;
          ctx.drawImage(src, horiz ? x - streakPx : x, horiz ? y : y - streakPx, w, h);
          ctx.drawImage(src, horiz ? x + streakPx * 0.6 : x, horiz ? y : y + streakPx * 0.6, w, h);
          ctx.restore();
        }
      };

      drawShifted(fromCanvas, offset);
      drawShifted(toCanvas, offset - dist * sign);
      break;
    }

    case "zoom-through": {
      // Outgoing zooms aggressively forward while incoming eases from slightly zoomed-out
      const fromScale = 1 + 0.34 * ep;
      const toScale = 1.24 - 0.24 * ep;
      ctx.save();
      ctx.translate(w / 2, h / 2);
      ctx.scale(fromScale, fromScale);
      ctx.globalAlpha = 1 - ep;
      ctx.drawImage(fromCanvas, -w / 2, -h / 2, w, h);
      ctx.restore();

      ctx.save();
      ctx.translate(w / 2, h / 2);
      ctx.scale(toScale, toScale);
      ctx.globalAlpha = ep;
      ctx.drawImage(toCanvas, -w / 2, -h / 2, w, h);
      ctx.restore();
      break;
    }

    case "light-leak-flash": {
      ctx.drawImage(fromCanvas, 0, 0, w, h);
      ctx.globalAlpha = ep;
      ctx.drawImage(toCanvas, 0, 0, w, h);
      const peak = Math.pow(Math.sin(p * Math.PI), 1.35);
      if (peak > 0.01) {
        const g = ctx.createRadialGradient(
          w * (0.25 + 0.5 * ep),
          h * 0.35,
          10,
          w * 0.5,
          h * 0.5,
          Math.max(w, h) * 0.85
        );
        g.addColorStop(0, `rgba(255, 250, 235, ${(0.82 * peak).toFixed(3)})`);
        g.addColorStop(0.45, `rgba(251, 191, 36, ${(0.55 * peak).toFixed(3)})`);
        g.addColorStop(1, `rgba(234, 88, 12, ${(0.18 * peak).toFixed(3)})`);
        ctx.save();
        ctx.globalCompositeOperation = "screen";
        ctx.globalAlpha = 1;
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
        ctx.restore();
      }
      break;
    }

    case "paper-tear": {
      // RTL jagged parchment edge sweep revealing incoming scene
      ctx.drawImage(fromCanvas, 0, 0, w, h);
      const edgeX = w * (1 - ep);
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(w, 0);
      ctx.lineTo(w, h);
      const steps = 42;
      for (let i = steps; i >= 0; i--) {
        const y = (i / steps) * h;
        const jag =
          Math.sin(i * 2.7 + 1.1) * 18 +
          Math.cos(i * 6.1) * 9 +
          Math.sin(i * 11.3) * 5;
        ctx.lineTo(edgeX + jag, y);
      }
      ctx.closePath();
      ctx.clip();
      ctx.drawImage(toCanvas, 0, 0, w, h);
      ctx.restore();

      // Parchment deckled fiber highlight + shadow along tear line
      const edgeAlpha = Math.sin(p * Math.PI);
      if (edgeAlpha > 0.02) {
        ctx.save();
        ctx.beginPath();
        for (let i = 0; i <= steps; i++) {
          const y = (i / steps) * h;
          const jag =
            Math.sin(i * 2.7 + 1.1) * 18 +
            Math.cos(i * 6.1) * 9 +
            Math.sin(i * 11.3) * 5;
          if (i === 0) ctx.moveTo(edgeX + jag, y);
          else ctx.lineTo(edgeX + jag, y);
        }
        ctx.strokeStyle = `rgba(246, 236, 214, ${(0.88 * edgeAlpha).toFixed(3)})`;
        ctx.lineWidth = 10;
        ctx.shadowColor = "rgba(30, 20, 10, 0.55)";
        ctx.shadowBlur = 14;
        ctx.stroke();
        ctx.restore();
      }
      break;
    }

    case "iris-focus": {
      ctx.drawImage(fromCanvas, 0, 0, w, h);
      const maxR = Math.hypot(w, h) * 0.62;
      const r = Math.max(1, maxR * ep);
      ctx.save();
      ctx.beginPath();
      ctx.arc(w * 0.5, h * 0.48, r, 0, Math.PI * 2);
      ctx.clip();
      ctx.drawImage(toCanvas, 0, 0, w, h);
      ctx.restore();

      // Subtle brass lens rim during reveal
      const rimAlpha = Math.sin(p * Math.PI) * 0.45;
      if (rimAlpha > 0.01) {
        ctx.save();
        ctx.strokeStyle = `rgba(217, 119, 6, ${rimAlpha.toFixed(3)})`;
        ctx.lineWidth = 6;
        ctx.beginPath();
        ctx.arc(w * 0.5, h * 0.48, r, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }
      break;
    }

    default: {
      ctx.drawImage(p < 0.5 ? fromCanvas : toCanvas, 0, 0, w, h);
      break;
    }
  }

  ctx.restore();
}
