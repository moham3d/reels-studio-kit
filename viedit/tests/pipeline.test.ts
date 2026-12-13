import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import {
  loadElevenLabsEnv,
  parseEnvContent,
  slugifyAudioFilename,
  transcriptWordsToCaptions,
} from "../src/elevenlabs.js";
import {
  classifySpeechSegments,
  detectGpuRenderSupport,
  mergeOverlappingSegments,
  parseFps,
  parseSilenceDetectOutput,
} from "../src/ffmpeg.js";
import {
  buildMotionBrollHtml,
  buildStarterHyperframeHtml,
  buildVfxOverlayHtml,
} from "../src/hyperframes.js";
import { Canvas } from "skia-canvas";
import { CREATOR_QA_CHECKLIST } from "../src/mcp.js";
import { OCTOPUS_BRAND_KIT } from "../src/skia/brandKit.js";
import { PALETTES, resolveMotionTone, resolveSnippetPalette } from "../src/skia/drawEngine.js";
import {
  applyEasing,
  drawBandScrims,
  drawCaptions,
  drawTitle,
  easeAnticipate,
  easeOutBack,
  easeOutElastic,
  fitTextToWidth,
  getScaledBands,
  PLATE_BANDS,
  registerBundledSkiaFonts,
  resolveSkiaFontFamily,
  scrimRects,
} from "../src/skia/layout.js";
import { drawSkiaLayers, inferSkiaLayersFromPlan } from "../src/skia/scenes.js";
import { resolveSnippetRenderer } from "../src/skia/snippets.js";
import { SUPPORTED_SNIPPET_IDS } from "../src/skia/supportedSnippets.js";
import {
  buildMotionCopySceneHtml,
  MOTION_COPY_MOVES,
  type MotionCopyPreset,
} from "../src/motionCopy.js";
import {
  computeMinReadableSec,
  resolveProjectPaths,
  saveEditPlan,
} from "../src/project.js";
import { computeTotalFrames } from "../src/timeline.js";
import { OCTOPUS_BRAND_KIT } from "../src/skia/brandKit.js";
import { inferSkiaScenesFromPlan } from "../src/skia/renderer.js";
import { computeCutTimeline } from "../src/timeline.js";
import { EditPlanSchema } from "../src/types.js";

