import { describe, expect, it } from "vitest";
import { Canvas, loadImage } from "skia-canvas";
import { buildPostGradeFilter } from "../src/ffmpeg.js";
import { OCTOPUS_BRAND_KIT } from "../src/skia/brandKit.js";
import { drawVisualEffects } from "../src/skia/effects.js";
import {
  computeKenBurnsRect,
  drawBrandBadge,
  drawProgressBar,
  registerBundledSkiaFonts,
} from "../src/skia/layout.js";
import { drawFrameAt, frameHasContent } from "../src/skia/renderer.js";
import { inferSkiaLayersFromPlan } from "../src/skia/scenes.js";
import { resolveSnippetRenderer } from "../src/skia/snippets.js";
import { SUPPORTED_SNIPPET_IDS } from "../src/skia/supportedSnippets.js";
import {
  compositeBrollTransition,
  computeCameraTransform,
} from "../src/skia/transitions.js";
import { EditPlanSchema } from "../src/types.js";

async function makeSolidImage(w: number, h: number, color: string) {
  const c = new Canvas(w, h, { gpu: false });
  const ctx = c.getContext("2d");
  ctx.fillStyle = color;
  ctx.fillRect(0, 0, w, h);
  return loadImage(await c.toBuffer("png"));
}

async function makeCenterPatchImage(w: number, h: number, color: string) {
  const c = new Canvas(w, h, { gpu: false });
  const ctx = c.getContext("2d");
  ctx.fillStyle = color;
  ctx.fillRect(w * 0.35, h * 0.35, w * 0.3, h * 0.3);
  return loadImage(await c.toBuffer("png"));
}

