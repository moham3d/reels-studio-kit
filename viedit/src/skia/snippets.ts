import alea from "alea";
import { scaleLinear } from "d3-scale";
import { area, curveCatmullRom, line } from "d3-shape";
import QRCode from "qrcode";
import rough from "roughjs";
import { createNoise2D } from "simplex-noise";
import { Path2D, type CanvasRenderingContext2D } from "skia-canvas";
import {
  canvasDraw,
  drawLucideIcon,
  drawSnippetBackdrop,
  fillRoundedRect,
  PALETTES,
  resolveAnchorPoint,
  resolveMotionTone,
  resolvePlacementBox,
  resolveSnippetPalette,
  type SnippetDrawContext,
  type SnippetPalette,
} from "./drawEngine.js";
import {
  clamp01,
  drawGlassCard,
  drawKicker,
  drawRoundedRect,
  drawWrappedBlock,
  easeOutBack,
  easeOutCubic,
  easeOutExpo,
  effectiveSkiaFontSize,
  fitTextToWidth,
  isRtlText,
  PLATE_BANDS,
  skiaFont,
} from "./layout.js";
import { SUPPORTED_SNIPPET_IDS } from "./supportedSnippets.js";
import { SNIPPET_V2_REGISTRY } from "./snippetsV2.js";

export { PALETTES, resolveSnippetPalette, type SnippetDrawContext, type SnippetPalette };
export type SnippetRenderer = (c: SnippetDrawContext) => void;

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
  const { brand, ctx } = c;
  const box = resolvePlacementBox(brand, height, c.placement ?? "center");
  if (c.props.backdrop) {
    drawSnippetBackdrop(ctx, box, c.props.backdrop);
  }
  return box;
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

function contrastInkAtPoint(
  ctx: SnippetDrawContext["ctx"],
  x: number,
  y: number,
  defaultDarkBg = true,
): {
  isDark: boolean;
  ink: string;
  sub: string;
  kicker: string;
  accent: string;
  track: string;
  rowBg: string;
} {
  let isDark = defaultDarkBg;
  try {
    const px = Math.max(0, Math.round(x));
    const py = Math.max(0, Math.round(y));
    const data = ctx.getImageData(px, py, 1, 1).data;
    const a = data[3] / 255;
    if (a >= 0.15) {
      const r = data[0];
      const g = data[1];
      const b = data[2];
      const lum = 0.299 * r + 0.587 * g + 0.114 * b;
      isDark = lum <= 150;
    }
  } catch {
    isDark = defaultDarkBg;
  }
  if (isDark) {
    return {
      isDark: true,
      ink: "#FFFFFF",
      sub: "#E2E8F0",
      kicker: "#60A5FA",
      accent: "#F87171",
      track: "rgba(255, 255, 255, 0.18)",
      rowBg: "rgba(255, 255, 255, 0.10)",
    };
  }
  return {
    isDark: false,
    ink: "#0F172A",
    sub: "#334155",
    kicker: "#1D4ED8",
    accent: "#DC2626",
    track: "rgba(15, 23, 42, 0.14)",
    rowBg: "rgba(15, 23, 42, 0.07)",
  };
}

function fitSingleLineFontSize(
  ctx: SnippetDrawContext["ctx"],
  text: string,
  startSize: number,
  maxWidth: number,
  weight = 700,
  minSize = 28,
): number {
  let size = startSize;
  while (size > minSize) {
    ctx.font = skiaFont(size, weight);
    if (ctx.measureText(text).width <= maxWidth) return size;
    size -= 4;
  }
  return minSize;
}

const donutChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const kicker = str(c.props.kicker);
  const labels = strings(c.props.labels);
  const labelRowsH = labels.length > 0 ? labels.length * 56 + 24 : 0;
  const card = drawStageCard(c, 580 + (kicker ? 76 : 0) + labelRowsH);
  const cx = brand.width / 2;
  let topOffset = 0;
  const cy = card.y + 235 + (kicker ? 72 : 0);
  const { ink: highContrastInk, sub: highContrastSub, kicker: highContrastKicker } = contrastInkAtPoint(ctx, cx, cy, true);
  if (kicker) {
    drawWrappedBlock(ctx, kicker, cx, card.y + 30, card.w - 72, 52, c.fontFamily, highContrastKicker, 1.2);
    topOffset = 72;
  }
  const segments = numbers(c.props.segments);
  const propValues = numbers(c.props.values);
  const rawSingle = Number(c.props.value);
  const hasSingle = c.props.value !== undefined && c.props.value !== null && Number.isFinite(rawSingle);
  let values: number[];
  if (segments.length > 0) {
    values = segments;
  } else if (propValues.length > 0) {
    values = propValues.length === 1 ? [propValues[0], Math.max(0, 100 - propValues[0])] : propValues;
  } else if (hasSingle) {
    values = [rawSingle, Math.max(0, 100 - rawSingle)];
  } else {
    values = [70, 30];
  }
  const colors = [c.palette.accent, c.palette.accent2, highContrastSub, highContrastInk];
  drawArcSegments(c, cx, cy, 155, values, colors);
  const top = Math.round(values[0]);
  const suffix = str(c.props.suffix) || "%";
  const centreText = `${top}${suffix}`;
  ctx.save();
  ctx.fillStyle = highContrastInk;
  const centreSize = fitSingleLineFontSize(ctx, centreText, 104, 236, 700, 34);
  ctx.font = skiaFont(centreSize, 700);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = "ltr";
  ctx.fillText(centreText, cx, cy, 240);
  ctx.restore();
  const title = str(c.props.title ?? c.props.label);
  if (title) {
    drawWrappedBlock(ctx, title, cx, card.y + 440 + topOffset, card.w - 72, 56, c.fontFamily, highContrastInk, 1.22);
  }
  labels.forEach((label, i) => {
    const ly = card.y + 540 + topOffset + i * 56;
    if (ly > card.y + card.h - 10) return;
    ctx.fillStyle = colors[i % colors.length];
    ctx.fillRect(card.x + 40, ly - 18, 26, 26);
    drawWrappedBlock(ctx, label, cx, ly - 24, card.w - 130, 48, c.fontFamily, highContrastSub, 1.2);
  });
};

const barChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const topOffset = (kicker ? 68 : 0) + (title ? 68 : 0);
  const card = drawStageCard(c, 580 + topOffset);
  const { ink: highContrastInk, sub: highContrastSub, kicker: highContrastKicker } = contrastInkAtPoint(
    ctx,
    brand.width / 2,
    card.y + 120,
    true,
  );
  const values = numbers(c.props.values ?? c.props.segments);
  const vals = values.length > 0 ? values : [40, 70, 55, 90];
  const labels = strings(c.props.labels ?? c.props.items);
  const max = Math.max(...vals, 1);
  const chartH = 300;
  const gap = 28;
  const barW = (card.w - 112 - gap * (vals.length - 1)) / vals.length;
  const baseLineY = card.y + 460 + topOffset;
  vals.forEach((v, i) => {
    const p = easeOutExpo((c.localT - i * 0.12) / Math.min(1.0, Math.max(0.3, c.durationSec * 0.5)));
    const bh = (v / max) * chartH * Math.max(0, p);
    const x = card.x + 56 + i * (barW + gap);
    const y = baseLineY - bh;
    drawRoundedRect(ctx, x, y, barW, bh, 12);
    ctx.fillStyle = i % 2 === 0 ? c.palette.accent : c.palette.accent2;
    ctx.fill();
    // Numeric value label above bar
    ctx.save();
    ctx.font = skiaFont(46, 700);
    ctx.fillStyle = highContrastInk;
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.direction = "ltr";
    ctx.fillText(String(Math.round(v)), x + barW / 2, y - 10);
    ctx.restore();
    if (labels[i]) {
      ctx.save();
      ctx.font = skiaFont(46, 600);
      ctx.fillStyle = highContrastSub;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.direction = isRtlText(labels[i]) ? "rtl" : "ltr";
      ctx.fillText(labels[i], x + barW / 2, baseLineY + 14, barW + gap - 6);
      ctx.restore();
    }
  });
  let yCur = card.y + 28;
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, brand.width / 2, yCur, card.w - 72, 52, c.fontFamily, highContrastKicker, 1.2) + 12;
  }
  if (title) drawWrappedBlock(ctx, title, brand.width / 2, yCur, card.w - 72, 56, c.fontFamily, highContrastInk, 1.2);
};

const bulletChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const values = numbers(c.props.values ?? c.props.segments);
  const vals = values.length > 0 ? values : [62, 40, 85];
  const labels = strings(c.props.labels ?? c.props.items);
  const max = Math.max(...vals, 100);
  const targetVal = Number.isFinite(Number(c.props.target)) ? Number(c.props.target) : Math.round(max * 0.8);
  const topOffset = (kicker ? 68 : 0) + (title ? 68 : 0);
  const rowH = 128;
  const card = drawStageCard(c, topOffset + 80 + vals.slice(0, 5).length * rowH);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + 120, true);
  let yCur = card.y + 28;
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, brand.width / 2, yCur, card.w - 72, 50, c.fontFamily, ui.kicker, 1.2) + 10;
  }
  if (title) {
    yCur = drawWrappedBlock(ctx, title, brand.width / 2, yCur, card.w - 72, 56, c.fontFamily, ui.ink, 1.2) + 24;
  }
  const trackX = card.x + 60;
  const trackW = card.w - 120;
  const targetFrac = Math.min(1, Math.max(0, targetVal / max));
  vals.slice(0, 5).forEach((v, i) => {
    const p = easeOutExpo((c.localT - i * 0.12) / Math.min(1.0, Math.max(0.3, c.durationSec * 0.5)));
    const rowY = yCur + i * rowH;
    const label = labels[i] ?? `Item ${i + 1}`;
    const isRtl = isRtlText(label);
    ctx.save();
    ctx.font = skiaFont(46, 600);
    ctx.fillStyle = ui.ink;
    ctx.textBaseline = "bottom";
    ctx.direction = isRtl ? "rtl" : "ltr";
    ctx.textAlign = isRtl ? "right" : "left";
    ctx.fillText(label, isRtl ? trackX + trackW : trackX, rowY + 40, trackW - 120);
    // Numeric value opposite the label
    ctx.font = skiaFont(46, 700);
    ctx.fillStyle = ui.sub;
    ctx.direction = "ltr";
    ctx.textAlign = isRtl ? "left" : "right";
    ctx.fillText(`${Math.round(v)}`, isRtl ? trackX : trackX + trackW, rowY + 40);
    ctx.restore();

    const barY = rowY + 52;
    const barH = 44;
    // Outer qualitative range track
    drawRoundedRect(ctx, trackX, barY, trackW, barH, 10);
    ctx.fillStyle = ui.track;
    ctx.fill();
    // Actual value bar
    const bw = Math.max(4, (v / max) * trackW * Math.max(0, p));
    const bx = isRtl ? trackX + trackW - bw : trackX;
    drawRoundedRect(ctx, bx, barY + 8, bw, barH - 16, 8);
    ctx.fillStyle = i % 2 === 0 ? ui.accent : ui.kicker;
    ctx.fill();
    // Target marker vertical line
    const tx = isRtl ? trackX + trackW - targetFrac * trackW : trackX + targetFrac * trackW;
    ctx.save();
    ctx.fillStyle = ui.ink;
    ctx.fillRect(tx - 3, barY - 6, 6, barH + 12);
    ctx.restore();
  });
};

const comparisonChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const topOffset = (kicker ? 68 : 0) + (title ? 74 : 0);
  const card = drawStageCard(c, 420 + topOffset);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + 120, true);
  const before = Number(c.props.beforeValue ?? 100);
  const after = Number(c.props.afterValue ?? 70);
  const max = Math.max(before, after, 1);
  const items = [
    { label: str(c.props.beforeLabel, "before"), value: before, color: ui.isDark ? "#475569" : "#64748B", accent: ui.isDark ? "#CBD5E1" : "#334155" },
    { label: str(c.props.afterLabel, "after"), value: after, color: "#B91C1C", accent: ui.accent },
  ];
  const isRtl = isRtlText(items[0].label) || isRtlText(items[1].label);
  let yCur = card.y + 28;
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, brand.width / 2, yCur, card.w - 72, 50, c.fontFamily, ui.kicker, 1.2) + 12;
  }
  if (title) {
    yCur = drawWrappedBlock(ctx, title, brand.width / 2, yCur, card.w - 72, 56, c.fontFamily, ui.ink, 1.2) + 26;
  }
  const gap = 28;
  const padX = 44;
  const colW = (card.w - padX * 2 - gap) / 2;
  const colH = 310;
  items.forEach((item, i) => {
    const p = easeOutExpo((c.localT - i * 0.14) / Math.min(1.0, Math.max(0.3, c.durationSec * 0.5)));
    const slot = isRtl ? 1 - i : i;
    const cx0 = card.x + padX + slot * (colW + gap);
    const cy0 = yCur;
    const center = cx0 + colW / 2;

    // Side-by-side card surface
    drawRoundedRect(ctx, cx0, cy0, colW, colH, 24);
    ctx.fillStyle = ui.rowBg;
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = i === 1 ? item.color : ui.track;
    ctx.stroke();

    // Top color bar inside card
    drawRoundedRect(ctx, cx0 + 20, cy0 + 18, colW - 40, 12, 6);
    ctx.fillStyle = item.color;
    ctx.fill();

    // Card label (>= 50px for >= 9.4px cap @ 390)
    ctx.save();
    ctx.font = skiaFont(50, 600);
    ctx.fillStyle = ui.ink;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(item.label) ? "rtl" : "ltr";
    ctx.fillText(item.label, center, cy0 + 84, colW - 36);

    // Big numeric value
    const valText = String(Math.round(item.value * Math.max(0, p)));
    const numSize = fitSingleLineFontSize(ctx, valText, 96, colW - 40, 700, 48);
    ctx.font = skiaFont(numSize, 700);
    ctx.fillStyle = i === 1 ? ui.accent : ui.ink;
    ctx.direction = "ltr";
    ctx.fillText(valText, center, cy0 + 178, colW - 36);
    ctx.restore();

    // Proportional bar at bottom of card (absolute 0..100 scale when values fit in 0..100)
    const scaleMax = max <= 100 ? 100 : max;
    const barTrackW = colW - 48;
    const barX = cx0 + 24;
    const barY = cy0 + colH - 54;
    drawRoundedRect(ctx, barX, barY, barTrackW, 24, 12);
    ctx.fillStyle = ui.track;
    ctx.fill();
    const fillW = Math.max(12, Math.min(1, Math.max(0, item.value / scaleMax)) * barTrackW * Math.max(0, p));
    drawRoundedRect(ctx, isRtl ? barX + barTrackW - fillW : barX, barY, fillW, 24, 12);
    ctx.fillStyle = item.color;
    ctx.fill();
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
  const kicker = str(c.props.kicker);
  const title = str(c.props.title ?? c.props.label);
  const subtitle = str(c.props.subtitle);
  const cardH = 480 + (kicker ? 76 : 0) + (subtitle ? 72 : 0);
  const card = drawStageCard(c, cardH);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + cardH / 2, true);
  const propValues = numbers(c.props.values);
  const metricNum = Number(str(c.props.metric).replace(/[^\d.-]/g, ""));
  const hasMetricNum = str(c.props.metric).trim() !== "" && Number.isFinite(metricNum);
  const target =
    c.props.value !== undefined && c.props.value !== null && Number.isFinite(Number(c.props.value))
      ? Number(c.props.value)
      : propValues.length > 0
        ? propValues[0]
        : hasMetricNum
          ? metricNum
          : 100;
  const p = easeOutExpo(c.localT / Math.min(1.6, Math.max(0.4, c.durationSec * 0.55)));
  const display = `${str(c.props.prefix)}${Math.round(target * p).toLocaleString("en-US")}${str(c.props.suffix)}`;
  let yCur = card.y + 34;
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, brand.width / 2, yCur, card.w - 72, 52, c.fontFamily, ui.kicker, 1.2) + 14;
  }
  if (title) {
    yCur = drawWrappedBlock(ctx, title, brand.width / 2, yCur, card.w - 72, 58, c.fontFamily, ui.ink, 1.2) + 18;
  }
  const numY = Math.max(yCur + 84, card.y + (kicker && title ? 280 : 225));
  ctx.save();
  const numSize = fitSingleLineFontSize(ctx, display, 140, card.w - 96, 700, 44);
  ctx.font = skiaFont(numSize, 700);
  ctx.fillStyle = ui.accent;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(display) ? "rtl" : "ltr";
  ctx.fillText(display, brand.width / 2, numY, card.w - 84);
  ctx.restore();
  if (subtitle) {
    drawWrappedBlock(ctx, subtitle, brand.width / 2, numY + 92, card.w - 72, 52, c.fontFamily, ui.sub, 1.25);
  }
};

