import { z } from "zod";

export const ASPECT_PRESET_DIMENSIONS = {
  "9:16": { width: 1080, height: 1920 },
  "16:9": { width: 1920, height: 1080 },
  "1:1": { width: 1080, height: 1080 },
  "4:5": { width: 1080, height: 1350 },
} as const;

export const AspectPresetSchema = z.enum(["9:16", "16:9", "1:1", "4:5"]);
export type AspectPreset = z.infer<typeof AspectPresetSchema>;

export const ColorPresetSchema = z.enum([
  "none",
  "clean",
  "warm",
  "cinematic",
  "crisp",
  "bw",
  "vibrant",
  "moody",
  "teal-orange",
  "vintage",
  "parchment-warm",
  "cinematic-sepia",
  "ancient-gold",
  "indigo-mystery",
  "film-print",
]);

export type ColorPreset = z.infer<typeof ColorPresetSchema>;

export const KenBurnsModeSchema = z.enum([
  "none",
  "zoom-in",
  "zoom-out",
  "pan-left",
  "pan-right",
  "pan-up",
  "pan-down",
  "zoom-pan-diag",
  "dramatic-push",
]);

export type KenBurnsMode = z.infer<typeof KenBurnsModeSchema>;

export const BrollTransitionTypeSchema = z.enum([
  "none",
  "fade",
  "crossfade",
  "ink-wash",
  "whip-pan-left",
  "whip-pan-right",
  "whip-pan-up",
  "whip-pan-down",
  "zoom-through",
  "light-leak-flash",
  "paper-tear",
  "iris-focus",
]);

export type BrollTransitionType = z.infer<typeof BrollTransitionTypeSchema>;

export const BrollTransitionConfigSchema = z.object({
  type: BrollTransitionTypeSchema.default("none"),
  durationSec: z.number().min(0.08).max(2.0).default(0.45),
});

export type BrollTransitionConfig = z.infer<typeof BrollTransitionConfigSchema>;

export const BlendModeSchema = z.enum([
  "source-over",
  "screen",
  "multiply",
  "overlay",
  "soft-light",
  "lighter",
  "color-burn",
]);

export type BlendMode = z.infer<typeof BlendModeSchema>;

export const LayerAnimTypeSchema = z.enum([
  "fade",
  "pop-spring",
  "slide-up",
  "slide-down",
  "slide-rtl",
  "slide-ltr",
  "wipe-rtl",
  "stamp-slam",
  "blur-in",
  "none",
]);

export type LayerAnimType = z.infer<typeof LayerAnimTypeSchema>;

export const CameraImpactSchema = z.object({
  atSec: z.number().nonnegative(),
  type: z.enum(["punch", "shake", "flash", "zoom-pulse"]).default("punch"),
  intensity: z.number().min(0.05).max(2.0).default(0.6),
  durationSec: z.number().min(0.08).max(2.0).default(0.35),
});

export type CameraImpact = z.infer<typeof CameraImpactSchema>;

export const CutTransitionTypeSchema = z.enum([
  "none",
  "fade",
  "slide-left",
  "slide-right",
  "slide-up",
  "slide-down",
  "wipe-left",
  "wipe-right",
  "wipe-up",
  "wipe-down",
  "flip-left",
  "flip-right",
  "cube-left",
  "cube-right",
  "clock-wipe",
  "iris",
  "push-cut",
  "whip-blur",
  "zoom-crossfade",
  "flash-cut",
]);

export type CutTransitionType = z.infer<typeof CutTransitionTypeSchema>;

export const TransitionConfigSchema = z.object({
  type: CutTransitionTypeSchema.default("none"),
  durationSec: z.number().min(0.05).max(2.5).default(0.32),
  timing: z.enum(["linear", "spring"]).default("spring"),
});

export type TransitionConfig = z.infer<typeof TransitionConfigSchema>;

export const CameraMotionTypeSchema = z.enum([
  "none",
  "slow-zoom-in",
  "slow-zoom-out",
  "punch-in",
  "ken-burns",
  "handheld",
  "impact-shake",
]);

export type CameraMotionType = z.infer<typeof CameraMotionTypeSchema>;

