#!/usr/bin/env node
/**
 * Generate src/remotion/snippets/snippetAspectMap.ts from the unified agent catalog.
 *
 * The renderer uses this map to keep snippets aspect-correct:
 *   - 9:16 reels may only use 1080x1920-native (or responsive) snippets.
 *   - 16:9 long videos may only use 1920x1080-native (or responsive) snippets.
 *
 * Run from viedit: `node scripts/generate-snippet-aspect-map.mjs`
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const catalogPath = path.resolve(__dirname, "..", "..", "catalog", "agent-catalog.json");
const outPath = path.resolve(
  __dirname,
  "..",
  "src",
  "remotion",
  "snippets",
  "snippetAspectMap.ts"
);

export function classifyNativeResolution(raw) {
  const value = String(raw || "").trim().toLowerCase();
  if (!value) return "unknown";
  if (value.includes("responsive") || value.includes(" or ")) return "responsive";
  if (value.startsWith("1080x1920")) return "vertical";
  if (value.startsWith("1920x1080")) return "wide";
  return "unknown";
}

if (!fs.existsSync(catalogPath)) {
  if (fs.existsSync(outPath)) {
    console.warn(
      `Catalog missing at ${catalogPath}; keeping existing snippetAspectMap.ts.`
    );
    process.exit(0);
  }
  throw new Error(`Catalog missing at ${catalogPath}`);
}

const catalog = JSON.parse(fs.readFileSync(catalogPath, "utf8"));const snippets = Array.isArray(catalog.snippets) ? catalog.snippets : [];

const entries = [];
for (const item of snippets) {
  const id = String(item?.id || "").trim();
  if (!id) continue;
  entries.push([id, classifyNativeResolution(item?.native_resolution)]);
}
entries.sort(([a], [b]) => a.localeCompare(b));

const counts = entries.reduce(
  (acc, [, cls]) => {
    acc[cls] = (acc[cls] || 0) + 1;
    return acc;
  },
  {}
);

const lines = [
  "// AUTO-GENERATED from catalog/agent-catalog.json — do not edit by hand.",
  "// Regenerate with: node scripts/generate-snippet-aspect-map.mjs",
  "",
  'export type SnippetAspectClass = "vertical" | "wide" | "responsive" | "unknown";',
  "",
  "export const SNIPPET_ASPECT_MAP: Record<string, SnippetAspectClass> = {",
  ...entries.map(([id, cls]) => `  ${JSON.stringify(id)}: ${JSON.stringify(cls)},`),
  "};",
  "",
  "export function getSnippetAspect(snippetId: string): SnippetAspectClass {",
  '  return SNIPPET_ASPECT_MAP[String(snippetId || "").trim()] ?? "unknown";',
  "}",
  "",
];

fs.writeFileSync(outPath, lines.join("\n"), "utf8");
console.log(
  `Wrote ${path.relative(process.cwd(), outPath)} (${entries.length} snippets: ` +
    `vertical=${counts.vertical || 0}, wide=${counts.wide || 0}, ` +
    `responsive=${counts.responsive || 0}, unknown=${counts.unknown || 0})`
);