const stepsList: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const items = strings(c.props.items ?? c.props.steps);
  const list = (items.length > 0 ? items : ["Step one", "Step two", "Step three"]).slice(0, 5);
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const topOffset = (kicker ? 70 : 0) + (title ? 74 : 0);
  const rowH = 114;
  const card = drawStageCard(c, 84 + topOffset + list.length * rowH);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + 120, true);
  let y = card.y + 28;
  if (kicker) {
    y = drawWrappedBlock(ctx, kicker, brand.width / 2, y, card.w - 72, 52, c.fontFamily, ui.kicker, 1.2) + 12;
  }
  if (title) {
    y = drawWrappedBlock(ctx, title, brand.width / 2, y, card.w - 72, 56, c.fontFamily, ui.ink, 1.2) + 22;
  }
  list.forEach((item, i) => {
    const p = easeOutCubic((c.localT - i * 0.16) / 0.4);
    if (p <= 0) return;
    ctx.save();
    ctx.globalAlpha *= p;
    const ry = y + i * rowH;
    const isRtl = isRtlText(item);
    drawRoundedRect(ctx, card.x + 40, ry, card.w - 80, 94, 20);
    ctx.fillStyle = ui.rowBg;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = ui.track;
    ctx.stroke();
    // Numbered step badge (dark blue fill for >= 4.5:1 contrast with white text)
    const badgeX = isRtl ? card.x + card.w - 96 : card.x + 96;
    const badgeY = ry + 47;
    ctx.beginPath();
    ctx.arc(badgeX, badgeY, 31, 0, Math.PI * 2);
    ctx.fillStyle = "#1D4ED8";
    ctx.fill();
    ctx.font = skiaFont(48, 700);
    ctx.fillStyle = "#FFFFFF";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(String(i + 1), badgeX, badgeY + 1);
    // Step text
    ctx.font = skiaFont(50, 600);
    ctx.fillStyle = ui.ink;
    ctx.textAlign = isRtl ? "right" : "left";
    ctx.textBaseline = "middle";
    ctx.direction = isRtl ? "rtl" : "ltr";
    const textX = isRtl ? card.x + card.w - 148 : card.x + 148;
    ctx.fillText(item, textX, badgeY, card.w - 212);
    ctx.restore();
  });
};

const funnelChart: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const items = strings(c.props.items ?? c.props.steps);
  const rawVals = numbers(c.props.values ?? c.props.segments);
  const list = (items.length > 0 ? items : ["Stage A", "Stage B", "Stage C"]).slice(0, 5);
  const vals = list.map((_, i) =>
    rawVals[i] !== undefined && Number.isFinite(rawVals[i]) ? Math.max(0, rawVals[i]) : Math.max(10, 100 - i * 25),
  );
  const maxVal = Math.max(...vals, 1);
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const topOffset = (kicker ? 66 : 0) + (title ? 72 : 0);
  const rowH = 108;
  const card = drawStageCard(c, 80 + topOffset + list.length * rowH);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + 120, true);
  let y = card.y + 28;
  if (kicker) {
    y = drawWrappedBlock(ctx, kicker, brand.width / 2, y, card.w - 72, 48, c.fontFamily, ui.kicker, 1.2) + 12;
  }
  if (title) {
    y = drawWrappedBlock(ctx, title, brand.width / 2, y, card.w - 72, 56, c.fontFamily, ui.ink, 1.2) + 22;
  }
  const cx = brand.width / 2;
  const maxW = card.w - 88;
  const minW = Math.round(maxW * 0.28);
  // All fills guarantee >= 4.5:1 contrast against #FFFFFF text
  const colors = ui.isDark
    ? ["#B91C1C", "#1D4ED8", "#0F766E", "#B45309", "#6D28D9"]
    : ["#B91C1C", "#1D4ED8", "#0F766E", "#B45309", "#6D28D9"];
  list.forEach((item, i) => {
    const p = easeOutExpo((c.localT - i * 0.14) / 0.5);
    if (p <= 0) return;
    const ry = y + i * rowH;
    const frac = vals[i] / maxVal;
    const bw = Math.max(minW, (minW + (maxW - minW) * frac) * p);
    ctx.save();
    drawRoundedRect(ctx, cx - bw / 2, ry, bw, 84, 16);
    ctx.fillStyle = colors[i % colors.length];
    ctx.fill();
    const labelText = rawVals.length > 0 ? `${item}  ${Math.round(vals[i])}` : item;
    ctx.font = skiaFont(46, 700);
    ctx.fillStyle = "#FFFFFF";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(item) ? "rtl" : "ltr";
    ctx.fillText(labelText, cx, ry + 42, Math.max(bw - 24, 80));
    ctx.restore();
  });
};

const explainerFlow: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const items = strings(c.props.items ?? c.props.steps);
  const list = (items.length > 0 ? items : ["First", "Second", "Third"]).slice(0, 4);
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const topOffset = (kicker ? 66 : 0) + (title ? 72 : 0);
  const boxH = 88;
  const arrowGap = 48;
  const card = drawStageCard(c, 80 + topOffset + list.length * (boxH + arrowGap) - arrowGap);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + 120, true);
  let y = card.y + 28;
  if (kicker) {
    y = drawWrappedBlock(ctx, kicker, brand.width / 2, y, card.w - 72, 48, c.fontFamily, ui.kicker, 1.2) + 12;
  }
  if (title) {
    y = drawWrappedBlock(ctx, title, brand.width / 2, y, card.w - 72, 56, c.fontFamily, ui.ink, 1.2) + 22;
  }
  const cx = brand.width / 2;
  const boxW = card.w - 100;
  list.forEach((item, i) => {
    const p = easeOutCubic((c.localT - i * 0.18) / 0.4);
    if (p <= 0) return;
    const ry = y + i * (boxH + arrowGap);
    ctx.save();
    ctx.globalAlpha *= p;
    drawRoundedRect(ctx, cx - boxW / 2, ry, boxW, boxH, 22);
    ctx.fillStyle = ui.rowBg;
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = i === list.length - 1 ? ui.accent : ui.kicker;
    ctx.stroke();
    ctx.font = skiaFont(50, 600);
    ctx.fillStyle = ui.ink;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(item) ? "rtl" : "ltr";
    ctx.fillText(item, cx, ry + boxH / 2, boxW - 56);
    if (i < list.length - 1) {
      const ay1 = ry + boxH + 4;
      const ay2 = ry + boxH + arrowGap - 6;
      ctx.strokeStyle = ui.accent;
      ctx.lineWidth = 5;
      ctx.beginPath();
      ctx.moveTo(cx, ay1);
      ctx.lineTo(cx, ay2 - 8);
      ctx.stroke();
      ctx.fillStyle = ui.accent;
      ctx.beginPath();
      ctx.moveTo(cx, ay2);
      ctx.lineTo(cx - 12, ay2 - 16);
      ctx.lineTo(cx + 12, ay2 - 16);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  });
};

const quoteCard: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const card = drawStageCard(c, 500);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + card.h / 2, true);
  ctx.save();
  ctx.font = `700 140px Georgia, serif`;
  ctx.fillStyle = ui.accent;
  ctx.globalAlpha = 0.55;
  ctx.fillText("“", card.x + 48, card.y + 130);
  ctx.restore();

  const rawTitle = str(c.props.title ?? c.props.text);
  const highlight = str(c.props.quote);
  const quoteBody = rawTitle || highlight;
  const sweep = easeOutExpo(c.localT / 0.6);
  const canInlineSweep = Boolean(highlight && quoteBody && quoteBody.includes(highlight));

  let yCur = card.y + 112;
  let inlineMatched = false;
  if (quoteBody) {
    if (canInlineSweep) {
      const maxW = Math.min(PLATE_BANDS.maxLineWidth, card.w - 110);
      const { lines, fontSize: fittedSize } = fitTextToWidth(ctx, quoteBody, {
        maxWidth: maxW,
        maxLines: 4,
        startFontSize: 56,
        minFontSize: 28,
        weight: 400,
      });
      const step = effectiveSkiaFontSize(fittedSize) * 1.32;
      const effSize = effectiveSkiaFontSize(fittedSize);
      const rtl = isRtlText(quoteBody);
      ctx.save();
      ctx.font = skiaFont(fittedSize, 400);
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.direction = rtl ? "rtl" : "ltr";
      lines.forEach((lineText, idx) => {
        const lineY = yCur + idx * step;
        const pos = lineText.indexOf(highlight);
        if (pos >= 0) {
          inlineMatched = true;
          const fullW = ctx.measureText(lineText).width;
          const beforeW = ctx.measureText(lineText.slice(0, pos)).width;
          const hlW = ctx.measureText(highlight).width;
          const padX = 6;
          const fullMarkW = hlW + padX * 2;
          const drawW = fullMarkW * Math.max(0.18, sweep);
          const hlLeft = rtl
            ? brand.width / 2 + fullW / 2 - beforeW - hlW
            : brand.width / 2 - fullW / 2 + beforeW;
          const markX = rtl ? hlLeft + hlW + padX - drawW : hlLeft - padX;
          const markH = effSize * 1.06;
          ctx.save();
          ctx.translate(markX + 0.07 * markH, lineY - 2);
          ctx.transform(1, 0, -0.14, 1, 0, 0);
          drawRoundedRect(ctx, 0, 0, drawW, markH, 4);
          ctx.fillStyle = ui.isDark ? "rgba(250, 204, 21, 0.34)" : "rgba(250, 204, 21, 0.62)";
          ctx.fill();
          ctx.restore();
        }
        ctx.save();
        ctx.fillStyle = ui.ink;
        ctx.shadowColor = "rgba(0, 0, 0, 0.65)";
        ctx.shadowBlur = 8;
        ctx.shadowOffsetY = 2;
        ctx.fillText(lineText, brand.width / 2, lineY);
        ctx.restore();
      });
      ctx.restore();
      yCur += lines.length * step + 22;
    } else {
      yCur = drawWrappedBlock(ctx, quoteBody, brand.width / 2, yCur, card.w - 110, 56, c.fontFamily, ui.ink, 1.32) + 22;
    }
  }
  const showHighlightBand = Boolean(rawTitle && highlight && highlight !== rawTitle && !inlineMatched);
  if (showHighlightBand) {
    // Diagonal chisel highlighter marker sweep callout row when highlightText is distinct from title
    const pillW = Math.min(card.w - 120, Math.max(240, highlight.length * 30 + 64));
    ctx.save();
    ctx.save();
    ctx.translate(brand.width / 2 - pillW / 2, yCur + 8);
    ctx.transform(1, 0, -0.14, 1, 0, 0);
    drawRoundedRect(ctx, 0, 0, pillW * Math.max(0.18, sweep), 58, 4);
    ctx.fillStyle = ui.isDark ? "rgba(250, 204, 21, 0.34)" : "rgba(250, 204, 21, 0.62)";
    ctx.fill();
    ctx.restore();
    ctx.font = skiaFont(50, 700);
    ctx.fillStyle = ui.ink;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(highlight) ? "rtl" : "ltr";
    ctx.fillText(highlight, brand.width / 2, yCur + 36, card.w - 140);
    ctx.restore();
    yCur += 94;
  }
  const author = str(c.props.subtitle ?? c.props.author ?? c.props.attribution);
  if (author) {
    drawWrappedBlock(ctx, `— ${author}`, brand.width / 2, Math.max(yCur, card.y + card.h - 96), card.w - 110, 52, c.fontFamily, ui.sub, 1.25);
  }
};

