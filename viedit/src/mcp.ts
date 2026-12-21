#!/usr/bin/env node
import path from "node:path";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import {
  changeElevenlabsVoice,
  generateElevenlabsMusic,
  generateElevenlabsSfx,
  generateElevenlabsVoiceover,
  isolateElevenlabsVoice,
  listElevenlabsVoices,
  loadElevenLabsEnv,
  POPULAR_ELEVENLABS_VOICES,
  transcribeElevenlabsAudio,
} from "./elevenlabs.js";
import { extractFrameSheet } from "./ffmpeg.js";
import { STORY_ICON_NAMES } from "./skia/drawEngine.js";
import { SUPPORTED_SNIPPET_IDS } from "./skia/supportedSnippets.js";
import {
  indexBrolls,
  prepareHybridPack,
  prepareProject,
  resolveProjectPaths,
  saveEditPlan,
  verifyProjectCuts,
} from "./project.js";
import { REMOTION_SFX_PRESETS, renderProject } from "./render.js";
import {
  ASPECT_PRESET_DIMENSIONS,
  AspectPresetSchema,
  BlendModeSchema,
  BrollTransitionTypeSchema,
  BuiltInCaptionFontSchema,
  CameraMotionTypeSchema,
  CaptionAnimationSchema,
  CaptionPresetSchema,
  ColorPresetSchema,
  CutTransitionTypeSchema,
  EditPlanSchema,
  KenBurnsModeSchema,
  LayerAnimTypeSchema,
  MotionTemplateTypeSchema,
  TakeCutSchema,
  VideoEffectTypeSchema,
} from "./types.js";

export const CREATOR_QA_CHECKLIST = [
  "Mode: edit recorded takes, create a motion video from scratch, or combine both?",
  "Aspect ratio: 9:16 (Reels/Shorts/TikTok), 16:9 (YouTube), 4:5 (IG Feed), or 1:1 (Square)? Aspect is enforced: 9:16 renders accept only 1080x1920-native/responsive snippets; 16:9 renders accept only 1920x1080-native/responsive snippets.",
  "Hook / overlay position & framing: top safe zone, bottom (above captions), center, or none — framed boxed (dark glass), unboxed (borderless), or both?",
  "Cut transitions (cutTransition): none, fade, slide-*, wipe-*, flip-*, cube-*, clock-wipe, iris, push-cut, whip-blur, zoom-crossfade, or flash-cut?",
  "Camera motion & effects (cameraMotion / videoEffect / visualEffects): slow-zoom-in, punch-in, ken-burns, handheld, impact-shake | chromatic-aberration, zoom-blur, lens-blur, fisheye, duotone, thermal-vision, pixelate, crt-glitch | vignette, filmGrain, lightLeak, scanlines, particles (snow/rain/starburst)?",
  "Captions: font (lalezar ONLY — bundled face, no fallbacks), preset (boxed, clean-shadow, word-pill, neon, editorial), animation (pop, slide-up, fade, karaoke-pill, typewriter, bounce, none), position (bottom, center, top)?",
  "Color preset: clean, warm, cinematic, crisp, vibrant, moody, teal-orange, vintage, bw, or none?",
  "Audio & SFX (autoSfx / sfx / voiceover / audioTrack): bundled SFX (whoosh-in, whoosh-out, pop, tick, thump, ding, swoosh-soft, shimmer), transition SFX, background music with auto-ducking, or ElevenLabs voiceover / custom SFX / generated music / voice isolation / Scribe captions?",
  "Retention & finishing kit: top/bottom progressBar, brandBadge handle/watermark, ctaEndCard, scannable qrUrl overlay, or extra callout moments?",
];

