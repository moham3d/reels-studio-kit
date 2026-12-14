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
import { startMcpServer } from "./mcp.js";
import {
  indexBrolls,
  prepareHybridPack,
  prepareProject,
  saveEditPlan,
  verifyProjectCuts,
} from "./project.js";
import { REMOTION_SFX_PRESETS, renderProject } from "./render.js";
import { supportedSnippetIds } from "./skia/snippets.js";
import { renderStills } from "./skia/still.js";
import {
  AspectPresetSchema,
  BlendModeSchema,
  BrollTransitionTypeSchema,
  CameraMotionTypeSchema,
  CaptionAnimationSchema,
  CaptionFontSchema,
  CaptionPresetSchema,
  ColorPresetSchema,
  CutTransitionTypeSchema,
  KenBurnsModeSchema,
  LayerAnimTypeSchema,
  TakeCutSchema,
  VideoEffectTypeSchema,
} from "./types.js";
import { z } from "zod";

const program = new Command();

program
  .name("viedit")
  .description(
    "High-quality video editing & rendering pipeline (Node.js + Skia + FFmpeg)"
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
  .command("frame-sheet <videoPath> <outPath>")
  .description("Extract a timestamped contact sheet grid from a video")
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
  .description("Print all available transitions, effects, captions, and SFX")
  .action(() => {
    console.log(
      JSON.stringify(
        {
          aspectPresets: AspectPresetSchema.options,
          cutTransitions: CutTransitionTypeSchema.options,
          brollTransitions: BrollTransitionTypeSchema.options,
          kenBurnsModes: KenBurnsModeSchema.options,
          blendModes: BlendModeSchema.options,
          layerAnimations: LayerAnimTypeSchema.options,
          layerOrder: ["background", "between-bg-and-fg", "below-captions", "above-captions"],
          cameraMotions: CameraMotionTypeSchema.options,
          cameraImpactTypes: ["punch", "shake", "flash", "zoom-pulse"],
          videoEffects: VideoEffectTypeSchema.options,
          colorPresets: ColorPresetSchema.options,
          captionFonts: CaptionFontSchema.options,
          captionPresets: CaptionPresetSchema.options,
          captionAnimations: CaptionAnimationSchema.options,
          supportedSnippets: supportedSnippetIds(),
          remotionSfx: Object.keys(REMOTION_SFX_PRESETS).map((k) => `remotion:${k}`),
          elevenlabsVoices: POPULAR_ELEVENLABS_VOICES,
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
  .description("Render the final video using Skia + FFmpeg")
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
  .command("still <projectDir>")
  .description("Render preview PNG stills at given timestamps using the same drawing path as the encoder")
  .option("--at <seconds>", "Comma-separated timestamps in seconds", "0.5")
  .option("--out <dir>", "Output directory (inside the project)", "work/preview")
  .option("--plan <path>", "Render a candidate plan file instead of work/edit_plan.json")
  .option("--scale <n>", "Scale factor 0.1-1 (default 1)", "1")
  .action(
    async (
      projectDir: string,
      opts: { at: string; out: string; plan?: string; scale: string }
    ) => {
      const at = String(opts.at)
        .split(",")
        .map((v) => Number.parseFloat(v.trim()))
        .filter((v) => Number.isFinite(v));
      const res = await renderStills(projectDir, {
        at: at.length ? at : [0.5],
        outDir: opts.out,
        planPath: opts.plan,
        scale: Number.parseFloat(opts.scale) || 1,
      });
      console.log(JSON.stringify(res, null, 2));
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