const timeline: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const items = strings(c.props.items ?? c.props.events);
  const list = items.length > 0 ? items : ["past", "now", "next"];
  const kicker = str(c.props.kicker);
  const title = str(c.props.title);
  const headerExtra = (kicker ? 66 : 0) + (title ? 76 : 0);
  const card = drawStageCard(c, 520 + headerExtra);
  const ui = contrastInkAtPoint(ctx, brand.width / 2, card.y + 120, true);
  let yCur = card.y + 28;
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, brand.width / 2, yCur, card.w - 72, 52, c.fontFamily, ui.kicker, 1.2) + 12;
  }
  if (title) {
    yCur = drawWrappedBlock(ctx, title, brand.width / 2, yCur, card.w - 72, 56, c.fontFamily, ui.ink, 1.2) + 28;
  }
  const lineX = card.x + card.w - 76;
  const top = Math.max(card.y + 90, yCur + 24);
  const bottom = card.y + card.h - 56;
  const grow = easeOutCubic(c.localT / Math.min(1.0, Math.max(0.4, c.durationSec * 0.4)));
  ctx.fillStyle = ui.track;
  ctx.fillRect(lineX, top, 5, (bottom - top) * grow);
  const n = Math.min(list.length, 5);
  for (let i = 0; i < n; i++) {
    const y = top + ((bottom - top) * i) / Math.max(1, n - 1);
    const p = easeOutCubic((c.localT - i * 0.18) / 0.35);
    if (p <= 0) continue;
    const rawItem = list[i];
    const parts = rawItem.includes("|") ? rawItem.split("|").map((s) => s.trim()) : null;
    ctx.save();
    ctx.globalAlpha *= p;
    ctx.beginPath();
    ctx.arc(lineX + 2, y, 16, 0, Math.PI * 2);
    ctx.fillStyle = ui.accent;
    ctx.fill();
    if (parts && parts.length >= 2) {
      const year = parts[0];
      const evt = parts.slice(1).join(" · ");
      ctx.font = skiaFont(50, 700);
      ctx.fillStyle = ui.kicker;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.direction = "ltr";
      ctx.fillText(year, lineX - 34, y, 200);
      const yearW = Math.min(200, ctx.measureText(year).width);
      ctx.font = skiaFont(50, 600);
      ctx.fillStyle = ui.ink;
      ctx.textAlign = "right";
      ctx.direction = isRtlText(evt) ? "rtl" : "ltr";
      ctx.fillText(evt, lineX - 54 - yearW, y, card.w - 170 - yearW);
    } else {
      ctx.font = skiaFont(50, 600);
      ctx.fillStyle = ui.ink;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.direction = isRtlText(rawItem) ? "rtl" : "ltr";
      ctx.fillText(rawItem, lineX - 36, y, card.w - 140);
    }
    ctx.restore();
  }
};

const ctaCard: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const cx = brand.width / 2;
  const p = easeOutCubic(c.localT / 0.5);
  const ui = contrastInkAtPoint(ctx, cx, brand.height * 0.48, true);
  ctx.save();
  ctx.globalAlpha *= p;
  const hasExplicitHandle = "handle" in c.props && c.props.handle !== undefined;
  const handleText = hasExplicitHandle ? str(c.props.handle, "").trim() : brand.channelHandle.trim();
  const baseY = brand.height * 0.34;
  if (handleText) {
    ctx.save();
    ctx.font = skiaFont(50, 700);
    ctx.fillStyle = ui.kicker;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = "ltr";
    ctx.fillText(handleText.toUpperCase(), cx, baseY + 60);
    ctx.restore();
  }
  let yCur = drawWrappedBlock(
    ctx,
    str(c.props.title ?? c.props.headline, "Follow for more"),
    cx,
    baseY + 110,
    brand.width - brand.safeZone.side * 2 - 80,
    62,
    c.fontFamily,
    ui.ink,
    1.25
  ) + 28;
  const sub = str(c.props.subtitle ?? c.props.subtext);
  if (sub) {
    yCur = drawWrappedBlock(
      ctx,
      sub,
      cx,
      yCur,
      brand.width - brand.safeZone.side * 2 - 80,
      52,
      c.fontFamily,
      ui.sub,
      1.25
    ) + 34;
  }
  // Visible rounded CTA pill button (deep red fill >= 6.4:1 with white text)
  const pillW = 380;
  const pillH = 90;
  drawRoundedRect(ctx, cx - pillW / 2, yCur, pillW, pillH, 45);
  ctx.fillStyle = "#B91C1C";
  ctx.fill();
  ctx.font = skiaFont(50, 700);
  ctx.fillStyle = "#FFFFFF";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(str(c.props.title)) ? "rtl" : "ltr";
  ctx.fillText(str(c.props.ctaLabel, "FOLLOW"), cx, yCur + pillH / 2);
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

const editorialCover: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const cx = brand.width / 2;
  const pad = brand.safeZone.side;
  const maxW = brand.width - pad * 2;
  const ui = contrastInkAtPoint(ctx, cx, brand.height * 0.45, true);
  // Top masthead rule
  ctx.save();
  ctx.fillStyle = ui.accent;
  ctx.fillRect(pad, 240, maxW, 8);
  let yCur = 286;
  const kicker = str(c.props.kicker);
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, cx, yCur, maxW, 50, c.fontFamily, ui.kicker, 1.2) + 28;
  }
  const title = str(c.props.title ?? c.props.headline ?? c.props.label);
  if (title) {
    yCur = drawWrappedBlock(ctx, title, cx, yCur, maxW, 88, c.fontFamily, ui.ink, 1.18) + 26;
  }
  const metric = str(c.props.metric);
  if (metric) {
    yCur = drawWrappedBlock(ctx, metric, cx, yCur, maxW, 76, c.fontFamily, ui.accent, 1.15) + 24;
  }
  const subtitle = str(c.props.subtitle);
  if (subtitle) {
    yCur = drawWrappedBlock(ctx, subtitle, cx, yCur, maxW, 54, c.fontFamily, ui.sub, 1.25) + 32;
  }
  // Bottom masthead rule
  ctx.fillStyle = ui.track;
  ctx.fillRect(pad, yCur + 12, maxW, 4);
  ctx.restore();
};

const chapterTitle: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const cx = brand.width / 2;
  const pad = brand.safeZone.side;
  const maxW = brand.width - pad * 2;
  const ui = contrastInkAtPoint(ctx, cx, brand.height * 0.45, true);
  let yCur = 460;
  ctx.save();
  const kicker = str(c.props.kicker);
  if (kicker) {
    ctx.font = skiaFont(48, 700);
    const kw = Math.min(maxW - 40, ctx.measureText(kicker).width + 72);
    drawRoundedRect(ctx, cx - kw / 2, yCur, kw, 76, 38);
    ctx.fillStyle = "#1D4ED8";
    ctx.fill();
    ctx.fillStyle = "#FFFFFF";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(kicker) ? "rtl" : "ltr";
    ctx.fillText(kicker, cx, yCur + 35, maxW - 80);
    yCur += 108;
  }
  const title = str(c.props.title ?? c.props.headline ?? c.props.label);
  if (title) {
    yCur = drawWrappedBlock(ctx, title, cx, yCur, maxW, 82, c.fontFamily, ui.ink, 1.2) + 24;
  }
  // Short centered accent divider
  ctx.fillStyle = ui.accent;
  ctx.fillRect(cx - 110, yCur, 220, 8);
  yCur += 36;
  const metric = str(c.props.metric);
  if (metric) {
    yCur = drawWrappedBlock(ctx, metric, cx, yCur, maxW, 68, c.fontFamily, ui.accent, 1.15) + 18;
  }
  const subtitle = str(c.props.subtitle);
  if (subtitle) {
    drawWrappedBlock(ctx, subtitle, cx, yCur, maxW, 54, c.fontFamily, ui.sub, 1.25);
  }
  ctx.restore();
};

const lowerThird: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const pad = brand.safeZone.side;
  const boxW = brand.width - pad * 2;
  const title = str(c.props.title ?? c.props.headline ?? c.props.label);
  const subtitle = str(c.props.subtitle);
  const kicker = str(c.props.kicker);
  const metric = str(c.props.metric);
  const isRtl = isRtlText(title || subtitle || kicker);
  const boxH = 110 + (kicker ? 56 : 0) + (subtitle ? 64 : 0) + (metric ? 56 : 0);
  const boxX = pad;
  const boxY = Math.round(brand.height * 0.72) - Math.round(boxH / 2);
  const ui = contrastInkAtPoint(ctx, boxX + boxW / 2, boxY + boxH / 2, true);

  ctx.save();
  drawRoundedRect(ctx, boxX, boxY, boxW, boxH, 18);
  ctx.fillStyle = ui.isDark ? "rgba(15, 23, 42, 0.86)" : "rgba(255, 255, 255, 0.90)";
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = ui.track;
  ctx.stroke();

  // Thick vertical accent bar on leading edge
  const barW = 14;
  const barX = isRtl ? boxX + boxW - barW : boxX;
  drawRoundedRect(ctx, barX, boxY, barW, boxH, 6);
  ctx.fillStyle = ui.accent;
  ctx.fill();

  const textX = isRtl ? boxX + boxW - 44 : boxX + 44;
  const maxTextW = boxW - 88;
  ctx.textAlign = isRtl ? "right" : "left";
  ctx.textBaseline = "top";
  let yCur = boxY + 26;
  if (kicker) {
    ctx.font = skiaFont(48, 700);
    ctx.fillStyle = ui.kicker;
    ctx.direction = isRtlText(kicker) ? "rtl" : "ltr";
    ctx.fillText(kicker, textX, yCur, maxTextW);
    yCur += 58;
  }
  if (title) {
    ctx.font = skiaFont(60, 700);
    ctx.fillStyle = ui.ink;
    ctx.direction = isRtlText(title) ? "rtl" : "ltr";
    ctx.fillText(title, textX, yCur, maxTextW);
    yCur += 74;
  }
  if (metric) {
    ctx.font = skiaFont(50, 700);
    ctx.fillStyle = ui.accent;
    ctx.direction = isRtlText(metric) ? "rtl" : "ltr";
    ctx.fillText(metric, textX, yCur, maxTextW);
    yCur += 58;
  }
  if (subtitle) {
    ctx.font = skiaFont(50, 500);
    ctx.fillStyle = ui.sub;
    ctx.direction = isRtlText(subtitle) ? "rtl" : "ltr";
    ctx.fillText(subtitle, textX, yCur, maxTextW);
  }
  ctx.restore();
};

const genericHero: SnippetRenderer = (c) => {
  const { ctx, brand } = c;
  const cx = brand.width / 2;
  const maxW = brand.width - brand.safeZone.side * 2;
  const ui = contrastInkAtPoint(ctx, cx, 420, true);
  let yCur = 250;
  const kicker = str(c.props.kicker);
  if (kicker) {
    yCur = drawWrappedBlock(ctx, kicker, cx, yCur, maxW, 54, c.fontFamily, ui.kicker, 1.2) + 20;
  }
  const title = str(c.props.title ?? c.props.headline ?? c.props.label);
  if (title) {
    yCur = drawWrappedBlock(ctx, title, cx, yCur, maxW, 82, c.fontFamily, ui.ink, 1.22) + 20;
  }
  const metric = str(c.props.metric);
  if (metric) {
    yCur = drawWrappedBlock(ctx, metric, cx, yCur, maxW, 74, c.fontFamily, ui.accent, 1.15) + 18;
  }
  const subtitle = str(c.props.subtitle);
  if (subtitle) {
    drawWrappedBlock(ctx, subtitle, cx, yCur, maxW, 56, c.fontFamily, ui.sub, 1.25);
  }
};

function backgroundGrid(c: SnippetDrawContext): void {
  const { ctx, brand } = c;
  const cell = 90;
  const drift = (c.localT * 12) % cell;
  // Derive stroke strictly from actual rendered canvas luminance so default
  // dark scenes (where Zod defaults theme="editorial") stay clearly visible.
  const ui = contrastInkAtPoint(ctx, brand.width / 2, brand.height / 2, true);
  ctx.save();
  ctx.strokeStyle = ui.isDark
    ? "rgba(148, 163, 184, 0.48)"
    : "rgba(15, 23, 42, 0.30)";
  ctx.lineWidth = 2.5;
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
  const title = str(c.props.title);
  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, 160, brand.width - 140, 52, c.fontFamily, ui.ink, 1.2);
  }
  ctx.restore();
}

function bokehBackground(c: SnippetDrawContext): void {
  const { ctx, brand } = c;
  const theme = str(c.props.theme ?? c.props.palette).toLowerCase();
  const isEditorial = theme === "editorial" || theme === "light";
  const ui = contrastInkAtPoint(ctx, brand.width / 2, brand.height / 2, !isEditorial);
  ctx.save();
  for (let i = 0; i < 18; i++) {
    const x = ((Math.sin(i * 12.9898) + 1) / 2) * brand.width;
    const y = ((Math.sin(i * 78.233) + 1) / 2) * brand.height;
    const r = 70 + ((i * 37) % 130);
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    if (isEditorial) {
      const rgb = i % 2 === 0 ? "217, 119, 6" : "29, 78, 216";
      g.addColorStop(0, `rgba(${rgb}, 0.24)`);
      g.addColorStop(1, `rgba(${rgb}, 0)`);
    } else if (ui.isDark) {
      const rgb = i % 2 === 0 ? "56, 189, 248" : "244, 114, 182";
      g.addColorStop(0, `rgba(${rgb}, 0.20)`);
      g.addColorStop(1, `rgba(${rgb}, 0)`);
    } else {
      const rgb = i % 2 === 0 ? "30, 64, 175" : "180, 83, 9";
      g.addColorStop(0, `rgba(${rgb}, 0.20)`);
      g.addColorStop(1, `rgba(${rgb}, 0)`);
    }
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  ctx.restore();
}

export const BACKGROUND_RENDERERS: Record<string, SnippetRenderer> = {
  "rve-grid-pulse": backgroundGrid,
  "rve-bokeh-circles": bokehBackground,
};

export function lineAreaChart(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT, durationSec } = c;
  const box = drawStageCard(c, 580);
  const title = str(props.title, "Trend");
  const kicker = str(props.kicker, "DATA TREND");
  drawKicker(ctx, kicker, box.x + box.w / 2, box.y + 44, brand);
  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 72, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const vals = numbers(props.values);
  const data = vals.length >= 2 ? vals : [18, 32, 28, 54, 48, 86, 94];
  const minV = Math.min(...data);
  const maxV = Math.max(...data, minV + 1);

  const padX = 64;
  const plotX = box.x + padX;
  const plotW = box.w - padX * 2;
  const plotY = box.y + 185;
  const plotH = 310;

  const xScale = scaleLinear().domain([0, data.length - 1]).range([plotX, plotX + plotW]);
  const yScale = scaleLinear().domain([minV * 0.85, maxV * 1.05]).range([plotY + plotH, plotY]);

  const pts: Array<[number, number]> = data.map((v, i) => [xScale(i), yScale(v)]);
  const lineGen = line<[number, number]>().curve(curveCatmullRom.alpha(0.5));
  const areaGen = area<[number, number]>()
    .x((d) => d[0])
    .y0(plotY + plotH)
    .y1((d) => d[1])
    .curve(curveCatmullRom.alpha(0.5));

  const lineD = lineGen(pts) ?? "";
  const areaD = areaGen(pts) ?? "";

  const prog = easeOutCubic(localT / Math.min(1.4, Math.max(0.4, durationSec * 0.55)));
  ctx.save();
  ctx.beginPath();
  ctx.rect(plotX - 10, plotY - 20, (plotW + 20) * prog, plotH + 40);
  ctx.clip();

  const grad = ctx.createLinearGradient(0, plotY, 0, plotY + plotH);
  grad.addColorStop(0, `${palette.accent}55`);
  grad.addColorStop(1, `${palette.accent}00`);
  ctx.fillStyle = grad;
  ctx.fill(new Path2D(areaD));

  ctx.shadowColor = palette.accent;
  ctx.shadowBlur = 18;
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 5;
  ctx.stroke(new Path2D(lineD));
  ctx.restore();

  // Peak dot
  if (prog > 0.85) {
    const last = pts[pts.length - 1];
    ctx.save();
    ctx.beginPath();
    ctx.arc(last[0], last[1], 9, 0, Math.PI * 2);
    ctx.fillStyle = palette.ink;
    ctx.fill();
    ctx.lineWidth = 4;
    ctx.strokeStyle = palette.accent;
    ctx.stroke();
    ctx.restore();
  }
}

