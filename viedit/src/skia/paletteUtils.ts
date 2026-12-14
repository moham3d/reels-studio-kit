import { converter, formatHex, parse, wcagContrast } from "culori";

const toOklch = converter("oklch");

export interface CuloriPaletteSpec {
  ink: string;
  paper: string;
  accent: string;
  accent2: string;
  muted: string;
}

/**
 * Computes WCAG 2.1 contrast ratio between two CSS colors via `culori`.
 */
export function contrastRatio(fg: string, bg: string): number {
  const a = parse(fg);
  const b = parse(bg);
  if (!a || !b) return 1;
  return wcagContrast(a, b);
}

/**
 * Adjusts foreground lightness in perceptual OKLCH space until it satisfies `minRatio`
 * against `bg`, preserving hue and chroma as closely as possible.
 */
export function ensureOklchContrast(fg: string, bg: string, minRatio = 4.5): string {
  const fgParsed = parse(fg);
  const bgParsed = parse(bg);
  if (!fgParsed || !bgParsed) return fg;
  if (wcagContrast(fgParsed, bgParsed) >= minRatio) return formatHex(fgParsed) ?? fg;

  const bgLch = toOklch(bgParsed);
  const fgLch = toOklch(fgParsed);
  if (!bgLch || !fgLch) return fg;

  // Move away from background lightness
  const darken = (bgLch.l ?? 0.5) >= 0.5;
  let l = fgLch.l ?? 0.5;
  for (let step = 0; step < 24; step++) {
    l = darken ? Math.max(0.06, l - 0.04) : Math.min(0.97, l + 0.04);
    const candidate = { mode: "oklch" as const, l, c: fgLch.c ?? 0, h: fgLch.h };
    if (wcagContrast(candidate, bgParsed) >= minRatio) {
      return formatHex(candidate) ?? fg;
    }
  }
  return darken ? "#1A140E" : "#FAF5EB";
}

/**
 * Generates a harmonious parchment-aligned palette from a single base accent hex
 * using OKLCH lightness/hue shifts and automatic WCAG contrast verification.
 */
export function buildParchmentPalette(
  accentHex: string,
  paperHex = "#EADBC0"
): CuloriPaletteSpec {
  const baseAccent = toOklch(accentHex) ?? { mode: "oklch" as const, l: 0.52, c: 0.14, h: 48 };
  const h = baseAccent.h ?? 48;
  const accent2Raw = formatHex({
    mode: "oklch",
    l: Math.min(0.55, Math.max(0.35, baseAccent.l ?? 0.48)),
    c: Math.min(0.18, (baseAccent.c ?? 0.12) + 0.02),
    h: (h + 150) % 360,
  }) ?? "#1E3A5F";

  return {
    ink: ensureOklchContrast("#1F1812", paperHex, 7.0),
    paper: paperHex,
    accent: ensureOklchContrast(accentHex, paperHex, 3.5),
    accent2: ensureOklchContrast(accent2Raw, paperHex, 3.5),
    muted: ensureOklchContrast("#5E4F3B", paperHex, 4.5),
  };
}

/**
 * Curated parchment palette family aligned with the Reels Studio Unified Visual Identity
 * (aged parchment #EADBC0, sepia ink, burnt ochre, Nile indigo, glowing terracotta focal pop).
 */
export const PARCHMENT_PALETTES: Record<string, CuloriPaletteSpec> = {
  "parchment-ink": {
    ink: "#1F1812",
    paper: "#EADBC0",
    accent: "#C2410C",
    accent2: "#1E3A5F",
    muted: "#5C4D3A",
  },
  "parchment-nile": {
    ink: "#17202A",
    paper: "#E9DEC7",
    accent: "#1D4E89",
    accent2: "#B45309",
    muted: "#4F5D6B",
  },
  "parchment-ochre": {
    ink: "#23170D",
    paper: "#EFE1C4",
    accent: "#B45309",
    accent2: "#DC2626",
    muted: "#6B553B",
  },
  "parchment-indigo": {
    ink: "#191B2E",
    paper: "#E6DAC2",
    accent: "#312E81",
    accent2: "#EA580C",
    muted: "#54526A",
  },
};
