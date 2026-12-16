import { getIconData, iconToSVG } from "@iconify/utils";
import { icons as phIcons } from "@iconify-json/ph";
import { icons as tablerIcons } from "@iconify-json/tabler";
import { curveCatmullRom, line as d3Line } from "d3-shape";
import * as lucideIcons from "lucide-static";
import rough from "roughjs";
import { Path2D, type CanvasRenderingContext2D, type Image } from "skia-canvas";
import type { BrandKit } from "./brandKit.js";
import {
  applyEasing,
  clamp01,
  drawKicker,
  drawRoundedRect,
  drawWrappedBlock,
  easeOutBack,
  easeOutCubic,
  getScaledBands,
  PLATE_BANDS,
  type SkiaEasing,
} from "./layout.js";
import { PARCHMENT_PALETTES } from "./paletteUtils.js";
import { drawPartialSvgPath, morphSvgPath } from "./pathEffects.js";

export type MotionTone = "joy-delight" | "elegance-editorial" | "urgency-action" | "trust-clarity";

export interface MotionToneProfile {
  easing: SkiaEasing;
  enterSec: number;
  staggerSec: number;
  defaultAnimate: DrawAnimation;
}

export const MOTION_TONES: Record<MotionTone, MotionToneProfile> = {
  "joy-delight": { easing: "back", enterSec: 0.42, staggerSec: 0.08, defaultAnimate: "squash-pop" },
  "elegance-editorial": { easing: "in-out", enterSec: 0.55, staggerSec: 0.12, defaultAnimate: "arc-in" },
  "urgency-action": { easing: "anticipate", enterSec: 0.28, staggerSec: 0.05, defaultAnimate: "anticipation" },
  "trust-clarity": { easing: "cubic", enterSec: 0.4, staggerSec: 0.09, defaultAnimate: "slide-up" },
};

export function resolveMotionTone(props?: Record<string, unknown>): MotionToneProfile {
  const key = typeof props?.motionTone === "string" ? props.motionTone.toLowerCase().trim() : "";
  if (key in MOTION_TONES) {
    return MOTION_TONES[key as MotionTone];
  }
  return MOTION_TONES["trust-clarity"];
}

export interface SnippetPalette {
  ink: string;
  paper: string;
  accent: string;
  accent2: string;
  muted: string;
}

export type SkiaPlacement = "top" | "center" | "bottom" | "fullscreen";

export interface SnippetDrawContext {
  ctx: CanvasRenderingContext2D;
  props: Record<string, unknown>;
  localT: number;
  durationSec: number;
  brand: BrandKit;
  fontFamily: string;
  palette: SnippetPalette;
  placement?: SkiaPlacement;
  transparent?: boolean;
  anchor?: { x: number; y: number };
  mediaImages?: Map<string, Image>;
  /** Currently active background b-roll image (if still), used by live-magnifier etc. */
  activeBgImage?: Image;
}

/**
 * Converts a normalized (0..1) subject anchor into canvas pixel coordinates,
 * clamping Y above the caption lift zone (0.78 * h) so callouts/pins/spotlights
 * never collide with captions.
 */
export function resolveAnchorPoint(
  brand: BrandKit,
  anchor: { x: number; y: number } | undefined,
  defaultX = 0.5,
  defaultY = 0.48
): { x: number; y: number } {
  const nx = Math.min(0.92, Math.max(0.08, Number.isFinite(anchor?.x) ? Number(anchor!.x) : defaultX));
  const ny = Math.min(0.76, Math.max(0.14, Number.isFinite(anchor?.y) ? Number(anchor!.y) : defaultY));
  return {
    x: Math.round(brand.width * nx),
    y: Math.round(brand.height * ny),
  };
}

export interface SnippetBoxOverride {
  boxScale?: number;
  boxWidth?: number;
  boxHeight?: number;
  boxPadding?: number;
}

let activeSnippetBoxOverride: SnippetBoxOverride | null = null;

export function setActiveSnippetBoxOverride(ov: SnippetBoxOverride | null): void {
  activeSnippetBoxOverride = ov;
}

export function clearActiveSnippetBoxOverride(): void {
  activeSnippetBoxOverride = null;
}

export function resolvePlacementBox(
  brand: BrandKit,
  height: number,
  placement: SkiaPlacement = "center"
): { x: number; y: number; w: number; h: number } {
  if (placement === "fullscreen") {
    return { x: 0, y: 0, w: brand.width, h: brand.height };
  }
  const bands = getScaledBands(brand.width, brand.height);
  let w = Math.min(bands.maxLineWidth, brand.width - brand.safeZone.side * 2);
  const artHeight = Math.max(220, bands.art.yMax - bands.art.yMin);
  let h = Math.max(220, Math.min(artHeight, height));

  const ov = activeSnippetBoxOverride;
  if (ov) {
    if (ov.boxWidth && Number.isFinite(ov.boxWidth) && ov.boxWidth > 0) {
      w = ov.boxWidth <= 1 ? Math.round(brand.width * ov.boxWidth) : Math.round(ov.boxWidth);
    }
    if (ov.boxHeight && Number.isFinite(ov.boxHeight) && ov.boxHeight > 0) {
      h = ov.boxHeight <= 1 ? Math.round(brand.height * ov.boxHeight) : Math.round(ov.boxHeight);
    }
    if (ov.boxScale && Number.isFinite(ov.boxScale) && ov.boxScale > 0) {
      w = Math.round(w * ov.boxScale);
      h = Math.round(h * ov.boxScale);
    }
    if (ov.boxPadding && Number.isFinite(ov.boxPadding) && ov.boxPadding > 0) {
      w = Math.max(160, w - Math.round(ov.boxPadding * 2));
      h = Math.max(120, h - Math.round(ov.boxPadding * 2));
    }
    w = Math.max(160, Math.min(brand.width, w));
    h = Math.max(120, Math.min(brand.height, h));
  }

  const x = Math.round((brand.width - w) / 2);
  let y: number;
  if (placement === "top") {
    y = bands.art.yMin;
  } else if (placement === "bottom") {
    y = Math.max(bands.art.yMin, bands.art.yMax - h);
  } else {
    y = Math.max(0, Math.round(bands.art.yMin + (artHeight - h) / 2));
  }
  return { x, y, w, h };
}