function roughCallout(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT, durationSec } = c;
  const box = drawStageCard(c, 420);
  const kicker = str(props.kicker, "NOTE");
  const text = str(props.quote ?? props.title, "Key insight highlighted");
  drawKicker(ctx, kicker, box.x + box.w / 2, box.y + 46, brand);

  const gen = (rough as unknown as { generator: () => any }).generator();
  const rect = gen.rectangle(box.x + 38, box.y + 84, box.w - 76, box.h - 122, {
    roughness: 2.2,
    bowing: 1.8,
    stroke: palette.accent,
    strokeWidth: 3.2,
    seed: 42,
  });
  const prog = easeOutCubic(localT / Math.min(0.9, Math.max(0.3, durationSec * 0.4)));
  ctx.save();
  ctx.globalAlpha = prog;
  for (const op of gen.toPaths(rect)) {
    ctx.strokeStyle = op.stroke || palette.accent;
    ctx.lineWidth = op.strokeWidth || 3;
    ctx.stroke(new Path2D(op.d));
  }
  drawWrappedBlock(
    ctx,
    text,
    box.x + box.w / 2,
    box.y + 130,
    box.w - 140,
    46,
    c.fontFamily,
    palette.ink,
    1.32
  );
  ctx.restore();
}

function extractSvgPaths(svgStr: string): string[] {
  const paths: string[] = [];
  const dRe = /\sd="([^"]+)"/g;
  let m: RegExpExecArray | null;
  while ((m = dRe.exec(svgStr)) !== null) {
    paths.push(m[1]);
  }
  return paths;
}

function iconGrid(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const items = strings(props.items);
  const labels = items.length > 0 ? items.slice(0, 4) : ["Speed", "Clarity", "Consistency", "Scale"];
  const iconNames = strings(props.icons);
  const defaultIcons = ["Zap", "Sparkles", "ShieldCheck", "Rocket"];

  const box = drawStageCard(c, 160 + Math.ceil(labels.length / 2) * 190);
  const title = str(props.title, "Highlights");
  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 36, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const cols = 2;
  const gap = 24;
  const cellW = (box.w - 64 - gap) / cols;
  const cellH = 165;
  const startY = box.y + 125;

  labels.forEach((label, idx) => {
    const p = easeOutCubic((localT - idx * 0.14) / 0.35);
    if (p <= 0) return;
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const cx = box.x + 32 + col * (cellW + gap);
    const cy = startY + row * (cellH + gap);

    ctx.save();
    ctx.globalAlpha = p;

    const iconKey = iconNames[idx] || defaultIcons[idx % defaultIcons.length];
    drawLucideIcon(ctx, iconKey, cx + cellW / 2, cy + 48, 44, palette.accent, 2);

    drawWrappedBlock(ctx, label, cx + cellW / 2, cy + 94, cellW - 24, 28, c.fontFamily, palette.ink, 1.2);
    ctx.restore();
  });
}

function starfieldParticles(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const rng = alea("taaraf-starfield");
  const noise2D = createNoise2D(rng);
  const count = Math.min(80, Math.max(20, Number(props.count ?? 55)));

  ctx.save();
  for (let i = 0; i < count; i++) {
    const bx = rng() * brand.width;
    const by = rng() * brand.height;
    const r = 1.5 + rng() * 3.5;
    const n = noise2D(i * 0.37, localT * 0.45);
    const x = bx + n * 28;
    const y = (by - localT * (14 + (i % 5) * 6) + brand.height * 4) % brand.height;
    ctx.globalAlpha = 0.25 + 0.55 * (0.5 + 0.5 * Math.sin(localT * 2 + i));
    ctx.fillStyle = i % 4 === 0 ? palette.accent : palette.ink;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();

  const title = str(props.title);
  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, brand.height * 0.38, brand.width - 140, 58, c.fontFamily, palette.ink, 1.22);
  }
}

function qrCta(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette } = c;
  const box = drawStageCard(c, 500);
  const title = str(props.title, "Scan to Continue");
  const url = str(props.url, "https://co.undo.it/reels");

  const hasExplicitHandle = "handle" in props && props.handle !== undefined;
  const handleText = hasExplicitHandle ? str(props.handle, "").trim() : brand.channelHandle.trim();
  if (handleText) {
    drawKicker(ctx, handleText, box.x + box.w / 2, box.y + 44, brand);
  }
  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 78, box.w - 80, 42, c.fontFamily, palette.ink, 1.22);

  const qr = QRCode.create(url, { errorCorrectionLevel: "M" });
  const size = qr.modules.size;
  const qrPx = 240;
  const cell = qrPx / size;
  const qx = box.x + box.w / 2 - qrPx / 2;
  const qy = box.y + 185;

  drawGlassCard(ctx, qx - 18, qy - 18, qrPx + 36, qrPx + 36, brand, {
    bgColor: "#FFFFFF",
    borderColor: palette.accent,
    radius: 18,
  });
  ctx.fillStyle = "#02060D";
  for (let r = 0; r < size; r++) {
    for (let col = 0; col < size; col++) {
      if (qr.modules.get(r, col)) {
        ctx.fillRect(qx + col * cell, qy + r * cell, Math.ceil(cell), Math.ceil(cell));
      }
    }
  }
}

function mindMap(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const box = drawStageCard(c, 740);
  const centerLabel = str(props.center ?? props.title, "Core Idea");
  const rawItems = strings(props.items);
  const nodes = rawItems.length > 0 ? rawItems.slice(0, 6) : ["Speed", "Clarity", "Reach", "Retention", "Impact"];
  const icons = strings(props.icons);

  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2 + 12;
  const radius = Math.min(box.w, box.h) * 0.34;

  const tone = resolveMotionTone(props);
  // Branches + outer nodes (staggered follow-through + overshoot settle)
  nodes.forEach((label, i) => {
    const raw = clamp01((localT - i * tone.staggerSec) / tone.enterSec);
    if (raw <= 0) return;
    const p = easeOutBack(raw, 1.35);
    const alpha = easeOutCubic(raw);
    const angle = -Math.PI / 2 + (i / nodes.length) * Math.PI * 2;
    const nx = cx + Math.cos(angle) * radius * p;
    const ny = cy + Math.sin(angle) * radius * p;

    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    const ctrlX = (cx + nx) / 2 + Math.cos(angle + Math.PI / 2) * 26;
    const ctrlY = (cy + ny) / 2 + Math.sin(angle + Math.PI / 2) * 26;
    ctx.quadraticCurveTo(ctrlX, ctrlY, nx, ny);
    ctx.strokeStyle = i % 2 === 0 ? palette.accent : palette.accent2;
    ctx.lineWidth = 4;
    ctx.stroke();

    const pillW = 190;
    const pillH = 74;
    fillRoundedRect(ctx, nx - pillW / 2, ny - pillH / 2, pillW, pillH, 20, brand.colors.cardBg, i % 2 === 0 ? palette.accent : palette.accent2, 2);
    if (icons[i]) {
      drawLucideIcon(ctx, icons[i], nx - pillW / 2 + 30, ny, 28, palette.accent, 2);
      drawWrappedBlock(ctx, label, nx + 14, ny - 14, pillW - 56, 26, c.fontFamily, palette.ink, 1.15);
    } else {
      drawWrappedBlock(ctx, label, nx, ny - 14, pillW - 24, 26, c.fontFamily, palette.ink, 1.15);
    }
    ctx.restore();
  });

  // Center hub
  const hubP = easeOutCubic(localT / 0.35);
  ctx.save();
  ctx.globalAlpha = hubP;
  ctx.beginPath();
  ctx.arc(cx, cy, 86 * (0.85 + 0.15 * hubP), 0, Math.PI * 2);
  ctx.fillStyle = palette.paper;
  ctx.fill();
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 5;
  ctx.stroke();
  drawWrappedBlock(ctx, centerLabel, cx, cy - 18, 148, 30, c.fontFamily, palette.ink, 1.15);
  ctx.restore();
}

function vennDiagram(c: SnippetDrawContext): void {
  const { ctx, props, palette, localT } = c;
  const box = drawStageCard(c, 640);
  const title = str(props.title, "Where They Meet");
  const items = strings(props.items);
  const labels = items.length >= 2 ? items.slice(0, 3) : ["Data", "Story", "Design"];
  const centerText = str(props.center ?? props.insight, "Viral Reel");

  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 34, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2 + 40;
  const r = 155;
  const p = easeOutCubic(localT / 0.55);

  const offsets =
    labels.length === 3
      ? [
          { dx: -95, dy: -45, col: palette.accent },
          { dx: 95, dy: -45, col: palette.accent2 },
          { dx: 0, dy: 95, col: palette.muted },
        ]
      : [
          { dx: -105, dy: 0, col: palette.accent },
          { dx: 105, dy: 0, col: palette.accent2 },
        ];

  offsets.forEach((o, i) => {
    const x = cx + o.dx * p;
    const y = cy + o.dy * p;
    ctx.save();
    ctx.globalAlpha = 0.24 * p;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = o.col;
    ctx.fill();
    ctx.globalAlpha = 0.9 * p;
    ctx.strokeStyle = o.col;
    ctx.lineWidth = 4;
    ctx.stroke();
    const labelY = o.dy < 0 ? y - 62 : o.dy > 0 ? y + 48 : y - 16;
    const labelX = o.dx < 0 ? x - 35 : o.dx > 0 ? x + 35 : x;
    drawWrappedBlock(ctx, labels[i], labelX, labelY, 170, 30, c.fontFamily, palette.ink, 1.15);
    ctx.restore();
  });

  if (p > 0.4) {
    ctx.save();
    ctx.globalAlpha = easeOutCubic((p - 0.4) / 0.6);
    fillRoundedRect(ctx, cx - 105, cy - 28, 210, 56, 28, palette.paper, palette.accent, 2.5);
    drawWrappedBlock(ctx, centerText, cx, cy - 15, 188, 28, c.fontFamily, palette.ink, 1.1);
    ctx.restore();
  }
}

function cycleLoop(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const box = drawStageCard(c, 700);
  const title = str(props.title, "Feedback Loop");
  const raw = strings(props.items);
  const steps = raw.length >= 3 ? raw.slice(0, 5) : ["Hook", "Value", "Retention", "Share"];

  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 34, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2 + 30;
  const r = 215;

  // Ring track
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.strokeStyle = `${palette.accent}44`;
  ctx.lineWidth = 6;
  ctx.setLineDash([12, 10]);
  ctx.stroke();
  ctx.restore();

  steps.forEach((label, i) => {
    const p = easeOutCubic((localT - i * 0.14) / 0.35);
    if (p <= 0) return;
    const a = -Math.PI / 2 + (i / steps.length) * Math.PI * 2;
    const nextA = -Math.PI / 2 + ((i + 1) / steps.length) * Math.PI * 2;
    const nx = cx + Math.cos(a) * r;
    const ny = cy + Math.sin(a) * r;

    // Curved arc arrow toward next node
    ctx.save();
    ctx.globalAlpha = p;
    ctx.beginPath();
    ctx.arc(cx, cy, r, a + 0.28, a + (nextA - a) * 0.72);
    ctx.strokeStyle = palette.accent;
    ctx.lineWidth = 5;
    ctx.stroke();

    const cardW = 195;
    const cardH = 74;
    fillRoundedRect(ctx, nx - cardW / 2, ny - cardH / 2, cardW, cardH, 20, brand.colors.cardBg, palette.accent, 2.5);
    drawWrappedBlock(ctx, `${i + 1}. ${label}`, nx, ny - 15, cardW - 24, 28, c.fontFamily, palette.ink, 1.15);
    ctx.restore();
  });
}

function gaugeMeter(c: SnippetDrawContext): void {
  const { ctx, props, palette, localT, durationSec } = c;
  const box = drawStageCard(c, 540);
  const title = str(props.title, "Performance Score");
  const value = Math.max(0, Math.min(100, Number(props.value ?? 84)));
  const suffix = str(props.suffix, "%");
  const label = str(props.subtitle ?? props.kicker, "Above target");

  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 36, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const cx = box.x + box.w / 2;
  const cy = box.y + 350;
  const r = 210;
  const raw = clamp01(localT / Math.min(1.1, durationSec * 0.6));
  const p = easeOutBack(raw, 1.25);
  const countP = easeOutExpo(raw);

  // Background track
  ctx.save();
  ctx.lineWidth = 34;
  ctx.lineCap = "round";
  ctx.strokeStyle = "rgba(255,255,255,0.12)";
  ctx.beginPath();
  ctx.arc(cx, cy, r, Math.PI, Math.PI * 2);
  ctx.stroke();

  // Value arc
  const endAngle = Math.PI + (value / 100) * Math.PI * p;
  ctx.strokeStyle = value >= 70 ? palette.accent : palette.accent2;
  ctx.beginPath();
  ctx.arc(cx, cy, r, Math.PI, endAngle);
  ctx.stroke();

  // Needle
  const nx = cx + Math.cos(endAngle) * (r - 36);
  const ny = cy + Math.sin(endAngle) * (r - 36);
  ctx.beginPath();
  ctx.moveTo(cx, cy);
  ctx.lineTo(nx, ny);
  ctx.strokeStyle = palette.ink;
  ctx.lineWidth = 7;
  ctx.stroke();

  ctx.beginPath();
  ctx.arc(cx, cy, 16, 0, Math.PI * 2);
  ctx.fillStyle = palette.accent;
  ctx.fill();

  ctx.fillStyle = palette.ink;
  ctx.font = skiaFont(76, 400);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(`${Math.round(value * countP)}${suffix}`, cx, cy + 64);

  drawWrappedBlock(ctx, label, cx, cy + 122, box.w - 100, 32, c.fontFamily, palette.muted, 1.2);
  ctx.restore();
}

