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
import { SUPPORTED_SNIPPET_IDS } from "./skia/supportedSnippets.js";
import {
  buildMotionBrollHtml,
  buildStickmanBrollHtml,
  buildVfxOverlayHtml,
  renderHyperframeScene,
  scaffoldHyperframeScene,
} from "./hyperframes.js";
import {
  BROWSER_FRAME_SHEET_SNIPPET,
  buildMotionCopySceneHtml,
  MOTION_COPY_MOVES,
} from "./motionCopy.js";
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
  BuiltInCaptionFontSchema,
  CameraMotionTypeSchema,
  CaptionAnimationSchema,
  CaptionPresetSchema,
  ColorPresetSchema,
  CutTransitionTypeSchema,
  EditPlanSchema,
  MotionTemplateTypeSchema,
  TakeCutSchema,
  VideoEffectTypeSchema,
} from "./types.js";

const STICKMAN_ICON_VALUES = [
  "bottle",
  "shredder",
  "pot",
  "shorts",
  "chart",
  "check",
  "alert",
  "spark",
] as const;

const MOTION_COPY_PRESETS = [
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
] as const;

export const CREATOR_QA_CHECKLIST = [
  "Mode: edit recorded takes, create a motion video from scratch, Motion-Copy remake (render_motion_copy_scene), or combine both?",
  "Aspect ratio: 9:16 (Reels/Shorts/TikTok), 16:9 (YouTube), 4:5 (IG Feed), or 1:1 (Square)? Aspect is enforced: 9:16 renders accept only 1080x1920-native/responsive snippets; 16:9 renders accept only 1920x1080-native/responsive snippets.",
  "Hook / overlay position & framing: top safe zone, bottom (above captions), center, or none — framed boxed (dark glass), unboxed (borderless), or both?",
  "Cut transitions (cutTransition): none, fade, slide-*, wipe-*, flip-*, cube-*, clock-wipe, iris, push-cut, whip-blur, zoom-crossfade, or flash-cut?",
  "Camera motion & Remotion effects (cameraMotion / videoEffect / visualEffects): slow-zoom-in, punch-in, ken-burns, handheld, impact-shake | chromatic-aberration, zoom-blur, lens-blur, fisheye, duotone, thermal-vision, pixelate, crt-glitch | vignette, filmGrain, lightLeak, scanlines, particles (snow/rain/starburst)?",
  "Visual / B-roll & Motion-Copy presets: rgb-glitch, holo-pixel, crt-retro (vfx-js), stat-counter, split-compare, quote-highlight, stickman, or Motion-Copy (whip-blur, morph-orbit, node-journey, blobs-reveal, glass-card, word-bars, liquid-shape, scramble-title, end-card, manifesto-reel)?",
  "Captions: font (playpen, cairo, markazi, amiri, tajawal, ibm-plex, changa, lalezar, system), preset (boxed, clean-shadow, word-pill, neon, editorial), animation (pop, slide-up, fade, karaoke-pill, typewriter, bounce, none), position (bottom, center, top)?",
  "Color preset: clean, warm, cinematic, crisp, vibrant, moody, teal-orange, vintage, bw, or none?",
  "Audio & SFX (autoSfx / sfx / voiceover / audioTrack): bundled SFX (whoosh-in, whoosh-out, pop, tick, thump, ding, swoosh-soft, shimmer), Remotion SFX (remotion:whip, remotion:whoosh, remotion:vineBoom, remotion:shutterModern, etc.), transition SFX, background music with auto-ducking, or ElevenLabs voiceover / custom SFX / generated music / voice isolation / Scribe captions?",
  "Retention & finishing kit: top/bottom progressBar, brandBadge handle/watermark, ctaEndCard, scannable qrUrl overlay, or extra callout moments?",
];

