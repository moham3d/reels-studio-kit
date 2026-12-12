import { spawn, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Canvas, ImageData, loadImage, type Image } from "skia-canvas";
import { detectGpuRenderSupport, resolveFfmpegPath } from "../ffmpeg.js";
import { loadEditPlan, resolveProjectPaths } from "../project.js";
import { computeCutTimeline } from "../timeline.js";
import type { EditPlan } from "../types.js";
import { loadBrandKit, type BrandKit } from "./brandKit.js";
import { drawVisualEffects } from "./effects.js";
import {
  drawBackground,
  drawBandScrims,
  drawCaptions,
  drawProgressBar,
  drawTitle,
  registerBundledSkiaFonts,
  resolveSkiaFontFamily,
} from "./layout.js";
import { drawSkiaLayers, inferSkiaLayersFromPlan, type SkiaLayerSpec } from "./scenes.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function resolveAssetFile(
  asset: string,
  rootDir: string,
  subDirs: string[]
): string | null {
  if (!asset) return null;
  const cleaned = asset.replace(/^viedit\//, "");
  if (path.isAbsolute(asset) && fs.existsSync(asset)) return asset;
  for (const cand of [asset, cleaned]) {
    const rel = path.resolve(rootDir, cand);
    if (fs.existsSync(rel)) return rel;
    for (const sub of subDirs) {
      const p = path.resolve(rootDir, sub, cand);
      if (fs.existsSync(p)) return p;
    }
  }
  const bundledSfx = path.resolve(__dirname, "..", "..", "assets", "sfx");
  for (const cand of [asset, `${asset}.wav`, `${asset}.mp3`]) {
    const p = path.join(bundledSfx, cand);
    if (fs.existsSync(p)) return p;
  }
  return null;
}

class VideoFrameStream {
  private proc: ChildProcess;
  private frameBytes: number;
  private chunks: Buffer[] = [];
  private buffered = 0;
  private ended = false;
  private waiters: Array<() => void> = [];

  constructor(ffmpegBin: string, videoPath: string, w: number, h: number, fps: number) {
    this.frameBytes = w * h * 4;
    const inputArgs = videoPath.toLowerCase().endsWith(".webm")
      ? ["-c:v", "libvpx-vp9", "-stream_loop", "-1", "-i", videoPath]
      : ["-stream_loop", "-1", "-i", videoPath];
    this.proc = spawn(
      ffmpegBin,
      [
        ...inputArgs,
        "-vf",
        `fps=${fps},scale=${w}:${h}:force_original_aspect_ratio=increase,crop=${w}:${h}`,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-",
      ],
      { stdio: ["ignore", "pipe", "ignore"] }
    );
    this.proc.stdout?.on("data", (chunk: Buffer) => {
      this.chunks.push(chunk);
      this.buffered += chunk.length;
      if (this.buffered >= this.frameBytes) {
        const wList = this.waiters.splice(0);
        wList.forEach((fn) => fn());
      }
    });
    this.proc.stdout?.on("end", () => {
      this.ended = true;
      const wList = this.waiters.splice(0);
      wList.forEach((fn) => fn());
    });
  }

  async nextFrame(): Promise<Buffer | null> {
    while (this.buffered < this.frameBytes && !this.ended) {
      await new Promise<void>((resolve) => this.waiters.push(resolve));
    }
    if (this.buffered < this.frameBytes) return null;

    const out = Buffer.allocUnsafe(this.frameBytes);
    let offset = 0;
    while (offset < this.frameBytes && this.chunks.length > 0) {
      const head = this.chunks[0];
      const need = this.frameBytes - offset;
      if (head.length <= need) {
        head.copy(out, offset);
        offset += head.length;
        this.chunks.shift();
      } else {
        head.copy(out, offset, 0, need);
        this.chunks[0] = head.subarray(need);
        offset += need;
      }
    }
    this.buffered -= this.frameBytes;
    return out;
  }

  close(): void {
    try {
      this.proc.kill("SIGKILL");
    } catch {
      // ignore
    }
  }
}

// Backwards-compatible alias: scenes are now full layer specs drawn by the
// snippet registry in scenes.ts / snippets.ts.
export function inferSkiaScenesFromPlan(plan: EditPlan): SkiaLayerSpec[] {
  return inferSkiaLayersFromPlan(plan);
}

function parseHexColor(value: string | undefined): [number, number, number] | null {
  if (!value) return null;
  const m = /^#([0-9a-f]{6})$/i.exec(value.trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/**
 * True when the RGBA frame contains pixels that differ from the flat
 * background fill, i.e. something was actually drawn.
 */
export function frameHasContent(
  rgba: Uint8Array,
  w: number,
  h: number,
  background?: string
): boolean {
  const bg = parseHexColor(background) ?? [0, 0, 0];
  const step = 16;
  let differing = 0;
  let sampled = 0;
  for (let y = 0; y < h; y += step) {
    for (let x = 0; x < w; x += step) {
      const i = (y * w + x) * 4;
      const dr = Math.abs(rgba[i] - bg[0]);
      const dg = Math.abs(rgba[i + 1] - bg[1]);
      const db = Math.abs(rgba[i + 2] - bg[2]);
      sampled++;
      if (dr + dg + db > 24) differing++;
    }
  }
  return sampled > 0 && differing / sampled > 0.01;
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

  const ffmpegBin = resolveFfmpegPath();
  const gpu = detectGpuRenderSupport();

  // Preload image brolls and open streaming decoders for video brolls
  const brollImages = new Map<string, Image>();
  const brollVideos = new Map<string, VideoFrameStream>();
  for (const b of plan.brolls) {
    const p = resolveAssetFile(b.asset, paths.rootDir, ["brolls", "work", "work/overlays"]);
    if (!p) continue;
    if (/\.(png|jpe?g|webp)$/i.test(p) && !brollImages.has(b.asset)) {
      brollImages.set(b.asset, await loadImage(p));
    } else if (/\.(mp4|mov|webm|mkv)$/i.test(p) && !brollVideos.has(b.asset)) {
      brollVideos.set(b.asset, new VideoFrameStream(ffmpegBin, p, w, h, fps));
    }
  }

  const layers = inferSkiaLayersFromPlan(plan);

  // Pixel-level self-check: a requested visual that draws nothing must fail
  // the render instead of producing a silent empty video. Every layer is
  // sampled at its midpoint; background layers are excluded because a blank
  // backdrop is not itself a "visual".
  const emptyLayers = layers.filter((l) => l.layer !== "background" && l.endSec - l.startSec > 0.2);
  const unverified: string[] = [];

  const videoEncArgs = gpu.hasNvenc
    ? ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", "16", "-b:v", "0"]
    : ["-c:v", "libx264", "-preset", "medium", "-crf", "17"];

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
  if (!plan.voiceover && !plan.audioTrack) {
    throw new Error("Render failed: edit_plan has neither voiceover nor audioTrack.");
  }
  if (plan.voiceover) {
    const p = resolveAssetFile(plan.voiceover.asset, paths.rootDir, ["work", "audio", "sfx"]);
    if (!p) {
      throw new Error(`Voiceover audio asset not found: ${plan.voiceover.asset}`);
    }
    audioInputs.push({ path: p, startSec: plan.voiceover.startSec, volume: plan.voiceover.volume });
  }
  if (plan.audioTrack) {
    const p = resolveAssetFile(plan.audioTrack.asset, paths.rootDir, ["work", "audio", "sfx"]);
    if (!p) {
      throw new Error(`AudioTrack asset not found: ${plan.audioTrack.asset}`);
    }
    audioInputs.push({ path: p, startSec: plan.audioTrack.startSec, volume: plan.audioTrack.volume });
  }
  for (const s of plan.sfx) {
    const p = resolveAssetFile(s.asset, paths.rootDir, ["work", "sfx", "audio"]);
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
  const overlayCanvas = new Canvas(w, h);
  const overlayCtx = overlayCanvas.getContext("2d");
  const captionFontFamily = resolveSkiaFontFamily(plan.captionStyle?.font, brand.fonts.caption);
  const verifiedLayers = new Set<string>();

  try {
    for (let frame = 0; frame < totalFrames; frame++) {
      const t = frame / fps;
      const activeBroll = plan.brolls.find((b) => b.mode !== "overlay" && t >= b.startSec && t < b.endSec);
      const activeOverlays = plan.brolls.filter((b) => b.mode === "overlay" && t >= b.startSec && t < b.endSec);
      const bgImg = activeBroll ? brollImages.get(activeBroll.asset) : undefined;
      const bgVid = activeBroll ? brollVideos.get(activeBroll.asset) : undefined;

      if (bgVid) {
        const vidBuf = await bgVid.nextFrame();
        if (vidBuf) {
          ctx.putImageData(new ImageData(new Uint8ClampedArray(vidBuf), w, h), 0, 0);
          drawBandScrims(ctx, w, h, {
            title: Boolean(plan.title),
            caption: plan.captions.length > 0,
          });
        } else {
          drawBackground(ctx, w, h, t, brand, undefined, plan.backgroundColor);
        }
      } else {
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
            : undefined,
          plan.backgroundColor,
          {
            title: Boolean(plan.title),
            caption: plan.captions.length > 0,
          }
        );
      }

      for (const ov of activeOverlays) {
        const ovVid = brollVideos.get(ov.asset);
        const ovImg = brollImages.get(ov.asset);
        if (ovVid) {
          const ovBuf = await ovVid.nextFrame();
          if (ovBuf) {
            overlayCtx.putImageData(new ImageData(new Uint8ClampedArray(ovBuf), w, h), 0, 0);
            ctx.save();
            ctx.globalAlpha = ov.opacity ?? 1;
            ctx.drawImage(overlayCanvas, 0, 0);
            ctx.restore();
          }
        } else if (ovImg) {
          ctx.save();
          ctx.globalAlpha = ov.opacity ?? 1;
          ctx.drawImage(ovImg, 0, 0, w, h);
          ctx.restore();
        }
      }

      const drawn = drawSkiaLayers(ctx, layers, t, brand);
      const pending = drawn.filter((id) => !verifiedLayers.has(id));
      if (pending.length > 0) {
        // Sample the region the layer was supposed to draw into: anything
        // painted over the flat background counts as drawn.
        const frameBuf = await canvas.toBuffer("raw");
        const px = new Uint8Array(frameBuf.buffer, frameBuf.byteOffset, frameBuf.byteLength);
        for (const id of pending) {
          const layer = layers.find((l) => l.id === id);
          if (!layer) continue;
          if (frameHasContent(px, w, h, plan.backgroundColor)) verifiedLayers.add(id);
          else if (t > (layer.startSec + layer.endSec) / 2) unverified.push(id);
        }
      }

      drawTitle(ctx, plan.title, w, h, brand, plan.titleStyle);
      drawCaptions(ctx, t, plan.captions, w, h, brand, {
        style: plan.captionStyle,
        fontFamily: captionFontFamily,
      });
      drawProgressBar(ctx, frame / Math.max(1, totalFrames - 1), w, h, brand, plan.progressBar);
      drawVisualEffects(ctx, plan.visualEffects, w, h, t, frame);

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

    const missing = emptyLayers.filter((l) => !verifiedLayers.has(l.id)).map((l) => l.id);
    if (missing.length > 0) {
      throw new Error(
        `Render produced no visible pixels for ${missing.length} requested visual layer(s): ` +
          `${missing.slice(0, 8).join(", ")}${missing.length > 8 ? "…" : ""}. ` +
          `The plan asked for these but nothing drew; refusing to emit an empty video.`
      );
    }
  } finally {
    for (const v of brollVideos.values()) {
      v.close();
    }
  }

  return { outputPath, plan };
}