function anatomyCallout(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const box = drawStageCard(c, 680);
  const title = str(props.title, "Key Components");
  const iconName = str(props.icon, "Brain");
  const raw = strings(props.items);
  const labels = raw.length >= 2 ? raw.slice(0, 4) : ["Signal", "Filter", "Memory", "Output"];

  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 34, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2 + 24;

  // Focal hub
  const hubP = easeOutCubic(localT / 0.35);
  ctx.save();
  ctx.globalAlpha = hubP;
  ctx.beginPath();
  ctx.arc(cx, cy, 108, 0, Math.PI * 2);
  ctx.fillStyle = `${palette.accent}22`;
  ctx.fill();
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 4;
  ctx.stroke();
  drawLucideIcon(ctx, iconName, cx, cy, 96, palette.accent, 2);
  ctx.restore();

  const anchors = [
    { ax: cx - 86, ay: cy - 60, lx: box.x + 36, ly: cy - 155, align: "left" as const },
    { ax: cx + 86, ay: cy - 60, lx: box.x + box.w - 36, ly: cy - 155, align: "right" as const },
    { ax: cx - 86, ay: cy + 60, lx: box.x + 36, ly: cy + 155, align: "left" as const },
    { ax: cx + 86, ay: cy + 60, lx: box.x + box.w - 36, ly: cy + 155, align: "right" as const },
  ];

  labels.forEach((label, i) => {
    const a = anchors[i];
    const p = easeOutCubic((localT - i * 0.12) / 0.35);
    if (p <= 0) return;
    ctx.save();
    ctx.globalAlpha = p;
    const elbowX = a.align === "left" ? a.lx + 120 : a.lx - 120;
    ctx.beginPath();
    ctx.moveTo(a.ax, a.ay);
    ctx.lineTo(elbowX, a.ly);
    ctx.lineTo(a.lx, a.ly);
    ctx.strokeStyle = palette.accent2;
    ctx.lineWidth = 3;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(a.ax, a.ay, 6, 0, Math.PI * 2);
    ctx.fillStyle = palette.accent2;
    ctx.fill();

    const pillW = 210;
    const pillH = 56;
    const px = a.align === "left" ? a.lx : a.lx - pillW;
    fillRoundedRect(ctx, px, a.ly - pillH - 8, pillW, pillH, 16, brand.colors.cardBg, palette.accent, 2);
    drawWrappedBlock(ctx, label, px + pillW / 2, a.ly - pillH + 8, pillW - 20, 28, c.fontFamily, palette.ink, 1.1);
    ctx.restore();
  });
}

function barRace(c: SnippetDrawContext): void {
  const { ctx, props, palette, localT } = c;
  const items = strings(props.items);
  const labels = items.length > 0 ? items.slice(0, 5) : ["Alpha", "Beta", "Gamma", "Delta"];
  const vals = numbers(props.values);
  const values = vals.length >= labels.length ? vals.slice(0, labels.length) : labels.map((_, i) => 95 - i * 16);
  const maxV = Math.max(...values, 1);

  const box = drawStageCard(c, 180 + labels.length * 102);
  const title = str(props.title, "Top Ranking");
  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 34, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const tone = resolveMotionTone(props);
  const barMaxW = box.w - 130;
  labels.forEach((label, i) => {
    const raw = clamp01((localT - i * tone.staggerSec) / Math.max(0.35, tone.enterSec));
    if (raw <= 0) return;
    const p = easeOutBack(raw, 1.2);
    const alpha = easeOutCubic(raw);
    const y = box.y + 122 + i * 96;
    const w = Math.max(44, (values[i] / maxV) * barMaxW * p);
    const col = i === 0 ? palette.accent : i === 1 ? palette.accent2 : palette.muted;

    ctx.save();
    ctx.globalAlpha = alpha;
    fillRoundedRect(ctx, box.x + 36, y + 6, 46, 46, 23, col);
    ctx.fillStyle = "#FFFFFF";
    ctx.font = skiaFont(26, 400);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(`#${i + 1}`, box.x + 59, y + 29);

    ctx.fillStyle = palette.ink;
    ctx.font = skiaFont(28, 400);
    ctx.textAlign = isRtlText(label) ? "right" : "left";
    ctx.textBaseline = "top";
    ctx.fillText(label, isRtlText(label) ? box.x + 98 + barMaxW : box.x + 98, y);
    fillRoundedRect(ctx, box.x + 98, y + 38, w, 24, 12, col);
    ctx.fillStyle = palette.ink;
    ctx.font = skiaFont(24, 400);
    ctx.textAlign = "left";
    ctx.fillText(`${Math.round(values[i] * alpha)}`, box.x + 110 + w, y + 50);
    ctx.restore();
  });
}

function matrixQuadrant(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const box = drawStageCard(c, 680);
  const title = str(props.title, "Impact vs Effort");
  const xLabel = str(props.xLabel, "Effort →");
  const yLabel = str(props.yLabel, "Impact ↑");
  const quads = strings(props.quadrants);
  const qLabels = quads.length >= 4 ? quads.slice(0, 4) : ["Quick Wins", "Big Bets", "Fill-ins", "Avoid"];

  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 34, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const gx = box.x + 70;
  const gy = box.y + 120;
  const gw = box.w - 120;
  const gh = box.h - 190;
  const midX = gx + gw / 2;
  const midY = gy + gh / 2;
  const p = easeOutCubic(localT / 0.45);

  ctx.save();
  ctx.globalAlpha = p;
  fillRoundedRect(ctx, gx, gy, gw, gh, 20, brand.colors.cardBg, `${palette.muted}55`, 2);
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(midX, gy + 16);
  ctx.lineTo(midX, gy + gh - 16);
  ctx.moveTo(gx + 16, midY);
  ctx.lineTo(gx + gw - 16, midY);
  ctx.stroke();

  const centers = [
    { x: gx + gw * 0.25, y: gy + gh * 0.25, col: palette.accent },
    { x: gx + gw * 0.75, y: gy + gh * 0.25, col: palette.accent2 },
    { x: gx + gw * 0.25, y: gy + gh * 0.75, col: palette.muted },
    { x: gx + gw * 0.75, y: gy + gh * 0.75, col: palette.muted },
  ];
  centers.forEach((pt, i) => {
    ctx.beginPath();
    ctx.arc(pt.x, pt.y - 18, 14, 0, Math.PI * 2);
    ctx.fillStyle = pt.col;
    ctx.fill();
    drawWrappedBlock(ctx, qLabels[i], pt.x, pt.y + 14, gw * 0.42, 28, c.fontFamily, palette.ink, 1.1);
  });

  drawWrappedBlock(ctx, xLabel, midX, gy + gh + 16, gw, 26, c.fontFamily, palette.muted, 1.1);
  drawWrappedBlock(ctx, yLabel, gx + 70, gy - 36, 220, 26, c.fontFamily, palette.muted, 1.1);
  ctx.restore();
}

function waveRibbon(c: SnippetDrawContext): void {
  const { ctx, props, brand, palette, localT } = c;
  const layers = 4;
  const baseY = brand.height * 0.56;
  const ptsPerWave = 24;

  for (let l = 0; l < layers; l++) {
    const pts: Array<[number, number]> = [];
    for (let i = 0; i <= ptsPerWave; i++) {
      const x = (i / ptsPerWave) * brand.width;
      const y =
        baseY +
        l * 55 +
        Math.sin(i * 0.45 + localT * (1.8 + l * 0.35) + l) * (48 + l * 10);
      pts.push([x, y]);
    }
    const areaGen = area<[number, number]>()
      .x((d) => d[0])
      .y0(brand.height)
      .y1((d) => d[1])
      .curve(curveCatmullRom.alpha(0.5));
    const d = areaGen(pts) || "";
    if (d) {
      ctx.save();
      ctx.globalAlpha = 0.14 + l * 0.06;
      ctx.fillStyle = l % 2 === 0 ? palette.accent : palette.accent2;
      ctx.fill(new Path2D(d));
      ctx.restore();
    }
  }

  const title = str(props.title, "");
  if (title) {
    drawWrappedBlock(ctx, title, brand.width / 2, brand.height * 0.32, brand.width - 160, 62, c.fontFamily, palette.ink, 1.2);
  }
}

function pyramidTiers(c: SnippetDrawContext): void {
  const { ctx, props, palette, localT } = c;
  const items = strings(props.items);
  const tiers = items.length > 0 ? items.slice(0, 5) : ["Purpose", "Strategy", "Systems", "Execution"];
  const box = drawStageCard(c, 180 + tiers.length * 108);
  const title = str(props.title, "Hierarchy");
  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 34, box.w - 80, 42, c.fontFamily, palette.ink, 1.2);

  const cx = box.x + box.w / 2;
  const maxW = box.w - 110;
  const minW = 220;
  const tierH = 82;
  const gap = 14;
  const startY = box.y + 120;

  tiers.forEach((label, i) => {
    const idxFromBottom = tiers.length - 1 - i;
    const p = easeOutCubic((localT - idxFromBottom * 0.12) / 0.35);
    if (p <= 0) return;

    const topFrac = i / tiers.length;
    const botFrac = (i + 1) / tiers.length;
    const topW = minW + (maxW - minW) * topFrac;
    const botW = minW + (maxW - minW) * botFrac;
    const y = startY + i * (tierH + gap);

    ctx.save();
    ctx.globalAlpha = p;
    ctx.beginPath();
    ctx.moveTo(cx - topW / 2, y);
    ctx.lineTo(cx + topW / 2, y);
    ctx.lineTo(cx + botW / 2, y + tierH);
    ctx.lineTo(cx - botW / 2, y + tierH);
    ctx.closePath();
    ctx.fillStyle = i === 0 ? `${palette.accent}CC` : i % 2 === 1 ? `${palette.accent2}88` : `${palette.accent}55`;
    ctx.fill();
    ctx.strokeStyle = palette.accent;
    ctx.lineWidth = 2.5;
    ctx.stroke();

    drawWrappedBlock(ctx, label, cx, y + tierH / 2 - 14, botW - 36, 28, c.fontFamily, palette.ink, 1.1);
    ctx.restore();
  });
}

function drawImageCover(
  ctx: CanvasRenderingContext2D,
  img: { width: number; height: number },
  dx: number,
  dy: number,
  dw: number,
  dh: number
): void {
  const iw = Math.max(1, img.width);
  const ih = Math.max(1, img.height);
  const scale = Math.max(dw / iw, dh / ih);
  const sw = dw / scale;
  const sh = dh / scale;
  const sx = (iw - sw) / 2;
  const sy = (ih - sh) / 2;
  ctx.drawImage(img as any, sx, sy, sw, sh, dx, dy, dw, dh);
}

/** Pack A1: Spotlight / Magnifier Loupe */
const spotlightLoupe: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT, durationSec } = c;
  const w = brand.width;
  const h = brand.height;
  const target = resolveAnchorPoint(brand, c.anchor, 0.5, 0.46);
  const hasFrom = typeof props.fromX === "number" || typeof props.fromY === "number";
  const startPt = hasFrom
    ? resolveAnchorPoint(
        brand,
        {
          x: typeof props.fromX === "number" ? props.fromX : target.x / w,
          y: typeof props.fromY === "number" ? props.fromY : target.y / h,
        },
        target.x / w,
        target.y / h
      )
    : target;

  const moveP = easeOutCubic(localT / Math.min(1.0, Math.max(0.35, durationSec * 0.45)));
  const cx = startPt.x + (target.x - startPt.x) * moveP;
  const cy = startPt.y + (target.y - startPt.y) * moveP;
  const baseRadius = Math.max(80, Math.min(340, Number(props.radius) || 175));
  const openP = easeOutBack(localT / 0.45);
  const r = baseRadius * (0.65 + 0.35 * openP);
  const dimOpacity = clamp01(Number(props.dimOpacity ?? 0.64)) * easeOutCubic(localT / 0.3);
  const shape = str(props.shape, "circle");

  // Full-frame dimming with even-odd spotlight cutout.
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, w, h);
  if (shape === "rounded") {
    const rw = r * 2.1;
    const rh = r * 1.55;
    ctx.roundRect(cx - rw / 2, cy - rh / 2, rw, rh, 36);
  } else {
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
  }
  ctx.fillStyle = `rgba(6, 9, 16, ${dimOpacity.toFixed(3)})`;
  ctx.fill("evenodd");
  ctx.restore();

  // Animated glowing reticle ring around the spotlight.
  const pulse = 1 + 0.025 * Math.sin(localT * 4.2);
  ctx.save();
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 5;
  ctx.shadowColor = palette.accent;
  ctx.shadowBlur = 22;
  ctx.beginPath();
  if (shape === "rounded") {
    const rw = r * 2.1 * pulse;
    const rh = r * 1.55 * pulse;
    ctx.roundRect(cx - rw / 2, cy - rh / 2, rw, rh, 36);
  } else {
    ctx.arc(cx, cy, r * pulse, 0, Math.PI * 2);
  }
  ctx.stroke();

  // Outer dashed calibration ring for circle loupe.
  if (shape !== "rounded") {
    ctx.shadowBlur = 0;
    ctx.setLineDash([12, 14]);
    ctx.lineDashOffset = -localT * 28;
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = `${palette.ink}99`;
    ctx.beginPath();
    ctx.arc(cx, cy, r + 18, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);

    // 4 subtle cardinal ticks.
    for (let i = 0; i < 4; i++) {
      const ang = (i * Math.PI) / 2;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(ang) * (r - 10), cy + Math.sin(ang) * (r - 10));
      ctx.lineTo(cx + Math.cos(ang) * (r + 12), cy + Math.sin(ang) * (r + 12));
      ctx.strokeStyle = palette.accent;
      ctx.lineWidth = 3.5;
      ctx.stroke();
    }
  }
  ctx.restore();

  const kicker = str(props.kicker);
  const label = str(props.title ?? props.label);
  const placeBelow = cy < h * 0.45;
  const textY = placeBelow ? Math.min(h * 0.72, cy + r + 52) : Math.max(220, cy - r - 96);
  if (kicker) {
    drawKicker(ctx, kicker, cx, textY - 26, brand);
  }
  if (label) {
    drawWrappedBlock(ctx, label, cx, textY, w - 180, 44, c.fontFamily, "#FFFFFF", 1.2);
  }
};