export const PALETTES: Record<string, SnippetPalette> = {
  parchment: { ink: "#1F1812", paper: "#EADBC0", accent: "#B45309", accent2: "#DC2626", muted: "#6B5B45" },
  ...PARCHMENT_PALETTES,
  dark: { ink: "#F8FAFC", paper: "#0B1220", accent: "#38BDF8", accent2: "#F472B6", muted: "#94A3B8" },
  editorial: { ink: "#111827", paper: "#F9FAFB", accent: "#DC2626", accent2: "#1D4ED8", muted: "#6B7280" },
  cyber: { ink: "#E0F2FE", paper: "#090D16", accent: "#22D3EE", accent2: "#A855F7", muted: "#7DD3FC" },
  emerald: { ink: "#ECFDF5", paper: "#052E16", accent: "#10B981", accent2: "#FBBF24", muted: "#6EE7B7" },
  sunset: { ink: "#FFF7ED", paper: "#1C1018", accent: "#FB923C", accent2: "#F43F5E", muted: "#FDBA74" },
  minimal: { ink: "#18181B", paper: "#FFFFFF", accent: "#2563EB", accent2: "#059669", muted: "#71717A" },
};

function _parseHexRgb(hex: string): [number, number, number] | null {
  const m = String(hex || "").trim().match(/^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/);
  if (!m) return null;
  let h = m[1];
  if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}