export const VideoEffectTypeSchema = z.enum([
  "none",
  "chromatic-aberration",
  "zoom-blur",
  "lens-blur",
  "fisheye",
  "duotone",
  "thermal-vision",
  "pixelate",
  "crt-glitch",
]);

export type VideoEffectType = z.infer<typeof VideoEffectTypeSchema>;

export const PostGradeSchema = z.object({
  enabled: z.boolean().default(true),
  lutPath: z.string().optional(),
  shaderPath: z.string().optional(),
  paperGrain: z.number().min(0).max(1).default(0),
  chromaticAberration: z.number().min(0).max(10).default(0),
  contrast: z.number().min(0.5).max(2.0).default(1.0),
  saturation: z.number().min(0).max(2.5).default(1.0),
  brightness: z.number().min(-0.5).max(0.5).default(0),
});

export type PostGradeConfig = z.infer<typeof PostGradeSchema>;

export const VisualEffectsSchema = z.object({
  vignette: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        amount: z.number().min(0).max(1).optional(),
        strength: z.number().min(0).max(1).optional(),
        radius: z.number().min(0).max(1).default(0.62),
        color: z.string().optional(),
      }),
    ])
    .optional(),
  filmGrain: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        amount: z.number().min(0).max(1).default(0.08),
      }),
    ])
    .optional(),
  lightLeak: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        seed: z.number().default(1),
        hueShift: z.number().min(0).max(360).default(0),
        opacity: z.number().min(0).max(1).default(0.42),
        atSec: z.number().nonnegative().optional(),
        durationSec: z.number().positive().optional(),
      }),
    ])
    .optional(),
  scanlines: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        opacity: z.number().min(0).max(1).default(0.22),
      }),
    ])
    .optional(),
  paperTexture: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        opacity: z.number().min(0).max(1).default(0.14),
      }),
    ])
    .optional(),
  lensStreak: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        opacity: z.number().min(0).max(1).default(0.35),
        color: z.string().default("#FDE68A"),
        atSec: z.number().nonnegative().optional(),
        durationSec: z.number().positive().default(0.9),
      }),
    ])
    .optional(),
  vignettePulse: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        bpm: z.number().min(30).max(220).default(90),
        amount: z.number().min(0).max(1).default(0.22),
        color: z.string().default("#F59E0B"),
      }),
    ])
    .optional(),
  particles: z.enum(["none", "snow", "rain", "starburst", "dust", "embers"]).default("none"),
  atmosphericHaze: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        opacity: z.number().min(0).max(1).default(0.24),
        color: z.string().default("#F5E6CC"),
        speed: z.number().min(0.1).max(3).default(0.7),
      }),
    ])
    .optional(),
  waterCaustics: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        opacity: z.number().min(0).max(1).default(0.2),
        color: z.string().default("#BAE6FD"),
        speed: z.number().min(0.1).max(3).default(1.0),
      }),
    ])
    .optional(),
  warmHalation: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        opacity: z.number().min(0).max(1).default(0.22),
        color: z.string().default("#EA580C"),
      }),
    ])
    .optional(),
  audioPulse: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        amount: z.number().min(0).max(1).default(0.24),
        color: z.string().default("#F59E0B"),
        mode: z.enum(["vignette", "glow", "border"]).default("vignette"),
      }),
    ])
    .optional(),
});

export type VisualEffectsConfig = z.infer<typeof VisualEffectsSchema>;

export const CaptionWordSchema = z.object({
  text: z.string(),
  startSec: z.number().nonnegative(),
  endSec: z.number().nonnegative(),
});

export type CaptionWord = z.infer<typeof CaptionWordSchema>;

export const CaptionSegmentSchema = z.object({
  startSec: z.number().nonnegative(),
  endSec: z.number().nonnegative(),
  text: z.string(),
  rtl: z.boolean().optional(),
  words: z.array(CaptionWordSchema).optional(),
});

export type CaptionSegment = z.infer<typeof CaptionSegmentSchema>;

