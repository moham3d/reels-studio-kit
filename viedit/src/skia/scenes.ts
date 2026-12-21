import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { CanvasRenderingContext2D, Image } from "skia-canvas";
import type { BlendMode, LayerAnimType, MotionOverlay, SnippetScene } from "../types.js";
import type { BrandKit } from "./brandKit.js";
import {
  clamp01,
  clearActiveSnippetFontOverride,
  drawGlassCard,
  drawKicker,
  drawRoundedRect,
  drawWrappedBlock,
  easeOutBack,
  easeOutCubic,
  easeOutExpo,
  isRtlText,
  resolveSkiaFontFamily,
  setActiveSnippetFontOverride,
} from "./layout.js";
import {
  isSnippetSupported,
  resolveSnippetPalette,
  resolveSnippetRenderer,
  type SnippetDrawContext,
} from "./snippets.js";
import {
  clearActiveSnippetBoxOverride,
  setActiveSnippetBoxOverride,
  type SkiaPlacement,
} from "./drawEngine.js";

interface CustomSnippetEntry {
  id: string;
  palette?: string;
  defaultProps?: Record<string, unknown>;
  defaultOpacity?: number;
  default_opacity?: number;
  dark_only?: boolean;
}

function loadCustomSnippetsMap(): Map<string, CustomSnippetEntry> {
  const map = new Map<string, CustomSnippetEntry>();
  const moduleDir = path.dirname(fileURLToPath(import.meta.url));
  const candidates = [
    process.env.REELS_CUSTOM_SNIPPETS_PATH?.trim(),
    path.resolve(process.cwd(), "data", "custom_snippets.json"),
    path.resolve(process.cwd(), "..", "data", "custom_snippets.json"),
    path.resolve(process.cwd(), "..", "..", "custom_snippets.json"),
    path.resolve(moduleDir, "..", "..", "..", "data", "custom_snippets.json"),
  ].filter((p): p is string => Boolean(p));

  for (const file of candidates) {
    if (!fs.existsSync(file)) continue;
    try {
      const raw = JSON.parse(fs.readFileSync(file, "utf8"));
      const list = Array.isArray(raw) ? raw : raw && typeof raw === "object" ? Object.values(raw) : [];
      for (const item of list) {
        if (item && typeof item === "object" && typeof (item as CustomSnippetEntry).id === "string") {
          const entry = item as CustomSnippetEntry;
          map.set(entry.id, entry);
        }
      }
      break;
    } catch {
      // Ignore malformed custom_snippets.json
    }
  }
  return map;
}

/** A visual layer derived from the plan, drawn by a registry renderer. */
export interface SkiaLayerSpec {
  id: string;
  source: "snippet" | "motion" | "cta";
  kind: string;
  startSec: number;
  endSec: number;
  layer: "background" | "between-bg-and-fg" | "below-captions" | "above-captions";
  props: Record<string, unknown>;
  fontFamily: string;
  paletteName?: string;
  placement?: SkiaPlacement;
  transparent?: boolean;
  anchor?: { x: number; y: number };
  opacity?: number;
  blendMode?: BlendMode;
  enterAnim?: LayerAnimType;
  exitAnim?: LayerAnimType;
  enterSec?: number;
  exitSec?: number;
}

function motionKind(template: string): string {
  switch (template) {
    case "stat-counter":
      return "core-stat-counter";
    case "bar-chart":
      return "core-bar-chart";
    case "bullet-chart":
      return "rve-bullet-chart";
    case "donut-chart":
      return "core-donut-chart";
    case "comparison-chart":
      return "rve-comparison-chart";
    case "quote-highlight":
      return "rve-quote-card";
    case "progress-steps":
      return "core-progress-steps";
    case "explainer-flow":
      return "core-explainer-flow";
    case "funnel-chart":
      return "core-funnel-chart";
    case "timeline-era":
      return "core-timeline-era";
    case "subscribe-cta":
      return "rve-end-card";
    case "chapter-title":
      return "rve-chapter-title";
    case "editorial-cover":
      return "rve-editorial-cover";
    case "lower-third":
      return "rve-lower-third";
    case "grid-bg":
      return "rve-grid-pulse";
    case "bokeh-bg":
      return "rve-bokeh-circles";
    default:
      return "rve-animated-text";
  }
}

