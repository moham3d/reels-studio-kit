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
  fillRoundedRect,
  PALETTES,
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
  isRtlText,
} from "./layout.js";
import { SUPPORTED_SNIPPET_IDS } from "./supportedSnippets.js";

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
  const { ctx, brand, palette, props } = c;
  const box = resolvePlacementBox(brand, height, c.placement ?? "center");
  const isTransparent =
    c.transparent === true ||
    props.transparent === true ||
    props.showCard === false ||
    palette.paper === "transparent";
  if (!isTransparent) {
    drawGlassCard(ctx, box.x, box.y, box.w, box.h, brand, {
      glowColor: brand.colors.glowPrimary,
      bgColor: /^#[0-9a-f]{6}$/i.test(palette.paper) ? `${palette.paper}E6` : "rgba(8, 22, 38, 0.82)",
      borderColor: `${palette.accent}66`,
    });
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
    drawGlassCard(ctx, cx, cy, cellW, cellH, brand, { radius: 20 });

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

  drawKicker(ctx, brand.channelHandle, box.x + box.w / 2, box.y + 44, brand);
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
  ctx.font = `800 76px "${c.fontFamily}", sans-serif`;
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
    ctx.font = `800 26px "${c.fontFamily}", sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(`#${i + 1}`, box.x + 59, y + 29);

    ctx.fillStyle = palette.ink;
    ctx.font = `700 28px "${c.fontFamily}", sans-serif`;
    ctx.textAlign = isRtlText(label) ? "right" : "left";
    ctx.textBaseline = "top";
    ctx.fillText(label, isRtlText(label) ? box.x + 98 + barMaxW : box.x + 98, y);
    fillRoundedRect(ctx, box.x + 98, y + 38, w, 24, 12, col);
    ctx.fillStyle = palette.ink;
    ctx.font = `700 24px "${c.fontFamily}", sans-serif`;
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

const SNIPPET_REGISTRY: Record<string, SnippetRenderer> = {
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