export function getLuminance(hex: string): number | null {
  const rgb = _parseHexRgb(hex);
  if (!rgb) return null;
  const [r, g, b] = rgb.map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(hex1: string, hex2: string): number | null {
  const l1 = getLuminance(hex1);
  const l2 = getLuminance(hex2);
  if (l1 === null || l2 === null) return null;
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

export function getContrastTextColor(hexBg: string): string {
  const lum = getLuminance(hexBg);
  if (lum === null) return "#FFFFFF";
  return lum > 0.35 ? "#111827" : "#F8FAFC";
}

export function ensureContrast(fgHex: string, bgHex: string, minRatio: number = 4.5): string {
  const ratio = contrastRatio(fgHex, bgHex);
  if (ratio !== null && ratio < minRatio) {
    return getContrastTextColor(bgHex);
  }
  return fgHex;
}

export function resolveSnippetPalette(
  name: string | undefined,
  brand: BrandKit,
  props?: Record<string, unknown>
): SnippetPalette {
  const propPalette = typeof props?.palette === "string" ? props.palette : undefined;
  const key = (name ?? propPalette ?? "").toLowerCase().trim();
  const base: SnippetPalette = PALETTES[key]
    ? { ...PALETTES[key] }
    : {
        ink: brand.colors.textPrimary,
        paper: "#0B1220",
        accent: brand.colors.accent,
        accent2: brand.colors.accentWarm,
        muted: brand.colors.textMuted,
      };

  if (props?.palette && typeof props.palette === "object" && !Array.isArray(props.palette)) {
    const po = props.palette as Record<string, unknown>;
    if (typeof po.ink === "string" && po.ink.trim()) base.ink = po.ink.trim();
    if (typeof po.text === "string" && po.text.trim()) base.ink = po.text.trim();
    if (typeof po.paper === "string" && po.paper.trim()) base.paper = po.paper.trim();
    if (typeof po.bg === "string" && po.bg.trim()) base.paper = po.bg.trim();
    if (typeof po.accent === "string" && po.accent.trim()) base.accent = po.accent.trim();
    if (typeof po.accent2 === "string" && po.accent2.trim()) base.accent2 = po.accent2.trim();
    if (typeof po.muted === "string" && po.muted.trim()) base.muted = po.muted.trim();
  }

  if (props) {
    if (typeof props.ink === "string" && props.ink.trim()) base.ink = props.ink.trim();
    if (typeof props.text === "string" && props.text.trim()) base.ink = props.text.trim();
    if (typeof props.textColor === "string" && props.textColor.trim()) base.ink = props.textColor.trim();
    if (typeof props.paper === "string" && props.paper.trim()) base.paper = props.paper.trim();
    if (typeof props.bg === "string" && props.bg.trim()) base.paper = props.bg.trim();
    if (typeof props.bgColor === "string" && props.bgColor.trim()) base.paper = props.bgColor.trim();
    if (typeof props.accent === "string" && props.accent.trim()) base.accent = props.accent.trim();
    if (typeof props.accentColor === "string" && props.accentColor.trim()) base.accent = props.accentColor.trim();
    if (typeof props.accent2 === "string" && props.accent2.trim()) base.accent2 = props.accent2.trim();
    if (typeof props.muted === "string" && props.muted.trim()) base.muted = props.muted.trim();
  }

  // Enforce readable contrast between foreground text and card background
  base.ink = ensureContrast(base.ink, base.paper, 4.5);
  base.muted = ensureContrast(base.muted, base.paper, 3.0);
  return base;
}

export function resolveColorToken(
  token: unknown,
  palette: SnippetPalette,
  brand: BrandKit,
  fallback?: string
): string | undefined {
  if (typeof token !== "string" || !token.trim()) return fallback;
  const t = token.trim();
  switch (t.toLowerCase()) {
    case "accent":
      return palette.accent;
    case "accent2":
      return palette.accent2;
    case "ink":
      return palette.ink;
    case "paper":
      return palette.paper;
    case "muted":
      return palette.muted;
    case "glow":
      return brand.colors.glowPrimary;
    case "cardbg":
      return brand.colors.cardBg;
    case "cardborder":
      return brand.colors.cardBorder;
    case "none":
      return undefined;
    default:
      return t;
  }
}

function attr(tag: string, name: string): number {
  const m = new RegExp(`\\b${name}="([^"]+)"`).exec(tag);
  return m ? Number(m[1]) || 0 : 0;
}

/** Curated friendly story-icon aliases resolved cleanly to lucide-static icons. */
export const STORY_ICON_ALIASES: Record<string, string> = {
  pin: "MapPin",
  location: "MapPin",
  map: "Map",
  compass: "Compass",
  clock: "Clock",
  time: "Clock",
  history: "History",
  hourglass: "Hourglass",
  calendar: "Calendar",
  crown: "Crown",
  warning: "TriangleAlert",
  alert: "TriangleAlert",
  danger: "TriangleAlert",
  check: "CheckCircle2",
  fact: "CheckCircle2",
  verified: "BadgeCheck",
  myth: "XCircle",
  busted: "XCircle",
  cross: "XCircle",
  search: "Search",
  magnifier: "Search",
  loupe: "ZoomIn",
  zoom: "ZoomIn",
  flame: "Flame",
  fire: "Flame",
  eye: "Eye",
  book: "BookOpen",
  scroll: "ScrollText",
  document: "FileText",
  bolt: "Zap",
  lightning: "Zap",
  shield: "Shield",
  star: "Star",
  sparkles: "Sparkles",
  heart: "Heart",
  skull: "Skull",
  award: "Award",
  trophy: "Trophy",
  camera: "Camera",
  globe: "Globe",
  earth: "Globe",
  layers: "Layers",
  "trending-up": "TrendingUp",
  "trending-down": "TrendingDown",
  chart: "BarChart3",
  chat: "MessageCircle",
  message: "MessageSquare",
  quote: "Quote",
  ruler: "Ruler",
  scale: "Scale",
  stamp: "Stamp",
  split: "SplitSquareHorizontal",
  image: "Image",
  sticker: "Sticker",
  arrow: "ArrowUpRight",
  pointer: "MousePointerClick",
  target: "Crosshair",
  brain: "Brain",
  rocket: "Rocket",
  anchor: "Anchor",
  feather: "Feather",
  key: "KeyRound",
  lock: "Lock",
  unlock: "LockOpen",
  bell: "Bell",
  megaphone: "Megaphone",
  info: "Info",
  lightbulb: "Lightbulb",
  idea: "Lightbulb",
  sun: "Sun",
  moon: "Moon",
  mountain: "Mountain",
  waves: "Waves",
  footprints: "Footprints",
  landmark: "Landmark",
  pyramid: "Triangle",
};

export const STORY_ICON_NAMES: readonly string[] = Object.keys(STORY_ICON_ALIASES).sort();

export function resolveStoryIconName(iconName: string): string {
  const raw = String(iconName || "").trim();
  if (!raw) return "Sparkles";
  const iconsMap = lucideIcons as unknown as Record<string, string>;
  if (iconsMap[raw]) return raw;
  const lower = raw.toLowerCase().replace(/[_\s]+/g, "-");
  if (STORY_ICON_ALIASES[lower] && iconsMap[STORY_ICON_ALIASES[lower]]) {
    return STORY_ICON_ALIASES[lower];
  }
  const pascal = lower
    .split("-")
    .map((part) => (part ? part[0].toUpperCase() + part.slice(1) : ""))
    .join("");
  if (iconsMap[pascal]) return pascal;
  return "Sparkles";
}

function resolveIconifySvg(iconName: string): { body: string; viewBoxSize: number; fillMode: boolean } | null {
  const raw = String(iconName || "").trim();
  const colonIdx = raw.indexOf(":");
  if (colonIdx <= 0) return null;
  const prefix = raw.slice(0, colonIdx).toLowerCase();
  const name = raw.slice(colonIdx + 1).trim().toLowerCase().replace(/[_\s]+/g, "-");
  if (!name) return null;

  const iconSet =
    prefix === "tabler"
      ? tablerIcons
      : prefix === "ph" || prefix === "phosphor"
        ? phIcons
        : null;
  if (!iconSet) return null;

  const data = getIconData(iconSet, name);
  if (!data) return null;

  const built = iconToSVG(data, { height: "auto" });
  const vb = built.attributes.viewBox || "0 0 24 24";
  const parts = vb.split(/\s+/).map(Number);
  const viewBoxSize = parts.length === 4 && Number.isFinite(parts[2]) && parts[2] > 0 ? parts[2] : 24;
  // Phosphor icons are fill-based (viewBox 0 0 256 256); Tabler icons are stroke-based (0 0 24 24)
  const fillMode = prefix === "ph" || prefix === "phosphor";
  return { body: built.body, viewBoxSize, fillMode };
}

/**
 * Renders any `lucide-static` icon, friendly story-icon alias, or Iconify icon
 * (`tabler:<name>`, `ph:<name>`) centered at (cx, cy) at the requested pixel `size`.
 */
export function drawLucideIcon(
  ctx: CanvasRenderingContext2D,
  iconName: string,
  cx: number,
  cy: number,
  size: number,
  color: string,
  lineWidth = 2
): void {
  const iconify = resolveIconifySvg(iconName);
  let svgRaw = "";
  let viewBoxSize = 24;
  let fillMode = false;

  if (iconify) {
    svgRaw = iconify.body;
    viewBoxSize = iconify.viewBoxSize;
    fillMode = iconify.fillMode;
  } else {
    const iconsMap = lucideIcons as unknown as Record<string, string>;
    const resolved = resolveStoryIconName(iconName);
    svgRaw = iconsMap[resolved] || iconsMap.Sparkles || "";
  }
  if (!svgRaw) return;

  const scale = size / viewBoxSize;
  ctx.save();
  ctx.translate(cx - size / 2, cy - size / 2);
  ctx.scale(scale, scale);
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = lineWidth * (viewBoxSize / 24);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  const elemRe = /<(path|circle|rect|line|polyline|polygon)\b([^>]*)\/?>/g;
  let m: RegExpExecArray | null;
  while ((m = elemRe.exec(svgRaw)) !== null) {
    const tag = m[1];
    const attrs = m[2];
    const useFill = fillMode || (/\bfill="currentColor"/.test(attrs) && !/\bstroke="currentColor"/.test(attrs));
    if (tag === "path") {
      const dm = /\bd="([^"]+)"/.exec(attrs);
      if (dm) {
        const p2d = new Path2D(dm[1]);
        if (useFill) ctx.fill(p2d);
        else ctx.stroke(p2d);
      }
    } else if (tag === "circle") {
      ctx.beginPath();
      ctx.arc(attr(attrs, "cx"), attr(attrs, "cy"), attr(attrs, "r"), 0, Math.PI * 2);
      if (useFill) ctx.fill();
      else ctx.stroke();
    } else if (tag === "rect") {
      const x = attr(attrs, "x");
      const y = attr(attrs, "y");
      const w = attr(attrs, "width");
      const h = attr(attrs, "height");
      const rx = attr(attrs, "rx");
      ctx.beginPath();
      if (rx > 0) ctx.roundRect(x, y, w, h, rx);
      else ctx.rect(x, y, w, h);
      if (useFill) ctx.fill();
      else ctx.stroke();
    } else if (tag === "line") {
      ctx.beginPath();
      ctx.moveTo(attr(attrs, "x1"), attr(attrs, "y1"));
      ctx.lineTo(attr(attrs, "x2"), attr(attrs, "y2"));
      ctx.stroke();
    } else if (tag === "polyline" || tag === "polygon") {
      const pm = /\bpoints="([^"]+)"/.exec(attrs);
      if (pm) {
        const nums = pm[1].trim().split(/[\s,]+/).map(Number);
        if (nums.length >= 4) {
          ctx.beginPath();
          ctx.moveTo(nums[0], nums[1]);
          for (let i = 2; i < nums.length - 1; i += 2) {
            ctx.lineTo(nums[i], nums[i + 1]);
          }
          if (tag === "polygon") ctx.closePath();
          if (useFill) ctx.fill();
          else ctx.stroke();
        }
      }
    }
  }
  ctx.restore();
}