function motionProps(m: MotionOverlay, kind: string): Record<string, unknown> {
  const raw = m as unknown as Record<string, unknown>;
  const p: Record<string, unknown> =
    raw.props && typeof raw.props === "object" && !Array.isArray(raw.props)
      ? { ...(raw.props as Record<string, unknown>) }
      : {};
  const title = m.title ?? m.metric;
  if (title && p.title === undefined) p.title = title;
  if (m.metric !== undefined && p.metric === undefined) p.metric = m.metric;
  if (m.subtitle && p.subtitle === undefined) p.subtitle = m.subtitle;
  if (m.kicker && p.kicker === undefined) p.kicker = m.kicker;
  if (m.items && p.items === undefined) p.items = m.items;
  if (m.values && p.values === undefined) p.values = m.values;
  if (m.highlightText && p.quote === undefined) p.quote = m.highlightText;
  if (m.theme !== undefined && p.theme === undefined) p.theme = m.theme;
  if (kind === "rve-end-card" && p.handle === undefined) {
    p.handle = typeof raw.handle === "string" ? raw.handle : "";
  }
  if (kind === "rve-comparison-chart") {
    p.beforeLabel = m.items?.[0] ?? p.beforeLabel ?? "before";
    p.afterLabel = m.items?.[1] ?? p.afterLabel ?? "after";
    p.beforeValue = m.values?.[0] ?? p.beforeValue ?? 100;
    p.afterValue = m.values?.[1] ?? p.afterValue ?? 70;
  }
  const parseMetricNum = (val: unknown): number | undefined => {
    if (typeof val === "number" && Number.isFinite(val)) return val;
    if (typeof val === "string") {
      const cleaned = val.replace(/[^\d.-]/g, "");
      if (cleaned !== "") {
        const n = Number(cleaned);
        if (Number.isFinite(n)) return n;
      }
    }
    return undefined;
  };
  if (kind === "core-stat-counter") {
    const rawNum = m.metric !== undefined ? parseMetricNum(m.metric) : parseMetricNum(m.values?.[0]);
    if (rawNum !== undefined) p.value = rawNum;
    if (typeof m.metric === "string") {
      const suffix = m.metric.replace(/[\d.,\s-]/g, "");
      if (suffix) p.suffix = suffix;
    }
  }
  if (kind === "core-donut-chart") {
    const rawNum =
      parseMetricNum(raw.value) ??
      (Array.isArray(m.values) && m.values.length > 0 ? parseMetricNum(m.values[0]) : undefined) ??
      (m.metric !== undefined ? parseMetricNum(m.metric) : undefined);
    if (rawNum !== undefined) p.value = rawNum;
    if (typeof m.metric === "string") {
      const suffix = m.metric.replace(/[\d.,\s-]/g, "");
      if (suffix) p.suffix = suffix;
    }
  }
  return p;
}

/**
 * Builds every visual layer the plan asks for. Layers are ordered by the plan's
 * own layer field at draw time, so a background overlay, a fullscreen snippet
 * and a top overlay in the same window all draw.
 */