/** Pack A2: Archival Date / Era Flip Counter */
const dateStamp: SnippetRenderer = (c) => {
  const { ctx, props, palette, localT, durationSec } = c;
  const box = drawStageCard(c, 340);
  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2;

  const fromDate = str(props.fromDate ?? props.fromYear, "");
  const toDate = str(props.toDate ?? props.date ?? props.title, "1332 BC");
  const era = str(props.era ?? props.kicker, "ARCHIVE");
  const subtitle = str(props.subtitle, "");

  const flipWindow = Math.min(1.1, Math.max(0.45, durationSec * 0.45));
  const p = clamp01(localT / flipWindow);
  const eased = easeOutExpo(p);

  // If both fromDate and toDate contain leading integers, interpolate smoothly; otherwise roll-flip.
  let displayText = toDate;
  if (fromDate && fromDate !== toDate) {
    const mFrom = /^(-?\d+(?:\.\d+)?)(.*)$/.exec(fromDate.trim());
    const mTo = /^(-?\d+(?:\.\d+)?)(.*)$/.exec(toDate.trim());
    if (mFrom && mTo && mFrom[2].trim() === mTo[2].trim()) {
      const v0 = Number(mFrom[1]);
      const v1 = Number(mTo[1]);
      const cur = Math.round(v0 + (v1 - v0) * eased);
      displayText = `${cur}${mTo[2]}`;
    } else {
      displayText = p < 0.45 ? fromDate : toDate;
    }
  }

  const plaqueW = Math.min(box.w - 40, 740);
  const plaqueH = 168;
  const px = cx - plaqueW / 2;
  const py = cy - plaqueH / 2 + 10;

  // Archival split-flap badge with double-ruled border.
  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,0.45)";
  ctx.shadowBlur = 24;
  ctx.shadowOffsetY = 10;
  fillRoundedRect(ctx, px, py, plaqueW, plaqueH, 22, "rgba(18, 14, 10, 0.86)", palette.accent, 3.5);
  ctx.shadowBlur = 0;

  // Inner engraved hairline border + split-flap center seam.
  drawRoundedRect(ctx, px + 10, py + 10, plaqueW - 20, plaqueH - 20, 14);
  ctx.strokeStyle = `${palette.accent}66`;
  ctx.lineWidth = 1.5;
  ctx.stroke();

  ctx.beginPath();
  ctx.moveTo(px + 18, py + plaqueH / 2);
  ctx.lineTo(px + plaqueW - 18, py + plaqueH / 2);
  ctx.strokeStyle = "rgba(0,0,0,0.55)";
  ctx.lineWidth = 3;
  ctx.stroke();

  // Corner brass rivets.
  for (const [rx, ry] of [
    [px + 24, py + 24],
    [px + plaqueW - 24, py + 24],
    [px + 24, py + plaqueH - 24],
    [px + plaqueW - 24, py + plaqueH - 24],
  ]) {
    ctx.beginPath();
    ctx.arc(rx, ry, 4.5, 0, Math.PI * 2);
    ctx.fillStyle = palette.accent;
    ctx.fill();
  }

  // Flip squash effect near midpoint when swapping non-numeric strings.
  const scaleY = fromDate && fromDate !== toDate ? 1 - 0.35 * Math.sin(p * Math.PI) * (1 - p) : easeOutBack(localT / 0.35);
  ctx.translate(cx, py + plaqueH / 2);
  ctx.scale(1, Math.max(0.15, scaleY));
  ctx.fillStyle = "#FEF3C7";
  ctx.font = skiaFont(86, 400);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(displayText) ? "rtl" : "ltr";
  ctx.fillText(displayText, 0, 4);
  ctx.restore();

  if (era) {
    drawKicker(ctx, era, cx, py - 24, c.brand);
  }
  if (subtitle) {
    drawWrappedBlock(ctx, subtitle, cx, py + plaqueH + 26, box.w - 80, 36, c.fontFamily, palette.ink, 1.2);
  }
};

/** Pack A3: Location Pin & Coordinate Ticker */
const mapPin: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT, durationSec } = c;
  const target = resolveAnchorPoint(brand, c.anchor, 0.52, 0.44);
  const hasRoute = typeof props.fromX === "number" || typeof props.fromY === "number";
  const fromPt = hasRoute
    ? resolveAnchorPoint(
        brand,
        {
          x: typeof props.fromX === "number" ? props.fromX : 0.22,
          y: typeof props.fromY === "number" ? props.fromY : 0.62,
        },
        0.22,
        0.62
      )
    : null;

  // Optional animated dotted route arc.
  if (fromPt) {
    const routeP = easeOutCubic(localT / Math.min(0.9, Math.max(0.35, durationSec * 0.4)));
    const midX = (fromPt.x + target.x) / 2;
    const midY = Math.min(fromPt.y, target.y) - 110;
    const steps = 28;
    const maxStep = Math.max(1, Math.floor(steps * routeP));

    ctx.save();
    ctx.beginPath();
    ctx.arc(fromPt.x, fromPt.y, 9, 0, Math.PI * 2);
    ctx.fillStyle = palette.accent2;
    ctx.fill();

    ctx.strokeStyle = palette.accent;
    ctx.lineWidth = 4.5;
    ctx.setLineDash([10, 10]);
    ctx.beginPath();
    for (let i = 0; i <= maxStep; i++) {
      const u = i / steps;
      const x = (1 - u) * (1 - u) * fromPt.x + 2 * (1 - u) * u * midX + u * u * target.x;
      const y = (1 - u) * (1 - u) * fromPt.y + 2 * (1 - u) * u * midY + u * u * target.y;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  // Expanding concentric radar ripples at target.
  for (let rIdx = 0; rIdx < 2; rIdx++) {
    const phase = (localT * 0.9 + rIdx * 0.5) % 1;
    const rad = 14 + phase * 76;
    ctx.save();
    ctx.beginPath();
    ctx.arc(target.x, target.y, rad, 0, Math.PI * 2);
    ctx.strokeStyle = palette.accent;
    ctx.globalAlpha = (1 - phase) * 0.75;
    ctx.lineWidth = 3.5;
    ctx.stroke();
    ctx.restore();
  }

  // Dropping map pin with bounce.
  const dropP = easeOutBack(localT / 0.42);
  const dropOffsetY = (1 - dropP) * -120;
  const pinTipY = target.y + dropOffsetY;

  ctx.save();
  // Ground shadow
  ctx.beginPath();
  ctx.ellipse(target.x, target.y + 4, 24 * dropP, 8 * dropP, 0, 0, Math.PI * 2);
  ctx.fillStyle = "rgba(0, 0, 0, 0.42)";
  ctx.fill();

  // Teardrop pin silhouette
  ctx.translate(target.x, pinTipY);
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.bezierCurveTo(-36, -34, -44, -68, -44, -84);
  ctx.arc(0, -84, 44, Math.PI, 0, false);
  ctx.bezierCurveTo(44, -68, 36, -34, 0, 0);
  ctx.closePath();
  ctx.fillStyle = palette.accent;
  ctx.shadowColor = "rgba(0,0,0,0.45)";
  ctx.shadowBlur = 16;
  ctx.fill();
  ctx.lineWidth = 4;
  ctx.strokeStyle = "#FFFFFF";
  ctx.stroke();

  // Inner icon or circle
  const iconName = str(props.icon, "");
  if (iconName) {
    drawLucideIcon(ctx, iconName, 0, -84, 34, "#FFFFFF", 2.4);
  } else {
    ctx.beginPath();
    ctx.arc(0, -84, 16, 0, Math.PI * 2);
    ctx.fillStyle = "#FFFFFF";
    ctx.fill();
  }
  ctx.restore();

  // Place label & coordinate ticker pill
  const label = str(props.label ?? props.title, "Wadi Al-Hitan");
  const coords = str(props.coords ?? props.subtitle, "29.26° N, 30.04° E");
  const pillP = easeOutCubic((localT - 0.18) / 0.35);
  if (pillP > 0) {
    const pillW = Math.min(brand.width - 140, Math.max(360, label.length * 24 + 90));
    const pillH = coords ? 112 : 68;
    const px = Math.max(60, Math.min(brand.width - pillW - 60, target.x - pillW / 2));
    const py = Math.min(brand.height * 0.72 - pillH, target.y + 30);

    ctx.save();
    ctx.globalAlpha = pillP;
    fillRoundedRect(ctx, px, py, pillW, pillH, 18, "rgba(10, 14, 24, 0.86)", palette.accent, 2.5);
    drawWrappedBlock(ctx, label, px + pillW / 2, py + 14, pillW - 40, 38, c.fontFamily, "#FFFFFF", 1.15);
    if (coords) {
      ctx.fillStyle = palette.accent;
      ctx.font = skiaFont(24, 400);
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.direction = "ltr";
      ctx.fillText(coords, px + pillW / 2, py + 68);
    }
    ctx.restore();
  }
};

/** Pack A4: Document / Highlighter Sweep Card */
const highlighterCard: SnippetRenderer = (c) => {
  const { ctx, props, palette, localT } = c;
  const box = drawStageCard(c, 420);
  const kicker = str(props.kicker, "ARCHIVE EXCERPT");
  const text = str(props.text ?? props.quote ?? props.title, "Hidden beneath the desert sands lies an ancient ocean.");
  const highlight = str(props.highlight ?? props.keyPhrase, "");
  const source = str(props.source ?? props.subtitle, "");
  const rtl = isRtlText(text);

  const cardH = 330;
  const cy = box.y + (box.h - cardH) / 2;

  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,0.4)";
  ctx.shadowBlur = 24;
  ctx.shadowOffsetY = 10;
  fillRoundedRect(ctx, box.x, cy, box.w, cardH, 24, "rgba(245, 236, 218, 0.94)", palette.accent, 3);
  ctx.shadowBlur = 0;

  // Vertical editorial accent rule (right side for RTL, left side for LTR).
  const barX = rtl ? box.x + box.w - 28 : box.x + 18;
  fillRoundedRect(ctx, barX, cy + 28, 10, cardH - 56, 5, palette.accent);

  if (kicker) {
    drawKicker(ctx, kicker, box.x + box.w / 2, cy + 44, c.brand);
  }

  // Animated glowing highlighter sweep band behind the key line.
  const sweepP = easeOutCubic((localT - 0.25) / 0.75);
  if (sweepP > 0) {
    const bandW = (box.w - 130) * sweepP;
    const bandY = highlight ? cy + 158 : cy + 128;
    const bandX = rtl ? box.x + box.w - 65 - bandW : box.x + 65;
    ctx.save();
    ctx.fillStyle = `${palette.accent}52`;
    drawRoundedRect(ctx, bandX, bandY, bandW, 56, 10);
    ctx.fill();
    ctx.restore();
  }

  // Excerpt text
  drawWrappedBlock(ctx, text, box.x + box.w / 2, cy + 84, box.w - 130, 40, c.fontFamily, "#1F1812", 1.32);

  if (highlight) {
    drawWrappedBlock(ctx, highlight, box.x + box.w / 2, cy + 162, box.w - 140, 42, c.fontFamily, "#111827", 1.2);
  }

  if (source) {
    ctx.fillStyle = "#6B5B45";
    ctx.font = skiaFont(24, 400);
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.direction = isRtlText(source) ? "rtl" : "ltr";
    ctx.fillText(`— ${source}`, box.x + box.w / 2, cy + cardH - 22);
  }
  ctx.restore();
};

/** Pack A5: Visual Scale / Size Comparison Bar */
const scaleCompare: SnippetRenderer = (c) => {
  const { ctx, props, palette, localT } = c;
  const box = drawStageCard(c, 500);
  const title = str(props.title, "Scale Comparison");
  const leftLabel = str(props.leftLabel ?? props.beforeLabel, "Basilosaurus");
  const rightLabel = str(props.rightLabel ?? props.afterLabel, "Human");
  const leftVal = Math.max(0.01, Number(props.leftValue ?? 18));
  const rightVal = Math.max(0.01, Number(props.rightValue ?? 1.75));
  const unit = str(props.unit, "m");
  const leftIcon = str(props.leftIcon, "ruler");
  const rightIcon = str(props.rightIcon, "footprints");

  drawWrappedBlock(ctx, title, box.x + box.w / 2, box.y + 18, box.w - 60, 44, c.fontFamily, palette.ink, 1.2);

  const maxV = Math.max(leftVal, rightVal);
  const grow = easeOutExpo(localT / 0.85);
  const trackX = box.x + 48;
  const trackW = box.w - 96;

  const rows = [
    { label: leftLabel, val: leftVal, icon: leftIcon, color: palette.accent, y: box.y + 120 },
    { label: rightLabel, val: rightVal, icon: rightIcon, color: palette.accent2, y: box.y + 250 },
  ];

  rows.forEach((row) => {
    const frac = Math.max(0.08, row.val / maxV) * grow;
    const barW = Math.max(44, trackW * frac);

    ctx.save();
    // Row header: label + animated value
    ctx.fillStyle = palette.ink;
    ctx.font = skiaFont(30, 400);
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    ctx.direction = isRtlText(row.label) ? "rtl" : "ltr";
    ctx.fillText(row.label, trackX + 44, row.y - 10);

    drawLucideIcon(ctx, row.icon, trackX + 16, row.y - 24, 28, row.color, 2.2);

    ctx.fillStyle = row.color;
    ctx.font = skiaFont(34, 400);
    ctx.textAlign = "right";
    ctx.direction = "ltr";
    const shownVal = (row.val * grow).toFixed(row.val % 1 === 0 ? 0 : 1);
    ctx.fillText(`${shownVal}${unit}`, trackX + trackW, row.y - 10);

    // Track + animated bar
    fillRoundedRect(ctx, trackX, row.y, trackW, 44, 14, "rgba(255,255,255,0.12)");
    fillRoundedRect(ctx, trackX, row.y, barW, 44, 14, row.color);
    ctx.restore();
  });

  // Graduated architectural ruler along bottom
  const rulerY = box.y + 350;
  ctx.save();
  ctx.strokeStyle = `${palette.ink}88`;
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.moveTo(trackX, rulerY);
  ctx.lineTo(trackX + trackW, rulerY);
  ctx.stroke();

  const ticks = 20;
  for (let i = 0; i <= ticks; i++) {
    const tx = trackX + (trackW * i) / ticks;
    const major = i % 5 === 0;
    ctx.beginPath();
    ctx.moveTo(tx, rulerY);
    ctx.lineTo(tx, rulerY + (major ? 22 : 11));
    ctx.stroke();
  }

  // Ratio multiplier callout badge
  const ratio = Math.max(leftVal, rightVal) / Math.min(leftVal, rightVal);
  const badgeP = easeOutBack((localT - 0.35) / 0.4);
  if (badgeP > 0) {
    const bw = 240;
    const bh = 58;
    const bx = box.x + (box.w - bw) / 2;
    const by = rulerY + 38;
    ctx.translate(bx + bw / 2, by + bh / 2);
    ctx.scale(badgeP, badgeP);
    fillRoundedRect(ctx, -bw / 2, -bh / 2, bw, bh, 29, palette.accent);
    ctx.fillStyle = "#090D16";
    ctx.font = skiaFont(34, 400);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = "ltr";
    ctx.fillText(`${ratio.toFixed(1)}×`, 0, 2);
  }
  ctx.restore();
};