describe("Viedit core pipeline", () => {
  it("parses fractional and integer FPS strings", () => {
    expect(parseFps("30000/1001")).toBe(29.97);
    expect(parseFps("60/1")).toBe(60);
    expect(parseFps(undefined)).toBe(30);
  });

  it("extracts speech segments from FFmpeg silencedetect stderr", () => {
    const stderr = [
      "[silencedetect @ 0x1] silence_start: 0.0",
      "[silencedetect @ 0x1] silence_end: 1.0 | silence_duration: 1.0",
      "[silencedetect @ 0x1] silence_start: 3.5",
      "[silencedetect @ 0x1] silence_end: 4.5 | silence_duration: 1.0",
    ].join("\n");

    const segments = parseSilenceDetectOutput(stderr, 6.0, 0.05);
    expect(segments.length).toBe(2);
    expect(segments[0].startSec).toBeCloseTo(0.95, 2);
    expect(segments[0].endSec).toBeCloseTo(3.55, 2);
    expect(segments[1].startSec).toBeCloseTo(4.45, 2);
    expect(segments[1].endSec).toBeCloseTo(6.0, 2);
  });

  it("merges overlapping or nearly-touching speech segments", () => {
    const merged = mergeOverlappingSegments(
      [
        { startSec: 1.0, endSec: 2.0 },
        { startSec: 2.1, endSec: 3.5 },
        { startSec: 5.0, endSec: 6.0 },
      ],
      0.15
    );
    expect(merged).toEqual([
      { startSec: 1.0, endSec: 3.5 },
      { startSec: 5.0, endSec: 6.0 },
    ]);
  });

  it("resolves existing folder structure conventions", () => {
    const p = resolveProjectPaths("/tmp/demo-reel");
    expect(p.clipsDir).toBe(path.resolve("/tmp/demo-reel", "clips"));
    expect(p.brollsDir).toBe(path.resolve("/tmp/demo-reel", "brolls"));
    expect(p.workDir).toBe(path.resolve("/tmp/demo-reel", "work"));
    expect(p.overlaysDir).toBe(path.resolve("/tmp/demo-reel", "work", "overlays"));
    expect(p.outputVideoPath).toBe(
      path.resolve("/tmp/demo-reel", "output", "final.mp4")
    );
  });

  it("validates EditPlanSchema and computes total frames", () => {
    const plan = EditPlanSchema.parse({
      cuts: [
        { clip: "take1.mp4", startSec: 1, endSec: 4 },
        { clip: "take2.mp4", startSec: 0, endSec: 4, speed: 2 },
      ],
      captions: [
        { startSec: 0, endSec: 2, text: "مرحبا بكم", rtl: true },
      ],
    });
    expect(plan.width).toBe(1080);
    expect(plan.height).toBe(1920);
    expect(plan.fps).toBe(30);
    // 3s at 1x (90 frames) + 2s at 2x (60 frames) = 150 frames
    expect(computeTotalFrames(plan)).toBe(150);
  });

  it("generates valid starter HyperFrames HTML with GSAP and timing attributes", () => {
    const html = buildStarterHyperframeHtml("intro-badge", {
      width: 1080,
      height: 1920,
      fps: 30,
      durationSec: 4,
    });
    expect(html).toContain('data-fps="30"');
    expect(html).toContain('data-duration="4"');
    expect(html).toContain("gsap.min.js");
    expect(html).toContain("intro-badge");
  });

  it("generates transparent vfx-js overlays in boxed and unboxed framing", () => {
    const unboxed = buildVfxOverlayHtml("vfx_glitch", {
      title: "معلومة سريعة",
      effect: "rgb-glitch",
      style: "unboxed",
      icon: "spark",
      durationSec: 3.5,
    });
    expect(unboxed).toContain('data-composition-id="vfx_glitch"');
    expect(unboxed).toContain("./assets/vendor/vfx-core/index.js");
    expect(unboxed).toContain("uGlitch");
    expect(unboxed).toContain("background: transparent;");
    expect(unboxed).toContain('dir="rtl"');

    const crt = buildVfxOverlayHtml("vfx_crt", {
      title: "Retro CRT",
      effect: "crt-retro",
      style: "unboxed",
    });
    expect(crt).toContain("uCrt");

    const boxed = buildVfxOverlayHtml("vfx_holo", {
      title: "Shader Reveal",
      effect: "holo-pixel",
      style: "boxed",
      placement: "bottom-above-captions",
      icon: "chart",
      durationSec: 3.2,
    });
    expect(boxed).toContain('data-composition-id="vfx_holo"');
    expect(boxed).toContain("uPixel");
    expect(boxed).toContain("bottom: 380px;");
    expect(boxed).toContain("border-radius: 26px;");
  });

  it("includes overlay framing and vfx-js shader options in creator Q&A checklist", () => {
    const joined = CREATOR_QA_CHECKLIST.join("\n");
    expect(joined).toContain("boxed");
    expect(joined).toContain("unboxed");
    expect(joined).toContain("rgb-glitch");
    expect(joined).toContain("holo-pixel");
  });

  it("classifies short fragments and marks the last take in each retake cluster", () => {
    const classified = classifySpeechSegments([
      { startSec: 26.7, endSec: 30.5 }, // reading take
      { startSec: 31.2, endSec: 31.6 }, // 0.4s cue fragment
      { startSec: 32.5, endSec: 33.9 }, // rehearsal (gap 2.0s from 30.5)
      { startSec: 35.8, endSec: 39.1 }, // final acted take in cluster 1
      { startSec: 52.5, endSec: 54.8 }, // cluster 2
    ]);
    expect(classified[0].usable).toBe(true);
    expect(classified[0].isLastInCluster).toBe(false);
    expect(classified[1].usable).toBe(false);
    expect(classified[1].skipReason).toBe("short_fragment");
    expect(classified[3].isLastInCluster).toBe(true);
    expect(classified[4].isLastInCluster).toBe(true);
  });

  it("blocks saveEditPlan when strict verification is requested without acting confirmation", async () => {
    const tmpDir = await fs.promises.mkdtemp(path.join(os.tmpdir(), "viedit-strict-"));
    try {
      await expect(
        saveEditPlan(
          tmpDir,
          {
            cuts: [{ clip: "missing.mp4", startSec: 1.0, endSec: 1.4 }],
          },
          { strict: true }
        )
      ).rejects.toThrow(/Strict cut verification blocked saveEditPlan/);
    } finally {
      await fs.promises.rm(tmpDir, { recursive: true, force: true });
    }
  });

  it("supports create-from-scratch plans without cuts and computes overlay duration", () => {
    const plan = EditPlanSchema.parse({
      backgroundColor: "#0f172a",
      hyperframes: [{ sceneId: "intro_stat", startSec: 0, endSec: 4.5 }],
      captions: [{ startSec: 0.5, endSec: 4.0, text: "أهلا بكم", rtl: true }],
    });
    expect(plan.cuts).toEqual([]);
    expect(computeTotalFrames(plan)).toBe(135);
    expect(() => EditPlanSchema.parse({})).toThrow();
  });

  it("generates documentary motion B-rolls and computes reading-time minimums", () => {
    const stat = buildMotionBrollHtml("stat_90", {
      kind: "stat-counter",
      title: "نسبة القطن المطلوبة",
      value: 90,
      suffix: "%",
      sourceTag: "نصيحة طبية",
      placement: "center",
    });
    expect(stat).toContain('data-composition-id="stat_90"');
    expect(stat).toContain("statNum");
    expect(stat).toContain('dir="rtl"');

    const split = buildMotionBrollHtml("cmp_1", {
      kind: "split-compare",
      title: "Comparison",
      leftLabel: "Polyester",
      leftValue: "High Heat",
      rightLabel: "Cotton",
      rightValue: "Breathable",
    });
    expect(split).toContain("halfBad");
    expect(split).toContain("halfGood");

    const quote = buildMotionBrollHtml("qt_1", {
      kind: "quote-highlight",
      title: "Study",
      quote: "Fine particles reach deep into the lungs",
      highlightText: "deep into the lungs",
    });
    expect(quote).toContain("hlBar");

    expect(computeMinReadableSec("Hello world")).toBeGreaterThanOrEqual(1.2);
    expect(computeMinReadableSec("这是一个长一点的中文字幕测试句子")).toBeGreaterThan(3.0);
  });

  it("resolves aspect presets, cut transitions, Remotion effects, and CTA end cards", () => {
    const landscapePlan = EditPlanSchema.parse({
      aspectPreset: "16:9",
      cutTransition: { type: "whip-blur", durationSec: 0.5, timing: "spring" },
      cameraMotion: "punch-in",
      videoEffect: "chromatic-aberration",
      visualEffects: {
        vignette: true,
        filmGrain: { enabled: true, amount: 0.1 },
        lightLeak: true,
        particles: "snow",
      },
      captionStyle: {
        font: "lalezar",
        preset: "word-pill",
        animation: "karaoke-pill",
      },
      progressBar: { enabled: true, position: "top" },
      brandBadge: { text: "@creator", position: "top-left" },
      ctaEndCard: { title: "Follow for more", durationSec: 2 },
      cuts: [
        { clip: "a.mp4", startSec: 0, endSec: 2 },
        { clip: "b.mp4", startSec: 0, endSec: 2, transition: { type: "clock-wipe", durationSec: 0.5 } },
      ],
    });

    expect(landscapePlan.width).toBe(1920);
    expect(landscapePlan.height).toBe(1080);

    const tl = computeCutTimeline(landscapePlan);
    // 60 frames + 60 frames - 15 overlap = 105 cut frames + 60 CTA frames = 165
    expect(tl.totalCutFrames).toBe(105);
    expect(tl.transitionAtSecs.length).toBe(1);
    expect(tl.ctaStartFrame).toBe(105);
    expect(tl.totalFrames).toBe(165);
    expect(computeTotalFrames(landscapePlan)).toBe(165);
  });

  it("builds deterministic Motion-Copy scenes for every preset and exposes move cookbook", () => {
    const presets: MotionCopyPreset[] = [
      "whip-blur",
      "morph-orbit",
      "node-journey",
      "blobs-reveal",
      "glass-card",
      "word-bars",
      "liquid-shape",
      "scramble-title",
      "end-card",
      "manifesto-reel",
    ];

    for (const preset of presets) {
      const html = buildMotionCopySceneHtml(`mc_${preset}`, {
        preset,
        title: "فكرة بتتحرك",
        subtitle: "بنظام واضح",
        items: ["ابدأ بالهيكل", "اعمل إيقاع", "ادّي معنى"],
        url: "example.com",
        metric: "98%",
        progressPct: 92,
      });
      expect(html).toContain(`data-composition-id="mc_${preset}"`);
      expect(html).toContain("window.__timelines");
      expect(html).toContain('dir="rtl"');
    }

    expect(MOTION_COPY_MOVES.length).toBeGreaterThanOrEqual(10);
  });

  it("includes transitions, Remotion effects, Motion-Copy, and finishing kit in Q&A checklist", () => {
    const joined = CREATOR_QA_CHECKLIST.join("\n");
    expect(joined).toContain("cutTransition");
    expect(joined).toContain("whip-blur");
    expect(joined).toContain("lightLeak");
    expect(joined).toContain("word-pill");
    expect(joined).toContain("progressBar");
    expect(joined).toContain("ctaEndCard");
    expect(joined).toContain("ElevenLabs");
  });

  it("parses env content, loads project env safely, and slugifies audio filenames", async () => {
    const parsed = parseEnvContent(
      [
        "# comment",
        'ELEVENLABS_API_KEY="sk_test_123"',
        "export ELEVENLABS_DEFAULT_VOICE_ID='voice_abc'",
        "EMPTY_VAR=",
      ].join("\n")
    );
    expect(parsed.ELEVENLABS_API_KEY).toBe("sk_test_123");
    expect(parsed.ELEVENLABS_DEFAULT_VOICE_ID).toBe("voice_abc");
    expect(parsed.EMPTY_VAR).toBe("");

    const tmpDir = await fs.promises.mkdtemp(path.join(os.tmpdir(), "viedit-env-"));
    const prevVal = process.env.VIEDIT_TEST_ENV_KEY;
    delete process.env.VIEDIT_TEST_ENV_KEY;
    try {
      await fs.promises.writeFile(
        path.join(tmpDir, ".env"),
        "VIEDIT_TEST_ENV_KEY=loaded_from_project\n",
        "utf8"
      );
      loadElevenLabsEnv(tmpDir);
      expect(process.env.VIEDIT_TEST_ENV_KEY).toBe("loaded_from_project");
    } finally {
      if (prevVal === undefined) delete process.env.VIEDIT_TEST_ENV_KEY;
      else process.env.VIEDIT_TEST_ENV_KEY = prevVal;
      await fs.promises.rm(tmpDir, { recursive: true, force: true });
    }

    expect(slugifyAudioFilename("My Hook Hit!", "sfx", ".mp3")).toBe("My_Hook_Hit.mp3");
    expect(slugifyAudioFilename("intro.wav", "voiceover")).toBe("intro.wav");
  });

  it("converts ElevenLabs Scribe word tokens to RTL/LTR CaptionSegment[] and supports voiceover + music ducking", () => {
    const captions = transcriptWordsToCaptions(
      [
        { text: "أهلاً", start: 0.0, end: 0.35, type: "word" },
        { text: " ", start: 0.35, end: 0.38, type: "spacing" },
        { text: "بكم", start: 0.38, end: 0.7, type: "word" },
        { text: "في", start: 0.72, end: 0.9, type: "word" },
        { text: "فيديت.", start: 0.92, end: 1.4, type: "word" },
        { text: "Build", start: 2.1, end: 2.4, type: "word" },
        { text: "fast.", start: 2.45, end: 2.9, type: "word" },
      ],
      { maxWordsPerCaption: 6 }
    );
    expect(captions.length).toBe(2);
    expect(captions[0].rtl).toBe(true);
    expect(captions[0].text).toBe("أهلاً بكم في فيديت.");
    expect(captions[0].words?.length).toBe(4);
    expect(captions[1].rtl).toBe(false);
    expect(captions[1].text).toBe("Build fast.");

    const scratchVoPlan = EditPlanSchema.parse({
      hyperframes: [{ sceneId: "hero", startSec: 0, endSec: 4 }],
      voiceover: { asset: "audio/voiceover.mp3", startSec: 0, volume: 1, durationSec: 4.5 },
      audioTrack: {
        asset: "audio/music.mp3",
        startSec: 0,
        volume: 0.6,
        duckDuringSpeech: true,
        duckVolume: 0.2,
      },
      captions,
    });
    const tl = computeCutTimeline(scratchVoPlan);
    expect(tl.speechIntervals.length).toBe(2);
    expect(tl.totalFrames).toBe(135);
  });

  it("auto-detects GPU/NVENC first and falls back to CPU defaults when VIEDIT_GPU=0", () => {
    const prev = process.env.VIEDIT_GPU;
    try {
      process.env.VIEDIT_GPU = "0";
      const cpu = detectGpuRenderSupport(true);
      expect(cpu.hasGpu).toBe(false);
      expect(cpu.hasNvenc).toBe(false);
      expect(cpu.binariesDirectory).toBeNull();

      delete process.env.VIEDIT_GPU;
      const auto = detectGpuRenderSupport(true);
      expect(typeof auto.hasGpu).toBe("boolean");
      expect(typeof auto.hasNvenc).toBe("boolean");
      if (auto.hasNvenc) {
        expect(auto.binariesDirectory).toBeTruthy();
      }
    } finally {
      if (prev === undefined) delete process.env.VIEDIT_GPU;
      else process.env.VIEDIT_GPU = prev;
    }
  });

  it("registers and renders all 40 Skia snippets including skia-canvas-draw, palettes, and color overrides", () => {
    expect(SUPPORTED_SNIPPET_IDS.length).toBe(40);
    for (const id of [
      "skia-canvas-draw",
      "skia-mind-map",
      "skia-venn-diagram",
      "skia-cycle-loop",
      "skia-gauge-meter",
      "skia-anatomy-callout",
      "skia-bar-race",
      "skia-matrix-quadrant",
      "skia-wave-ribbon",
      "skia-pyramid-tiers",
    ]) {
      expect(SUPPORTED_SNIPPET_IDS).toContain(id);
    }

    // All 7 style palettes + per-snippet color overrides
    for (const name of ["parchment", "dark", "editorial", "cyber", "emerald", "sunset", "minimal"]) {
      const pal = resolveSnippetPalette(name, OCTOPUS_BRAND_KIT);
      expect(pal.accent).toBe(PALETTES[name].accent);
    }
    const overridden = resolveSnippetPalette("dark", OCTOPUS_BRAND_KIT, {
      accent: "#10B981",
      bgColor: "#052e16",
      ink: "#ECFDF5",
    });
    expect(overridden.accent).toBe("#10B981");
    expect(overridden.paper).toBe("#052e16");
    expect(overridden.ink).toBe("#ECFDF5");

    const canvas = new Canvas(1080, 1920);
    const ctx = canvas.getContext("2d");

    for (const id of SUPPORTED_SNIPPET_IDS) {
      const fn = resolveSnippetRenderer(id);
      expect(typeof fn).toBe("function");
      fn({
        ctx,
        props: { title: "Test", items: ["A", "B", "C", "D"], values: [10, 40, 25, 80], value: 75 },
        localT: 1.2,
        durationSec: 4,
        brand: OCTOPUS_BRAND_KIT,
        fontFamily: "MarkaziText",
        palette: overridden,
      });
    }

    // Exercise every primitive in skia-canvas-draw
    const drawFn = resolveSnippetRenderer("skia-canvas-draw");
    drawFn({
      ctx,
      props: {
        title: "Full Engine Test",
        kicker: "ENGINE",
        commands: [
          { type: "grid", cols: 4, rows: 4 },
          { type: "rect", x: 100, y: 100, w: 200, h: 120, r: 16, fill: "paper", stroke: "accent", rough: true },
          { type: "circle", cx: 500, cy: 300, r: 60, fill: "accent", animate: "pop" },
          { type: "ellipse", cx: 700, cy: 300, rx: 80, ry: 40, stroke: "accent2" },
          { type: "line", x1: 100, y1: 500, x2: 900, y2: 500, stroke: "muted", dash: [8, 6], animate: "draw" },
          { type: "arrow", x1: 200, y1: 600, x2: 800, y2: 600, stroke: "accent", curved: true, animate: "draw" },
          { type: "path", d: "M 100 700 Q 300 620 500 700 T 900 700", stroke: "accent2", rough: true },
          { type: "polyline", points: [[100, 800], [300, 740], [600, 820], [900, 760]], smooth: true, stroke: "accent" },
          { type: "polygon", points: [[450, 840], [550, 840], [500, 920]], fill: "accent2" },
          { type: "arc", cx: 200, cy: 200, r: 50, startDeg: 0, endDeg: 270, stroke: "accent" },
          { type: "icon", name: "Clock", x: 500, y: 500, size: 64, color: "accent" },
          { type: "badge", x: 500, y: 150, text: "OK" },
          { type: "text", x: 500, y: 940, text: "النهاية", size: 36, color: "ink" },
          { type: "group", x: 50, y: 50, scale: 0.9, rotateDeg: 5, children: [{ type: "circle", cx: 0, cy: 0, r: 20, fill: "accent" }] },
        ],
      },
      localT: 1.5,
      durationSec: 4,
      brand: OCTOPUS_BRAND_KIT,
      fontFamily: "MarkaziText",
      palette: overridden,
    });
  });

  it("resolves custom agent-registered snippets from custom_snippets.json to skia-canvas-draw", async () => {
    const tmpDir = await fs.promises.mkdtemp(path.join(os.tmpdir(), "viedit-custom-"));
    const customFile = path.join(tmpDir, "custom_snippets.json");
    const prevEnv = process.env.REELS_CUSTOM_SNIPPETS_PATH;
    try {
      await fs.promises.writeFile(
        customFile,
        JSON.stringify([
          {
            id: "test-custom-orbit",
            palette: "cyber",
            defaultProps: {
              title: "Orbit",
              commands: [{ type: "circle", cx: 500, cy: 500, r: 120, stroke: "accent" }],
            },
          },
        ]),
        "utf8"
      );
      process.env.REELS_CUSTOM_SNIPPETS_PATH = customFile;
      const layers = inferSkiaLayersFromPlan({
        snippets: [
          {
            snippetId: "test-custom-orbit",
            startSec: 0,
            endSec: 3,
            layer: "below-captions",
            placement: "center",
            stageMode: "auto",
            opacity: 1,
            props: { kicker: "SPACE" },
          },
        ],
      });
      expect(layers.length).toBe(1);
      expect(layers[0].kind).toBe("skia-canvas-draw");
      expect(layers[0].paletteName).toBe("cyber");
      expect(layers[0].props.title).toBe("Orbit");
      expect(layers[0].props.kicker).toBe("SPACE");
      expect(Array.isArray(layers[0].props.commands)).toBe(true);
    } finally {
      if (prevEnv === undefined) delete process.env.REELS_CUSTOM_SNIPPETS_PATH;
      else process.env.REELS_CUSTOM_SNIPPETS_PATH = prevEnv;
      await fs.promises.rm(tmpDir, { recursive: true, force: true });
    }
  });

  it("supports Disney easing curves, motionTone profiles, and squash-pop/anticipation/arc-in animations", () => {
    expect(easeOutBack(0.75)).toBeGreaterThan(1); // overshoot before settling
    expect(easeAnticipate(0.11)).toBeLessThan(0); // wind-up dip
    expect(easeOutElastic(1)).toBe(1);
    expect(applyEasing(1, "in-out")).toBe(1);

    expect(resolveMotionTone({ motionTone: "joy-delight" }).easing).toBe("back");
    expect(resolveMotionTone({ motionTone: "urgency-action" }).defaultAnimate).toBe("anticipation");
    expect(resolveMotionTone({ motionTone: "elegance-editorial" }).defaultAnimate).toBe("arc-in");

    const canvas = new Canvas(1080, 1920);
    const ctx = canvas.getContext("2d");
    const drawFn = resolveSnippetRenderer("skia-canvas-draw");
    drawFn({
      ctx,
      props: {
        motionTone: "joy-delight",
        commands: [
          { type: "circle", cx: 300, cy: 400, r: 80, fill: "accent", animate: "squash-pop", easing: "back" },
          { type: "rect", x: 500, y: 340, w: 180, h: 120, r: 18, fill: "accent2", animate: "anticipation", delaySec: 0.1 },
          { type: "badge", x: 500, y: 700, text: "Follow-through", animate: "arc-in", delaySec: 0.2 },
        ],
      },
      localT: 0.45,
      durationSec: 4,
      brand: OCTOPUS_BRAND_KIT,
      fontFamily: "MarkaziText",
      palette: PALETTES.dark,
    });
  });

  it("renders Pop Captions with spoken-word highlighting for strict fonts", () => {
    const canvas = new Canvas(1080, 1920);
    const ctx = canvas.getContext("2d");
    for (const font of ["lalezar"] as const) {
      const painted = drawCaptions(
        ctx,
        1.2,
        [
          {
            startSec: 0,
            endSec: 3,
            text: "سر الصحراء البيضاء في مصر",
            rtl: true,
            words: [
              { text: "سر", startSec: 0.0, endSec: 0.5 },
              { text: "الصحراء", startSec: 0.5, endSec: 1.4 },
              { text: "البيضاء", startSec: 1.4, endSec: 2.2 },
              { text: "في", startSec: 2.2, endSec: 2.5 },
              { text: "مصر", startSec: 2.5, endSec: 3.0 },
            ],
          },
        ],
        1080,
        1920,
        OCTOPUS_BRAND_KIT,
        {
          style: {
            font,
            preset: "word-pill",
            animation: "pop",
            position: "bottom",
            fontSize: 52,
            textColor: "#FFFFFF",
            highlightColor: "#FACC15",
            backgroundColor: "rgba(10, 12, 18, 0.78)",
            strokeColor: "rgba(0, 0, 0, 0.85)",
            strokeWidth: 1,
            uppercase: false,
          },
          fontFamily: font,
        }
      );
      expect(painted).toBe(true);
    }
  });

  it("threads transparent and placement through inferSkiaLayersFromPlan and drawSkiaLayers", async () => {
    const layers = inferSkiaLayersFromPlan({
      snippets: [
        {
          snippetId: "core-stat-counter",
          startSec: 0,
          endSec: 4,
          layer: "below-captions",
          placement: "top",
          stageMode: "auto",
          transparent: true,
          opacity: 1,
          props: { value: 95, suffix: "%", label: "Accuracy" },
        },
      ],
    });
    expect(layers).toHaveLength(1);
    expect(layers[0].placement).toBe("top");
    expect(layers[0].transparent).toBe(true);

    const canvas = new Canvas(1080, 1920);
    const ctx = canvas.getContext("2d");
    const drawn = drawSkiaLayers(ctx, layers, 1.0, OCTOPUS_BRAND_KIT);
    expect(drawn).toEqual([layers[0].id]);

    // Verify bottom-half pixels remain transparent (alpha === 0) when placement is "top" & transparent is true
    const raw = await canvas.toBuffer("raw");
    const bottomPixelAlpha = raw[(1400 * 1080 + 540) * 4 + 3];
    expect(bottomPixelAlpha).toBe(0);
  });

  it("enforces Lalezar-only bundled font, 940px fitting, band contracts, and zero boxes/cards", async () => {
    registerBundledSkiaFonts();
    expect(resolveSkiaFontFamily("system")).toBe("Lalezar");
    expect(resolveSkiaFontFamily("cairo")).toBe("Lalezar");
    expect(resolveSkiaFontFamily(undefined)).toBe("Lalezar");

    const canvas = new Canvas(1080, 1920);
    const ctx = canvas.getContext("2d");

    // 1) Long title is reduced to 1 line <= 940 px without cropping
    const longTitle = "هذا عنوان عربي طويل جداً لاختبار تقليص الخط إلى سطر واحد داخل العرض المسموح";
    const fittedTitle = fitTextToWidth(ctx, longTitle, {
      maxWidth: PLATE_BANDS.maxLineWidth,
      maxLines: 1,
      startFontSize: 64,
    });
    expect(fittedTitle.lines).toHaveLength(1);
    expect(ctx.measureText(fittedTitle.lines[0]).width).toBeLessThanOrEqual(940);

    // 2) Long caption fits in <= 2 lines, each <= 940 px
    const longCaption = "هذا نص تعليق طويل يختبر الالتفاف إلى سطرين بحد أقصى مع قياس العرض قبل الرسم";
    const fittedCap = fitTextToWidth(ctx, longCaption, {
      maxWidth: PLATE_BANDS.maxLineWidth,
      maxLines: 2,
      startFontSize: 62,
    });
    expect(fittedCap.lines.length).toBeLessThanOrEqual(2);
    for (const ln of fittedCap.lines) {
      expect(ctx.measureText(ln).width).toBeLessThanOrEqual(940);
    }

    // 3) Band scrims leave art band (y=800, y=1490) transparent. The caption
    //    scrim now runs to the FRAME EDGE (y=h) rather than stopping on the
    //    band boundary, so the strip below it is no longer bare artwork.
    drawBandScrims(ctx, 1080, 1920, { title: true, caption: true });
    expect(drawTitle(ctx, "عنوان الاختبار", 1080, 1920, OCTOPUS_BRAND_KIT)).toBe(true);
    expect(
      drawCaptions(
        ctx,
        0.5,
        [{ startSec: 0, endSec: 2, text: "نص تجريبي قصير", rtl: true }],
        1080,
        1920,
        OCTOPUS_BRAND_KIT,
        { style: { font: "lalezar", preset: "word-pill", animation: "none" } as any }
      )
    ).toBe(true);

    const raw = await canvas.toBuffer("raw");
    const alphaAt = (px: number, py: number) => raw[(py * 1080 + px) * 4 + 3];
    expect(alphaAt(540, 800)).toBe(0); // art band untouched
    expect(alphaAt(540, 1380)).toBeLessThan(3); // pocket starts from nothing
    // Captions sit centred in 1450-1800, so that is where the backing must be.
    expect(alphaAt(540, 1625)).toBeGreaterThan(90);
    // Feathered back to nothing before the decorative bottom border.
    expect(alphaAt(540, 1919)).toBeLessThan(3);
    // Clipped: the side ornaments and scroll banner keep their own colour.
    expect(alphaAt(10, 1625)).toBeLessThan(3);
    // Monotonic rise up to the pocket peak => no hard seam anywhere.
    const pocket = scrimRects(1080, 1920).bottom;
    const peakY = Math.floor((pocket.y0 + pocket.y1) / 2);
    let prevAlpha = -1;
    for (let y = pocket.y0 + 10; y <= peakY; y += 20) {
      const v = alphaAt(540, y);
      expect(v).toBeGreaterThanOrEqual(prevAlpha);
      prevAlpha = v;
    }

    // Captions alone must never paint glyphs into the reserved bottom margin.
    const capOnly = new Canvas(1080, 1920);
    const capOnlyCtx = capOnly.getContext("2d");
    drawCaptions(
      capOnlyCtx,
      1.0,
      [{ startSec: 0, endSec: 5, text: "هذا نص تعليق عربي طويل يختبر حدود الباند السفلي", rtl: true }],
      1080,
      1920,
      OCTOPUS_BRAND_KIT,
      { style: { font: "lalezar", preset: "word-pill", animation: "none", fontSize: 62 } as any }
    );
    const capRaw = await capOnly.toBuffer("raw");
    let glyphBottom = -1;
    for (let y = 0; y < 1920; y++) {
      for (let x = 0; x < 1080; x++) {
        if (capRaw[(y * 1080 + x) * 4 + 3] > 8) glyphBottom = Math.max(glyphBottom, y);
      }
    }
    expect(glyphBottom).toBeGreaterThan(PLATE_BANDS.caption.yMin);
    expect(glyphBottom).toBeLessThan(PLATE_BANDS.bottomMargin.yMin);

    // 4) skia-canvas-draw does not paint a card/rectangle behind itself
    const cardCanvas = new Canvas(1080, 1920);
    const cardCtx = cardCanvas.getContext("2d");
    const drawFn = resolveSnippetRenderer("skia-canvas-draw");
    drawFn({
      ctx: cardCtx,
      props: { commands: [], showCard: true },
      localT: 1,
      durationSec: 4,
      brand: OCTOPUS_BRAND_KIT,
      fontFamily: "Lalezar",
      palette: resolveSnippetPalette("dark", OCTOPUS_BRAND_KIT),
      placement: "center",
    });
    const cardRaw = await cardCanvas.toBuffer("raw");
    // Corner of the placement box (x=80, y=500) must remain transparent (no glass card rect)
    expect(cardRaw[(500 * 1080 + 80) * 4 + 3]).toBe(0);
  });

  it("honors the minFontSize legibility floor", () => {
    const canvas = new Canvas(1080, 1920);
    const ctx = canvas.getContext("2d");
    const huge = "هذا نص تعليق عربي طويل جدا جدا جدا يختبر حدود الباند السفلي ويحتوي على كلمات كثيرة جدا لقياس التقليص والالتفاف على سطرين فقط في التعليق";
    const twoLine = fitTextToWidth(ctx, huge, { maxWidth: 940, maxLines: 2, startFontSize: 62, minFontSize: 20 });
    expect(twoLine.fontSize).toBeGreaterThanOrEqual(20);
    expect(twoLine.lines).toHaveLength(2);

    const oneLine = fitTextToWidth(ctx, huge, { maxWidth: 940, maxLines: 1, startFontSize: 64, minFontSize: 22 });
    expect(oneLine.fontSize).toBeGreaterThanOrEqual(22);
  });

  it("rejects non-bundled caption fonts at schema level", async () => {
    const { CaptionFontSchema, CaptionStyleSchema } = await import("../src/types.js");
    expect(CaptionFontSchema.safeParse("lalezar").success).toBe(true);
    expect(CaptionFontSchema.safeParse("playpen").success).toBe(false);
    expect(CaptionFontSchema.safeParse("system").success).toBe(false);
    const parsed = CaptionStyleSchema.parse({});
    expect(parsed.font).toBe("lalezar");
  });

  it("keeps PLATE_BANDS in lockstep with plate_prompt.py CANONICAL_BANDS", () => {
    const pyPath = path.resolve(process.cwd(), "..", "plate_prompt.py");
    const py = fs.readFileSync(pyPath, "utf8");
    const readBand = (name: string) => {
      const m = py.match(new RegExp(`"${name}":\\s*\\{\\s*"y_min":\\s*(\\d+),\\s*"y_max":\\s*(\\d+)`));
      if (!m) throw new Error(`band '${name}' not found in plate_prompt.py`);
      return { yMin: Number(m[1]), yMax: Number(m[2]) };
    };
    expect(PLATE_BANDS.title).toEqual(readBand("title"));
    expect(PLATE_BANDS.art).toEqual(readBand("art"));
    expect(PLATE_BANDS.caption).toEqual(readBand("caption"));
    expect(PLATE_BANDS.bottomMargin).toEqual(readBand("bottom_margin"));
    const maxLine = Number((py.match(/MAX_LINE_WIDTH_PX\s*=\s*(\d+)/) || [])[1]);
    expect(maxLine).toBe(PLATE_BANDS.maxLineWidth);
  });

  it("draws eased, clipped pocket scrims instead of edge-anchored slabs", () => {
    const W = 1080;
    const H = 1920;
    const r = scrimRects(W, H);
    const bands = getScaledBands(W, H);

    // A slab anchored to a band edge starts at full strength (visible seam) and
    // runs edge to edge over the ornate border. A pocket must do neither.
    expect(r.bottom.y0).toBeLessThan(bands.caption.yMin);
    expect(r.bottom.y1).toBeLessThan(H); // back to zero before the frame
    expect(r.top.y0).toBeGreaterThan(0); // never smears the top border
    expect(r.top.y1).toBeGreaterThan(bands.title.yMax * 0.5);
    // clipped horizontally inside the ornate border
    expect(r.bottom.insetX).toBeGreaterThan(0);
    expect(r.bottom.insetX).toBeLessThan(W * 0.1);
    // the pocket peak must land inside the caption band, where captions live
    const mid = (r.bottom.y0 + r.bottom.y1) / 2;
    expect(mid).toBeGreaterThan(bands.caption.yMin);
    expect(mid).toBeLessThan(bands.caption.yMax);
  });
});