export function inferSkiaLayersFromPlan(
  plan: {
    snippets?: SnippetScene[];
    motionOverlays?: MotionOverlay[];
    ctaEndCard?: { title: string; subtitle?: string; handle?: string; durationSec: number };
  }
): SkiaLayerSpec[] {
  const layers: SkiaLayerSpec[] = [];

  (plan.motionOverlays ?? []).forEach((m, i) => {
    const kind = motionKind(m.template);
    const mProps = motionProps(m, kind);
    for (const k of ["fontScale", "fontSize", "titleFontSize", "bodyFontSize", "boxScale", "boxWidth", "boxHeight", "boxPadding"] as const) {
      if (m[k] !== undefined && mProps[k] === undefined) mProps[k] = m[k];
    }
    layers.push({
      id: `motion_${i}_${m.template}`,
      source: "motion",
      kind,
      startSec: m.startSec,
      endSec: m.endSec,
      layer: m.layer,
      props: mProps,
      fontFamily: resolveSkiaFontFamily(m.font ?? undefined),
      paletteName: m.theme === "dark" ? "dark" : "editorial",
      placement: m.placement,
      transparent: m.transparent,
      blendMode: m.blendMode,
      enterAnim: m.enterAnim,
      exitAnim: m.exitAnim,
      enterSec: m.enterSec,
      exitSec: m.exitSec,
    });
  });

  const customMap = (plan.snippets ?? []).some((s) => !isSnippetSupported(s.snippetId))
    ? loadCustomSnippetsMap()
    : new Map<string, CustomSnippetEntry>();

  (plan.snippets ?? []).forEach((s, i) => {
    const custom = !isSnippetSupported(s.snippetId) ? customMap.get(s.snippetId) : undefined;
    const resolvedKind = custom ? "skia-canvas-draw" : s.snippetId;
    const mergedProps: Record<string, unknown> = {
      ...(custom?.defaultProps ?? {}),
      ...(s.props ?? {}),
    };
    if (s.stageTitle) mergedProps.title = mergedProps.title ?? s.stageTitle;
    if (s.stageSubtitle) mergedProps.subtitle = mergedProps.subtitle ?? s.stageSubtitle;
    if (s.stageKicker) mergedProps.kicker = mergedProps.kicker ?? s.stageKicker;
    if (s.backdrop !== undefined && mergedProps.backdrop === undefined) {
      mergedProps.backdrop = s.backdrop;
    }
    for (const k of ["fontScale", "fontSize", "titleFontSize", "bodyFontSize", "boxScale", "boxWidth", "boxHeight", "boxPadding"] as const) {
      if (s[k] !== undefined && mergedProps[k] === undefined) mergedProps[k] = s[k];
    }

    const isTransparent = Boolean(
      s.transparent ||
      s.stageMode === "cutout-floating" ||
      mergedProps.transparent === true ||
      mergedProps.bgColor === "transparent"
    );
    const placement: SkiaPlacement =
      s.placement ?? (s.stageMode === "fullscreen" ? "fullscreen" : "center");
    const ax = s.anchorX ?? (typeof mergedProps.anchorX === "number" ? mergedProps.anchorX : undefined);
    const ay = s.anchorY ?? (typeof mergedProps.anchorY === "number" ? mergedProps.anchorY : undefined);
    const anchor =
      ax !== undefined || ay !== undefined
        ? { x: ax ?? 0.5, y: ay ?? 0.48 }
        : undefined;

    const defaultOpacity =
      typeof custom?.defaultOpacity === "number"
        ? custom.defaultOpacity
        : typeof custom?.default_opacity === "number"
          ? custom.default_opacity
          : 1;
    const resolvedOpacity =
      s.opacity !== undefined
        ? s.opacity
        : typeof mergedProps.opacity === "number"
          ? mergedProps.opacity
          : defaultOpacity;

    layers.push({
      id: `snippet_${i}_${s.snippetId}`,
      source: "snippet",
      kind: resolvedKind,
      startSec: s.startSec,
      endSec: s.endSec,
      layer: s.layer,
      props: mergedProps,
      fontFamily: resolveSkiaFontFamily(s.font ?? undefined),
      paletteName: s.palette ?? custom?.palette,
      placement,
      transparent: isTransparent,
      anchor,
      opacity: resolvedOpacity,
      blendMode: s.blendMode,
      enterAnim: s.enterAnim,
      exitAnim: s.exitAnim,
      enterSec: s.enterSec,
      exitSec: s.exitSec,
    });
  });

  if (plan.ctaEndCard) {
    const cta = plan.ctaEndCard;
    const maxEnd = Math.max(
      0,
      ...layers.map((l) => l.endSec)
    );
    const start = Math.max(0, maxEnd - cta.durationSec);
    const ctaProps: Record<string, unknown> = { title: cta.title, subtitle: cta.subtitle };
    if (cta.handle !== undefined) ctaProps.handle = cta.handle;
    layers.push({
      id: "cta_end_card",
      source: "cta",
      kind: "rve-end-card",
      startSec: start,
      endSec: Math.max(start + 0.1, maxEnd),
      layer: "above-captions",
      props: ctaProps,
      fontFamily: resolveSkiaFontFamily(undefined),
    });
  }

  return layers;
}

