#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { Command } from "commander";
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
import {
  buildMotionBrollHtml,
  buildStickmanBrollHtml,
  buildVfxOverlayHtml,
  renderHyperframeScene,
  scaffoldHyperframeScene,
} from "./hyperframes.js";
import { startMcpServer } from "./mcp.js";
import {
  buildMotionCopySceneHtml,
  MOTION_COPY_MOVES,
  type MotionCopyPreset,
} from "./motionCopy.js";
import {
  indexBrolls,
  prepareHybridPack,
  prepareProject,
  saveEditPlan,
  verifyProjectCuts,
} from "./project.js";
import { REMOTION_SFX_PRESETS, renderProject } from "./render.js";
import { supportedSnippetIds } from "./skia/snippets.js";
import {
  AspectPresetSchema,
  CameraMotionTypeSchema,
  CaptionAnimationSchema,
  CaptionFontSchema,
  CaptionPresetSchema,
  ColorPresetSchema,
  CutTransitionTypeSchema,
  TakeCutSchema,
  VideoEffectTypeSchema,
} from "./types.js";
import { z } from "zod";

async function scaffoldAndRenderCli(
  projectDir: string,
  sceneId: string,
  html: string,
  durationSec: number
): Promise<void> {
  await scaffoldHyperframeScene(projectDir, sceneId, { html, durationSec });
  const res = await renderHyperframeScene(projectDir, sceneId);
  console.log(JSON.stringify(res, null, 2));
}

const program = new Command();

program
  .name("viedit")
  .description(
    "High-quality video editing & rendering pipeline from raw takes (Node.js + Remotion + HyperFrames)"
  )
  .version("0.1.0");

program
  .command("supported-snippets")
  .description("Print the snippet ids the skia engine can draw (JSON array)")
  .action(() => {
    console.log(JSON.stringify(supportedSnippetIds()));
  });

program
  .command("prepare <projectDir>")
  .description("Probe raw clips, detect speech segments, and optionally normalize audio")
  .option("--normalize", "Normalize clip audio to -14 LUFS", false)
  .action(async (projectDir: string, opts: { normalize: boolean }) => {
    const report = await prepareProject(projectDir, {
      normalizeAudio: opts.normalize,
    });
    console.log(JSON.stringify(report, null, 2));
  });

program
  .command("prepare-hybrid <projectDir>")
  .description("Pack speech-only MP3 + midpoint thumbnails for low-token AI planning")
  .action(async (projectDir: string) => {
    const report = await prepareHybridPack(projectDir);
    console.log(JSON.stringify(report, null, 2));
  });

program
  .command("index-brolls <brollsDir>")
  .description("Inspect available B-roll videos and images")
  .action(async (brollsDir: string) => {
    const assets = await indexBrolls(brollsDir);
    console.log(JSON.stringify(assets, null, 2));
  });