export const TakeCutSchema = z.object({
  clip: z.string().min(1),
  startSec: z.number().nonnegative(),
  endSec: z.number().positive(),
  volume: z.number().min(0).max(2).default(1),
  speed: z.number().min(0.25).max(4).default(1),
  transition: TransitionConfigSchema.optional(),
  motion: CameraMotionTypeSchema.optional(),
  videoEffect: VideoEffectTypeSchema.optional(),
  performanceConfirmed: z.boolean().optional(),
  allowShortFragment: z.boolean().optional(),
  allowOffCamera: z.boolean().optional(),
});

export type TakeCut = z.infer<typeof TakeCutSchema>;

export const BrollOverlaySchema = z.object({
  asset: z.string().min(1),
  sceneId: z.string().optional(),
  startSec: z.number().nonnegative(),
  endSec: z.number().positive(),
  mode: z.enum(["fullscreen", "pip", "overlay"]).default("fullscreen"),
  opacity: z.number().min(0).max(1).default(1),
  kenBurns: KenBurnsModeSchema.optional(),
  kenBurnsIntensity: z.number().min(0).max(2).optional(),
  focusX: z.number().min(0).max(1).optional(),
  focusY: z.number().min(0).max(1).optional(),
  transition: BrollTransitionConfigSchema.optional(),
  blendMode: BlendModeSchema.optional(),
  layer: z
    .enum(["background", "between-bg-and-fg", "below-captions", "above-captions"])
    .optional(),
  fgCutoutAsset: z.string().optional(),
  fgParallaxScale: z.number().min(0.95).max(1.25).optional(),
  cameraMotion: CameraMotionTypeSchema.optional(),
  fadeInSec: z.number().nonnegative().optional(),
  fadeOutSec: z.number().nonnegative().optional(),
  enterAnim: LayerAnimTypeSchema.optional(),
  exitAnim: LayerAnimTypeSchema.optional(),
});

export type BrollOverlay = z.infer<typeof BrollOverlaySchema>;

export const BuiltInCaptionFontSchema = z.enum(["lalezar"]);

export const STRICT_POP_FONTS = ["lalezar"] as const;

/** Captions render with the single bundled Lalezar face; no font fallbacks. */
export const CaptionFontSchema = BuiltInCaptionFontSchema;

export type CaptionFont = z.infer<typeof CaptionFontSchema>;

export const CaptionAnimationSchema = z.enum([
  "pop",
  "slide-up",
  "fade",
  "karaoke-pill",
  "typewriter",
  "bounce",
  "none",
]);

export type CaptionAnimation = z.infer<typeof CaptionAnimationSchema>;

export const CaptionPresetSchema = z.enum([
  "boxed",
  "clean-shadow",
  "word-pill",
  "neon",
  "editorial",
]);

export type CaptionPreset = z.infer<typeof CaptionPresetSchema>;

export const CaptionStyleSchema = z.object({
  font: CaptionFontSchema.default("lalezar"),
  preset: CaptionPresetSchema.default("boxed"),
  animation: CaptionAnimationSchema.default("pop"),
  position: z.enum(["bottom", "center", "top"]).default("bottom"),
  fontSize: z.number().int().positive().default(54),
  textColor: z.string().default("#FFFFFF"),
  highlightColor: z.string().default("#FACC15"),
  keywordColor: z.string().optional(),
  highlightKeywords: z.array(z.string()).optional(),
  backgroundColor: z.string().default("rgba(10, 12, 18, 0.72)"),
  pillColor: z.string().optional(),
  strokeColor: z.string().default("rgba(0, 0, 0, 0.88)"),
  strokeWidth: z.number().min(0).max(8).default(0),
  uppercase: z.boolean().default(false),
});

export type CaptionStyle = z.infer<typeof CaptionStyleSchema>;

export const SfxEventSchema = z.object({
  asset: z.string().min(1),
  atSec: z.number().nonnegative(),
  volume: z.number().min(0).max(2).default(0.35),
});

export type SfxEvent = z.infer<typeof SfxEventSchema>;

export const AutoSfxSchema = z.object({
  hookIn: z.string().optional(),
  hookOut: z.string().optional(),
  brollIn: z.string().optional(),
  transition: z.string().optional(),
  snippetIn: z.string().optional(),
  volume: z.number().min(0).max(2).default(0.35),
});