export function createVieditMcpServer(): McpServer {
  const server = new McpServer(
    {
      name: "viedit",
      version: "0.2.0",
    },
    {
      instructions:
        "Viedit Creator Suite: (1) For recorded footage, run prepare_hybrid_pack, inspect [START | ZOOM | END] contactSheets, prefer cluster-final takes (* / isLastInCluster), and reject phone/script-reading or off-camera takes. For scratch reels, cuts[] may be empty when brolls[], snippets[], or ctaEndCard are supplied. (2) Run a concise one-shot Q&A covering mode, aspect ratio, hook position/framing, cutTransition/cameraMotion/visualEffects, captions (font/preset/animation), colorPreset, SFX/music ducking, and retention finishing kit (progressBar, brandBadge, ctaEndCard, qrUrl). (3) Call verify_cuts and inspect work/thumbs/verify_cuts.jpg before save_edit_plan when cuts[] exist, setting performanceConfirmed: true on each verified acting cut (or cutsVerified: true on the plan).",
    }
  );

  server.tool(
    "list_viedit_capabilities",
    "List all supported Remotion transitions, camera motions, Remotion effects, color presets, caption presets/animations, SFX presets, and Motion-Copy deterministic move recipes.",
    {},
    async () => {
      const payload = {
        aspectPresets: ASPECT_PRESET_DIMENSIONS,
        aspectPresetValues: AspectPresetSchema.options,
        cutTransitions: CutTransitionTypeSchema.options,
        brollTransitions: BrollTransitionTypeSchema.options,
        kenBurnsModes: KenBurnsModeSchema.options,
        blendModes: BlendModeSchema.options,
        layerAnimations: LayerAnimTypeSchema.options,
        layerOrder: ["background", "between-bg-and-fg", "below-captions", "above-captions"],
        cameraMotions: CameraMotionTypeSchema.options,
        cameraImpactTypes: ["punch", "shake", "flash", "zoom-pulse"],
        depthSandwiching: "Set fgCutoutAsset (BiRefNet transparent PNG) + optional fgParallaxScale on a broll, and place snippets/overlays on layer: 'between-bg-and-fg' to render behind the subject.",
        backgroundFocusBlur: "boolean | { enabled, maxBlurPx } — blurs background broll while foreground snippets are active.",
        videoEffects: VideoEffectTypeSchema.options,
        visualEffects: {
          vignette: "boolean | { enabled, amount | strength, radius, color }",
          filmGrain: "boolean | { enabled, amount }",
          lightLeak: "boolean | { enabled, seed, hueShift, opacity, atSec, durationSec }",
          scanlines: "boolean | { enabled, opacity }",
          paperTexture: "boolean | { enabled, opacity }",
          lensStreak: "boolean | { enabled, opacity, color, atSec, durationSec }",
          vignettePulse: "boolean | { enabled, bpm, amount, color }",
          atmosphericHaze: "boolean | { enabled, opacity, color, speed }",
          waterCaustics: "boolean | { enabled, opacity, color, speed }",
          warmHalation: "boolean | { enabled, opacity, color }",
          audioPulse: "boolean | { enabled, amount, color, mode: 'vignette'|'glow'|'border' }",
          particles: ["none", "snow", "rain", "starburst", "dust", "embers"],
        },
        progressBar: "{ enabled, position: 'top'|'bottom', color, trackColor, heightPx, rtl, chapterTicks: number[], glow }",
        brandBadge: "{ text, subtext?, position: 'top-left'|'top-right'|'bottom-left'|'bottom-right', accentColor }",
        autoSfx: "{ hookIn?, hookOut?, brollIn?, transition?, snippetIn?, volume }",
        supportedSnippets: SUPPORTED_SNIPPET_IDS,
        subjectAnchoring: "Normalized anchorX / anchorY (0..1) on snippets[], clamped above caption lift zone (y <= 0.76)",
        storyIconAliases: STORY_ICON_NAMES,
        colorPresets: ColorPresetSchema.options,
        captionFonts: ["lalezar"],
        captionPresets: ["word-pill"],
        captionAnimations: ["pop"],
        motionTemplates: MotionTemplateTypeSchema.options,
        strictVisualProfiles: [
          {
            id: "flow-images",
            name: "Flow-Images",
            description: "Generate any # of Flow images with prompts reserving negative space for Skia placements (top, center, bottom, fullscreen), layer transparent:true Skia snippets in that exact placement, and use Pop Captions (lalezar ONLY) highlighting spoken words.",
            allowedCaptionFonts: ["lalezar"],
            skiaTransparentRequired: true,
          },
          {
            id: "flow-videos",
            name: "Flow-Videos",
            description: "Generate any # of 3s-4s Flow videos based on topic and agent scenes, use Pop Captions (lalezar ONLY) highlighting spoken words, and optionally layer transparent:true Skia snippets on top if needed.",
            allowedCaptionFonts: ["lalezar"],
            clipDurationRangeSec: [3.0, 4.0],
            skiaTransparentRequired: true,
          },
        ],
        motionTemplateCatalog: [
          { id: "editorial-cover", name: "Editorial Cover", description: "Magazine/newspaper masthead cover with animated rules and bold headline.", previewUrl: "/reels/templates-assets/remotion-editorial-cover.png" },
          { id: "chapter-title", name: "Chapter Title", description: "Section divider with kicker badge, expanding accent rule, and subtitle.", previewUrl: "/reels/templates-assets/remotion-editorial-cover.png" },
          { id: "stat-counter", name: "Stat Counter", description: "Animated easeOutExpo numeric counter with circular SVG progress ring.", previewUrl: "/reels/templates-assets/remotion-editorial-motion.png" },
          { id: "donut-chart", name: "Donut Chart", description: "Animated SVG ring percentage chart with centered metric.", previewUrl: "/reels/templates-assets/remotion-data-viz.png" },
          { id: "bar-chart", name: "Bar Chart", description: "Staggered vertical bar chart with live counting labels.", previewUrl: "/reels/templates-assets/remotion-data-viz.png" },
          { id: "comparison-chart", name: "Comparison Chart", description: "Side-by-side 2-card comparison with animated progress bars.", previewUrl: "/reels/templates-assets/remotion-data-viz.png" },
          { id: "funnel-chart", name: "Funnel Chart", description: "Stepped conversion/drop-off funnel bars.", previewUrl: "/reels/templates-assets/remotion-data-viz.png" },
          { id: "bullet-chart", name: "Bullet Chart", description: "Metric bars measured against a vertical target threshold marker.", previewUrl: "/reels/templates-assets/remotion-data-viz.png" },
          { id: "progress-steps", name: "Progress Steps", description: "Numbered sequential action cards sliding in with stagger.", previewUrl: "/reels/templates-assets/remotion-timeline-flow.png" },
          { id: "timeline-era", name: "Timeline Era", description: "Vertical milestone timeline ('date | event') with growing track.", previewUrl: "/reels/templates-assets/remotion-timeline-flow.png" },
          { id: "explainer-flow", name: "Explainer Flow", description: "Cause-and-effect node flow diagram with directional arrows.", previewUrl: "/reels/templates-assets/remotion-timeline-flow.png" },
          { id: "quote-highlight", name: "Quote Highlight", description: "Editorial quote card with animated chisel marker sweep inline over highlightText when matched in title, or as a swept callout row below when distinct.", previewUrl: "/reels/templates-assets/remotion-editorial-cover.png" },
          { id: "lower-third", name: "Lower Third", description: "Accent-bordered speaker/source bar wiping in cleanly.", previewUrl: "/reels/templates-assets/remotion-editorial-cover.png" },
          { id: "subscribe-cta", name: "Subscribe CTA", description: "Spring-animated pulsing call-to-action pill.", previewUrl: "/reels/templates-assets/remotion-editorial-motion.png" },
          { id: "grid-bg", name: "Grid Background", description: "Animated parchment/dark parallax grid backdrop.", previewUrl: "/reels/templates-assets/remotion-editorial-motion.png" },
          { id: "bokeh-bg", name: "Bokeh Background", description: "Deterministic seeded-random floating bokeh backdrop.", previewUrl: "/reels/templates-assets/remotion-editorial-motion.png" },
        ],
        skiaSnippets: [...SUPPORTED_SNIPPET_IDS],
        drawingGuidance: {
          engine: "skia-canvas + FFmpeg NVENC",
          drawEngine: {
            snippetId: "skia-canvas-draw",
            description: "Declarative drawing engine letting agents draw arbitrary diagrams, flows, anatomy, routes, or scenes via props.commands[].",
            coordSpace: "normalized (0..1000 inside stage card or fullscreen) | pixel (0..width, 0..height)",
            primitives: [
              "rect", "circle", "ellipse", "line", "arrow", "path (SVG d)",
              "polygon (smooth/rough)", "polyline (smooth/rough)", "arc",
              "text (RTL/LTR)", "icon (lucide-static)", "badge", "grid", "group",
            ],
            animations: [
              "fade", "pop", "squash-pop", "anticipation", "arc-in",
              "slide-up", "slide-left", "slide-right", "draw", "pulse", "float", "none",
            ],
            easings: ["cubic", "in-out", "back", "elastic", "anticipate", "expo"],
            motionTones: {
              "joy-delight": "Bouncy easeOutBack + squash-pop + 80ms stagger (celebrations, wins, hooks)",
              "elegance-editorial": "Smooth easeInOutCubic + arc-in + 550ms slow-in/out (quotes, stories)",
              "urgency-action": "Snappy 280ms anticipation + pulse (CTAs, alerts, hooks)",
              "trust-clarity": "Disciplined easeOutCubic + slide-up + staged reveals (charts, explainers)",
            },
            timing: "enterAt (0..1), exitAt (0..1), delaySec (follow-through stagger in seconds)",
            colorTokens: ["accent", "accent2", "ink", "paper", "muted", "glow", "cardBg", "cardBorder", "or any hex/css color"],
          },
          palettes: ["parchment", "dark", "editorial", "cyber", "emerald", "sunset", "minimal"],
          colorOverrides: "Set snippet.palette or pass props.palette, props.accent, props.accent2, props.ink, props.paper, props.bgColor, props.muted.",
          libraries: {
            "skia-canvas-draw": "Pass props.commands: DrawCommand[] for custom agentic visuals.",
            "d3-shape + d3-scale": "Use 'skia-line-area' (props.values[]) and 'skia-wave-ribbon' (props.title).",
            "roughjs": "Use 'skia-rough-callout' or set rough: true on commands in 'skia-canvas-draw'.",
            "lucide-static": "Use 'skia-icon-grid', 'skia-mind-map', 'skia-anatomy-callout', or {type:'icon', name:'Brain'} in 'skia-canvas-draw'.",
            "simplex-noise + alea": "Use 'skia-starfield-particles' with props.count and optional props.title.",
            "qrcode": "Use 'skia-qr-cta' with props.url and props.title for scannable end cards.",
          },
        },
        bundledSfx: [
          "whoosh-in",
          "whoosh-out",
          "pop",
          "shimmer",
          "tick",
          "thump",
          "ding",
          "swoosh-soft",
          "paper-turn",
          "paper-rustle",
        ],
        remotionSfxPresets: Object.keys(REMOTION_SFX_PRESETS).map(
          (k) => `remotion:${k}`
        ),
        elevenlabsAudioTools: [
          "elevenlabs_list_voices",
          "elevenlabs_generate_voiceover",
          "elevenlabs_generate_sfx",
          "elevenlabs_generate_music",
          "elevenlabs_isolate_voice",
          "elevenlabs_transcribe_audio",
          "elevenlabs_change_voice",
        ],
        popularElevenlabsVoices: POPULAR_ELEVENLABS_VOICES,
        creatorQuestions: CREATOR_QA_CHECKLIST,
      };
      return {
        content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
      };
    }
  );

  server.tool(
    "prepare_project",
    "Probe raw takes in clips/, detect speech segments, and index brolls/.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      normalizeAudio: z
        .boolean()
        .optional()
        .describe("Whether to normalize clip audio to -14 LUFS"),
    },
    async ({ projectDir, normalizeAudio }) => {
      const report = await prepareProject(projectDir, { normalizeAudio });
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              { ...report, creatorQuestions: CREATOR_QA_CHECKLIST },
              null,
              2
            ),
          },
        ],
      };
    }
  );

  server.tool(
    "prepare_hybrid_pack",
    "Create speech-only work/hybrid_speech.mp3 and 360p midpoint thumbnails for low-token AI planning.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
    },
    async ({ projectDir }) => {
      const report = await prepareHybridPack(projectDir);
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              { ...report, creatorQuestions: CREATOR_QA_CHECKLIST },
              null,
              2
            ),
          },
        ],
      };
    }
  );

  server.tool(
    "extract_frame_sheet",
    "Map any reference video or rendered output into a timestamped cols x rows contact sheet (from motion-copy frame-sheet) for move-by-move inspection or A/B comparison.",
    {
      videoPath: z.string().describe("Path to the video file to sample"),
      outputPath: z
        .string()
        .optional()
        .describe("Optional output JPEG path (defaults to <projectDir>/work/thumbs/frame_sheet.jpg when projectDir is provided, or next to videoPath)"),
      projectDir: z
        .string()
        .optional()
        .describe("Optional project directory for default output placement"),
      startSec: z.number().nonnegative().optional(),
      stepSec: z.number().positive().optional(),
      cols: z.number().int().min(1).max(10).optional(),
      rows: z.number().int().min(1).max(10).optional(),
      tileWidth: z.number().int().min(120).max(1080).optional(),
    },
    async ({
      videoPath,
      outputPath,
      projectDir,
      startSec,
      stepSec,
      cols,
      rows,
      tileWidth,
    }) => {
      const absVideo = path.resolve(videoPath);
      const defaultOut = projectDir
        ? path.join(
            resolveProjectPaths(projectDir).thumbsDir,
            `${path.parse(absVideo).name}_framesheet.jpg`
          )
        : path.join(
            path.dirname(absVideo),
            `${path.parse(absVideo).name}_framesheet.jpg`
          );
      const result = await extractFrameSheet(
        absVideo,
        path.resolve(outputPath ?? defaultOut),
        { startSec, stepSec, cols, rows, tileWidth }
      );
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "index_brolls",
    "List and probe B-roll videos and images in a directory.",
    {
      brollsDir: z.string().describe("Path to the brolls directory"),
    },
    async ({ brollsDir }) => {
      const assets = await indexBrolls(brollsDir);
      return {
        content: [{ type: "text", text: JSON.stringify(assets, null, 2) }],
      };
    }
  );

  server.tool(
    "verify_cuts",
    "Extract zoomed [START | ZOOM | END] frames into work/thumbs/verify_cuts.jpg and run strict duration, off-camera, and multi-take cluster checks on proposed cuts.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      cuts: z.array(TakeCutSchema).min(1).describe("Proposed timeline cuts to verify"),
    },
    async ({ projectDir, cuts }) => {
      const report = await verifyProjectCuts(projectDir, cuts);
      return {
        content: [{ type: "text", text: JSON.stringify(report, null, 2) }],
      };
    }
  );

  server.tool(
    "save_edit_plan",
    "Validate, strictly verify acting cuts (requires performanceConfirmed: true or cutsVerified: true when raw clips exist), and save EditPlan JSON to work/edit_plan.json.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      plan: EditPlanSchema.describe("Validated EditPlan object"),
    },
    async ({ projectDir, plan }) => {
      const saved = await saveEditPlan(projectDir, plan);
      return {
        content: [{ type: "text", text: JSON.stringify(saved, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_list_voices",
    "List available ElevenLabs voices (premade, cloned, or search by keyword/category) for voiceover and voice changing.",
    {
      projectDir: z.string().optional().describe("Optional project directory to check for .env overrides"),
      search: z.string().optional().describe("Optional search query (voice name or description)"),
      category: z.string().optional().describe("Optional category filter (e.g. premade, cloned, generated)"),
      voiceType: z.string().optional().describe("Optional voice type filter"),
      pageSize: z.number().int().min(1).max(100).optional(),
    },
    async ({ projectDir, search, category, voiceType, pageSize }) => {
      const result = await listElevenlabsVoices(projectDir, {
        search,
        category,
        voiceType,
        pageSize,
      });
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_generate_voiceover",
    "Generate realistic TTS voiceover audio via ElevenLabs (default eleven_v4) into <projectDir>/audio/<name>.mp3, returning assetRef & durationSec for EditPlan.voiceover.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      text: z.string().min(1).describe("Script text to synthesize (supports 90+ languages including Arabic and English)"),
      voiceId: z.string().optional().describe("ElevenLabs voice ID (defaults to George: JBFqnCBsd6RMkjVDRZzb)"),
      modelId: z
        .enum([
          "eleven_v4",
          "eleven_v4_turbo",
          "eleven_flash_v2_5",
          "eleven_flash_v2",
          "eleven_multilingual_v2",
          "eleven_v3",
        ])
        .optional()
        .describe("ElevenLabs TTS model (defaults to eleven_v4)"),
      languageCode: z.string().optional().describe("Optional ISO 639-1 language code (e.g. ar, en)"),
      stability: z.number().min(0).max(1).optional(),
      similarityBoost: z.number().min(0).max(1).optional(),
      style: z.number().min(0).max(1).optional().describe("v2/v3 models only"),
      speed: z.number().min(0.25).max(4).optional().describe("v2/v3 models only"),
      applyTextNormalization: z.enum(["auto", "on", "off"]).optional(),
      previousText: z.string().optional(),
      nextText: z.string().optional(),
      outputName: z.string().optional().describe("Output filename inside audio/ (default voiceover.mp3)"),
      outputPath: z.string().optional().describe("Optional explicit output file path"),
    },
    async ({ projectDir, ...opts }) => {
      const result = await generateElevenlabsVoiceover(projectDir, opts);
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_generate_sfx",
    "Generate custom sound effects from a text prompt via ElevenLabs (default eleven_text_to_sound_v3) into <projectDir>/sfx/<name>.mp3.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      text: z.string().min(1).describe("Sound effect description (e.g. 'Crisp cinematic whoosh impact')"),
      modelId: z
        .enum(["eleven_text_to_sound_v3", "eleven_text_to_sound_v2"])
        .optional()
        .describe("SFX model (defaults to eleven_text_to_sound_v3)"),
      durationSeconds: z.number().min(0.5).max(30).optional(),
      promptInfluence: z.number().min(0).max(1).optional(),
      loop: z.boolean().optional().describe("Generate seamlessly looping SFX"),
      outputName: z.string().optional().describe("Output filename inside sfx/"),
      outputPath: z.string().optional().describe("Optional explicit output file path"),
    },
    async ({ projectDir, ...opts }) => {
      const result = await generateElevenlabsSfx(projectDir, opts);
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_generate_music",
    "Generate background music tracks via ElevenLabs Music API (default music_v2_5) into <projectDir>/audio/<name>.mp3 for EditPlan.audioTrack.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      prompt: z.string().min(1).describe("Music description (genre, mood, instrumentation, tempo)"),
      musicLengthMs: z.number().int().min(3000).max(600000).optional().describe("Duration in ms (3000-600000)"),
      modelId: z.enum(["music_v2_5", "music_v2", "music_v1"]).optional(),
      forceInstrumental: z.boolean().optional().describe("Guarantee instrumental output (default true)"),
      outputName: z.string().optional().describe("Output filename inside audio/ (default music.mp3)"),
      outputPath: z.string().optional().describe("Optional explicit output file path"),
    },
    async ({ projectDir, ...opts }) => {
      const result = await generateElevenlabsMusic(projectDir, opts);
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_isolate_voice",
    "Remove background noise/ambience and isolate clean speech from an audio or video clip via ElevenLabs Voice Isolator.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      inputPath: z.string().describe("Clip filename in clips/ or root, or path to audio/video file"),
      fileFormat: z.enum(["other", "pcm_s16le_16"]).optional(),
      applyToVideo: z.boolean().optional().describe("When true and input is a video, mux isolated audio into work/isolated/<clip>.mp4"),
      outputPath: z.string().optional().describe("Optional explicit audio output path"),
      outputVideoPath: z.string().optional().describe("Optional explicit remuxed video output path"),
    },
    async ({ projectDir, ...opts }) => {
      const result = await isolateElevenlabsVoice(projectDir, opts);
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_transcribe_audio",
    "Transcribe audio or video clips via ElevenLabs Scribe (default scribe_v3) into word-timed EditPlan captions[] and save transcript JSON.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      inputPath: z.string().describe("Clip filename, work/hybrid_speech.mp3, audio/voiceover.mp3, or media file path"),
      modelId: z.enum(["scribe_v3", "scribe_v2", "scribe_v2_medical"]).optional(),
      languageCode: z.string().optional().describe("Optional ISO 639-1/639-3 hint (e.g. ar, ara, en, eng)"),
      secondaryLanguageCodes: z.array(z.string()).optional(),
      diarize: z.boolean().optional(),
      numSpeakers: z.number().int().min(1).max(32).optional(),
      keyterms: z.array(z.string()).optional(),
      noVerbatim: z.boolean().optional().describe("Remove filler words and false starts"),
      tagAudioEvents: z.boolean().optional(),
      maxWordsPerCaption: z.number().int().min(1).max(16).optional(),
      maxCaptionDurationSec: z.number().min(0.5).max(10).optional(),
      saveJsonPath: z.string().optional(),
    },
    async ({ projectDir, ...opts }) => {
      const result = await transcribeElevenlabsAudio(projectDir, opts);
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "elevenlabs_change_voice",
    "Transform speaker voice in an audio or video clip while preserving pacing and emotion via ElevenLabs Voice Changer (speechToSpeech).",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      inputPath: z.string().describe("Clip filename or audio/video file path"),
      voiceId: z.string().optional().describe("Target ElevenLabs voice ID (defaults to George)"),
      modelId: z.enum(["eleven_multilingual_sts_v2", "eleven_english_sts_v2"]).optional(),
      removeBackgroundNoise: z.boolean().optional(),
      applyToVideo: z.boolean().optional().describe("When true and input is a video, mux revoiced audio into work/revoiced/<clip>.mp4"),
      outputName: z.string().optional(),
      outputPath: z.string().optional(),
      outputVideoPath: z.string().optional(),
    },
    async ({ projectDir, ...opts }) => {
      const result = await changeElevenlabsVoice(projectDir, opts);
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }
  );

  server.tool(
    "render_video",
    "Render the final video using Skia + FFmpeg into output/final.mp4.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      outputPath: z.string().optional().describe("Optional custom output MP4 path"),
    },
    async ({ projectDir, outputPath }) => {
      const result = await renderProject(projectDir, { outputPath });
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify({ outputPath: result.outputPath }, null, 2),
          },
        ],
      };
    }
  );

  return server;
}

export async function startMcpServer(): Promise<void> {
  loadElevenLabsEnv();
  const server = createVieditMcpServer();
  const transport = new StdioServerTransport();
  await server.connect(transport);
}

const isMain =
  process.argv[1]?.endsWith("mcp.js") || process.argv[1]?.endsWith("mcp.ts");
if (isMain) {
  startMcpServer().catch((err) => {
    console.error("MCP server error:", err);
    process.exit(1);
  });
}
