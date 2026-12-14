import { describe, expect, it } from "vitest";
import { Canvas } from "skia-canvas";
import { shapeTextToOutlines } from "../src/skia/arabicGlyphs.js";
import { OCTOPUS_BRAND_KIT } from "../src/skia/brandKit.js";
import { drawLucideIcon, PALETTES, resolveSnippetPalette } from "../src/skia/drawEngine.js";
import { buildProjectedRegion } from "../src/skia/geoData.js";
import { buildParchmentPalette, contrastRatio, ensureOklchContrast } from "../src/skia/paletteUtils.js";
import { morphSvgPath, sampleSvgPathAt } from "../src/skia/pathEffects.js";
import { resolveSnippetRenderer, supportedSnippetIds } from "../src/skia/snippets.js";

const NEW_SNIPPET_IDS = [
  "skia-arabic-calligraphy",
  "skia-route-trace",
  "skia-shape-morph",
  "skia-geo-map",
  "skia-topo-wash",
  "skia-voronoi-mosaic",
  "skia-sankey-flow",
  "skia-force-network",
  "skia-physics-drop",
] as const;

function countOpaquePixels(canvas: Canvas): number {
  const ctx = canvas.getContext("2d");
  const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  let nonZero = 0;
  for (let i = 3; i < data.length; i += 4) {
    if (data[i] > 10) nonZero++;
  }
  return nonZero;
}

describe("Phase 1 Skia/Node v2 expansion", () => {
  it("registers all 9 new v2 snippets in SNIPPET_REGISTRY", () => {
    const ids = new Set(supportedSnippetIds());
    for (const id of NEW_SNIPPET_IDS) {
      expect(ids.has(id)).toBe(true);
    }
  });

  it("shapes Arabic text with HarfBuzz + opentype.js into positioned glyph outlines", () => {
    const shaped = shapeTextToOutlines("أسرار الأهرامات", "Lalezar", 92);
    expect(shaped.rtl).toBe(true);
    expect(shaped.totalWidth).toBeGreaterThan(100);
    const withPaths = shaped.glyphs.filter((g) => g.svgPath.length > 0);
    expect(withPaths.length).toBeGreaterThanOrEqual(8);
  });

  it("samples SVG path properties and morphs shapes via Flubber", () => {
    const d = "M 10 10 L 110 10 L 110 110";
    const mid = sampleSvgPathAt(d, 0.5);
    expect(mid.totalLength).toBeCloseTo(200, 1);
    expect(mid.x).toBeCloseTo(110, 1);
    expect(mid.y).toBeCloseTo(10, 1);

    const morphed = morphSvgPath(
      "M 0 0 L 100 0 L 50 100 Z",
      "M 0 0 L 100 0 L 100 100 L 0 100 Z",
      0.5
    );
    expect(morphed).toBeDefined();
  });

  it("generates WCAG-compliant parchment palettes via culori", () => {
    expect(PALETTES["parchment-ink"]).toBeDefined();
    expect(PALETTES["parchment-nile"]).toBeDefined();
    const built = buildParchmentPalette("#C2410C", "#EADBC0");
    expect(contrastRatio(built.ink, built.paper)).toBeGreaterThanOrEqual(7.0);
    expect(contrastRatio(built.muted, built.paper)).toBeGreaterThanOrEqual(4.5);
    const fixed = ensureOklchContrast("#DDD3BE", "#EADBC0", 4.5);
    expect(contrastRatio(fixed, "#EADBC0")).toBeGreaterThanOrEqual(4.5);
  });

  it("projects Natural Earth Egypt & Nile TopoJSON via d3-geo", () => {
    const proj = buildProjectedRegion("egypt", { x: 40, y: 200, w: 1000, h: 700 });
    expect(proj.egyptFeature).not.toBeNull();
    expect(proj.nilePathSvg).toBeTruthy();
  });

  it("renders Iconify tabler:* and ph:* icons as well as Lucide icons", () => {
    const canvas = new Canvas(200, 200, { gpu: false });
    const ctx = canvas.getContext("2d");
    drawLucideIcon(ctx, "tabler:pyramid", 60, 100, 64, "#B45309", 2.5);
    drawLucideIcon(ctx, "ph:compass-rose-bold", 140, 100, 64, "#1F1812", 2.5);
    expect(countOpaquePixels(canvas)).toBeGreaterThan(200);
  });

  it.each(NEW_SNIPPET_IDS)("renders non-empty deterministic frames for %s", (snippetId) => {
    const renderer = resolveSnippetRenderer(snippetId);
    const palette = resolveSnippetPalette("parchment-ink", OCTOPUS_BRAND_KIT);

    const c1 = new Canvas(1080, 1920, { gpu: false });
    const ctx1 = c1.getContext("2d");
    renderer({
      ctx: ctx1,
      props: { palette: "parchment-ink" },
      localT: 1.2,
      durationSec: 3.0,
      brand: OCTOPUS_BRAND_KIT,
      fontFamily: "Lalezar",
      palette,
      placement: "center",
      transparent: true,
    });

    const pixels1 = countOpaquePixels(c1);
    expect(pixels1).toBeGreaterThan(500);

    // Determinism check: second render at same localT must produce identical pixel count
    const c2 = new Canvas(1080, 1920, { gpu: false });
    const ctx2 = c2.getContext("2d");
    renderer({
      ctx: ctx2,
      props: { palette: "parchment-ink" },
      localT: 1.2,
      durationSec: 3.0,
      brand: OCTOPUS_BRAND_KIT,
      fontFamily: "Lalezar",
      palette,
      placement: "center",
      transparent: true,
    });
    expect(countOpaquePixels(c2)).toBe(pixels1);
  });
});