export type AutoSfx = z.infer<typeof AutoSfxSchema>;

export const AudioTrackSchema = z.object({
  asset: z.string().min(1),
  startSec: z.number().nonnegative().default(0),
  volume: z.number().min(0).max(2).default(1),
  duckDuringSpeech: z.boolean().default(true),
  duckVolume: z.number().min(0).max(1).default(0.18),
});

export type AudioTrack = z.infer<typeof AudioTrackSchema>;

export const VoiceoverTrackSchema = z.object({
  asset: z.string().min(1),
  startSec: z.number().nonnegative().default(0),
  volume: z.number().min(0).max(2).default(1),
  durationSec: z.number().positive().optional(),
});

export type VoiceoverTrack = z.infer<typeof VoiceoverTrackSchema>;

export const ProgressBarSchema = z.object({
  enabled: z.boolean().default(true),
  position: z.enum(["top", "bottom"]).default("top"),
  color: z.string().default("#FACC15"),
  trackColor: z.string().default("rgba(255, 255, 255, 0.16)"),
  heightPx: z.number().int().min(2).max(24).default(8),
  rtl: z.boolean().default(false),
  chapterTicks: z.array(z.number().min(0).max(1)).optional(),
  glow: z.boolean().default(false),
});

export type ProgressBarConfig = z.infer<typeof ProgressBarSchema>;

export const BrandBadgeSchema = z.object({
  text: z.string().min(1),
  subtext: z.string().optional(),
  position: z
    .enum(["top-left", "top-right", "bottom-left", "bottom-right"])
    .default("top-left"),
  accentColor: z.string().default("#FACC15"),
});

export type BrandBadgeConfig = z.infer<typeof BrandBadgeSchema>;

export const CtaEndCardSchema = z.object({
  title: z.string().min(1),
  subtitle: z.string().optional(),
  handle: z.string().optional(),
  durationSec: z.number().min(1).max(10).default(2.5),
  accentColor: z.string().default("#FACC15"),
  backgroundColor: z.string().default("#090D16"),
});

export type CtaEndCardConfig = z.infer<typeof CtaEndCardSchema>;

export const MotionTemplateTypeSchema = z.enum([
  "stat-counter",
  "comparison-chart",
  "bar-chart",
  "donut-chart",
  "progress-steps",
  "quote-highlight",
  "subscribe-cta",
  "grid-bg",
  "bokeh-bg",
  "chapter-title",
  "editorial-cover",
  "timeline-era",
  "funnel-chart",
  "bullet-chart",
  "explainer-flow",
  "lower-third",
]);

export const MotionOverlaySchema = z
  .object({
    template: MotionTemplateTypeSchema,
    startSec: z.number().nonnegative(),
    endSec: z.number().positive(),
    layer: z
      .enum(["background", "between-bg-and-fg", "below-captions", "above-captions"])
      .default("below-captions"),
    blendMode: BlendModeSchema.optional(),
    enterAnim: LayerAnimTypeSchema.optional(),
    exitAnim: LayerAnimTypeSchema.optional(),
    enterSec: z.number().min(0.05).max(2.0).optional(),
    exitSec: z.number().min(0.05).max(2.0).optional(),
    placement: z
      .enum(["top", "center", "bottom", "fullscreen"])
      .default("center"),
    anchorX: z.number().min(0).max(1).optional(),
    anchorY: z.number().min(0).max(1).optional(),
    theme: z.enum(["editorial", "dark", "custom"]).default("editorial"),
    transparent: z.boolean().default(false),
    rtl: z.boolean().default(true),
    font: CaptionFontSchema.optional(),
    title: z.string().optional(),
    subtitle: z.string().optional(),
    kicker: z.string().optional(),
    metric: z.string().optional(),
    handle: z.string().optional(),
    highlightText: z.string().optional(),
    items: z.array(z.string()).optional(),
    values: z.array(z.number()).optional(),
    bgColor: z.string().optional(),
    accentColor: z.string().optional(),
    inkColor: z.string().optional(),
    fontScale: z.number().min(0.25).max(4).optional(),
    fontSize: z.number().min(10).max(240).optional(),
    titleFontSize: z.number().min(10).max(240).optional(),
    bodyFontSize: z.number().min(10).max(240).optional(),
    boxScale: z.number().min(0.25).max(3).optional(),
    boxWidth: z.number().positive().optional(),
    boxHeight: z.number().positive().optional(),
    boxPadding: z.number().min(0).max(200).optional(),
  })
  .strict()
  .refine((m) => m.endSec > m.startSec, {
    message: "MotionOverlay endSec must be greater than startSec.",
  });

