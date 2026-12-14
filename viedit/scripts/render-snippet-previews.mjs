#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Canvas } from "skia-canvas";
import { OCTOPUS_BRAND_KIT } from "../dist/skia/brandKit.js";
import { drawBackground, registerBundledSkiaFonts } from "../dist/skia/layout.js";
import { resolveSnippetPalette, resolveSnippetRenderer } from "../dist/skia/snippets.js";
import { SUPPORTED_SNIPPET_IDS } from "../dist/skia/supportedSnippets.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const outDir = path.join(root, "static", "templates");
fs.mkdirSync(outDir, { recursive: true });

registerBundledSkiaFonts();

const SAMPLE_PROPS = {
  "skia-canvas-draw": {
    kicker: "DRAW ENGINE",
    title: "Agentic Canvas",
    commands: [
      { type: "grid", cols: 6, rows: 6, opacity: 0.3 },
      { type: "circle", cx: 260, cy: 480, r: 125, fill: "accent", opacity: 0.22, stroke: "accent" },
      { type: "icon", name: "Cpu", x: 260, y: 480, size: 96, color: "accent" },
      { type: "arrow", x1: 395, y1: 480, x2: 590, y2: 480, stroke: "accent2", lineWidth: 6, curved: true },
      { type: "rect", x: 600, y: 360, w: 270, h: 240, r: 24, stroke: "accent2", fill: "paper", rough: true },
      { type: "text", x: 735, y: 445, text: "Custom\nVisual", size: 42, color: "ink" },
      { type: "badge", x: 500, y: 820, text: "14 Primitives + Rough.js + Lucide" },
    ],
  },
  "skia-mind-map": {
    center: "Viral Hook",
    items: ["Curiosity", "Contrast", "Emotion", "Visual", "Payoff"],
    icons: ["Sparkles", "Zap", "Heart", "Eye", "Rocket"],
  },
  "skia-venn-diagram": {
    title: "The Sweet Spot",
    items: ["Story", "Data", "Design"],
    center: "High Retention",
  },
  "skia-cycle-loop": {
    title: "Habit Loop",
    items: ["Cue", "Craving", "Response", "Reward"],
  },
  "skia-gauge-meter": {
    title: "Efficiency Index",
    value: 88,
    suffix: "%",
    subtitle: "Top 5% benchmark",
  },
  "skia-anatomy-callout": {
    title: "Neural Core",
    icon: "Brain",
    items: ["Prefrontal", "Amygdala", "Hippocampus", "Synapse"],
  },
  "skia-bar-race": {
    title: "Adoption Leaders",
    items: ["AI Video", "Short Form", "Podcasts", "Newsletters"],
    values: [94, 82, 61, 45],
  },
  "skia-matrix-quadrant": {
    title: "Impact vs Effort",
    xLabel: "Effort →",
    yLabel: "Impact ↑",
    quadrants: ["Quick Wins", "Big Bets", "Fill-ins", "Avoid"],
  },
  "skia-wave-ribbon": {
    title: "Smooth D3 Waves",
  },
  "skia-pyramid-tiers": {
    title: "Growth Pyramid",
    items: ["Brand", "Retention", "Product", "Distribution"],
  },
  "skia-spotlight-loupe": {
    kicker: "DETAIL FOCUS",
    title: "Ancient Fossilized Fin",
    anchorX: 0.52,
    anchorY: 0.45,
    radius: 170,
  },
  "skia-date-stamp": {
    era: "TIME JUMP",
    fromDate: "40M BC",
    toDate: "2026 AD",
    subtitle: "From Ancient Sea to Golden Desert",
  },
  "skia-map-pin": {
    label: "Wadi Al-Hitan",
    coords: "29.26° N, 30.04° E",
    anchorX: 0.56,
    anchorY: 0.44,
    fromX: 0.24,
    fromY: 0.62,
    icon: "compass",
  },
  "skia-highlighter-card": {
    kicker: "ARCHIVE EXCERPT",
    text: "Beneath the Egyptian desert sands,",
    highlight: "40-million-year-old whales still rest.",
    source: "Geological Survey",
  },
  "skia-scale-compare": {
    title: "Size Comparison",
    leftLabel: "Basilosaurus",
    leftValue: 18,
    rightLabel: "Human",
    rightValue: 1.75,
    unit: "m",
  },
  "skia-split-frame": {
    beforeLabel: "40M BC",
    afterLabel: "TODAY",
    orientation: "vertical",
  },
  "skia-pip-card": {
    kicker: "FIELD PHOTO",
    caption: "Fossilized vertebrae in situ",
    tiltDeg: -3.5,
  },
  "skia-sticker-pop": {
    icon: "crown",
    label: "FACT",
    size: 240,
    anchorX: 0.5,
    anchorY: 0.46,
  },
  "skia-chat-thread": {
    title: "MYTH VS FACT",
    messages: [
      { sender: "Viewer", text: "Were there really whales in the Sahara?", side: "left" },
      { sender: "Historian", text: "Yes — the Tethys Ocean covered Egypt 40M years ago.", side: "right" },
    ],
  },
  "skia-verdict-stamp": {
    verdict: "FACT",
    subtitle: "Verified by UNESCO World Heritage records",
    variant: "fact",
  },
  "skia-alert-toast": {
    kicker: "BREAKING FACT",
    title: "Whales Once Walked on Land",
    subtitle: "Fossils still preserve tiny hind legs",
    variant: "breaking",
  },
  "skia-pointer-callout": {
    label: "Hidden Hind Limb",
    subtitle: "Vestigial bone structure",
    anchorX: 0.62,
    anchorY: 0.52,
    rough: true,
  },
  "skia-live-magnifier": {
    label: "تفاصيل النقش الملكي",
    subtitle: "تكبير بصري مباشر",
    anchorX: 0.5,
    anchorY: 0.44,
    zoomFactor: 2.0,
    radius: 195,
  },
  "skia-before-after-wipe": {
    title: "قبل وبعد النقل",
    beforeLabel: "الموقع الأصلي",
    afterLabel: "الموقع الجديد",
  },
  "skia-chapter-ribbon": {
    badge: "٠١",
    title: "المتهم الأول: يوليوس قيصر",
    subtitle: "٤٨ قبل الميلاد",
  },
  "skia-manuscript-quote": {
    quote: "مئات الآلاف من لفائف البردي اختفت عبر قرون",
    source: "أرشيف الإسكندرية",
  },
};

