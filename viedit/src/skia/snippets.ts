import type { CanvasRenderingContext2D } from "skia-canvas";
import type { BrandKit } from "./brandKit.js";
import {
  drawGlassCard,
  drawKicker,
  drawRoundedRect,
  drawWrappedBlock,
  easeOutCubic,
  easeOutExpo,
  isRtlText,
} from "./layout.js";
import { SUPPORTED_SNIPPET_IDS } from "./supportedSnippets.js";

/**
 * Native skia snippet registry.
 *
 * Each entry is a real drawing driven by the snippet's props. Anything not in
 * this registry is rejected with an error by `resolveSnippetRenderer` instead
 * of being silently substituted with a different-looking generic card.
 */
export interface SnippetDrawContext {
  ctx: CanvasRenderingContext2D;
  props: Record<string, unknown>;
  localT: number;
  durationSec: number;
  brand: BrandKit;
  fontFamily: string;
  palette: {
    ink: string;
    paper: string;
    accent: string;
    accent2: string;
    muted: string;
  };
}

export type SnippetRenderer = (c: SnippetDrawContext) => void;

const PALETTES: Record<string, { ink: string; paper: string; accent: string; accent2: string; muted: string }> = {
  parchment: { ink: "#1F1812", paper: "#EADBC0", accent: "#B45309", accent2: "#DC2626", muted: "#6B5B45" },
  dark: { ink: "#F8FAFC", paper: "#0B1220", accent: "#38BDF8", accent2: "#F472B6", muted: "#94A3B8" },
  editorial: { ink: "#111827", paper: "#F9FAFB", accent: "#DC2626", accent2: "#1D4ED8", muted: "#6B7280" },
};

export function resolveSnippetPalette(
  name: string | undefined,
  brand: BrandKit
): SnippetDrawContext["palette"] {
  const key = (name ?? "").toLowerCase();
  if (PALETTES[key]) return PALETTES[key];
  return {
    ink: brand.colors.textPrimary,
    paper: "#0B1220",
    accent: brand.colors.accent,
    accent2: brand.colors.accentWarm,
    muted: brand.colors.textMuted,
  };
}

function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.map((x) => String(x)) : [];
}

function numbers(v: unknown): number[] {
  return Array.isArray(v) ? v.map((x) => Number(x)).filter((n) => Number.isFinite(n)) : [];
}

function str(v: unknown, fallback = ""): string {
  return v === undefined || v === null ? fallback : String(v);
}

function drawStageCard(c: SnippetDrawContext, height: number): { x: number; y: number; w: number; h: number } {
  const { ctx, brand, palette } = c;
  const w = brand.width - brand.safeZone.side * 2;
  const x = brand.safeZone.side;
  const y = Math.round(brand.height * 0.28);
  drawGlassCard(ctx, x, y, w, height, brand, {
    glowColor: brand.colors.glowPrimary,
    bgColor: /^#[0-9a-f]{6}$/i.test(palette.paper) ? `${palette.paper}E6` : "rgba(8, 22, 38, 0.82)",
    borderColor: `${palette.accent}66`,
  });
  return { x, y, w, h: height };
}

function drawArcSegments(
  c: SnippetDrawContext,
  cx: number,
  cy: number,
  radius: number,
  values: number[],
  colors: string[]
): void {
  const { ctx } = c;
  const total = values.reduce((a, b) => a + b, 0) || 1;
  const grow = easeOutExpo(c.localT / Math.min(1.2, Math.max(0.4, c.durationSec * 0.5)));
  let start = -Math.PI / 2;
  values.forEach((v, i) => {
    const sweep = (v / total) * Math.PI * 2 * grow;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, start, start + sweep);
    ctx.strokeStyle = colors[i % colors.length];
    ctx.lineWidth = 46;
    ctx.lineCap = "butt";
    ctx.stroke();
    start += sweep;
  });
}

const donutChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 560);
  const cx = brand.width / 2;
  const cy = card.y + 230;
  const segments = numbers(c.props.segments);
  const values = segments.length > 0 ? segments : [70, 30];
  const labels = strings(c.props.labels);
  const colors = [c.palette.accent, c.palette.accent2, c.palette.muted, c.palette.ink];
  drawArcSegments(c, cx, cy, 150, values, colors);
  const top = Math.round(values[0]);
  ctx.save();
  ctx.fillStyle = c.palette.ink;
  ctx.font = `700 92px ${c.fontFamily}, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = "ltr";
  ctx.fillText(`${top}%`, cx, cy);
  ctx.restore();
  const title = str(c.props.title ?? c.props.label);
  if (title) {
    drawWrappedBlock(ctx, title, cx, card.y + 430, card.w - 80, 42, c.fontFamily, c.palette.ink, 1.25);
  }
  labels.forEach((label, i) => {
    const ly = card.y + 520 + i * 38;
    if (ly > card.y + card.h - 10) return;
    ctx.fillStyle = colors[i % colors.length];
    ctx.fillRect(card.x + 40, ly - 16, 18, 18);
    drawWrappedBlock(ctx, label, cx, ly - 20, card.w - 120, 30, c.fontFamily, c.palette.muted, 1.2);
  });
};

const barChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 560);
  const values = numbers(c.props.values ?? c.props.segments);
  const vals = values.length > 0 ? values : [40, 70, 55, 90];
  const labels = strings(c.props.labels ?? c.props.items);
  const max = Math.max(...vals, 1);
  const chartH = 340;
  const gap = 28;
  const barW = (card.w - 120 - gap * (vals.length - 1)) / vals.length;
  vals.forEach((v, i) => {
    const p = easeOutExpo((c.localT - i * 0.12) / Math.min(1.0, Math.max(0.3, c.durationSec * 0.5)));
    const bh = (v / max) * chartH * Math.max(0, p);
    const x = card.x + 60 + i * (barW + gap);
    const y = card.y + 460 - bh;
    drawRoundedRect(ctx, x, y, barW, bh, 12);
    ctx.fillStyle = i % 2 === 0 ? c.palette.accent : c.palette.accent2;
    ctx.fill();
    if (labels[i]) {
      ctx.save();
      ctx.font = `600 26px ${c.fontFamily}, sans-serif`;
      ctx.fillStyle = c.palette.muted;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.direction = isRtlText(labels[i]) ? "rtl" : "ltr";
      ctx.fillText(labels[i], x + barW / 2, card.y + 475);
      ctx.restore();
    }
  });
  const title = str(c.props.title);
  if (title) drawWrappedBlock(ctx, title, brand.width / 2, card.y + 40, card.w - 80, 40, c.fontFamily, c.palette.ink, 1.2);
};

const comparisonChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 480);
  const before = Number(c.props.beforeValue ?? 100);
  const after = Number(c.props.afterValue ?? 70);
  const max = Math.max(before, after, 1);
  const rows = [
    { label: str(c.props.beforeLabel, "before"), value: before, color: c.palette.muted },
    { label: str(c.props.afterLabel, "after"), value: after, color: c.palette.accent },
  ];
  const title = str(c.props.title);
  if (title) drawWrappedBlock(ctx, title, brand.width / 2, card.y + 36, card.w - 80, 40, c.fontFamily, c.palette.ink, 1.2);
  rows.forEach((row, i) => {
    const p = easeOutExpo((c.localT - i * 0.15) / Math.min(1.0, Math.max(0.3, c.durationSec * 0.5)));
    const y = card.y + 150 + i * 150;
    const barMax = card.w - 140;
    const bw = (row.value / max) * barMax * Math.max(0, p);
    drawRoundedRect(ctx, card.x + 70, y, barMax, 56, 16);
    ctx.fillStyle = "rgba(255,255,255,0.10)";
    ctx.fill();
    drawRoundedRect(ctx, card.x + 70, y, Math.max(bw, 1), 56, 16);
    ctx.fillStyle = row.color;
    ctx.fill();
    ctx.save();
    ctx.font = `700 30px ${c.fontFamily}, sans-serif`;
    ctx.fillStyle = c.palette.ink;
    ctx.direction = isRtlText(row.label) ? "rtl" : "ltr";
    ctx.textAlign = ctx.direction === "rtl" ? "right" : "left";
    ctx.textBaseline = "bottom";
    ctx.fillText(row.label, ctx.direction === "rtl" ? card.x + card.w - 70 : card.x + 70, y - 8);
    ctx.restore();
  });
};

const soundWave: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 400);
  const bars = 48;
  const midY = card.y + card.h / 2;
  const maxH = 200;
  for (let i = 0; i < bars; i++) {
    const phase = i / bars;
    const envelope = Math.sin(phase * Math.PI);
    const wave = Math.abs(Math.sin(phase * 18 + c.localT * 6));
    const bh = Math.max(6, envelope * wave * maxH);
    const x = card.x + 50 + (i * (card.w - 100)) / bars;
    drawRoundedRect(ctx, x, midY - bh / 2, 10, bh, 5);
    ctx.fillStyle = i % 3 === 0 ? c.palette.accent2 : c.palette.accent;
    ctx.fill();
  }
  const title = str(c.props.title);
  if (title) drawWrappedBlock(ctx, title, brand.width / 2, card.y + card.h - 60, card.w - 80, 32, c.fontFamily, c.palette.ink, 1.2);
};

const statCounter: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 440);
  const target = Number(c.props.value ?? 100);
  const p = easeOutExpo(c.localT / Math.min(1.6, Math.max(0.4, c.durationSec * 0.55)));
  const display = `${str(c.props.prefix)}${Math.round(target * p).toLocaleString("en-US")}${str(c.props.suffix)}`;
  const title = str(c.props.title ?? c.props.label);
  if (title) drawWrappedBlock(ctx, title, brand.width / 2, card.y + 44, card.w - 80, 38, c.fontFamily, c.palette.muted, 1.2);
  ctx.save();
  ctx.font = `700 132px ${c.fontFamily}, sans-serif`;
  ctx.fillStyle = c.palette.accent;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(display) ? "rtl" : "ltr";
  ctx.fillText(display, brand.width / 2, card.y + 240);
  ctx.restore();
  const subtitle = str(c.props.subtitle);
  if (subtitle) drawWrappedBlock(ctx, subtitle, brand.width / 2, card.y + 350, card.w - 80, 32, c.fontFamily, c.palette.ink, 1.25);
};

const stepsList: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const items = strings(c.props.items ?? c.props.steps);
  const list = items.length > 0 ? items : ["line one", "line two", "line three"];
  const card = drawStageCard(c, 140 + list.slice(0, 4).length * 96);
  const title = str(c.props.title);
  let y = card.y + 40;
  if (title) {
    y = drawWrappedBlock(ctx, title, brand.width / 2, y, card.w - 80, 40, c.fontFamily, c.palette.ink, 1.2) + 20;
  }
  list.slice(0, 4).forEach((item, i) => {
    const p = easeOutCubic((c.localT - i * 0.2) / 0.4);
    if (p <= 0) return;
    ctx.save();
    ctx.globalAlpha *= p;
    const ry = y + i * 96;
    drawRoundedRect(ctx, card.x + 40, ry, card.w - 80, 76, 18);
    ctx.fillStyle = "rgba(255,255,255,0.07)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(card.x + card.w - 76, ry + 38, 14, 0, Math.PI * 2);
    ctx.fillStyle = c.palette.accent;
    ctx.fill();
    ctx.font = `700 32px ${c.fontFamily}, sans-serif`;
    ctx.fillStyle = c.palette.ink;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(item) ? "rtl" : "ltr";
    ctx.fillText(item, brand.width / 2, ry + 38, card.w - 200);
    ctx.restore();
  });
};

const quoteCard: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 460);
  ctx.save();
  ctx.font = `700 140px Georgia, serif`;
  ctx.fillStyle = c.palette.accent;
  ctx.globalAlpha = 0.5;
  ctx.fillText("”", card.x + 50, card.y + 150);
  ctx.restore();
  const quote = str(c.props.quote ?? c.props.text ?? c.props.title);
  drawWrappedBlock(ctx, quote, brand.width / 2, card.y + 120, card.w - 120, 46, c.fontFamily, c.palette.ink, 1.35);
  const author = str(c.props.author ?? c.props.attribution);
  if (author) drawWrappedBlock(ctx, `— ${author}`, brand.width / 2, card.y + card.h - 80, card.w - 120, 30, c.fontFamily, c.palette.muted, 1.2);
};

const timeline: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const items = strings(c.props.items ?? c.props.events);
  const list = items.length > 0 ? items : ["past", "now", "next"];
  const card = drawStageCard(c, 520);
  const lineX = card.x + card.w - 90;
  const top = card.y + 70;
  const bottom = card.y + card.h - 70;
  const grow = easeOutCubic(c.localT / Math.min(1.0, Math.max(0.4, c.durationSec * 0.4)));
  ctx.fillStyle = "rgba(255,255,255,0.18)";
  ctx.fillRect(lineX, top, 4, (bottom - top) * grow);
  const n = Math.min(list.length, 5);
  for (let i = 0; i < n; i++) {
    const y = top + ((bottom - top) * i) / Math.max(1, n - 1);
    const p = easeOutCubic((c.localT - i * 0.18) / 0.35);
    if (p <= 0) continue;
    ctx.save();
    ctx.globalAlpha *= p;
    ctx.beginPath();
    ctx.arc(lineX + 2, y, 16, 0, Math.PI * 2);
    ctx.fillStyle = c.palette.accent;
    ctx.fill();
    ctx.font = `700 32px ${c.fontFamily}, sans-serif`;
    ctx.fillStyle = c.palette.ink;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(list[i]) ? "rtl" : "ltr";
    ctx.fillText(list[i], lineX - 40, y, card.w - 160);
    ctx.restore();
  }
};

const ctaCard: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const cx = brand.width / 2;
  const p = easeOutCubic(c.localT / 0.5);
  ctx.save();
  ctx.globalAlpha *= p;
  drawGlassCard(ctx, brand.safeZone.side, brand.height * 0.34, brand.width - brand.safeZone.side * 2, 360, brand, {
    glowColor: brand.colors.glowPrimary,
    bgColor: "rgba(8, 22, 38, 0.85)",
  });
  drawKicker(ctx, brand.channelHandle, cx, brand.height * 0.34 + 60, brand);
  drawWrappedBlock(
    ctx,
    str(c.props.title ?? c.props.headline, "تابع للمزيد"),
    cx,
    brand.height * 0.34 + 110,
    brand.width - brand.safeZone.side * 2 - 80,
    54,
    c.fontFamily,
    c.palette.ink,
    1.25
  );
  const sub = str(c.props.subtitle ?? c.props.subtext);
  if (sub) {
    drawWrappedBlock(ctx, sub, cx, brand.height * 0.34 + 250, brand.width - brand.safeZone.side * 2 - 80, 34, c.fontFamily, c.palette.muted, 1.25);
  }
  ctx.restore();
};

const emojiSlider: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 620);
  const question = str(c.props.question, "which one?");
  drawWrappedBlock(ctx, question, brand.width / 2, card.y + 44, card.w - 90, 40, c.fontFamily, c.palette.ink, 1.25);
  const options = [str(c.props.optionA, "A"), str(c.props.optionB, "B")];
  const emoji = str(c.props.sticker, "✈️");
  options.forEach((opt, i) => {
    const y = card.y + 190 + i * 170;
    const selected = Number(c.props.answerIndex ?? 1) === i;
    drawRoundedRect(ctx, card.x + 60, y, card.w - 120, 130, 26);
    ctx.fillStyle = selected
      ? "rgba(56, 189, 248, 0.28)"
      : "rgba(255,255,255,0.07)";
    ctx.fill();
    ctx.strokeStyle = selected ? c.palette.accent : "rgba(255,255,255,0.14)";
    ctx.lineWidth = 3;
    ctx.stroke();
    drawWrappedBlock(ctx, `${emoji} ${opt}`, brand.width / 2, y + 40, card.w - 180, 38, c.fontFamily, c.palette.ink, 1.2);
  });
  const answer = str(c.props.answer);
  if (answer) {
    const p = easeOutCubic((c.localT - c.durationSec * 0.45) / 0.4);
    if (p > 0) {
      ctx.save();
      ctx.globalAlpha *= p;
      drawWrappedBlock(ctx, `✓ ${answer}`, brand.width / 2, card.y + card.h - 90, card.w - 90, 34, c.fontFamily, c.palette.accent, 1.2);
      ctx.restore();
    }
  }
  const username = str(c.props.username);
  if (username) drawWrappedBlock(ctx, username, brand.width / 2, card.y + card.h + 20, card.w, 26, c.fontFamily, c.palette.muted, 1.2);
};

const genericHero: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const cx = brand.width / 2;
  const topY = 280;
  const title = str(c.props.title ?? c.props.headline ?? c.props.label);
  if (title) drawWrappedBlock(ctx, title, cx, topY, brand.width - brand.safeZone.side * 2, 78, c.fontFamily, c.palette.ink, 1.22);
  const orbY = 1040;
  const pulse = 1 + 0.04 * Math.sin(c.localT * 3);
  ctx.save();
  ctx.shadowColor = brand.colors.accent;
  ctx.shadowBlur = 45;
  ctx.beginPath();
  ctx.arc(cx, orbY, 175 * pulse, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(14, 165, 233, 0.16)";
  ctx.fill();
  ctx.lineWidth = 3;
  ctx.strokeStyle = brand.colors.accent;
  ctx.stroke();
  ctx.restore();
};

function backgroundGrid(c: SnippetDrawContext): void {
  const { ctx, brand } = c;
  const cell = 90;
  const drift = (c.localT * 12) % cell;
  ctx.save();
  ctx.strokeStyle = "rgba(255, 255, 255, 0.07)";
  ctx.lineWidth = 1;
  for (let x = -cell + drift; x < brand.width + cell; x += cell) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, brand.height);
    ctx.stroke();
  }
  for (let y = -cell + drift; y < brand.height + cell; y += cell) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(brand.width, y);
    ctx.stroke();
  }
  ctx.restore();
}

function bokehBackground(c: SnippetDrawContext): void {
  const { ctx, brand } = c;
  ctx.save();
  for (let i = 0; i < 18; i++) {
    const x = ((Math.sin(i * 12.9898) + 1) / 2) * brand.width;
    const y = ((Math.sin(i * 78.233) + 1) / 2) * brand.height;
    const r = 60 + ((i * 37) % 120);
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, "rgba(56, 189, 248, 0.10)");
    g.addColorStop(1, "rgba(56, 189, 248, 0)");
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  ctx.restore();
}

export const BACKGROUND_RENDERERS: Record<string, SnippetRenderer> = {
  "rve-grid-pulse": backgroundGrid,
  "rve-bokeh-circles": bokehBackground,
};

export const SNIPPET_REGISTRY: Record<string, SnippetRenderer> = {
  "rve-grid-pulse": backgroundGrid,
  "rve-bokeh-circles": bokehBackground,
  "core-donut-chart": donutChart,
  "rve-donut-chart": donutChart,
  "dataviz-donut-kpi": donutChart,
  "core-bar-chart": barChart,
  "rve-chart-animation": barChart,
  "rve-comparison-chart": comparisonChart,
  "core-stat-counter": statCounter,
  "rve-stat-counter": statCounter,
  "rve-circular-progress": statCounter,
  "core-progress-steps": stepsList,
  "rve-progress-steps": stepsList,
  "rve-animated-list": stepsList,
  "core-quote-highlight": quoteCard,
  "rve-quote-card": quoteCard,
  "core-timeline-era": timeline,
  "rve-timeline-era": timeline,
  "core-explainer-flow": stepsList,
  "core-funnel-chart": barChart,
  "rve-end-card": ctaCard,
  "stories-interactive-emoji-slider": emojiSlider,
  "rve-sound-wave": soundWave,
  "rve-chapter-title": genericHero,
  "rve-animated-text": genericHero,
};

export function resolveSnippetRenderer(snippetId: string): SnippetRenderer {
  const fn = SNIPPET_REGISTRY[snippetId];
  if (!fn) {
    throw new Error(
      `Snippet '${snippetId}' is not supported by the skia engine. ` +
        `Supported snippets: ${Object.keys(SNIPPET_REGISTRY).sort().join(", ")}. ` +
        `Add a renderer in viedit/src/skia/snippets.ts or use a supported snippet.`
    );
  }
  return fn;
}

export function isSnippetSupported(snippetId: string): boolean {
  return Boolean(SNIPPET_REGISTRY[snippetId]);
}

export function supportedSnippetIds(): string[] {
  return Object.keys(SNIPPET_REGISTRY).sort();
}

// The generated list in supportedSnippets.ts is the contract the Python
// catalog and plan validation rely on; keep it honest.
{
  const registryIds = supportedSnippetIds();
  const listed = [...SUPPORTED_SNIPPET_IDS].sort();
  const same = registryIds.length === listed.length && registryIds.every((id, i) => id === listed[i]);
  if (!same) {
    throw new Error(
      "skia/supportedSnippets.ts is stale. Regenerate it with `node scripts/generate-skia-supported.mjs` " +
        `(registry: ${registryIds.join(", ")}; listed: ${listed.join(", ")}).`
    );
  }
}