export type MotionOverlay = z.infer<typeof MotionOverlaySchema>;

export const SnippetSceneSchema = z
  .object({
    snippetId: z.string().min(1),
    startSec: z.number().nonnegative(),
    endSec: z.number().positive(),
    layer: z
      .enum(["background", "between-bg-and-fg", "below-captions", "above-captions"])
      .default("below-captions"),
    blendMode: BlendModeSchema.optional(),
    enterAnim: LayerAnimTypeSchema.optional(),
    exitAnim: LayerAnimTypeSchema.optional(),
    enterSec: z.number().min(0.05).max(2.0).optional(),
    exitSec: z.number().min(0.05).max(2.0).optional(),
    placement: z
      .enum(["top", "center", "bottom", "fullscreen"])
      .default("center"),
    anchorX: z.number().min(0).max(1).optional(),
    anchorY: z.number().min(0).max(1).optional(),
    stageMode: z
      .enum([
        "auto",
        "parchment-card",
        "cutout-floating",
        "dark-card",
        "fullscreen",
      ])
      .default("auto"),
    palette: z.string().optional(),
    transparent: z.boolean().default(false),
    font: CaptionFontSchema.optional(),
    stageKicker: z.string().optional(),
    stageTitle: z.string().optional(),
    stageSubtitle: z.string().optional(),
    backdrop: z
      .union([
        z.boolean(),
        z.object({
          color: z.string().optional(),
          paddingPx: z.number().min(0).max(160).optional(),
          radiusPx: z.number().min(0).max(120).optional(),
        }),
      ])
      .optional(),
    opacity: z.number().min(0).max(1).optional(),
    fontScale: z.number().min(0.25).max(4).optional(),
    fontSize: z.number().min(10).max(240).optional(),
    titleFontSize: z.number().min(10).max(240).optional(),
    bodyFontSize: z.number().min(10).max(240).optional(),
    boxScale: z.number().min(0.25).max(3).optional(),
    boxWidth: z.number().positive().optional(),
    boxHeight: z.number().positive().optional(),
    boxPadding: z.number().min(0).max(200).optional(),
    props: z.record(z.unknown()).default({}),
  })
  .refine((s) => s.endSec > s.startSec, {
    message: "SnippetScene endSec must be greater than startSec.",
  });

export type SnippetScene = z.infer<typeof SnippetSceneSchema>;

const EditPlanBaseSchema = z.object({
  aspectPreset: AspectPresetSchema.optional(),
  width: z.number().int().positive().optional(),
  height: z.number().int().positive().optional(),
  fps: z.number().int().positive().default(30),
  backgroundColor: z.string().default("#000000"),
  colorPreset: ColorPresetSchema.default("none"),
  normalizeAudio: z.boolean().default(true),
  cutTransition: TransitionConfigSchema.optional(),
  brollTransition: BrollTransitionConfigSchema.optional(),
  cameraMotion: CameraMotionTypeSchema.default("none"),
  cameraImpacts: z.array(CameraImpactSchema).default([]),
  backgroundFocusBlur: z
    .union([
      z.boolean(),
      z.object({
        enabled: z.boolean().default(true),
        maxBlurPx: z.number().min(0).max(24).default(6),
      }),
    ])
    .optional(),
  videoEffect: VideoEffectTypeSchema.default("none"),
  visualEffects: VisualEffectsSchema.optional(),
  postGrade: PostGradeSchema.optional(),
  finishingPreset: z.string().optional(),
  cuts: z.array(TakeCutSchema).default([]),
  brolls: z.array(BrollOverlaySchema).default([]),
  motionOverlays: z.array(MotionOverlaySchema).default([]),
  snippets: z.array(SnippetSceneSchema).default([]),
  title: z.string().optional(),
  // "plate": the background plate already carries the headline (baked Flow JSON
  // typography), so the renderer must not draw the plan title over it.
  titleMode: z.enum(["auto", "plate"]).optional().default("auto"),
  titleStyle: z
    .object({
      fontSize: z.number().positive().optional(),
      textColor: z.string().optional(),
    })
    .optional(),
  captions: z.array(CaptionSegmentSchema).default([]),
  captionStyle: CaptionStyleSchema.optional(),
  sfx: z.array(SfxEventSchema).default([]),
  autoSfx: AutoSfxSchema.optional(),
  voiceover: VoiceoverTrackSchema.optional(),
  audioTrack: AudioTrackSchema.optional(),
  progressBar: ProgressBarSchema.optional(),
  brandBadge: BrandBadgeSchema.optional(),
  ctaEndCard: CtaEndCardSchema.optional(),
  skiaScenes: z.array(z.any()).optional(),
  qrUrl: z.string().url().optional(),
  cutsVerified: z.boolean().optional(),
});