program
  .command("hyperframe <projectDir> <sceneId>")
  .description("Scaffold or render a HyperFrames HTML/CSS/GSAP overlay scene")
  .option("--html <path>", "Path to custom HTML file for the scene")
  .option("--scaffold-only", "Only write the starter HTML without rendering", false)
  .action(
    async (
      projectDir: string,
      sceneId: string,
      opts: { html?: string; scaffoldOnly: boolean }
    ) => {
      if (opts.scaffoldOnly) {
        const htmlContent = opts.html
          ? await fs.promises.readFile(path.resolve(opts.html), "utf8")
          : undefined;
        const res = await scaffoldHyperframeScene(projectDir, sceneId, {
          html: htmlContent,
        });
        console.log(JSON.stringify(res, null, 2));
        return;
      }
      const res = await renderHyperframeScene(projectDir, sceneId, {
        htmlPath: opts.html,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("stickman-broll <projectDir> <sceneId>")
  .description("Generate and render a 3-step transparent animated stickman B-roll overlay")
  .requiredOption("--title <title>", "Header badge title")
  .requiredOption("--beats <items>", "Comma-separated labels (up to 3, e.g. 'Step 1,Step 2,Step 3')")
  .option("--icons <items>", "Comma-separated icons (bottle,shredder,pot,shorts,chart,check,alert,spark)")
  .option("--placement <pos>", "top or bottom-above-captions", "top")
  .option("--duration <sec>", "Duration in seconds", "4.5")
  .option("--width <px>", "Output width in pixels", "1080")
  .option("--height <px>", "Output height in pixels", "1920")
  .action(
    async (
      projectDir: string,
      sceneId: string,
      opts: {
        title: string;
        beats: string;
        icons?: string;
        placement: "top" | "bottom-above-captions";
        duration: string;
        width: string;
        height: string;
      }
    ) => {
      const labels = opts.beats
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
        .slice(0, 3);
      const iconList = (opts.icons ?? "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const durationSec = Number(opts.duration) || 4.5;
      const html = buildStickmanBrollHtml(sceneId, {
        title: opts.title,
        beats: labels.map((label, i) => ({
          label,
          icon: (iconList[i] as any) ?? undefined,
        })),
        placement: opts.placement,
        durationSec,
        width: Number(opts.width) || 1080,
        height: Number(opts.height) || 1920,
      });
      await scaffoldAndRenderCli(projectDir, sceneId, html, durationSec);
    }
  );

program
  .command("vfx-overlay <projectDir> <sceneId>")
  .description("Generate and render a transparent vfx-js WebGL shader visual overlay (boxed or unboxed)")
  .requiredOption("--title <title>", "Headline text")
  .option("--kicker <text>", "Optional eyebrow label")
  .option("--subtitle <text>", "Optional subtitle text")
  .option("--icon <name>", "Icon name (bottle,shredder,pot,shorts,chart,check,alert,spark)", "spark")
  .option("--effect <preset>", "rgb-glitch, holo-pixel, or crt-retro", "rgb-glitch")
  .option("--style <framing>", "boxed or unboxed", "unboxed")
  .option("--placement <pos>", "top or bottom-above-captions", "top")
  .option("--duration <sec>", "Duration in seconds", "3.5")
  .option("--width <px>", "Output width in pixels", "1080")
  .option("--height <px>", "Output height in pixels", "1920")
  .action(
    async (
      projectDir: string,
      sceneId: string,
      opts: {
        title: string;
        kicker?: string;
        subtitle?: string;
        icon: string;
        effect: "rgb-glitch" | "holo-pixel" | "crt-retro";
        style: "boxed" | "unboxed";
        placement: "top" | "bottom-above-captions";
        duration: string;
        width: string;
        height: string;
      }
    ) => {
      const durationSec = Number(opts.duration) || 3.5;
      const html = buildVfxOverlayHtml(sceneId, {
        title: opts.title,
        kicker: opts.kicker,
        subtitle: opts.subtitle,
        icon: opts.icon as any,
        effect: opts.effect,
        style: opts.style,
        placement: opts.placement,
        durationSec,
        width: Number(opts.width) || 1080,
        height: Number(opts.height) || 1920,
      });
      await scaffoldAndRenderCli(projectDir, sceneId, html, durationSec);
    }
  );

program
  .command("motion-broll <projectDir> <sceneId>")
  .description("Generate and render documentary motion B-rolls (stat-counter, split-compare, quote-highlight)")
  .requiredOption("--kind <kind>", "stat-counter, split-compare, or quote-highlight")
  .requiredOption("--title <title>", "Headline or stat description")
  .option("--style <framing>", "boxed or unboxed", "boxed")
  .option("--placement <pos>", "top, center, or bottom-above-captions", "top")
  .option("--duration <sec>", "Duration in seconds", "4.0")
  .option("--width <px>", "Output width in pixels", "1080")
  .option("--height <px>", "Output height in pixels", "1920")
  .option("--source <tag>", "Optional source chip")
  .option("--value <num>", "Target number for stat-counter")
  .option("--prefix <text>", "Stat prefix")
  .option("--suffix <text>", "Stat suffix (e.g. %)")
  .option("--left-label <text>", "Left label for split-compare")
  .option("--left-value <text>", "Left value for split-compare")
  .option("--right-label <text>", "Right label for split-compare")
  .option("--right-value <text>", "Right value for split-compare")
  .option("--quote <text>", "Quote text for quote-highlight")
  .option("--highlight <text>", "Phrase inside quote to sweep highlight")
  .action(
    async (
      projectDir: string,
      sceneId: string,
      opts: {
        kind: "stat-counter" | "split-compare" | "quote-highlight";
        title: string;
        style: "boxed" | "unboxed";
        placement: "top" | "center" | "bottom-above-captions";
        duration: string;
        width: string;
        height: string;
        source?: string;
        value?: string;
        prefix?: string;
        suffix?: string;
        leftLabel?: string;
        leftValue?: string;
        rightLabel?: string;
        rightValue?: string;
        quote?: string;
        highlight?: string;
      }
    ) => {
      const durationSec = Number(opts.duration) || 4.0;
      const html = buildMotionBrollHtml(sceneId, {
        kind: opts.kind,
        title: opts.title,
        style: opts.style,
        placement: opts.placement,
        durationSec,
        width: Number(opts.width) || 1080,
        height: Number(opts.height) || 1920,
        sourceTag: opts.source,
        value: opts.value !== undefined ? Number(opts.value) : undefined,
        prefix: opts.prefix,
        suffix: opts.suffix,
        leftLabel: opts.leftLabel,
        leftValue: opts.leftValue,
        rightLabel: opts.rightLabel,
        rightValue: opts.rightValue,
        quote: opts.quote,
        highlightText: opts.highlight,
      });
      await scaffoldAndRenderCli(projectDir, sceneId, html, durationSec);
    }
  );

program
  .command("motion-copy <projectDir> <sceneId>")
  .description("Generate and render Motion-Copy scenes (whip-blur, morph-orbit, node-journey, blobs-reveal, glass-card, word-bars, liquid-shape, scramble-title, end-card, manifesto-reel)")
  .requiredOption("--preset <preset>", "Motion-Copy preset name")
  .requiredOption("--title <title>", "Main headline or brand title")
  .option("--subtitle <text>", "Optional subtitle")
  .option("--kicker <text>", "Optional kicker/eyebrow")
  .option("--items <items>", "Comma-separated steps/words")
  .option("--url <url>", "URL or handle for end-card")
  .option("--metric <text>", "Metric text for glass-card")
  .option("--progress <pct>", "Progress percentage (0-100) for glass-card")
  .option("--solid", "Use solid background instead of transparent overlay", false)
  .option("--placement <pos>", "top, center, or bottom-above-captions", "center")
  .option("--duration <sec>", "Duration in seconds", "4.0")
  .option("--width <px>", "Output width in pixels", "1080")
  .option("--height <px>", "Output height in pixels", "1920")
  .option("--accent <hex>", "Accent color hex")
  .option("--bg <hex>", "Background color hex (when --solid)")
  .option("--ink <hex>", "Ink/text color hex")
  .action(
    async (
      projectDir: string,
      sceneId: string,
      opts: {
        preset: MotionCopyPreset;
        title: string;
        subtitle?: string;
        kicker?: string;
        items?: string;
        url?: string;
        metric?: string;
        progress?: string;
        solid: boolean;
        placement: "top" | "center" | "bottom-above-captions";
        duration: string;
        width: string;
        height: string;
        accent?: string;
        bg?: string;
        ink?: string;
      }
    ) => {
      const durationSec = Number(opts.duration) || 4.0;
      const items = opts.items
        ? opts.items.split(",").map((s) => s.trim()).filter(Boolean)
        : undefined;
      const html = buildMotionCopySceneHtml(sceneId, {
        preset: opts.preset,
        title: opts.title,
        subtitle: opts.subtitle,
        kicker: opts.kicker,
        items,
        url: opts.url,
        metric: opts.metric,
        progressPct: opts.progress ? Number(opts.progress) : undefined,
        transparent: opts.solid ? false : undefined,
        placement: opts.placement,
        durationSec,
        width: Number(opts.width) || 1080,
        height: Number(opts.height) || 1920,
        accentColor: opts.accent,
        bgColor: opts.bg,
        inkColor: opts.ink,
      });
      await scaffoldAndRenderCli(projectDir, sceneId, html, durationSec);
    }
  );

program
  .command("frame-sheet <videoPath> <outPath>")
  .description("Extract a timestamped contact sheet grid from a video (from motion-copy)")
  .option("--start <sec>", "Start timestamp in seconds", "0")
  .option("--step <sec>", "Interval between frames in seconds", "0.2")
  .option("--cols <n>", "Grid columns", "4")
  .option("--rows <n>", "Grid rows", "4")
  .option("--width <px>", "Tile width in pixels", "360")
  .action(
    async (
      videoPath: string,
      outPath: string,
      opts: {
        start: string;
        step: string;
        cols: string;
        rows: string;
        width: string;
      }
    ) => {
      const res = await extractFrameSheet(
        path.resolve(videoPath),
        path.resolve(outPath),
        {
          startSec: Number(opts.start) || 0,
          stepSec: Number(opts.step) || 0.2,
          cols: Number(opts.cols) || 4,
          rows: Number(opts.rows) || 4,
          tileWidth: Number(opts.width) || 360,
        }
      );
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("capabilities")
  .description("Print all available Remotion transitions, effects, captions, SFX, and Motion-Copy moves")
  .action(() => {
    console.log(
      JSON.stringify(
        {
          aspectPresets: AspectPresetSchema.options,
          cutTransitions: CutTransitionTypeSchema.options,
          cameraMotions: CameraMotionTypeSchema.options,
          videoEffects: VideoEffectTypeSchema.options,
          colorPresets: ColorPresetSchema.options,
          captionFonts: CaptionFontSchema.options,
          captionPresets: CaptionPresetSchema.options,
          captionAnimations: CaptionAnimationSchema.options,
          remotionSfx: Object.keys(REMOTION_SFX_PRESETS).map((k) => `remotion:${k}`),
          elevenlabsVoices: POPULAR_ELEVENLABS_VOICES,
          motionCopyMoves: MOTION_COPY_MOVES.map((m) => m.id),
        },
        null,
        2
      )
    );
  });

program
  .command("verify-cuts <projectDir> <planJsonPath>")
  .description("Extract zoomed [START | ZOOM | END] cut verification frames and check for reading/off-camera/short fragments")
  .action(async (projectDir: string, planJsonPath: string) => {
    const raw = JSON.parse(
      await fs.promises.readFile(path.resolve(planJsonPath), "utf8")
    ) as { cuts?: unknown };
    const parsedCuts = z.array(TakeCutSchema).min(1).parse(raw.cuts);
    const report = await verifyProjectCuts(projectDir, parsedCuts);
    console.log(JSON.stringify(report, null, 2));
    if (!report.ok) process.exit(1);
  });

program
  .command("apply-plan <projectDir> <planJsonPath>")
  .description("Validate, strictly verify cuts, and save an EditPlan JSON into work/edit_plan.json")
  .option("--skip-verify", "Bypass strict cut verification", false)
  .action(
    async (
      projectDir: string,
      planJsonPath: string,
      opts: { skipVerify: boolean }
    ) => {
      const raw = JSON.parse(
        await fs.promises.readFile(path.resolve(planJsonPath), "utf8")
      );
      const saved = await saveEditPlan(projectDir, raw, {
        strict: opts.skipVerify ? false : undefined,
      });
      console.log(`Saved EditPlan to ${saved.editPlanPath}`);
    }
  );

program
  .command("render <projectDir>")
  .description("Render the final video using Remotion + HyperFrames overlays")
  .option("--out <path>", "Custom output MP4 path")
  .option("--engine <engine>", "Render engine: remotion (default) or skia")
  .option("--json-progress", "Emit newline-delimited VIEDIT_PROGRESS JSON lines", false)
  .action(
    async (
      projectDir: string,
      opts: { out?: string; engine?: "remotion" | "skia"; jsonProgress: boolean }
    ) => {
      let lastEmittedPct = -1;
      let lastEmittedStage = "";
      const res = await renderProject(projectDir, {
        outputPath: opts.out,
        engine: opts.engine,
        onProgress: opts.jsonProgress
          ? undefined
          : (p) => {
              const pct = Math.round(p * 100);
              process.stdout.write(`\rRendering: ${pct}%`);
            },
        onDetailedProgress: opts.jsonProgress
          ? (detail) => {
              if (
                detail.percent !== lastEmittedPct ||
                detail.stage !== lastEmittedStage
              ) {
                lastEmittedPct = detail.percent;
                lastEmittedStage = detail.stage;
                process.stdout.write(
                  `VIEDIT_PROGRESS:${JSON.stringify(detail)}\n`
                );
              }
            }
          : undefined,
      });
      if (!opts.jsonProgress) {
        process.stdout.write("\n");
      }
      console.log(`Rendered video: ${res.outputPath}`);
    }
  );

program
  .command("elevenlabs-voices")
  .description("List available ElevenLabs voices for voiceover and voice changing")
  .option("--project <dir>", "Optional project directory for .env")
  .option("--search <query>", "Search voice name/description")
  .option("--category <cat>", "Filter category (premade, cloned, generated)")
  .option("--limit <n>", "Page size", "30")
  .action(
    async (opts: {
      project?: string;
      search?: string;
      category?: string;
      limit: string;
    }) => {
      const res = await listElevenlabsVoices(opts.project, {
        search: opts.search,
        category: opts.category,
        pageSize: Number(opts.limit) || 30,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("elevenlabs-tts <projectDir>")
  .description("Generate ElevenLabs voiceover MP3 into <projectDir>/audio/")
  .requiredOption("--text <text>", "Text to convert to speech")
  .option("--voice <id>", "ElevenLabs voice ID")
  .option("--model <id>", "Model ID", "eleven_v4")
  .option("--lang <code>", "ISO 639-1 language code (e.g. ar, en)")
  .option("--stability <n>", "Voice stability (0-1)")
  .option("--similarity <n>", "Similarity boost (0-1)")
  .option("--name <filename>", "Output filename inside audio/", "voiceover.mp3")
  .option("--out <path>", "Explicit output file path")
  .action(
    async (
      projectDir: string,
      opts: {
        text: string;
        voice?: string;
        model: string;
        lang?: string;
        stability?: string;
        similarity?: string;
        name: string;
        out?: string;
      }
    ) => {
      const res = await generateElevenlabsVoiceover(projectDir, {
        text: opts.text,
        voiceId: opts.voice,
        modelId: opts.model,
        languageCode: opts.lang,
        stability: opts.stability !== undefined ? Number(opts.stability) : undefined,
        similarityBoost:
          opts.similarity !== undefined ? Number(opts.similarity) : undefined,
        outputName: opts.name,
        outputPath: opts.out,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("elevenlabs-sfx <projectDir>")
  .description("Generate ElevenLabs sound effect MP3 into <projectDir>/sfx/")
  .requiredOption("--text <prompt>", "Sound effect prompt")
  .option("--duration <sec>", "Duration in seconds (0.5-30)")
  .option("--influence <n>", "Prompt influence (0-1)")
  .option("--loop", "Loop seamlessly", false)
  .option("--model <id>", "Model ID", "eleven_text_to_sound_v3")
  .option("--name <filename>", "Output filename inside sfx/")
  .option("--out <path>", "Explicit output file path")
  .action(
    async (
      projectDir: string,
      opts: {
        text: string;
        duration?: string;
        influence?: string;
        loop: boolean;
        model: "eleven_text_to_sound_v3" | "eleven_text_to_sound_v2";
        name?: string;
        out?: string;
      }
    ) => {
      const res = await generateElevenlabsSfx(projectDir, {
        text: opts.text,
        durationSeconds:
          opts.duration !== undefined ? Number(opts.duration) : undefined,
        promptInfluence:
          opts.influence !== undefined ? Number(opts.influence) : undefined,
        loop: opts.loop,
        modelId: opts.model,
        outputName: opts.name,
        outputPath: opts.out,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("elevenlabs-music <projectDir>")
  .description("Generate ElevenLabs background music MP3 into <projectDir>/audio/")
  .requiredOption("--prompt <prompt>", "Music prompt")
  .option("--length-ms <ms>", "Music duration in milliseconds (3000-600000)")
  .option("--vocals", "Allow vocals instead of forcing instrumental", false)
  .option("--model <id>", "Model ID", "music_v2_5")
  .option("--name <filename>", "Output filename inside audio/", "music.mp3")
  .option("--out <path>", "Explicit output file path")
  .action(
    async (
      projectDir: string,
      opts: {
        prompt: string;
        lengthMs?: string;
        vocals: boolean;
        model: "music_v2_5" | "music_v2" | "music_v1";
        name: string;
        out?: string;
      }
    ) => {
      const res = await generateElevenlabsMusic(projectDir, {
        prompt: opts.prompt,
        musicLengthMs:
          opts.lengthMs !== undefined ? Number(opts.lengthMs) : undefined,
        forceInstrumental: !opts.vocals,
        modelId: opts.model,
        outputName: opts.name,
        outputPath: opts.out,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("elevenlabs-isolate <projectDir> <inputPath>")
  .description("Isolate speech and strip background noise using ElevenLabs Voice Isolator")
  .option("--apply-to-video", "Mux isolated audio back onto video in work/isolated/", false)
  .option("--out <path>", "Explicit audio output path")
  .option("--out-video <path>", "Explicit remuxed video output path")
  .action(
    async (
      projectDir: string,
      inputPath: string,
      opts: { applyToVideo: boolean; out?: string; outVideo?: string }
    ) => {
      const res = await isolateElevenlabsVoice(projectDir, {
        inputPath,
        applyToVideo: opts.applyToVideo,
        outputPath: opts.out,
        outputVideoPath: opts.outVideo,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("elevenlabs-stt <projectDir> <inputPath>")
  .description("Transcribe audio/video with ElevenLabs Scribe into word-timed captions[] JSON")
  .option("--lang <code>", "Language hint (e.g. ar, ara, en, eng)")
  .option("--diarize", "Enable speaker diarization", false)
  .option("--no-verbatim", "Strip filler words and false starts", false)
  .option("--model <id>", "Scribe model ID", "scribe_v3")
  .option("--max-words <n>", "Max words per caption segment", "6")
  .option("--out <jsonPath>", "Explicit transcript JSON output path")
  .action(
    async (
      projectDir: string,
      inputPath: string,
      opts: {
        lang?: string;
        diarize: boolean;
        verbatim: boolean;
        model: "scribe_v3" | "scribe_v2" | "scribe_v2_medical";
        maxWords: string;
        out?: string;
      }
    ) => {
      const res = await transcribeElevenlabsAudio(projectDir, {
        inputPath,
        languageCode: opts.lang,
        diarize: opts.diarize,
        noVerbatim: !opts.verbatim,
        modelId: opts.model,
        maxWordsPerCaption: Number(opts.maxWords) || 6,
        saveJsonPath: opts.out,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("elevenlabs-voice-change <projectDir> <inputPath>")
  .description("Transform speaker voice in audio/video with ElevenLabs Voice Changer")
  .option("--voice <id>", "Target ElevenLabs voice ID")
  .option("--clean-noise", "Remove background noise before conversion", false)
  .option("--apply-to-video", "Mux converted audio back onto video in work/revoiced/", false)
  .option("--name <filename>", "Output filename inside audio/")
  .option("--out <path>", "Explicit audio output path")
  .option("--out-video <path>", "Explicit remuxed video output path")
  .action(
    async (
      projectDir: string,
      inputPath: string,
      opts: {
        voice?: string;
        cleanNoise: boolean;
        applyToVideo: boolean;
        name?: string;
        out?: string;
        outVideo?: string;
      }
    ) => {
      const res = await changeElevenlabsVoice(projectDir, {
        inputPath,
        voiceId: opts.voice,
        removeBackgroundNoise: opts.cleanNoise,
        applyToVideo: opts.applyToVideo,
        outputName: opts.name,
        outputPath: opts.out,
        outputVideoPath: opts.outVideo,
      });
      console.log(JSON.stringify(res, null, 2));
    }
  );

program
  .command("mcp")
  .description("Start the Viedit MCP stdio server")
  .action(async () => {
    await startMcpServer();
  });

loadElevenLabsEnv();
program.parseAsync(process.argv).catch((err: unknown) => {
  const message = err instanceof Error ? err.message : String(err);
  console.error(`Error: ${message}`);
  process.exit(1);
});