/** Pack B1: Before/After & Split Frame */
const splitFrame: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT, durationSec, mediaImages } = c;
  const box =
    c.placement === "fullscreen"
      ? { x: 0, y: 0, w: brand.width, h: brand.height }
      : drawStageCard(c, 720);

  const beforeKey = str(props.beforeImage);
  const afterKey = str(props.afterImage);
  const beforeImg = beforeKey ? mediaImages?.get(beforeKey) : undefined;
  const afterImg = afterKey ? mediaImages?.get(afterKey) : undefined;
  const beforeLabel = str(props.beforeLabel, "BEFORE");
  const afterLabel = str(props.afterLabel, "AFTER");
  const orientation = str(props.orientation, "vertical");

  const fixedSplit = typeof props.splitPos === "number" ? clamp01(props.splitPos) : null;
  const sweep =
    fixedSplit ??
    (0.5 + 0.24 * Math.sin((localT / Math.max(1.5, durationSec)) * Math.PI * 2 - Math.PI / 4));
  const splitX = box.x + box.w * sweep;
  const slant = orientation === "diagonal" ? 90 : 0;

  const drawFallbackHalf = (side: "before" | "after"): void => {
    const g = ctx.createLinearGradient(box.x, box.y, box.x + box.w, box.y + box.h);
    if (side === "before") {
      g.addColorStop(0, "#2C1D11");
      g.addColorStop(1, "#5C3D23");
    } else {
      g.addColorStop(0, "#0F172A");
      g.addColorStop(1, "#1E3A5F");
    }
    ctx.fillStyle = g;
    ctx.fillRect(box.x, box.y, box.w, box.h);
    drawLucideIcon(
      ctx,
      side === "before" ? "history" : "sparkles",
      side === "before" ? box.x + box.w * 0.25 : box.x + box.w * 0.75,
      box.y + box.h * 0.5,
      110,
      side === "before" ? "#FDE68A" : "#38BDF8",
      2
    );
  };

  ctx.save();
  if (c.placement !== "fullscreen") {
    drawRoundedRect(ctx, box.x, box.y, box.w, box.h, 28);
    ctx.clip();
  }

  // Left / Before region
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(box.x, box.y);
  ctx.lineTo(splitX + slant, box.y);
  ctx.lineTo(splitX - slant, box.y + box.h);
  ctx.lineTo(box.x, box.y + box.h);
  ctx.closePath();
  ctx.clip();
  if (beforeImg) drawImageCover(ctx, beforeImg, box.x, box.y, box.w, box.h);
  else drawFallbackHalf("before");
  ctx.restore();

  // Right / After region
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(splitX + slant, box.y);
  ctx.lineTo(box.x + box.w, box.y);
  ctx.lineTo(box.x + box.w, box.y + box.h);
  ctx.lineTo(splitX - slant, box.y + box.h);
  ctx.closePath();
  ctx.clip();
  if (afterImg) drawImageCover(ctx, afterImg, box.x, box.y, box.w, box.h);
  else drawFallbackHalf("after");
  ctx.restore();

  // Glowing divider line + drag handle
  ctx.strokeStyle = "#FFFFFF";
  ctx.lineWidth = 5;
  ctx.shadowColor = palette.accent;
  ctx.shadowBlur = 16;
  ctx.beginPath();
  ctx.moveTo(splitX + slant, box.y);
  ctx.lineTo(splitX - slant, box.y + box.h);
  ctx.stroke();
  ctx.shadowBlur = 0;

  const handleY = box.y + box.h / 2;
  ctx.beginPath();
  ctx.arc(splitX, handleY, 34, 0, Math.PI * 2);
  ctx.fillStyle = palette.accent;
  ctx.fill();
  ctx.lineWidth = 4;
  ctx.strokeStyle = "#FFFFFF";
  ctx.stroke();

  // Left/right chevrons inside handle
  ctx.strokeStyle = "#090D16";
  ctx.lineWidth = 4;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.moveTo(splitX - 8, handleY - 10);
  ctx.lineTo(splitX - 18, handleY);
  ctx.lineTo(splitX - 8, handleY + 10);
  ctx.moveTo(splitX + 8, handleY - 10);
  ctx.lineTo(splitX + 18, handleY);
  ctx.lineTo(splitX + 8, handleY + 10);
  ctx.stroke();

  // Corner labels
  const badgeY = box.y + 28;
  fillRoundedRect(ctx, box.x + 24, badgeY, 180, 48, 24, "rgba(10, 14, 24, 0.78)", palette.accent, 2);
  ctx.fillStyle = "#FFFFFF";
  ctx.font = skiaFont(26, 400);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(beforeLabel) ? "rtl" : "ltr";
  ctx.fillText(beforeLabel, box.x + 114, badgeY + 25);

  fillRoundedRect(ctx, box.x + box.w - 204, badgeY, 180, 48, 24, "rgba(10, 14, 24, 0.78)", palette.accent2, 2);
  ctx.fillStyle = "#FFFFFF";
  ctx.direction = isRtlText(afterLabel) ? "rtl" : "ltr";
  ctx.fillText(afterLabel, box.x + box.w - 114, badgeY + 25);

  ctx.restore();
};

/** Pack B2: Floating PiP / Polaroid Inset Card */
const pipCard: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT, mediaImages } = c;
  const imgKey = str(props.image);
  const img = imgKey ? mediaImages?.get(imgKey) : undefined;
  const caption = str(props.caption ?? props.title, "");
  const kicker = str(props.kicker, "");
  const tiltDeg = Number.isFinite(Number(props.tiltDeg)) ? Number(props.tiltDeg) : -3.5;

  const cardW = Math.max(280, Math.min(720, Number(props.width) || 480));
  const cardH = Math.max(300, Math.min(760, Number(props.height) || 540));
  const anchor = resolveAnchorPoint(brand, c.anchor, 0.5, 0.46);
  const pop = easeOutBack(localT / 0.45);

  ctx.save();
  ctx.translate(anchor.x, anchor.y);
  ctx.rotate((tiltDeg * Math.PI) / 180);
  ctx.scale(0.4 + 0.6 * pop, 0.4 + 0.6 * pop);

  // Polaroid outer frame with drop shadow
  ctx.shadowColor = "rgba(0, 0, 0, 0.52)";
  ctx.shadowBlur = 32;
  ctx.shadowOffsetY = 16;
  fillRoundedRect(ctx, -cardW / 2, -cardH / 2, cardW, cardH, 22, "#F8F4EC", palette.accent, 3);
  ctx.shadowBlur = 0;

  // Inner media aperture
  const pad = 20;
  const captionReserve = caption ? 92 : 24;
  const mediaW = cardW - pad * 2;
  const mediaH = cardH - pad - captionReserve;
  const mx = -cardW / 2 + pad;
  const my = -cardH / 2 + pad;

  ctx.save();
  drawRoundedRect(ctx, mx, my, mediaW, mediaH, 12);
  ctx.clip();
  if (img) {
    drawImageCover(ctx, img, mx, my, mediaW, mediaH);
  } else {
    const g = ctx.createLinearGradient(mx, my, mx + mediaW, my + mediaH);
    g.addColorStop(0, "#1E293B");
    g.addColorStop(1, "#0F172A");
    ctx.fillStyle = g;
    ctx.fillRect(mx, my, mediaW, mediaH);
    drawLucideIcon(ctx, str(props.icon, "camera"), mx + mediaW / 2, my + mediaH / 2, 88, palette.accent, 2);
  }
  ctx.restore();

  if (kicker) {
    fillRoundedRect(ctx, mx + 14, my + 14, Math.min(mediaW - 28, 200), 40, 20, "rgba(10,14,24,0.82)", palette.accent, 2);
    ctx.fillStyle = "#FFFFFF";
    ctx.font = skiaFont(22, 400);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.direction = isRtlText(kicker) ? "rtl" : "ltr";
    ctx.fillText(kicker, mx + 14 + Math.min(mediaW - 28, 200) / 2, my + 35);
  }

  if (caption) {
    drawWrappedBlock(ctx, caption, 0, my + mediaH + 18, mediaW - 12, 32, c.fontFamily, "#1F1812", 1.15);
  }
  ctx.restore();
};

/** Pack B3: Transparent Sticker / Prop Pop */
const stickerPop: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT, mediaImages } = c;
  const imgKey = str(props.stickerImage ?? props.image);
  const img = imgKey ? mediaImages?.get(imgKey) : undefined;
  const iconName = str(props.icon, "sparkles");
  const label = str(props.label ?? props.title, "");
  const size = Math.max(120, Math.min(460, Number(props.size) || 240));
  const baseTilt = Number.isFinite(Number(props.tiltDeg)) ? Number(props.tiltDeg) : -6;
  const anchor = resolveAnchorPoint(brand, c.anchor, 0.72, 0.36);

  const pop = easeOutBack(localT / 0.38);
  const wiggle = Math.sin(localT * 5.0) * 3.2;
  const sx = pop * (1 + 0.04 * Math.sin(localT * 6));
  const sy = pop * (1 - 0.04 * Math.sin(localT * 6));

  ctx.save();
  ctx.translate(anchor.x, anchor.y);
  ctx.rotate(((baseTilt + wiggle) * Math.PI) / 180);
  ctx.scale(Math.max(0.05, sx), Math.max(0.05, sy));
  ctx.shadowColor = "rgba(0, 0, 0, 0.45)";
  ctx.shadowBlur = 22;
  ctx.shadowOffsetY = 10;

  if (img) {
    const aspect = img.width / Math.max(1, img.height);
    const dw = aspect >= 1 ? size : size * aspect;
    const dh = aspect >= 1 ? size / aspect : size;
    ctx.drawImage(img as any, -dw / 2, -dh / 2, dw, dh);
  } else {
    // Die-cut vector sticker badge (thick white sticker outline + accent core + Lucide icon)
    const r = size * 0.44;
    ctx.beginPath();
    ctx.arc(0, 0, r + 12, 0, Math.PI * 2);
    ctx.fillStyle = "#FFFFFF";
    ctx.fill();

    ctx.beginPath();
    ctx.arc(0, 0, r, 0, Math.PI * 2);
    ctx.fillStyle = palette.accent;
    ctx.fill();

    ctx.shadowBlur = 0;
    drawLucideIcon(ctx, iconName, 0, label ? -18 : 0, r * 0.95, "#090D16", 2.4);
    if (label) {
      ctx.fillStyle = "#090D16";
      ctx.font = skiaFont(28, 400);
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.direction = isRtlText(label) ? "rtl" : "ltr";
      ctx.fillText(label, 0, r * 0.48);
    }
  }
  ctx.restore();
};

/** Pack C1: Diegetic Chat Thread */
const chatThread: SnippetRenderer = (c) => {
  const { ctx, props, palette, localT } = c;
  type Msg = { sender?: string; text: string; side?: "left" | "right" };
  let msgs: Msg[] = [];
  if (Array.isArray(props.messages)) {
    msgs = props.messages
      .filter((m): m is Record<string, unknown> => Boolean(m && typeof m === "object"))
      .map((m, i): Msg => ({
        sender: str(m.sender, ""),
        text: str(m.text, ""),
        side: m.side === "left" || m.side === "right" ? m.side : i % 2 === 0 ? "left" : "right",
      }))
      .filter((m) => Boolean(m.text));
  }
  if (msgs.length === 0) {
    const items = strings(props.items);
    const fallback = items.length > 0 ? items : ["Wait, was the desert really an ocean?", "Yes — 40 million years ago, whales swam here."];
    msgs = fallback.slice(0, 4).map((t, i) => ({
      sender: i % 2 === 0 ? "Question" : "Fact",
      text: t,
      side: i % 2 === 0 ? "left" : "right",
    }));
  }

  const box = drawStageCard(c, 160 + msgs.length * 148);
  const title = str(props.title, "");
  if (title) {
    drawKicker(ctx, title, box.x + box.w / 2, box.y + 24, c.brand);
  }

  let curY = box.y + (title ? 68 : 24);
  const maxBubbleW = Math.round(box.w * 0.78);

  msgs.slice(0, 4).forEach((m, i) => {
    const p = easeOutBack((localT - i * 0.42) / 0.36);
    if (p <= 0) return;

    const isRight = m.side === "right";
    const bx = isRight ? box.x + box.w - maxBubbleW - 16 : box.x + 16;
    const bh = 112;

    ctx.save();
    ctx.globalAlpha = clamp01(p);
    ctx.translate(bx + maxBubbleW / 2, curY + bh / 2);
    ctx.scale(0.82 + 0.18 * p, 0.82 + 0.18 * p);

    const fill = isRight ? palette.accent : "rgba(15, 23, 42, 0.88)";
    const stroke = isRight ? "#FFFFFF44" : `${palette.accent}88`;
    const textColor = isRight ? "#090D16" : "#F8FAFC";
    fillRoundedRect(ctx, -maxBubbleW / 2, -bh / 2, maxBubbleW, bh, 24, fill, stroke, 2.5);

    if (m.sender) {
      ctx.fillStyle = isRight ? "rgba(9,13,22,0.72)" : palette.accent;
      ctx.font = skiaFont(22, 400);
      ctx.textAlign = isRtlText(m.sender) ? "right" : "left";
      ctx.textBaseline = "top";
      ctx.direction = isRtlText(m.sender) ? "rtl" : "ltr";
      ctx.fillText(m.sender, isRtlText(m.sender) ? maxBubbleW / 2 - 24 : -maxBubbleW / 2 + 24, -bh / 2 + 12);
    }

    drawWrappedBlock(ctx, m.text, 0, m.sender ? -14 : -24, maxBubbleW - 48, 32, c.fontFamily, textColor, 1.18);
    ctx.restore();

    curY += bh + 28;
  });
};