export type DrawAnimation =
  | "fade"
  | "pop"
  | "squash-pop"
  | "anticipation"
  | "arc-in"
  | "slide-up"
  | "slide-left"
  | "slide-right"
  | "draw"
  | "pulse"
  | "float"
  | "none";

export interface DrawCommand {
  type: string;
  x?: number;
  y?: number;
  w?: number;
  h?: number;
  width?: number;
  height?: number;
  r?: number;
  radius?: number;
  cornerRadius?: number;
  borderRadius?: number;
  cx?: number;
  cy?: number;
  rx?: number;
  ry?: number;
  blur?: number;
  shadowBlur?: number;
  shadowColor?: string;
  x1?: number;
  y1?: number;
  x2?: number;
  y2?: number;
  d?: string;
  morphTo?: string;
  points?: Array<[number, number] | { x: number; y: number }>;
  startDeg?: number;
  endDeg?: number;
  fill?: string;
  stroke?: string;
  color?: string;
  textColor?: string;
  lineWidth?: number;
  dash?: number[];
  rough?: boolean;
  smooth?: boolean;
  curved?: boolean;
  headSize?: number;
  text?: string;
  name?: string;
  size?: number;
  weight?: string;
  align?: "left" | "center" | "right";
  maxWidth?: number;
  lineHeight?: number;
  font?: string;
  cols?: number;
  rows?: number;
  scale?: number;
  rotateDeg?: number;
  opacity?: number;
  enterAt?: number;
  exitAt?: number;
  delaySec?: number;
  easing?: SkiaEasing;
  animate?: DrawAnimation;
  children?: DrawCommand[];
}

interface CoordMapper {
  x: (v: number) => number;
  y: (v: number) => number;
  sx: (v: number) => number;
  sy: (v: number) => number;
  s: (v: number) => number;
  box: { x: number; y: number; w: number; h: number };
}

function createMapper(
  coordSpace: string,
  box: { x: number; y: number; w: number; h: number }
): CoordMapper {
  if (coordSpace === "pixel") {
    return {
      x: (v) => v,
      y: (v) => v,
      sx: (v) => v,
      sy: (v) => v,
      s: (v) => v,
      box,
    };
  }
  // Normalized 0..1000 mapped into the drawing box
  return {
    x: (v) => box.x + (v / 1000) * box.w,
    y: (v) => box.y + (v / 1000) * box.h,
    sx: (v) => (v / 1000) * box.w,
    sy: (v) => (v / 1000) * box.h,
    s: (v) => (v / 1000) * Math.min(box.w, box.h),
    box,
  };
}

function num(v: unknown, fallback = 0): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

function getPoints(pts: DrawCommand["points"], map: CoordMapper): Array<[number, number]> {
  if (!Array.isArray(pts)) return [];
  return pts.map((p) =>
    Array.isArray(p) ? [map.x(num(p[0])), map.y(num(p[1]))] : [map.x(num(p.x)), map.y(num(p.y))]
  );
}

export function fillRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
  fill?: string,
  stroke?: string,
  lineWidth = 2
): void {
  drawRoundedRect(ctx, x, y, w, h, r);
  if (fill) {
    ctx.fillStyle = fill;
    ctx.fill();
  }
  if (stroke) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.stroke();
  }
}