const customFlagIdx = process.argv.indexOf("--custom-id");
const customId = customFlagIdx >= 0 ? process.argv[customFlagIdx + 1] : null;
const customPath =
  process.env.REELS_CUSTOM_SNIPPETS_PATH ||
  path.join(root, "data", "custom_snippets.json");

let customEntry = null;
if (customId && fs.existsSync(customPath)) {
  const raw = JSON.parse(fs.readFileSync(customPath, "utf8"));
  const list = Array.isArray(raw) ? raw : Object.values(raw || {});
  customEntry = list.find((item) => item && item.id === customId) || null;
  if (!customEntry) {
    console.error(`Custom snippet '${customId}' not found in ${customPath}`);
    process.exit(1);
  }
}

const renderAll = process.argv.includes("--all");
const targetIds = customEntry
  ? [customEntry.id]
  : renderAll
    ? SUPPORTED_SNIPPET_IDS
    : Object.keys(SAMPLE_PROPS);

for (const id of targetIds) {
  const outPath = path.join(outDir, `skia-${id}.png`);
  if (!customEntry && !renderAll && !SAMPLE_PROPS[id] && fs.existsSync(outPath)) continue;

  const canvas = new Canvas(1080, 1920);
  const ctx = canvas.getContext("2d");
  const props = customEntry
    ? { ...(customEntry.defaultProps || {}) }
    : SAMPLE_PROPS[id] ?? { title: id, kicker: "SKIA", items: ["One", "Two", "Three"], value: 78, values: [22, 48, 35, 72, 64, 92] };
  const palette = resolveSnippetPalette(customEntry?.palette, OCTOPUS_BRAND_KIT, props);

  drawBackground(ctx, 1080, 1920, 2.2, OCTOPUS_BRAND_KIT);
  const renderer = resolveSnippetRenderer(customEntry ? "skia-canvas-draw" : id);
  renderer({
    ctx,
    props,
    localT: 2.2,
    durationSec: 4.0,
    brand: OCTOPUS_BRAND_KIT,
    fontFamily: OCTOPUS_BRAND_KIT.fonts.headline,
    palette,
  });

  // Resize to 540x960 for lightweight fast-loading PNG previews
  const small = new Canvas(540, 960);
  const sctx = small.getContext("2d");
  sctx.drawImage(canvas, 0, 0, 540, 960);
  const buf = await small.toBuffer("png");
  fs.writeFileSync(outPath, buf);
  console.log(`Rendered ${outPath} (${buf.length} bytes)`);
}