async function scaffoldAndRenderMcp(
  projectDir: string,
  sceneId: string,
  html: string,
  options?: {
    durationSec?: number;
    width?: number;
    height?: number;
    fps?: number;
    format?: "webm" | "mp4";
  }
) {
  const { format, ...scaffoldOpts } = options ?? {};
  await scaffoldHyperframeScene(projectDir, sceneId, { html, ...scaffoldOpts });
  const rendered = await renderHyperframeScene(projectDir, sceneId, { format });
  return {
    content: [{ type: "text" as const, text: JSON.stringify(rendered, null, 2) }],
  };
}

export function createVieditMcpServer(): McpServer {
  const server = new McpServer(
    {
      name: "viedit",
      version: "0.2.0",
    },
    {
      instructions:
        "Viedit Creator Mega Suite: (1) For recorded footage, run prepare_hybrid_pack, inspect [START | ZOOM | END] contactSheets, prefer cluster-final takes (* / isLastInCluster), and reject phone/script-reading or off-camera takes. For scratch or Motion-Copy reels, cuts[] may be empty when hyperframes[], brolls[], or ctaEndCard are supplied. For exact reel recreations, call extract_frame_sheet on a reference video and list_viedit_capabilities for Motion-Copy move recipes and Remotion options. (2) Run a concise one-shot Q&A covering mode, aspect ratio, hook position/framing, Remotion cutTransition/cameraMotion/visualEffects, B-roll/Motion-Copy presets, captions (font/preset/animation), colorPreset, SFX/music ducking, and retention finishing kit (progressBar, brandBadge, ctaEndCard, qrUrl). (3) Call verify_cuts and inspect work/thumbs/verify_cuts.jpg before save_edit_plan when cuts[] exist, setting performanceConfirmed: true on each verified acting cut (or cutsVerified: true on the plan).",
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
        cameraMotions: CameraMotionTypeSchema.options,
        videoEffects: VideoEffectTypeSchema.options,
        visualEffects: {
          vignette: "boolean | { enabled, amount, radius }",
          filmGrain: "boolean | { enabled, amount }",
          lightLeak: "boolean | { enabled, seed, hueShift, opacity, atSec, durationSec }",
          scanlines: "boolean | { enabled, opacity }",
          particles: ["none", "snow", "rain", "starburst"],
        },
        colorPresets: ColorPresetSchema.options,
        captionFonts: ["lalezar", "playpen", "ibm-plex"],
        captionPresets: ["word-pill"],
        captionAnimations: ["pop"],
        motionTemplates: MotionTemplateTypeSchema.options,
        strictVisualProfiles: [
          {
            id: "flow-images",
            name: "Flow-Images",
            description: "Generate any # of Flow images with prompts reserving negative space for Skia placements (top, center, bottom, fullscreen), layer transparent:true Skia snippets in that exact placement, and use Pop Captions (lalezar, playpen, ibm-plex ONLY) highlighting spoken words.",
            allowedCaptionFonts: ["lalezar", "playpen", "ibm-plex"],
            skiaTransparentRequired: true,
          },
          {
            id: "flow-videos",
            name: "Flow-Videos",
            description: "Generate any # of 3s-4s Flow videos based on topic and agent scenes, use Pop Captions (lalezar, playpen, ibm-plex ONLY) highlighting spoken words, and optionally layer transparent:true Skia snippets on top if needed.",
            allowedCaptionFonts: ["lalezar", "playpen", "ibm-plex"],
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
          { id: "quote-highlight", name: "Quote Highlight", description: "Editorial quote card with animated highlighter marker sweep.", previewUrl: "/reels/templates-assets/remotion-editorial-cover.png" },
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
        motionCopyPresets: MOTION_COPY_PRESETS,
        motionCopyMoves: MOTION_COPY_MOVES,
        browserFrameSheetSnippet: BROWSER_FRAME_SHEET_SNIPPET,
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
    "render_hyperframe_scene",
    "Write (optional) HTML/CSS/GSAP and render a transparent WebM HyperFrames overlay scene into work/overlays/<sceneId>.webm. HTML must declare data-width/data-height matching the target canvas (1080x1920 reels, 1920x1080 long videos).",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      sceneId: z.string().describe("Unique identifier for the overlay scene"),
      html: z
        .string()
        .optional()
        .describe("Complete HTML/CSS/GSAP document for HyperFrames"),
      durationSec: z.number().positive().optional(),
      width: z.number().int().positive().optional(),
      height: z.number().int().positive().optional(),
      fps: z.number().int().positive().optional(),
      format: z
        .enum(["webm", "mp4"])
        .optional()
        .describe("Output format: webm (VP9 alpha overlay) or mp4 (fast solid H.264 scene)"),
    },
    async ({ projectDir, sceneId, html, durationSec, width, height, fps, format }) => {
      if (html) {
        await scaffoldHyperframeScene(projectDir, sceneId, {
          html,
          durationSec,
          width,
          height,
          fps,
        });
      }
      const rendered = await renderHyperframeScene(projectDir, sceneId, { format });
      return {
        content: [{ type: "text", text: JSON.stringify(rendered, null, 2) }],
      };
    }
  );

  server.tool(
    "render_stickman_broll",
    "Generate and render a 3-step transparent animated stickman explainer B-roll overlay into work/overlays/<sceneId>.webm. width/height default to 1080x1920; use 1920x1080 for long videos.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      sceneId: z.string().describe("Unique identifier for the B-roll scene"),
      title: z.string().describe("Header badge title on the B-roll card"),
      beats: z
        .array(
          z.object({
            label: z.string(),
            stepText: z.string().optional(),
            icon: z.enum(STICKMAN_ICON_VALUES).optional(),
          })
        )
        .min(1)
        .max(3)
        .describe("Up to 3 sequential visual beats with labels and icons"),
      placement: z
        .enum(["top", "bottom-above-captions"])
        .optional()
        .describe("Card placement over the talking-head video"),
      durationSec: z.number().positive().optional(),
      width: z.number().int().positive().optional(),
      height: z.number().int().positive().optional(),
      rtl: z.boolean().optional(),
      accentColor: z.string().optional(),
    },
    async ({
      projectDir,
      sceneId,
      title,
      beats,
      placement,
      durationSec,
      width,
      height,
      rtl,
      accentColor,
    }) => {
      const html = buildStickmanBrollHtml(sceneId, {
        title,
        beats,
        placement,
        durationSec,
        width,
        height,
        rtl,
        accentColor,
      });
      return scaffoldAndRenderMcp(projectDir, sceneId, html, { durationSec, width, height });
    }
  );

  server.tool(
    "render_vfx_overlay",
    "Generate and render a transparent vfx-js WebGL shader visual overlay (boxed or unboxed) into work/overlays/<sceneId>.webm. width/height default to 1080x1920; use 1920x1080 for long videos.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      sceneId: z.string().describe("Unique identifier for the overlay scene"),
      title: z.string().describe("Headline text on the overlay"),
      kicker: z.string().optional().describe("Short uppercase/eyebrow label"),
      subtitle: z.string().optional().describe("Optional subtitle text"),
      icon: z.enum(STICKMAN_ICON_VALUES).optional(),
      effect: z
        .enum(["rgb-glitch", "holo-pixel", "crt-retro"])
        .optional()
        .describe("WebGL shader preset: rgb-glitch, holo-pixel, or crt-retro"),
      style: z
        .enum(["boxed", "unboxed"])
        .optional()
        .describe("Container framing: boxed (dark glass card) or unboxed (borderless floating)"),
      placement: z
        .enum(["top", "bottom-above-captions"])
        .optional()
        .describe("Overlay placement over the talking-head video"),
      durationSec: z.number().positive().optional(),
      width: z.number().int().positive().optional(),
      height: z.number().int().positive().optional(),
      rtl: z.boolean().optional(),
      accentColor: z.string().optional(),
    },
    async ({
      projectDir,
      sceneId,
      title,
      kicker,
      subtitle,
      icon,
      effect,
      style,
      placement,
      durationSec,
      width,
      height,
      rtl,
      accentColor,
    }) => {
      const html = buildVfxOverlayHtml(sceneId, {
        title,
        kicker,
        subtitle,
        icon,
        effect,
        style,
        placement,
        durationSec,
        width,
        height,
        rtl,
        accentColor,
      });
      return scaffoldAndRenderMcp(projectDir, sceneId, html, { durationSec, width, height });
    }
  );

  server.tool(
    "render_motion_broll",
    "Generate and render documentary-style motion B-roll / scratch scenes (stat-counter, split-compare, quote-highlight) into work/overlays/<sceneId>.webm. width/height default to 1080x1920; use 1920x1080 for long videos.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      sceneId: z.string().describe("Unique identifier for the overlay scene"),
      kind: z
        .enum(["stat-counter", "split-compare", "quote-highlight"])
        .describe("Motion B-roll template"),
      title: z.string().describe("Primary label or card title"),
      style: z.enum(["boxed", "unboxed"]).optional(),
      placement: z.enum(["top", "center", "bottom-above-captions"]).optional(),
      durationSec: z.number().positive().optional(),
      width: z.number().int().positive().optional(),
      height: z.number().int().positive().optional(),
      rtl: z.boolean().optional(),
      accentColor: z.string().optional(),
      sourceTag: z.string().optional().describe("Optional source chip (e.g. study or report)"),
      value: z.number().optional().describe("Target number for stat-counter"),
      prefix: z.string().optional(),
      suffix: z.string().optional(),
      decimals: z.number().int().min(0).max(4).optional(),
      leftLabel: z.string().optional(),
      leftValue: z.string().optional(),
      rightLabel: z.string().optional(),
      rightValue: z.string().optional(),
      quote: z.string().optional(),
      highlightText: z.string().optional(),
    },
    async (args) => {
      const { projectDir, sceneId, durationSec, width, height, ...opts } = args;
      const html = buildMotionBrollHtml(sceneId, { ...opts, durationSec, width, height });
      return scaffoldAndRenderMcp(projectDir, sceneId, html, { durationSec, width, height });
    }
  );

  server.tool(
    "render_motion_copy_scene",
    "Generate and render high-craft Motion-Copy / system-project scenes (whip-blur, morph-orbit, node-journey, blobs-reveal, glass-card, word-bars, liquid-shape, scramble-title, end-card, manifesto-reel) into work/overlays/<sceneId>.webm. width/height default to 1080x1920; use 1920x1080 for long videos.",
    {
      projectDir: z.string().describe("Path to the video project directory"),
      sceneId: z.string().describe("Unique identifier for the scene"),
      preset: z.enum(MOTION_COPY_PRESETS).describe("Motion-Copy preset template"),
      title: z.string().describe("Main headline or brand title"),
      subtitle: z.string().optional(),
      kicker: z.string().optional(),
      items: z
        .array(z.string())
        .optional()
        .describe("List of words/steps for node-journey, word-bars, or manifesto-reel"),
      url: z.string().optional().describe("URL or handle for end-card"),
      metric: z.string().optional().describe("Metric display for glass-card"),
      progressPct: z.number().min(0).max(100).optional(),
      transparent: z
        .boolean()
        .optional()
        .describe("True for transparent talking-head overlay, false for full-canvas solid scene"),
      placement: z.enum(["top", "center", "bottom-above-captions"]).optional(),
      durationSec: z.number().positive().optional(),
      width: z.number().int().positive().optional(),
      height: z.number().int().positive().optional(),
      fps: z.number().int().positive().optional(),
      rtl: z.boolean().optional(),
      accentColor: z.string().optional(),
      bgColor: z.string().optional(),
      inkColor: z.string().optional(),
    },
    async (args) => {
      const { projectDir, sceneId, durationSec, width, height, fps, ...rest } = args;
      const html = buildMotionCopySceneHtml(sceneId, {
        ...rest,
        durationSec,
        width,
        height,
        fps,
      });
      return scaffoldAndRenderMcp(projectDir, sceneId, html, {
        durationSec,
        width,
        height,
        fps,
      });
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
    "Render the final video using Remotion (transitions, effects, captions, progressBar, ctaEndCard, SFX) + HyperFrames overlays into output/final.mp4. Aborts before rendering on opposite-aspect snippets or HyperFrame overlays.",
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
