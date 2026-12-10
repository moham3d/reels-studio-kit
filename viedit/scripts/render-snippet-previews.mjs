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