function drawRoughOp(
  ctx: CanvasRenderingContext2D,
  gen: any,
  drawable: any,
  fill: string | undefined,
  stroke: string | undefined,
  lineWidth: number
): void {
  for (const op of gen.toPaths(drawable)) {
    const p = new Path2D(op.d);
    if (op.fill && fill) {
      ctx.fillStyle = fill;
      ctx.fill(p);
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lineWidth;
      ctx.stroke(p);
    }
  }
}

function renderCommand(
  cmd: DrawCommand,
  c: SnippetDrawContext,
  map: CoordMapper,
  gen: any,
  index: number,
  tone: MotionToneProfile
): void {
  const { ctx, localT, durationSec, palette, brand, fontFamily } = c;
  const dur = Math.max(0.5, durationSec);
  const enterSec = clamp01(num(cmd.enterAt, 0)) * dur + Math.max(0, num(cmd.delaySec, 0));
  const exitSec = clamp01(num(cmd.exitAt, 1)) * dur;
  if (localT < enterSec || localT > exitSec) return;

  const anim: DrawAnimation = cmd.animate ?? (c.props.motionTone ? tone.defaultAnimate : "fade");
  const enterWindow = Math.min(tone.enterSec, Math.max(0.15, (exitSec - enterSec) * 0.35));
  const rawProg = clamp01((localT - enterSec) / enterWindow);
  const easing: SkiaEasing = cmd.easing ?? tone.easing;
  const p = anim === "none" ? 1 : applyEasing(rawProg, easing);

  const baseOpacity = cmd.opacity !== undefined ? clamp01(num(cmd.opacity, 1)) : 1;
  const fadeAlpha = anim === "none" ? 1 : clamp01(easeOutCubic(rawProg));

  ctx.save();
  ctx.globalAlpha *= baseOpacity * fadeAlpha;

  const cmdCx = map.x(num(cmd.cx ?? (cmd.x !== undefined && cmd.w !== undefined ? cmd.x + cmd.w / 2 : cmd.x), 500));
  const cmdCy = map.y(num(cmd.cy ?? (cmd.y !== undefined && cmd.h !== undefined ? cmd.y + cmd.h / 2 : cmd.y), 500));

  if (anim === "slide-up") {
    ctx.translate(0, (1 - p) * 32);
  } else if (anim === "slide-left") {
    ctx.translate((1 - p) * 40, 0);
  } else if (anim === "slide-right") {
    ctx.translate(-(1 - p) * 40, 0);
  } else if (anim === "arc-in") {
    const u = 1 - clamp01(rawProg);
    const arcX = u * 48;
    const arcY = u * u * 36 - Math.sin(clamp01(rawProg) * Math.PI) * 28;
    ctx.translate(arcX, arcY);
  } else if (anim === "anticipation") {
    const ap = applyEasing(rawProg, "anticipate");
    ctx.translate(0, (1 - ap) * 34);
  } else if (anim === "squash-pop") {
    const sp = easeOutBack(rawProg, 2.0);
    const sx = 1 + (1 - clamp01(rawProg)) * 0.14 * Math.sin(clamp01(rawProg) * Math.PI);
    const sy = sp / sx;
    ctx.translate(cmdCx, cmdCy);
    ctx.scale(Math.max(0.4, sx), Math.max(0.4, sy));
    ctx.translate(-cmdCx, -cmdCy);
  } else if (anim === "float") {
    ctx.translate(0, Math.sin(localT * 2.4 + index) * 8);
  } else if (anim === "pulse") {
    const s = 1 + 0.05 * Math.sin(localT * 4 + index);
    ctx.translate(cmdCx, cmdCy);
    ctx.scale(s, s);
    ctx.translate(-cmdCx, -cmdCy);
  } else if (anim === "pop") {
    const s = 0.72 + 0.28 * p;
    ctx.translate(cmdCx, cmdCy);
    ctx.scale(s, s);
    ctx.translate(-cmdCx, -cmdCy);
  }

  const fill = resolveColorToken(cmd.fill, palette, brand);
  const stroke = resolveColorToken(cmd.stroke, palette, brand);
  const lineWidth = map.s(num(cmd.lineWidth, 3));
  const drawProg = anim === "draw" ? p : 1;

  const blurPx = num(cmd.blur, 0);
  if (blurPx > 0) {
    ctx.filter = `blur(${Math.max(0.5, map.s(blurPx)).toFixed(1)}px)`;
  }
  const sBlur = num(cmd.shadowBlur, 0);
  if (sBlur > 0) {
    ctx.shadowBlur = Math.max(0.5, map.s(sBlur));
    ctx.shadowColor = resolveColorToken(cmd.shadowColor, palette, brand, fill ?? stroke ?? palette.accent)!;
  }

  switch (cmd.type) {
    case "grid": {
      const cols = Math.max(2, Math.min(24, Math.round(num(cmd.cols, 8))));
      const rows = Math.max(2, Math.min(24, Math.round(num(cmd.rows, 8))));
      ctx.strokeStyle = stroke ?? `${palette.muted}40`;
      ctx.lineWidth = Math.max(1, lineWidth * 0.5);
      for (let i = 1; i < cols; i++) {
        const gx = map.box.x + (i / cols) * map.box.w;
        ctx.beginPath();
        ctx.moveTo(gx, map.box.y);
        ctx.lineTo(gx, map.box.y + map.box.h);
        ctx.stroke();
      }
      for (let j = 1; j < rows; j++) {
        const gy = map.box.y + (j / rows) * map.box.h;
        ctx.beginPath();
        ctx.moveTo(map.box.x, gy);
        ctx.lineTo(map.box.x + map.box.w, gy);
        ctx.stroke();
      }
      break;
    }

    case "rect": {
      const x = map.x(num(cmd.x));
      const y = map.y(num(cmd.y));
      const w = map.sx(num(cmd.w ?? cmd.width, 120));
      const h = map.sy(num(cmd.h ?? cmd.height, 80));
      const rawR = cmd.r ?? cmd.rx ?? cmd.ry ?? cmd.radius ?? cmd.cornerRadius ?? cmd.borderRadius;
      const r = map.s(num(rawR, 0));
      if (cmd.rough) {
        const drawable = gen.rectangle(x, y, w, h, {
          roughness: 1.8,
          stroke: stroke ?? palette.accent,
          fill: fill,
          strokeWidth: lineWidth,
          seed: index + 11,
        });
        drawRoughOp(ctx, gen, drawable, fill, stroke ?? palette.accent, lineWidth);
      } else {
        fillRoundedRect(ctx, x, y, w, h, r, fill, stroke, lineWidth);
      }
      break;
    }

    case "wash":
    case "glow": {
      const cx = map.x(num(cmd.cx ?? cmd.x, 500));
      const cy = map.y(num(cmd.cy ?? cmd.y, 500));
      const rx = map.sx(num(cmd.rx ?? cmd.r, 180));
      const ry = map.sy(num(cmd.ry ?? cmd.r, 180));
      const col = resolveColorToken(cmd.fill ?? cmd.color, palette, brand, palette.accent)!;
      const rgb = _parseHexRgb(col);
      const maxR = Math.max(1, Math.max(rx, ry));
      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(rx / maxR, ry / maxR);
      const grad = ctx.createRadialGradient(0, 0, 0, 0, 0, maxR);
      if (rgb) {
        grad.addColorStop(0, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},1)`);
        grad.addColorStop(0.55, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.45)`);
        grad.addColorStop(1, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0)`);
      } else {
        grad.addColorStop(0, col);
        grad.addColorStop(1, "rgba(0,0,0,0)");
      }
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(0, 0, maxR, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      break;
    }

    case "circle": {
      const cx = map.x(num(cmd.cx ?? cmd.x, 500));
      const cy = map.y(num(cmd.cy ?? cmd.y, 500));
      const r = map.s(num(cmd.r, 60));
      if (cmd.rough) {
        const drawable = gen.circle(cx, cy, r * 2, {
          roughness: 1.8,
          stroke: stroke ?? palette.accent,
          fill,
          strokeWidth: lineWidth,
          seed: index + 17,
        });
        drawRoughOp(ctx, gen, drawable, fill, stroke ?? palette.accent, lineWidth);
      } else {
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        if (fill) {
          ctx.fillStyle = fill;
          ctx.fill();
        }
        if (stroke || !fill) {
          ctx.strokeStyle = stroke ?? palette.accent;
          ctx.lineWidth = lineWidth;
          ctx.stroke();
        }
      }
      break;
    }

    case "ellipse": {
      const cx = map.x(num(cmd.cx ?? cmd.x, 500));
      const cy = map.y(num(cmd.cy ?? cmd.y, 500));
      const rx = map.sx(num(cmd.rx, 90));
      const ry = map.sy(num(cmd.ry, 55));
      if (cmd.rough) {
        const drawable = gen.ellipse(cx, cy, rx * 2, ry * 2, {
          roughness: 1.8,
          stroke: stroke ?? palette.accent,
          fill,
          strokeWidth: lineWidth,
          seed: index + 23,
        });
        drawRoughOp(ctx, gen, drawable, fill, stroke ?? palette.accent, lineWidth);
      } else {
        ctx.beginPath();
        ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
        if (fill) {
          ctx.fillStyle = fill;
          ctx.fill();
        }
        if (stroke || !fill) {
          ctx.strokeStyle = stroke ?? palette.accent;
          ctx.lineWidth = lineWidth;
          ctx.stroke();
        }
      }
      break;
    }

    case "line": {
      const x1 = map.x(num(cmd.x1, 100));
      const y1 = map.y(num(cmd.y1, 500));
      const x2raw = map.x(num(cmd.x2, 900));
      const y2raw = map.y(num(cmd.y2, 500));
      const x2 = x1 + (x2raw - x1) * drawProg;
      const y2 = y1 + (y2raw - y1) * drawProg;
      if (cmd.rough) {
        const drawable = gen.line(x1, y1, x2, y2, {
          roughness: 1.6,
          stroke: stroke ?? palette.accent,
          strokeWidth: lineWidth,
          seed: index + 29,
        });
        drawRoughOp(ctx, gen, drawable, undefined, stroke ?? palette.accent, lineWidth);
      } else {
        ctx.beginPath();
        if (Array.isArray(cmd.dash)) ctx.setLineDash(cmd.dash.map((d) => map.s(num(d))));
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.strokeStyle = stroke ?? palette.accent;
        ctx.lineWidth = lineWidth;
        ctx.lineCap = "round";
        ctx.stroke();
      }
      break;
    }

    case "arrow": {
      const x1 = map.x(num(cmd.x1, 200));
      const y1 = map.y(num(cmd.y1, 500));
      const x2raw = map.x(num(cmd.x2, 800));
      const y2raw = map.y(num(cmd.y2, 500));
      const x2 = x1 + (x2raw - x1) * drawProg;
      const y2 = y1 + (y2raw - y1) * drawProg;
      const col = stroke ?? palette.accent;
      const head = map.s(num(cmd.headSize, 18));

      ctx.strokeStyle = col;
      ctx.fillStyle = col;
      ctx.lineWidth = lineWidth;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      if (cmd.curved) {
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2 - Math.abs(x2 - x1) * 0.2;
        ctx.quadraticCurveTo(mx, my, x2, y2);
      } else {
        ctx.lineTo(x2, y2);
      }
      ctx.stroke();

      if (drawProg > 0.75) {
        const angle = Math.atan2(y2 - y1, x2 - x1);
        ctx.beginPath();
        ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
        ctx.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
        ctx.closePath();
        ctx.fill();
      }
      break;
    }

    case "path": {
      const d = typeof cmd.d === "string" ? cmd.d.trim() : "";
      if (!d) break;
      const morphTo = typeof cmd.morphTo === "string" ? cmd.morphTo.trim() : "";
      if (morphTo) {
        const p2d = morphSvgPath(d, morphTo, drawProg);
        if (fill) {
          ctx.fillStyle = fill;
          ctx.fill(p2d);
        }
        if (stroke || !fill) {
          ctx.strokeStyle = stroke ?? palette.accent;
          ctx.lineWidth = lineWidth;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.stroke(p2d);
        }
      } else if (cmd.rough) {
        const drawable = gen.path(d, {
          roughness: 1.6,
          stroke: stroke ?? palette.accent,
          fill,
          strokeWidth: lineWidth,
          seed: index + 31,
        });
        drawRoughOp(ctx, gen, drawable, fill, stroke ?? palette.accent, lineWidth);
      } else if (drawProg < 0.999 && !fill) {
        drawPartialSvgPath(ctx, d, drawProg, {
          strokeStyle: stroke ?? palette.accent,
          lineWidth,
        });
      } else {
        const p2d = new Path2D(d);
        if (fill) {
          ctx.fillStyle = fill;
          ctx.fill(p2d);
        }
        if (stroke || !fill) {
          ctx.strokeStyle = stroke ?? palette.accent;
          ctx.lineWidth = lineWidth;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.stroke(p2d);
        }
      }
      break;
    }

    case "polygon":
    case "polyline": {
      const pts = getPoints(cmd.points, map);
      if (pts.length < 2) break;
      if (cmd.smooth) {
        const genLine = d3Line<[number, number]>()
          .x((pt) => pt[0])
          .y((pt) => pt[1])
          .curve(curveCatmullRom.alpha(0.5));
        const d = genLine(pts) || "";
        if (d) {
          const p2d = new Path2D(d);
          if (fill && cmd.type === "polygon") {
            ctx.fillStyle = fill;
            ctx.fill(p2d);
          }
          ctx.strokeStyle = stroke ?? palette.accent;
          ctx.lineWidth = lineWidth;
          ctx.lineCap = "round";
          ctx.stroke(p2d);
        }
      } else if (cmd.rough) {
        const drawable =
          cmd.type === "polygon"
            ? gen.polygon(pts, { roughness: 1.6, stroke: stroke ?? palette.accent, fill, strokeWidth: lineWidth, seed: index + 37 })
            : gen.linearPath(pts, { roughness: 1.6, stroke: stroke ?? palette.accent, strokeWidth: lineWidth, seed: index + 37 });
        drawRoughOp(ctx, gen, drawable, fill, stroke ?? palette.accent, lineWidth);
      } else {
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        const limit = cmd.type === "polyline" && anim === "draw"
          ? Math.max(2, Math.round(pts.length * drawProg))
          : pts.length;
        for (let i = 1; i < limit; i++) {
          ctx.lineTo(pts[i][0], pts[i][1]);
        }
        if (cmd.type === "polygon") ctx.closePath();
        if (fill && cmd.type === "polygon") {
          ctx.fillStyle = fill;
          ctx.fill();
        }
        if (stroke || !fill || cmd.type === "polyline") {
          ctx.strokeStyle = stroke ?? palette.accent;
          ctx.lineWidth = lineWidth;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.stroke();
        }
      }
      break;
    }

    case "arc": {
      const cx = map.x(num(cmd.cx ?? cmd.x, 500));
      const cy = map.y(num(cmd.cy ?? cmd.y, 500));
      const r = map.s(num(cmd.r, 100));
      const start = ((num(cmd.startDeg, -90) * Math.PI) / 180);
      const endTarget = ((num(cmd.endDeg, 180) * Math.PI) / 180);
      const end = start + (endTarget - start) * drawProg;
      ctx.beginPath();
      ctx.arc(cx, cy, r, start, end);
      ctx.strokeStyle = stroke ?? palette.accent;
      ctx.lineWidth = lineWidth;
      ctx.lineCap = "round";
      ctx.stroke();
      break;
    }

    case "text": {
      const text = typeof cmd.text === "string" ? cmd.text : "";
      if (!text) break;
      const x = map.x(num(cmd.x, 500));
      const y = map.y(num(cmd.y, 500));
      const size = Math.max(16, Math.round(map.s(num(cmd.size, 42))));
      const maxWidth = Math.min(
        PLATE_BANDS.maxLineWidth,
        cmd.maxWidth ? map.sx(num(cmd.maxWidth)) : map.box.w * 0.88
      );
      const color = resolveColorToken(cmd.color ?? cmd.fill, palette, brand, palette.ink)!;
      drawWrappedBlock(
        ctx,
        text,
        x,
        y,
        maxWidth,
        size,
        typeof cmd.font === "string" ? cmd.font : fontFamily,
        color,
        num(cmd.lineHeight, 1.25)
      );
      break;
    }

    case "icon": {
      const name = typeof cmd.name === "string" ? cmd.name : "Sparkles";
      const x = map.x(num(cmd.x ?? cmd.cx, 500));
      const y = map.y(num(cmd.y ?? cmd.cy, 500));
      const size = Math.max(20, map.s(num(cmd.size, 84)));
      const color = resolveColorToken(cmd.color ?? cmd.stroke, palette, brand, palette.accent)!;
      drawLucideIcon(ctx, name, x, y, size, color, num(cmd.lineWidth, 2));
      break;
    }

    case "badge": {
      const text = typeof cmd.text === "string" ? cmd.text : "TAG";
      const x = map.x(num(cmd.x, 500));
      const y = map.y(num(cmd.y, 500));
      const fontSize = Math.max(18, Math.round(map.s(num(cmd.size, 28))));
      const txtCol = resolveColorToken(cmd.textColor ?? cmd.color, palette, brand, palette.ink)!;
      drawWrappedBlock(ctx, text, x, y - fontSize * 0.55, PLATE_BANDS.maxLineWidth, fontSize, fontFamily, txtCol, 1.1);
      break;
    }

    case "group": {
      const gx = cmd.x !== undefined ? map.x(num(cmd.x)) : 0;
      const gy = cmd.y !== undefined ? map.y(num(cmd.y)) : 0;
      ctx.save();
      if (cmd.x !== undefined || cmd.y !== undefined) {
        ctx.translate(gx, gy);
      }
      if (cmd.rotateDeg) {
        ctx.rotate((num(cmd.rotateDeg) * Math.PI) / 180);
      }
      if (cmd.scale) {
        const sc = num(cmd.scale, 1);
        ctx.scale(sc, sc);
      }
      if (Array.isArray(cmd.children)) {
        cmd.children.forEach((child, ci) => renderCommand(child, c, map, gen, index * 10 + ci, tone));
      }
      ctx.restore();
      break;
    }

    default:
      break;
  }

  ctx.restore();
}

/**
 * Declarative agentic drawing engine (`skia-canvas-draw`).
 * Agents pass `commands[]` (or `shapes[]`) using normalized 0..1000 or pixel coordinates.
 */
export function canvasDraw(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette } = c;
  const placement = c.placement ?? (props.fullscreen === true ? "fullscreen" : "center");
  const fullscreen = placement === "fullscreen" || props.fullscreen === true;
  const coordSpace = typeof props.coordSpace === "string" ? props.coordSpace : "normalized";

  let box: { x: number; y: number; w: number; h: number };
  if (fullscreen || coordSpace === "pixel") {
    box = { x: 0, y: 0, w: brand.width, h: brand.height };
  } else {
    const h = Math.max(360, Math.min(brand.height * 0.72, num(props.cardHeight, 620)));
    const placed = resolvePlacementBox(brand, h, placement);
    const { x, y, w } = placed;
    // Never draw a card/box/rectangle behind skia-canvas-draw.
    let topOffset = 36;
    if (typeof props.kicker === "string" && props.kicker.trim()) {
      drawKicker(ctx, props.kicker.trim(), x + w / 2, y + topOffset, brand);
      topOffset += 46;
    }
    if (typeof props.title === "string" && props.title.trim()) {
      drawWrappedBlock(ctx, props.title.trim(), x + w / 2, y + topOffset, w - 80, 44, c.fontFamily, palette.ink, 1.2);
      topOffset += 70;
    }
    box = { x: x + 24, y: y + topOffset, w: w - 48, h: placed.h - topOffset - 24 };
  }

  const rawList = Array.isArray(props.commands)
    ? props.commands
    : Array.isArray(props.shapes)
      ? props.shapes
      : [];

  const commands: DrawCommand[] =
    rawList.length > 0
      ? (rawList as DrawCommand[])
      : [
          { type: "grid", cols: 6, rows: 6, opacity: 0.35 },
          { type: "circle", cx: 280, cy: 480, r: 120, fill: "accent", opacity: 0.22, stroke: "accent", animate: "pop" },
          { type: "icon", name: "Cpu", x: 280, cy: 480, y: 480, size: 96, color: "accent", animate: "pop" },
          { type: "arrow", x1: 410, y1: 480, x2: 590, y2: 480, stroke: "accent2", lineWidth: 6, animate: "draw", enterAt: 0.15 },
          { type: "rect", x: 600, y: 370, w: 260, h: 220, r: 28, stroke: "accent2", fill: "paper", rough: true, enterAt: 0.25 },
          { type: "text", x: 730, y: 455, text: "Custom Visual", size: 46, color: "ink", enterAt: 0.3 },
        ];

  const map = createMapper(coordSpace, box);
  const gen = (rough as unknown as { generator: () => any }).generator();
  const tone = resolveMotionTone(props);

  commands.forEach((cmd, idx) => {
    if (cmd && typeof cmd === "object" && typeof cmd.type === "string") {
      renderCommand(cmd, c, map, gen, idx, tone);
    }
  });
}

export interface SnippetBackdropSpec {
  color?: string;
  paddingPx?: number;
  radiusPx?: number;
}

/**
 * Draw an optional translucent rounded-rect backdrop behind a text/snippet box
 * when `props.backdrop` is truthy (`true` or `{color, paddingPx, radiusPx}`).
 */
export function drawSnippetBackdrop(
  ctx: CanvasRenderingContext2D,
  box: { x: number; y: number; w: number; h: number },
  backdrop: unknown
): void {
  if (!backdrop) return;
  const spec: SnippetBackdropSpec =
    typeof backdrop === "object" && backdrop !== null ? (backdrop as SnippetBackdropSpec) : {};
  const color =
    typeof spec.color === "string" && spec.color.trim()
      ? spec.color.trim()
      : "rgba(14, 11, 8, 0.62)";
  const pad =
    typeof spec.paddingPx === "number" && Number.isFinite(spec.paddingPx)
      ? Math.max(0, Math.min(160, spec.paddingPx))
      : 24;
  const radius =
    typeof spec.radiusPx === "number" && Number.isFinite(spec.radiusPx)
      ? Math.max(0, Math.min(120, spec.radiusPx))
      : 24;
  ctx.save();
  ctx.shadowColor = "transparent";
  ctx.shadowBlur = 0;
  fillRoundedRect(ctx, box.x - pad, box.y - pad, box.w + pad * 2, box.h + pad * 2, radius, color);
  ctx.restore();
}