describe("Visual Enrichment, Transitions, Compositing & Snippets", () => {
  it("supports all 68 Skia snippets including the 4 new documentary snippets", () => {
    expect(SUPPORTED_SNIPPET_IDS.length).toBe(68);
    for (const id of [
      "skia-live-magnifier",
      "skia-before-after-wipe",
      "skia-chapter-ribbon",
      "skia-manuscript-quote",
    ]) {
      expect(SUPPORTED_SNIPPET_IDS).toContain(id);
    }
  });

  it("parses and preserves all new EditPlanSchema visual fields", () => {
    const parsed = EditPlanSchema.parse({
      aspectPreset: "9:16",
      backgroundColor: "#EADBC0",
      colorPreset: "parchment-warm",
      brollTransition: { type: "ink-wash", durationSec: 0.5 },
      cameraMotion: "handheld",
      cameraImpacts: [{ atSec: 2.0, type: "punch", intensity: 0.8, durationSec: 0.35 }],
      backgroundFocusBlur: { enabled: true, maxBlurPx: 5 },
      brolls: [
        {
          asset: "brolls/scene_01.jpg",
          startSec: 0,
          endSec: 4,
          kenBurns: "pan-right",
          kenBurnsIntensity: 1.2,
          focusX: 0.6,
          focusY: 0.4,
          fgCutoutAsset: "work/gpu/scene_01_fg.png",
          fgParallaxScale: 1.06,
        },
        {
          asset: "overlays/rays.mov",
          startSec: 0,
          endSec: 4,
          mode: "overlay",
          layer: "between-bg-and-fg",
          blendMode: "screen",
          opacity: 0.8,
        },
      ],
      snippets: [
        {
          snippetId: "skia-chapter-ribbon",
          startSec: 0.2,
          endSec: 3.5,
          layer: "between-bg-and-fg",
          blendMode: "multiply",
          enterAnim: "pop-spring",
          exitAnim: "wipe-rtl",
          enterSec: 0.4,
          exitSec: 0.3,
          opacity: 0.9,
          transparent: true,
          props: { badge: "٠١", title: "الفصل الأول" },
        },
      ],
      visualEffects: {
        vignette: { enabled: true, strength: 0.22, color: "#2A1A0E" },
        filmGrain: { enabled: true, amount: 0.06 },
        atmosphericHaze: { enabled: true, opacity: 0.2 },
        waterCaustics: { enabled: true, opacity: 0.18 },
        warmHalation: { enabled: true, opacity: 0.2 },
        audioPulse: { enabled: true, amount: 0.24, mode: "vignette" },
        particles: "dust",
      },
      progressBar: {
        enabled: true,
        position: "top",
        color: "#D97706",
        heightPx: 6,
        rtl: true,
        chapterTicks: [0.33, 0.66],
        glow: true,
      },
      brandBadge: { text: "@taaraf.eg", position: "top-left" },
      autoSfx: { hookIn: "whoosh-in", transition: "paper-turn", snippetIn: "pop", volume: 0.35 },
    });

    expect(parsed.colorPreset).toBe("parchment-warm");
    expect(parsed.brollTransition?.type).toBe("ink-wash");
    expect(parsed.brolls[0].kenBurns).toBe("pan-right");
    expect(parsed.brolls[0].fgCutoutAsset).toBe("work/gpu/scene_01_fg.png");
    expect(parsed.brolls[1].blendMode).toBe("screen");
    expect(parsed.snippets[0].layer).toBe("between-bg-and-fg");
    expect(parsed.snippets[0].enterAnim).toBe("pop-spring");
    expect(parsed.progressBar?.rtl).toBe(true);
    expect(parsed.autoSfx?.snippetIn).toBe("pop");
  });

  it("computes distinct Ken Burns rectangles across modes", async () => {
    const img = await makeSolidImage(1080, 1920, "#EADBC0");
    const zoomIn = computeKenBurnsRect(1080, 1920, { img, localT: 3.5, durationSec: 4, kenBurns: "zoom-in" });
    const zoomOut = computeKenBurnsRect(1080, 1920, { img, localT: 3.5, durationSec: 4, kenBurns: "zoom-out" });
    const panRight = computeKenBurnsRect(1080, 1920, { img, localT: 3.5, durationSec: 4, kenBurns: "pan-right" });
    const panLeft = computeKenBurnsRect(1080, 1920, { img, localT: 3.5, durationSec: 4, kenBurns: "pan-left" });

    expect(zoomIn.dw).toBeGreaterThan(zoomOut.dw);
    expect(panRight.dx).not.toBe(panLeft.dx);
  });

  it("blends outgoing and incoming b-rolls across native Skia transitions", async () => {
    const w = 240;
    const h = 320;
    const fromC = new Canvas(w, h, { gpu: false });
    fromC.getContext("2d").fillStyle = "#FF0000";
    fromC.getContext("2d").fillRect(0, 0, w, h);

    const toC = new Canvas(w, h, { gpu: false });
    toC.getContext("2d").fillStyle = "#0000FF";
    toC.getContext("2d").fillRect(0, 0, w, h);

    for (const type of [
      "crossfade",
      "ink-wash",
      "whip-pan-left",
      "zoom-through",
      "light-leak-flash",
      "paper-tear",
      "iris-focus",
    ] as const) {
      const out = new Canvas(w, h, { gpu: false });
      compositeBrollTransition(out.getContext("2d"), fromC, toC, w, h, type, 0.5);
      const raw = await out.toBuffer("raw");
      const midIdx = (Math.floor(h / 2) * w + Math.floor(w / 2)) * 4;
      const cornerIdx = (10 * w + 10) * 4;
      const sum = raw[midIdx] + raw[midIdx + 2] + raw[cornerIdx] + raw[cornerIdx + 2];
      expect(sum).toBeGreaterThan(100);
    }
  });

  it("computes handheld camera motion and timed camera impacts", () => {
    const cam = computeCameraTransform(1.5, 1.5, 4, 1080, 1920, "handheld", [
      { atSec: 1.4, type: "flash", intensity: 1.0, durationSec: 0.4 },
    ]);
    expect(cam.scale).toBeGreaterThan(1.02);
    expect(cam.flashAlpha).toBeGreaterThan(0.1);
  });

  it("renders 2.5D behind-subject layering (fgCutoutAsset over between-bg-and-fg snippet)", async () => {
    registerBundledSkiaFonts();
    const w = 360;
    const h = 640;
    const bgImg = await makeSolidImage(w, h, "#102030");
    const fgImg = await makeCenterPatchImage(w, h, "#00FF00");

    const plan = EditPlanSchema.parse({
      width: w,
      height: h,
      fps: 30,
      backgroundColor: "#000000",
      brolls: [
        {
          asset: "bg.png",
          startSec: 0,
          endSec: 4,
          kenBurns: "none",
          fgCutoutAsset: "fg.png",
          fgParallaxScale: 1.0,
        },
      ],
      snippets: [
        {
          snippetId: "skia-canvas-draw",
          startSec: 0,
          endSec: 4,
          layer: "between-bg-and-fg",
          transparent: true,
          enterAnim: "none",
          exitAnim: "none",
          props: {
            coordSpace: "normalized",
            fullscreen: true,
            commands: [{ type: "rect", x: 0, y: 0, w: 1000, h: 1000, fill: "#FF0000" }],
          },
        },
      ],
    });

    const canvas = new Canvas(w, h, { gpu: false });
    const ctx = canvas.getContext("2d");
    const ov = new Canvas(w, h, { gpu: false });
    await drawFrameAt(
      {
        plan,
        brand: { ...OCTOPUS_BRAND_KIT, width: w, height: h },
        layers: inferSkiaLayersFromPlan(plan),
        canvas,
        ctx,
        overlayCanvas: ov,
        overlayCtx: ov.getContext("2d"),
        brollImages: new Map([
          ["bg.png", bgImg],
          ["fg.png", fgImg],
        ]),
        brollVideos: new Map(),
        captionFontFamily: "Lalezar",
        totalFrames: 120,
      },
      1.0
    );

    const raw = await canvas.toBuffer("raw");
    // Center pixel must be green (fgCutoutAsset on top of red midground snippet)
    const center = (Math.floor(h / 2) * w + Math.floor(w / 2)) * 4;
    expect(raw[center + 1]).toBeGreaterThan(200);
    expect(raw[center]).toBeLessThan(40);
    // Outer corner pixel must be red (midground snippet visible around cutout)
    const corner = (20 * w + 20) * 4;
    expect(raw[corner]).toBeGreaterThan(200);
    expect(raw[corner + 1]).toBeLessThan(40);
  });

  it("renders all 4 new storytelling Skia snippets cleanly", async () => {
    registerBundledSkiaFonts();
    const bgImg = await makeSolidImage(1080, 1920, "#D97706");
    for (const id of [
      "skia-live-magnifier",
      "skia-before-after-wipe",
      "skia-chapter-ribbon",
      "skia-manuscript-quote",
    ]) {
      const c = new Canvas(1080, 1920, { gpu: false });
      const ctx = c.getContext("2d");
      const renderer = resolveSnippetRenderer(id);
      renderer({
        ctx,
        props: {
          title: "اختبار بصري",
          label: "عدسة",
          quote: "نص تاريخي مهم",
          badge: "٠١",
        },
        localT: 1.5,
        durationSec: 4.0,
        brand: OCTOPUS_BRAND_KIT,
        fontFamily: "Lalezar",
        palette: {
          ink: "#1F1812",
          paper: "transparent",
          accent: "#D97706",
          accent2: "#1E3A5F",
          muted: "#6B4E2E",
        },
        transparent: true,
        activeBgImage: bgImg,
      });
      const raw = await c.toBuffer("raw");
      expect(frameHasContent(new Uint8Array(raw), 1080, 1920, "#000000")).toBe(true);
    }
  });

  it("renders upgraded visualEffects, RTL progressBar, brandBadge, and colorPreset filters", async () => {
    registerBundledSkiaFonts();
    const c = new Canvas(360, 640, { gpu: false });
    const ctx = c.getContext("2d");
    const drew = drawVisualEffects(
      ctx,
      {
        vignette: { enabled: true, strength: 0.3, radius: 0.6 },
        filmGrain: { enabled: true, amount: 0.1 },
        atmosphericHaze: { enabled: true, opacity: 0.25, color: "#F5E6CC", speed: 0.8 },
        waterCaustics: { enabled: true, opacity: 0.2, color: "#BAE6FD", speed: 1.0 },
        warmHalation: { enabled: true, opacity: 0.25, color: "#EA580C" },
        audioPulse: { enabled: true, amount: 0.3, color: "#F59E0B", mode: "border" },
        particles: "dust",
      },
      360,
      640,
      1.2,
      36,
      { audioLevel: 0.85, backgroundColor: "#EADBC0" }
    );
    expect(drew).toBe(true);
    expect(
      drawProgressBar(ctx, 0.4, 360, 640, OCTOPUS_BRAND_KIT, {
        enabled: true,
        position: "top",
        color: "#D97706",
        trackColor: "rgba(0,0,0,0.2)",
        heightPx: 6,
        rtl: true,
        chapterTicks: [0.25, 0.5, 0.75],
        glow: true,
      })
    ).toBe(true);
    expect(
      drawBrandBadge(ctx, 360, 640, OCTOPUS_BRAND_KIT, {
        text: "@taaraf.eg",
        position: "top-left",
        accentColor: "#F59E0B",
      })
    ).toBe(true);

    const vf = buildPostGradeFilter(undefined, {
      colorPreset: "parchment-warm",
      videoEffect: "chromatic-aberration",
    });
    expect(vf).toContain("colorbalance");
    expect(vf).toContain("rgbashift");
  });

  it("suppresses default @taaraf.eg handle on rve-end-card when handle is explicitly empty string", async () => {
    registerBundledSkiaFonts();
    const renderEndCard = async (props: Record<string, unknown>) => {
      const c = new Canvas(1080, 1920, { gpu: false });
      const ctx = c.getContext("2d");
      resolveSnippetRenderer("rve-end-card")({
        ctx,
        props,
        localT: 1.0,
        durationSec: 3.0,
        brand: OCTOPUS_BRAND_KIT,
        fontFamily: "Lalezar",
        palette: {
          ink: "#FFFFFF",
          paper: "transparent",
          accent: "#FACC15",
          accent2: "#38BDF8",
          muted: "#94A3B8",
        },
        transparent: true,
      });
      const raw = await c.toBuffer("raw");
      // Sample the kicker band around y = brand.height * 0.34 + 60 (~712px)
      let nonZero = 0;
      for (let y = 700; y <= 725; y++) {
        for (let x = 340; x <= 740; x++) {
          if (raw[(y * 1080 + x) * 4 + 3] > 20) nonZero++;
        }
      }
      return nonZero;
    };

    const withDefault = await renderEndCard({ title: "شكراً للمتابعة" });
    const withEmpty = await renderEndCard({ title: "شكراً للمتابعة", handle: "" });
    expect(withDefault).toBeGreaterThan(200);
    expect(withEmpty).toBe(0);
  });

  it("wraps skia-arabic-calligraphy subtitle cleanly when fontScale > 1", async () => {
    registerBundledSkiaFonts();
    const c = new Canvas(1080, 1920, { gpu: false });
    const ctx = c.getContext("2d");
    resolveSnippetRenderer("skia-arabic-calligraphy")({
      ctx,
      props: {
        text: "أبو سمبل",
        subtitle: "معبد اتفكك واتنقل حتة حتة من مكانه الأصلي بالكامل",
        fontSize: 96,
        fontScale: 1.35,
      },
      localT: 2.0,
      durationSec: 4.0,
      brand: OCTOPUS_BRAND_KIT,
      fontFamily: "Lalezar",
      palette: {
        ink: "#1F1812",
        paper: "transparent",
        accent: "#D97706",
        accent2: "#1E3A5F",
        muted: "#6B4E2E",
      },
      transparent: true,
    });
    const raw = await c.toBuffer("raw");
    expect(frameHasContent(new Uint8Array(raw), 1080, 1920, "#000000")).toBe(true);
  });
});
