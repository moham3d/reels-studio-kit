import { spawn } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Canvas, loadImage, type Image } from "skia-canvas";
import { detectGpuRenderSupport, resolveFfmpegPath } from "../ffmpeg.js";
import { loadEditPlan, resolveProjectPaths } from "../project.js";
import { computeCutTimeline } from "../timeline.js";
import type { EditPlan } from "../types.js";
import { loadBrandKit, type BrandKit } from "./brandKit.js";
import {
  drawBackground,
  drawCaptions,
  drawProgressBar,
  registerBundledSkiaFonts,
} from "./layout.js";
import { drawSkiaScene, type SkiaSceneSpec } from "./scenes.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function resolveAssetFile(
  asset: string,
  rootDir: string,
  subDirs: string[]
): string | null {
  if (!asset) return null;
  if (path.isAbsolute(asset) && fs.existsSync(asset)) return asset;
  const rel = path.resolve(rootDir, asset);
  if (fs.existsSync(rel)) return rel;
  for (const sub of subDirs) {
    const p = path.resolve(rootDir, sub, asset);
    if (fs.existsSync(p)) return p;
  }
  const bundledSfx = path.resolve(__dirname, "..", "..", "assets", "sfx");
  for (const cand of [asset, `${asset}.wav`, `${asset}.mp3`]) {
    const p = path.join(bundledSfx, cand);
    if (fs.existsSync(p)) return p;
  }
  return null;
}

export function inferSkiaScenesFromPlan(plan: EditPlan): SkiaSceneSpec[] {
  const ext = plan as EditPlan & { skiaScenes?: SkiaSceneSpec[] };
  if (Array.isArray(ext.skiaScenes) && ext.skiaScenes.length > 0) {
    return ext.skiaScenes;
  }
  return plan.hyperframes.map((hf, idx) => {
    const id = hf.sceneId.toLowerCase();
    let kind: SkiaSceneSpec["kind"] = "image-beat";
    if (idx === 0 || id.includes("hook") || id.includes("hero")) kind = "hero";
    else if (id.includes("stat") || id.includes("math") || id.includes("heat") || id.includes("pressure"))
      kind = "stat-counter";
    else if (id.includes("split") || id.includes("compare") || id.includes("vs"))
      kind = "split-compare";
    else if (id.includes("cta") || id.includes("end") || id.includes("outro"))
      kind = "cta-end";
    else if (id.includes("recap") || id.includes("list")) kind = "recap-list";
    else if (id.includes("quote")) kind = "quote-highlight";

    return {
      id: hf.sceneId,
      kind,
      startSec: hf.startSec,
      endSec: hf.endSec,
      title: hf.sceneId.replace(/[_-]+/g, " "),
    };
  });
}

