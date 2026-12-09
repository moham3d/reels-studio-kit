import fs from "node:fs";
import path from "node:path";
import { z } from "zod";

export const BrandKitSchema = z.object({
  name: z.string().default("taaraf-octopus"),
  channelHandle: z.string().default("@taaraf.eg"),
  width: z.number().int().positive().default(1080),
  height: z.number().int().positive().default(1920),
  fps: z.number().int().positive().default(30),
  colors: z
    .object({
      bgTop: z.string().default("#02060D"),
      bgBottom: z.string().default("#04101F"),
      glowPrimary: z.string().default("rgba(56, 189, 248, 0.18)"),
      glowSecondary: z.string().default("rgba(14, 165, 233, 0.10)"),
      accent: z.string().default("#38BDF8"),
      accentLight: z.string().default("#7DD3FC"),
      accentWarm: z.string().default("#F87171"),
      cardBg: z.string().default("rgba(8, 22, 38, 0.76)"),
      cardBorder: z.string().default("rgba(56, 189, 248, 0.28)"),
      textPrimary: z.string().default("#FFFFFF"),
      textMuted: z.string().default("#94A3B8"),
      progressBar: z.string().default("#38BDF8"),
      progressTrack: z.string().default("rgba(255, 255, 255, 0.14)"),
    })
    .default({}),
  fonts: z
    .object({
      headline: z.string().default("Cairo"),
      body: z.string().default("Tajawal"),
      caption: z.string().default("MarkaziText"),
      kicker: z.string().default("IBMPlex"),
    })
    .default({}),
  motion: z
    .object({
      enterSec: z.number().positive().default(0.45),
      exitSec: z.number().positive().default(0.3),
    })
    .default({}),
  safeZone: z
    .object({
      top: z.number().nonnegative().default(130),
      bottom: z.number().nonnegative().default(320),
      side: z.number().nonnegative().default(72),
    })
    .default({}),
  caption: z
    .object({
      fontSize: z.number().positive().default(62),
      bottomOffset: z.number().positive().default(165),
      maxWidth: z.number().positive().default(920),
      strokeWidth: z.number().nonnegative().default(4),
      strokeColor: z.string().default("rgba(0, 0, 0, 0.88)"),
      highlightColor: z.string().default("#7DD3FC"),
    })
    .default({}),
  progressBar: z
    .object({
      enabled: z.boolean().default(true),
      heightPx: z.number().positive().default(6),
    })
    .default({}),
});

export type BrandKit = z.infer<typeof BrandKitSchema>;

export const OCTOPUS_BRAND_KIT: BrandKit = BrandKitSchema.parse({});

export function loadBrandKit(projectDir: string): BrandKit {
  const candidates = [
    process.env.VIEDIT_BRAND_KIT?.trim(),
    path.join(projectDir, "brand-kit.json"),
  ].filter((p): p is string => Boolean(p));

  for (const file of candidates) {
    if (fs.existsSync(file)) {
      const raw = JSON.parse(fs.readFileSync(file, "utf8"));
      return BrandKitSchema.parse(raw);
    }
  }
  return OCTOPUS_BRAND_KIT;
}