export const EditPlanSchema = EditPlanBaseSchema.refine(
  (p) =>
    p.cuts.length > 0 ||
    p.brolls.length > 0 ||
    p.motionOverlays.length > 0 ||
    p.snippets.length > 0 ||
    Boolean(p.skiaScenes?.length) ||
    Boolean(p.ctaEndCard),
  {
    message:
      "EditPlan must include at least one cut, broll, motionOverlay, snippet, or ctaEndCard.",
  }
).transform((p) => {
  const presetDims = p.aspectPreset
    ? ASPECT_PRESET_DIMENSIONS[p.aspectPreset]
    : ASPECT_PRESET_DIMENSIONS["9:16"];
  return {
    ...p,
    width: p.width ?? presetDims.width,
    height: p.height ?? presetDims.height,
  };
});

export type EditPlan = z.infer<typeof EditPlanSchema>;

export type TakeSkipReason =
  | "short_fragment"
  | "no_subject"
  | "head_down_or_reading";

export interface SpeechSegment {
  startSec: number;
  endSec: number;
  durationSec?: number;
  usable?: boolean;
  skipReason?: TakeSkipReason;
  subjectScore?: number;
  upperFaceScore?: number;
  isLastInCluster?: boolean;
}

export interface CutVerificationItem {
  index: number;
  clip: string;
  startSec: number;
  endSec: number;
  durationSec: number;
  ok: boolean;
  errors: string[];
  warnings: string[];
  minSubjectScore: number;
  minUpperFaceScore: number;
}

export interface CutVerificationReport {
  ok: boolean;
  verifySheetPath: string | null;
  errors: string[];
  warnings: string[];
  cuts: CutVerificationItem[];
}

export interface ClipMetadata {
  filename: string;
  path: string;
  durationSec: number;
  width: number;
  height: number;
  fps: number;
  hasAudio: boolean;
  speechSegments: SpeechSegment[];
}

export interface BrollAsset {
  filename: string;
  path: string;
  kind: "video" | "image";
  durationSec?: number;
  width: number;
  height: number;
}

export interface ProjectPaths {
  rootDir: string;
  clipsDir: string;
  brollsDir: string;
  scriptPath: string;
  workDir: string;
  overlaysDir: string;
  thumbsDir: string;
  normalizedDir: string;
  editPlanPath: string;
  prepJsonPath: string;
  hybridAudioPath: string;
  outputDir: string;
  outputVideoPath: string;
}

export interface ProjectPrepReport {
  projectDir: string;
  clips: ClipMetadata[];
  brolls: BrollAsset[];
  scriptText: string | null;
  totalSpeechSec: number;
}

export interface HybridPackReport {
  prep: ProjectPrepReport;
  hybridAudioPath: string;
  thumbnails: string[];
  contactSheets?: string[];
  hookPlacement?: {
    recommendedPlacement: "top" | "bottom-above-captions";
    topSubjectScore: number;
    bottomSubjectScore: number;
  };
}