export async function renderSkiaProject(
  projectDir: string,
  options?: {
    outputPath?: string;
    onProgress?: (progress: number) => void;
    brandKit?: BrandKit;
  }
): Promise<{ outputPath: string; plan: EditPlan }> {
  registerBundledSkiaFonts();
  const paths = resolveProjectPaths(projectDir);
  const plan = await loadEditPlan(projectDir);
  const brand = options?.brandKit ?? loadBrandKit(paths.rootDir);

  if (plan.cuts.length > 0) {
    throw new Error(
      "Skia engine does not support raw camera cuts[]; use scratch/image mode (cuts: [])."
    );
  }

  await fsp.mkdir(paths.outputDir, { recursive: true });
  const outputPath = options?.outputPath
    ? path.resolve(options.outputPath)
    : paths.outputVideoPath;

  const w = plan.width || brand.width;
  const h = plan.height || brand.height;
  const fps = plan.fps || brand.fps;
  const { totalFrames } = computeCutTimeline(plan);
  const totalSec = totalFrames / fps;

  // Preload image brolls
  const brollImages = new Map<string, Image>();
  for (const b of plan.brolls) {
    const p = resolveAssetFile(b.asset, paths.rootDir, ["brolls"]);
    if (p && /\.(png|jpe?g|webp)$/i.test(p) && !brollImages.has(b.asset)) {
      brollImages.set(b.asset, await loadImage(p));
    }
  }

  const scenes = inferSkiaScenesFromPlan(plan);

  // Build FFmpeg audio inputs + filter_complex
  const ffmpegBin = resolveFfmpegPath();
  const gpu = detectGpuRenderSupport();
  const videoEncArgs = gpu.hasNvenc
    ? ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21"]
    : ["-c:v", "libx264", "-preset", "medium", "-crf", "19"];

  const ffArgs: string[] = [
    "-y",
    "-f",
    "rawvideo",
    "-pix_fmt",
    "rgba",
    "-s",
    `${w}x${h}`,
    "-r",
    String(fps),
    "-i",
    "-",
  ];

  const audioInputs: Array<{ path: string; startSec: number; volume: number }> = [];
  if (plan.voiceover) {
    const p = resolveAssetFile(plan.voiceover.asset, paths.rootDir, ["audio", "sfx"]);
    if (p) audioInputs.push({ path: p, startSec: plan.voiceover.startSec, volume: plan.voiceover.volume });
  }
  if (plan.audioTrack) {
    const p = resolveAssetFile(plan.audioTrack.asset, paths.rootDir, ["audio", "sfx"]);
    if (p) audioInputs.push({ path: p, startSec: plan.audioTrack.startSec, volume: plan.audioTrack.volume });
  }
  for (const s of plan.sfx) {
    const p = resolveAssetFile(s.asset, paths.rootDir, ["sfx", "audio"]);
    if (p) audioInputs.push({ path: p, startSec: s.atSec, volume: s.volume });
  }

  for (const a of audioInputs) {
    ffArgs.push("-i", a.path);
  }

  if (audioInputs.length > 0) {
    const filters: string[] = [];
    const mixLabels: string[] = [];
    audioInputs.forEach((a, idx) => {
      const inIdx = idx + 1;
      const delayMs = Math.max(0, Math.round(a.startSec * 1000));
      const lbl = `a${idx}`;
      filters.push(
        `[${inIdx}:a]aresample=44100,aformat=channel_layouts=stereo,volume=${a.volume},adelay=${delayMs}|${delayMs}[${lbl}]`
      );
      mixLabels.push(`[${lbl}]`);
    });
    const mixChain =
      mixLabels.length === 1
        ? `${mixLabels[0]}apad=whole_dur=${totalSec.toFixed(3)},atrim=0:${totalSec.toFixed(3)},loudnorm=I=-14:TP=-1.6:LRA=7[aout]`
        : `${mixLabels.join("")}amix=inputs=${mixLabels.length}:duration=longest:normalize=0,apad=whole_dur=${totalSec.toFixed(3)},atrim=0:${totalSec.toFixed(3)},loudnorm=I=-14:TP=-1.6:LRA=7[aout]`;
    filters.push(mixChain);
    ffArgs.push("-filter_complex", filters.join(";"), "-map", "0:v", "-map", "[aout]");
  } else {
    ffArgs.push("-f", "lavfi", "-t", totalSec.toFixed(3), "-i", "anullsrc=r=44100:cl=stereo");
    ffArgs.push("-map", "0:v", "-map", "1:a");
  }

  ffArgs.push(
    ...videoEncArgs,
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-b:a",
    "192k",
    "-movflags",
    "+faststart",
    outputPath
  );

  const ff = spawn(ffmpegBin, ffArgs, { stdio: ["pipe", "ignore", "pipe"] });
  let ffErr = "";
  ff.stderr.on("data", (chunk: Buffer) => {
    ffErr += chunk.toString("utf8");
  });
  const ffDone = new Promise<number>((resolve, reject) => {
    ff.on("error", reject);
    ff.on("close", (code) => resolve(code ?? 1));
  });

  const canvas = new Canvas(w, h);
  const ctx = canvas.getContext("2d");

  for (let frame = 0; frame < totalFrames; frame++) {
    const t = frame / fps;
    const activeBroll = plan.brolls.find((b) => t >= b.startSec && t < b.endSec);
    const bgImg = activeBroll ? brollImages.get(activeBroll.asset) : undefined;

    drawBackground(
      ctx,
      w,
      h,
      t,
      brand,
      bgImg && activeBroll
        ? {
            img: bgImg,
            localT: t - activeBroll.startSec,
            durationSec: activeBroll.endSec - activeBroll.startSec,
          }
        : undefined
    );

    const activeScene = scenes.find((s) => t >= s.startSec && t < s.endSec);
    if (activeScene) {
      drawSkiaScene(
        ctx,
        activeScene,
        t - activeScene.startSec,
        activeScene.endSec - activeScene.startSec,
        brand,
        Boolean(bgImg)
      );
    }

    drawCaptions(ctx, t, plan.captions, w, h, brand);
    drawProgressBar(ctx, frame / Math.max(1, totalFrames - 1), w, brand);

    const raw = await canvas.toBuffer("raw");
    if (!ff.stdin.write(raw)) {
      await new Promise<void>((resolve) => ff.stdin.once("drain", resolve));
    }

    if (frame % 15 === 0 || frame === totalFrames - 1) {
      const p = (frame + 1) / totalFrames;
      options?.onProgress?.(p);
      console.log(
        `VIEDIT_PROGRESS ${JSON.stringify({
          stage: "rendering",
          progress: Number(p.toFixed(4)),
          percent: Math.round(p * 100),
          label: `Skia rendering frame ${frame + 1}/${totalFrames}…`,
          renderedFrames: frame + 1,
          encodedFrames: frame + 1,
          totalFrames,
        })}`
      );
    }
  }

  ff.stdin.end();
  const code = await ffDone;
  if (code !== 0) {
    throw new Error(`FFmpeg (skia) exited with code ${code}: ${ffErr.slice(-600)}`);
  }

  return { outputPath, plan };
}
