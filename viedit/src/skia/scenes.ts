import fs from "node:fs";
import path from "node:path";
import type { CanvasRenderingContext2D, Image } from "skia-canvas";
import type { MotionOverlay, SnippetScene } from "../types.js";
import type { BrandKit } from "./brandKit.js";
import {
  clamp01,
  clearActiveSnippetFontOverride,
  drawGlassCard,
  drawKicker,
  drawRoundedRect,
  drawWrappedBlock,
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
}

function loadCustomSnippetsMap(): Map<string, CustomSnippetEntry> {
  const map = new Map<string, CustomSnippetEntry>();
  const candidates = [
    process.env.REELS_CUSTOM_SNIPPETS_PATH?.trim(),
    path.resolve(process.cwd(), "data", "custom_snippets.json"),
    path.resolve(process.cwd(), "..", "data", "custom_snippets.json"),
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
  layer: "background" | "below-captions" | "above-captions";
  props: Record<string, unknown>;
  fontFamily: string;
  paletteName?: string;
  placement?: SkiaPlacement;
  transparent?: boolean;
  anchor?: { x: number; y: number };
}

function motionKind(template: string): string {
  switch (template) {
    case "stat-counter":
    case "bar-chart":
    case "bullet-chart":
      return "core-stat-counter";
    case "donut-chart":
      return "core-donut-chart";
    case "comparison-chart":
      return "rve-comparison-chart";
    case "quote-highlight":
      return "rve-quote-card";
    case "progress-steps":
    case "explainer-flow":
    case "funnel-chart":
      return "core-progress-steps";
    case "timeline-era":
      return "core-timeline-era";
    case "subscribe-cta":
      return "rve-end-card";
    case "chapter-title":
    case "editorial-cover":
    case "lower-third":
      return "rve-chapter-title";
    case "grid-bg":
      return "rve-grid-pulse";
    case "bokeh-bg":
      return "rve-bokeh-circles";
    default:
      return "rve-animated-text";
  }
}

function motionProps(m: MotionOverlay, kind: string): Record<string, unknown> {
  const p: Record<string, unknown> = {};
  const title = m.title ?? m.metric;
  if (title) p.title = title;
  if (m.subtitle) p.subtitle = m.subtitle;
  if (m.kicker) p.kicker = m.kicker;
  if (m.items) p.items = m.items;
  if (m.values) p.values = m.values;
  if (m.highlightText) p.quote = m.highlightText;
  if (kind === "rve-comparison-chart") {
    p.beforeLabel = m.items?.[0] ?? "before";
    p.afterLabel = m.items?.[1] ?? "after";
    p.beforeValue = m.values?.[0] ?? 100;
    p.afterValue = m.values?.[1] ?? 70;
  }
  if (kind === "core-stat-counter" && m.metric) {
    const num = Number(String(m.metric).replace(/[^\d.-]/g, ""));
    if (Number.isFinite(num)) p.value = num;
    const suffix = String(m.metric).replace(/[\d.,\s-]/g, "");
    if (suffix) p.suffix = suffix;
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
    });
  });

  if (plan.ctaEndCard) {
    const cta = plan.ctaEndCard;
    const maxEnd = Math.max(
      0,
      ...layers.map((l) => l.endSec)
    );
    const start = Math.max(0, maxEnd - cta.durationSec);
    layers.push({
      id: "cta_end_card",
      source: "cta",
      kind: "rve-end-card",
      startSec: start,
      endSec: Math.max(start + 0.1, maxEnd),
      layer: "above-captions",
      props: { title: cta.title, subtitle: cta.subtitle },
      fontFamily: resolveSkiaFontFamily(undefined),
    });
  }

  return layers;
}

const LAYER_ORDER: Record<SkiaLayerSpec["layer"], number> = {
  background: 0,
  "below-captions": 1,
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

/**
 * Draws every layer active at time t, ordered background → below captions →
 * above captions. Returns the ids of the layers that drew.
 */
export function drawSkiaLayers(
  ctx: CanvasRenderingContext2D,
  layers: SkiaLayerSpec[],
  t: number,
  brand: BrandKit,
  mediaImages?: Map<string, Image>
): string[] {
  const active = layers
    .filter((l) => t >= l.startSec && t < l.endSec)
    .sort((a, b) => LAYER_ORDER[a.layer] - LAYER_ORDER[b.layer]);

  const drawn: string[] = [];
  for (const layer of active) {
    const localT = t - layer.startSec;
    const durationSec = layer.endSec - layer.startSec;
    const env = Math.min(
      easeOutCubic(localT / Math.max(0.05, brand.motion.enterSec)),
      easeOutCubic((durationSec - localT) / Math.max(0.05, brand.motion.exitSec))
    );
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
    ctx.globalAlpha = clamp01(env);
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