const LAYER_ORDER: Record<SkiaLayerSpec["layer"], number> = {
  background: 0,
  "between-bg-and-fg": 1,
  "below-captions": 2,
  "above-captions": 3,
};

function paletteFor(layer: SkiaLayerSpec, brand: BrandKit): SnippetDrawContext["palette"] {
  const pal =
    layer.source === "motion" || layer.source === "snippet"
      ? resolveSnippetPalette(layer.paletteName, brand, layer.props)
      : {
          ink: brand.colors.textPrimary,
          paper: "#0B1220",
          accent: brand.colors.accent,
          accent2: brand.colors.accentWarm,
          muted: brand.colors.textMuted,
        };
  if (layer.transparent) {
    return { ...pal, paper: "transparent" };
  }
  return pal;
}

export interface DrawSkiaLayersOptions {
  /** Optional filter to draw only layers matching a subset of layer buckets. */
  onlyLayers?: Array<SkiaLayerSpec["layer"]>;
  /** Currently active background image (for live-magnifier). */
  activeBgImage?: Image;
}

/**
 * Draws every layer active at time t, ordered background → between-bg-and-fg →
 * below-captions → above-captions. Returns the ids of the layers that drew.
 */
export function drawSkiaLayers(
  ctx: CanvasRenderingContext2D,
  layers: SkiaLayerSpec[],
  t: number,
  brand: BrandKit,
  mediaImages?: Map<string, Image>,
  options?: DrawSkiaLayersOptions
): string[] {
  const allowed = options?.onlyLayers ? new Set(options.onlyLayers) : null;
  const active = layers
    .filter((l) => t >= l.startSec && t < l.endSec && (!allowed || allowed.has(l.layer)))
    .sort((a, b) => LAYER_ORDER[a.layer] - LAYER_ORDER[b.layer]);

  const drawn: string[] = [];
  for (const layer of active) {
    const localT = t - layer.startSec;
    const durationSec = layer.endSec - layer.startSec;
    const enterSec = Math.max(0.05, layer.enterSec ?? brand.motion.enterSec);
    const exitSec = Math.max(0.05, layer.exitSec ?? brand.motion.exitSec);
    const enterAnim: LayerAnimType = layer.enterAnim ?? "fade";
    const exitAnim: LayerAnimType = layer.exitAnim ?? "fade";

    const rawEnter = enterAnim === "none" ? 1 : clamp01(localT / enterSec);
    const rawExit = exitAnim === "none" ? 1 : clamp01((durationSec - localT) / exitSec);
    const enterP = easeOutCubic(rawEnter);
    const exitP = easeOutCubic(rawExit);
    const env = Math.min(enterP, exitP);
    if (env <= 0) continue;

    const renderer = resolveSnippetRenderer(layer.kind);
    const p = layer.props || {};
    const numProp = (k: string): number | undefined => {
      const v = p[k];
      return typeof v === "number" && Number.isFinite(v) ? v : undefined;
    };
    setActiveSnippetFontOverride({
      fontScale: numProp("fontScale"),
      fontSize: numProp("fontSize"),
      titleFontSize: numProp("titleFontSize"),
      bodyFontSize: numProp("bodyFontSize"),
    });
    setActiveSnippetBoxOverride({
      boxScale: numProp("boxScale"),
      boxWidth: numProp("boxWidth"),
      boxHeight: numProp("boxHeight"),
      boxPadding: numProp("boxPadding") ?? numProp("padding"),
    });
    ctx.save();
    const baseOpacity = typeof layer.opacity === "number" ? clamp01(layer.opacity) : 1;
    ctx.globalAlpha = clamp01(env * baseOpacity);
    if (layer.blendMode && layer.blendMode !== "source-over") {
      ctx.globalCompositeOperation = layer.blendMode;
    }

    // Apply entrance / exit transform choreography
    const w = brand.width;
    const h = brand.height;
    let tx = 0;
    let ty = 0;
    let sc = 1;
    if (rawEnter < 1) {
      switch (enterAnim) {
        case "pop-spring":
          sc = Math.max(0.1, easeOutBack(rawEnter, 1.8));
          break;
        case "stamp-slam":
          sc = 1.45 - 0.45 * easeOutExpo(rawEnter);
          break;
        case "slide-up":
          ty = (1 - enterP) * 90;
          break;
        case "slide-down":
          ty = -(1 - enterP) * 90;
          break;
        case "slide-rtl":
          tx = (1 - enterP) * 140;
          break;
        case "slide-ltr":
          tx = -(1 - enterP) * 140;
          break;
        case "wipe-rtl": {
          const revealW = w * enterP;
          ctx.beginPath();
          ctx.rect(w - revealW, 0, revealW, h);
          ctx.clip();
          break;
        }
        case "blur-in": {
          const blurPx = Math.round((1 - enterP) * 12);
          if (blurPx > 0) (ctx as any).filter = `blur(${blurPx}px)`;
          break;
        }
        default:
          break;
      }
    }
    if (rawExit < 1) {
      switch (exitAnim) {
        case "slide-up":
          ty -= (1 - exitP) * 70;
          break;
        case "slide-down":
          ty += (1 - exitP) * 70;
          break;
        case "slide-rtl":
          tx -= (1 - exitP) * 120;
          break;
        case "slide-ltr":
          tx += (1 - exitP) * 120;
          break;
        case "pop-spring":
        case "stamp-slam":
          sc *= 0.85 + 0.15 * exitP;
          break;
        case "wipe-rtl": {
          const keepW = w * exitP;
          ctx.beginPath();
          ctx.rect(0, 0, keepW, h);
          ctx.clip();
          break;
        }
        case "blur-in": {
          const blurPx = Math.round((1 - exitP) * 10);
          if (blurPx > 0) (ctx as any).filter = `blur(${blurPx}px)`;
          break;
        }
        default:
          break;
      }
    }
    if (tx !== 0 || ty !== 0 || sc !== 1) {
      ctx.translate(w / 2 + tx, h / 2 + ty);
      ctx.scale(sc, sc);
      ctx.translate(-w / 2, -h / 2);
    }

    if (layer.transparent) {
      ctx.shadowColor = "rgba(0, 0, 0, 0.48)";
      ctx.shadowBlur = 10;
      ctx.shadowOffsetX = 0;
      ctx.shadowOffsetY = 2;
    }
    try {
      renderer({
        ctx,
        props: layer.props,
        localT,
        durationSec,
        brand,
        fontFamily: layer.fontFamily,
        palette: paletteFor(layer, brand),
        placement: layer.placement,
        transparent: layer.transparent,
        anchor: layer.anchor,
        mediaImages,
        activeBgImage: options?.activeBgImage,
      });
    } finally {
      clearActiveSnippetFontOverride();
      clearActiveSnippetBoxOverride();
      ctx.restore();
    }
    drawn.push(layer.id);
  }
  return drawn;
}

// Kept for backwards compatibility with existing imports/tests.
export const drawSkiaScene = drawSkiaLayers;
export type SkiaSceneSpec = SkiaLayerSpec;

// Re-exported so scenes consumers keep working.
export { drawGlassCard, drawKicker, drawRoundedRect, drawWrappedBlock, easeOutExpo, isRtlText };