/** Pack C2: Verdict Rubber Stamp */
const verdictStamp: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT } = c;
  const verdict = str(props.verdict ?? props.title, "FACT");
  const subtitle = str(props.subtitle, "");
  const variant = str(props.variant, "fact").toLowerCase();
  const tiltDeg = Number.isFinite(Number(props.tiltDeg)) ? Number(props.tiltDeg) : -10;
  const anchor = resolveAnchorPoint(brand, c.anchor, 0.5, 0.45);

  const color =
    variant === "myth" || variant === "busted"
      ? "#EF4444"
      : variant === "warning"
        ? "#F59E0B"
        : variant === "fact"
          ? "#10B981"
          : palette.accent;

  // Fast slam-down from scale 2.6 -> 1.0 in 0.22s with micro-vibration settle.
  const slamT = clamp01(localT / 0.22);
  const scale = slamT < 1 ? 2.6 - 1.65 * easeOutCubic(slamT) : 1 + Math.sin((localT - 0.22) * 45) * 0.03 * Math.exp(-(localT - 0.22) * 10);
  const shakeX = slamT >= 1 ? Math.sin((localT - 0.22) * 65) * 6 * Math.exp(-(localT - 0.22) * 14) : 0;

  const stampW = Math.min(brand.width - 140, Math.max(400, verdict.length * 56 + 140));
  const stampH = 166;

  ctx.save();
  ctx.translate(anchor.x + shakeX, anchor.y);
  ctx.rotate((tiltDeg * Math.PI) / 180);
  ctx.scale(scale, scale);

  // Subtle dark backing so stamp pops on bright parchment plates
  fillRoundedRect(ctx, -stampW / 2, -stampH / 2, stampW, stampH, 18, "rgba(9, 13, 22, 0.52)");

  // Outer & inner distressed double stamp border
  ctx.strokeStyle = color;
  ctx.lineWidth = 9;
  drawRoundedRect(ctx, -stampW / 2, -stampH / 2, stampW, stampH, 18);
  ctx.stroke();

  ctx.lineWidth = 3;
  drawRoundedRect(ctx, -stampW / 2 + 12, -stampH / 2 + 12, stampW - 24, stampH - 24, 10);
  ctx.stroke();

  // Deterministic ink speckle dots around stamp edge
  const rand = alea(`stamp-${verdict}`);
  ctx.fillStyle = color;
  for (let i = 0; i < 24; i++) {
    const sx = (rand() - 0.5) * (stampW + 24);
    const sy = (rand() - 0.5) * (stampH + 24);
    if (Math.abs(sx) < stampW / 2 - 14 && Math.abs(sy) < stampH / 2 - 14) continue;
    ctx.beginPath();
    ctx.arc(sx, sy, 1.5 + rand() * 3, 0, Math.PI * 2);
    ctx.fill();
  }

  ctx.fillStyle = color;
  ctx.font = skiaFont(86, 400);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.direction = isRtlText(verdict) ? "rtl" : "ltr";
  ctx.fillText(verdict, 0, 4);
  ctx.restore();

  if (subtitle && localT > 0.2) {
    drawWrappedBlock(ctx, subtitle, anchor.x, anchor.y + stampH / 2 + 44, brand.width - 180, 36, c.fontFamily, palette.ink, 1.2);
  }
};

/** Pack C3: Breaking / Fact-Check Alert Toast */
const alertToast: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT, durationSec } = c;
  const kicker = str(props.kicker, "FACT CHECK");
  const title = str(props.title, "Key Discovery");
  const subtitle = str(props.subtitle, "");
  const variant = str(props.variant, "breaking").toLowerCase();
  const iconName = str(props.icon, variant === "fact" ? "check" : variant === "info" ? "info" : "alert");
  const rtl = isRtlText(title) || isRtlText(kicker);

  const accent =
    variant === "breaking" ? "#EF4444" : variant === "fact" ? "#10B981" : palette.accent;

  const toastW = Math.min(brand.width - 120, 860);
  const toastH = subtitle ? 132 : 98;
  const tx = (brand.width - toastW) / 2;
  const targetY = 148;
  const slideP = easeOutBack(localT / 0.4);
  const ty = -toastH + (targetY + toastH) * slideP;

  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,0.45)";
  ctx.shadowBlur = 24;
  ctx.shadowOffsetY = 10;
  fillRoundedRect(ctx, tx, ty, toastW, toastH, 22, "rgba(10, 14, 24, 0.9)", `${accent}CC`, 2.5);
  ctx.shadowBlur = 0;

  // Accent side bar (right for RTL, left for LTR)
  const barX = rtl ? tx + toastW - 14 : tx + 4;
  fillRoundedRect(ctx, barX, ty + 14, 10, toastH - 28, 5, accent);

  // Icon + pulsing live dot
  const iconCx = rtl ? tx + toastW - 58 : tx + 58;
  const iconCy = ty + toastH / 2;
  ctx.beginPath();
  ctx.arc(iconCx, iconCy, 28, 0, Math.PI * 2);
  ctx.fillStyle = `${accent}2E`;
  ctx.fill();
  drawLucideIcon(ctx, iconName, iconCx, iconCy, 32, accent, 2.3);

  const pulseAlpha = 0.45 + 0.55 * Math.abs(Math.sin(localT * 5));
  ctx.beginPath();
  ctx.arc(iconCx + (rtl ? -24 : 24), iconCy - 20, 6, 0, Math.PI * 2);
  ctx.fillStyle = accent;
  ctx.globalAlpha = pulseAlpha;
  ctx.fill();
  ctx.globalAlpha = 1;

  // Text block
  const textAlign = rtl ? "right" : "left";
  const textX = rtl ? tx + toastW - 104 : tx + 104;
  ctx.textAlign = textAlign;
  ctx.textBaseline = "top";
  ctx.direction = rtl ? "rtl" : "ltr";

  ctx.fillStyle = accent;
  ctx.font = skiaFont(22, 400);
  ctx.fillText(kicker, textX, ty + 16);

  ctx.fillStyle = "#FFFFFF";
  ctx.font = skiaFont(34, 400);
  ctx.fillText(title, textX, ty + 46);

  if (subtitle) {
    ctx.fillStyle = "#CBD5E1";
    ctx.font = skiaFont(24, 400);
    ctx.fillText(subtitle, textX, ty + 88);
  }

  // Live progress hairline along bottom
  const prog = clamp01(localT / Math.max(0.2, durationSec));
  fillRoundedRect(ctx, tx + 20, ty + toastH - 6, (toastW - 40) * prog, 4, 2, accent);
  ctx.restore();
};

/** Pack C4: Curved Pointer Callout anchored to (anchorX, anchorY) */
const pointerCallout: SnippetRenderer = (c) => {
  const { ctx, brand, props, palette, localT } = c;
  const target = resolveAnchorPoint(brand, c.anchor, 0.5, 0.5);
  const label = str(props.label ?? props.title, "Look closer here");
  const subtitle = str(props.subtitle, "");
  const sidePref = str(props.side, "auto").toLowerCase();
  const useRough = props.rough !== false;

  // Pick a label offset that stays inside the safe margins and points cleanly to target.
  const placeLeft = sidePref === "left" || (sidePref === "auto" && target.x > brand.width * 0.54);
  const placeTop = sidePref === "top";
  const lx = placeTop
    ? Math.max(220, Math.min(brand.width - 220, target.x))
    : placeLeft
      ? Math.max(230, target.x - 250)
      : Math.min(brand.width - 230, target.x + 250);
  const ly = placeTop
    ? Math.max(220, target.y - 220)
    : Math.max(220, target.y - 170);

  const drawP = easeOutCubic(localT / 0.45);
  const pulse = 1 + 0.18 * Math.sin(localT * 5);

  // Pulsing target dot at subject anchor
  ctx.save();
  ctx.beginPath();
  ctx.arc(target.x, target.y, 18 * pulse, 0, Math.PI * 2);
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = 3.5;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(target.x, target.y, 8, 0, Math.PI * 2);
  ctx.fillStyle = palette.accent;
  ctx.fill();

  // Curved pointer arrow from label toward subject
  const sx = lx;
  const sy = ly + 42;
  const ex = target.x + (sx < target.x ? -20 : 20);
  const ey = target.y - 18;
  const ctrlX = (sx + ex) / 2 + (sx < ex ? 40 : -40);
  const ctrlY = Math.min(sy, ey) - 24;

  const steps = 22;
  const endStep = Math.max(1, Math.floor(steps * drawP));
  const pts: Array<[number, number]> = [];
  for (let i = 0; i <= endStep; i++) {
    const u = i / steps;
    const x = (1 - u) * (1 - u) * sx + 2 * (1 - u) * u * ctrlX + u * u * ex;
    const y = (1 - u) * (1 - u) * sy + 2 * (1 - u) * u * ctrlY + u * u * ey;
    pts.push([x, y]);
  }

  if (pts.length >= 2) {
    if (useRough) {
      const gen = (rough as unknown as { generator: () => any }).generator();
      const drawable = gen.linearPath(pts, { stroke: palette.accent, strokeWidth: 5, roughness: 1.2, seed: 7 });
      for (const op of gen.toPaths(drawable)) {
        ctx.strokeStyle = op.stroke || palette.accent;
        ctx.lineWidth = op.strokeWidth || 5;
        ctx.lineCap = "round";
        ctx.stroke(new Path2D(op.d));
      }
    } else {
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.strokeStyle = palette.accent;
      ctx.lineWidth = 5;
      ctx.lineCap = "round";
      ctx.stroke();
    }

    // Arrowhead at the final point
    const [x2, y2] = pts[pts.length - 1];
    const [x1, y1] = pts[pts.length - 2];
    const ang = Math.atan2(y2 - y1, x2 - x1);
    const headLen = 20;
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - headLen * Math.cos(ang - 0.45), y2 - headLen * Math.sin(ang - 0.45));
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - headLen * Math.cos(ang + 0.45), y2 - headLen * Math.sin(ang + 0.45));
    ctx.strokeStyle = palette.accent;
    ctx.lineWidth = 5;
    ctx.lineCap = "round";
    ctx.stroke();
  }

  // Callout pill at (lx, ly)
  const pillW = Math.min(460, Math.max(260, label.length * 22 + 72));
  const pillH = subtitle ? 104 : 68;
  const pop = easeOutBack(localT / 0.35);
  ctx.translate(lx, ly);
  ctx.scale(pop, pop);
  fillRoundedRect(ctx, -pillW / 2, -pillH / 2, pillW, pillH, 18, "rgba(10, 14, 24, 0.88)", palette.accent, 2.5);
  drawWrappedBlock(ctx, label, 0, subtitle ? -34 : -18, pillW - 36, 32, c.fontFamily, "#FFFFFF", 1.15);
  if (subtitle) {
    drawWrappedBlock(ctx, subtitle, 0, 10, pillW - 36, 24, c.fontFamily, palette.accent, 1.15);
  }
  ctx.restore();
};

export const SNIPPET_REGISTRY: Record<string, SnippetRenderer> = {
  "rve-grid-pulse": backgroundGrid,
  "rve-bokeh-circles": bokehBackground,
  "core-donut-chart": donutChart,
  "rve-donut-chart": donutChart,
  "dataviz-donut-kpi": donutChart,
  "core-bar-chart": barChart,
  "rve-bullet-chart": bulletChart,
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
  "core-explainer-flow": explainerFlow,
  "core-funnel-chart": funnelChart,
  "rve-end-card": ctaCard,
  "stories-interactive-emoji-slider": emojiSlider,
  "rve-sound-wave": soundWave,
  "rve-editorial-cover": editorialCover,
  "rve-chapter-title": chapterTitle,
  "rve-lower-third": lowerThird,
  "rve-animated-text": genericHero,
  "skia-line-area": lineAreaChart,
  "skia-rough-callout": roughCallout,
  "skia-icon-grid": iconGrid,
  "skia-starfield-particles": starfieldParticles,
  "skia-qr-cta": qrCta,
  "skia-canvas-draw": canvasDraw,
  "skia-mind-map": mindMap,
  "skia-venn-diagram": vennDiagram,
  "skia-cycle-loop": cycleLoop,
  "skia-gauge-meter": gaugeMeter,
  "skia-anatomy-callout": anatomyCallout,
  "skia-bar-race": barRace,
  "skia-matrix-quadrant": matrixQuadrant,
  "skia-wave-ribbon": waveRibbon,
  "skia-pyramid-tiers": pyramidTiers,
  // Pack A: Editorial & Documentary Overlays
  "skia-spotlight-loupe": spotlightLoupe,
  "skia-date-stamp": dateStamp,
  "skia-map-pin": mapPin,
  "skia-highlighter-card": highlighterCard,
  "skia-scale-compare": scaleCompare,
  // Pack B: Multi-Visual & PiP Compositing
  "skia-split-frame": splitFrame,
  "skia-pip-card": pipCard,
  "skia-sticker-pop": stickerPop,
  // Pack C: Diegetic UI & Viral Hook Elements
  "skia-chat-thread": chatThread,
  "skia-verdict-stamp": verdictStamp,
  "skia-alert-toast": alertToast,
  "skia-pointer-callout": pointerCallout,
  // Pack D: v2 Typography, Path, Geo, Data-Viz & Physics
  ...SNIPPET_V2_REGISTRY,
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
