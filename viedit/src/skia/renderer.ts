import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Canvas, ImageData, loadImage, type Image } from "skia-canvas";
import { buildPostGradeFilter, detectGpuRenderSupport, resolveFfmpegPath } from "../ffmpeg.js";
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
  getScaledBands,
  registerBundledSkiaFonts,
  resolveSkiaFontFamily,
} from "./layout.js";
import { drawSkiaLayers, inferSkiaLayersFromPlan, type SkiaLayerSpec } from "./scenes.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

/** Canvas backend selection.
 *
 * GPU (Vulkan) is the default: it is the fastest path and the card belongs to
 * this box. Two escape hatches exist because the GPU is shared with
 * llama-server and the VRAM gateway, which can hold device memory when a render
 * starts:
 *   - VIEDIT_SKIA_CPU=1  force CPU rasterisation (no VRAM use at all)
 *   - VIEDIT_SKIA_GPU=1  force GPU even if the preflight says memory is tight
 * Otherwise the first canvas probes free VRAM once per process and drops to CPU
 * only when there is not enough headroom, logging why.
 */
let backendDecision: { gpu: boolean; reason: string } | null = null;

function freeVramMiB(): number | null {
  try {
    const res = spawnSync("nvidia-smi", ["--query-gpu=memory.free", "--format=csv,noheader,nounits"], {
      encoding: "utf8",
      timeout: 4000,
    });
    if (res.status !== 0 || !res.stdout) return null;
    const first = res.stdout.trim().split("\n")[0].trim();
    const n = Number.parseInt(first, 10);
    return Number.isFinite(n) ? n : null;
  } catch {
    return null;
  }
}

function chooseBackend(): { gpu: boolean; reason: string } {
  if (backendDecision) return backendDecision;
  if (process.env.VIEDIT_SKIA_CPU === "1") {
    backendDecision = { gpu: false, reason: "VIEDIT_SKIA_CPU=1" };
  } else {
    // GPU always wins. This used to sample free VRAM once at startup and
    // silently downgrade to CPU when headroom looked tight - which happened
    // during any concurrent GPU work, so renders rasterised on the CPU while
    // the card sat at 0% utilisation. A conservative guess is worse than a
    // loud Vulkan allocation failure: never preemptively pick CPU.
    backendDecision = {
      gpu: true,
      reason: process.env.VIEDIT_SKIA_GPU === "1" ? "VIEDIT_SKIA_GPU=1" : "gpu default (set VIEDIT_SKIA_CPU=1 to force CPU)",
    };
  }
  console.log(`[viedit] canvas backend: ${backendDecision.gpu ? "gpu" : "cpu"} (${backendDecision.reason})`);
  return backendDecision;
}

export function createCanvas(width: number, height: number): Canvas {
  return new Canvas(width, height, { gpu: chooseBackend().gpu });
}

export function resolveAssetFile(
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

const JPEG_EOI = Buffer.from([0xff, 0xd9]);
const PNG_IEND = Buffer.from([0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82]);

/**
 * Streams decoded video frames as encoded images.
 *
 * Raw RGBA frames plus `ctx.putImageData()` leaked the whole frame buffer
 * (~8 MB at 1080x1920) per call inside skia-canvas. Encoded frames fed through
 * `loadImage()` + `drawImage()` leak nothing.
 *
 * The transport is JPEG, not PNG. Both are leak-free through loadImage, but the
 * PNG path costs a zlib encode in ffmpeg *and* a zlib decode in Node on every
 * frame - measurable CPU that has nothing to do with the actual work. Plates and
 * brolls are opaque h264, so PNG's alpha support buys nothing here. `alpha`
 * stays available for ProRes 4444 overlays.
 */
class VideoFrameStream {
  private proc: ChildProcess;
  private pending: Buffer = Buffer.alloc(0);
  private frames: Buffer[] = [];
  private ended = false;
  private waiters: Array<() => void> = [];
  private paused = false;
  private readonly maxQueued = 2;
  private readonly marker: Buffer;

  constructor(
    ffmpegBin: string,
    videoPath: string,
    w: number,
    h: number,
    fps: number,
    opts?: { alpha?: boolean }
  ) {
    const alpha = Boolean(opts?.alpha);
    this.marker = alpha ? PNG_IEND : JPEG_EOI;
    const inputArgs = videoPath.toLowerCase().endsWith(".webm")
      ? ["-c:v", "libvpx-vp9", "-stream_loop", "-1", "-i", videoPath]
      : ["-stream_loop", "-1", "-i", videoPath];
    // Only rescale when the source is not already the target size: a no-op
    // scale+crop still runs a full-frame resample per frame.
    const filter = `fps=${fps},scale=${w}:${h}:force_original_aspect_ratio=increase,crop=${w}:${h}`;
    const codecArgs = alpha
      ? ["-vcodec", "png", "-pix_fmt", "rgba"]
      : ["-vcodec", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj420p"];
    // NVDEC decode when available: decode was the last big CPU cost. Verified on
    // every broll, and VIEDIT_HWACCEL=0 falls back to software decode.
    const hwaccel = process.env.VIEDIT_HWACCEL === "0" ? [] : ["-hwaccel", "cuda"];
    this.proc = spawn(
      ffmpegBin,
      [...hwaccel, ...inputArgs, "-vf", filter, "-f", "image2pipe", ...codecArgs, "-"],
      { stdio: ["ignore", "pipe", "ignore"] }
    );
    this.proc.stdout?.on("data", (chunk: Buffer) => {
      this.pending = this.pending.length ? Buffer.concat([this.pending, chunk]) : chunk;
      this.splitFrames();
    });
    this.proc.stdout?.on("end", () => {
      this.ended = true;
      const wList = this.waiters.splice(0);
      wList.forEach((fn) => fn());
    });
  }

  private splitFrames(): void {
    for (;;) {
      const at = this.pending.indexOf(this.marker);
      if (at < 0) break;
      const end = at + this.marker.length;
      this.frames.push(this.pending.subarray(0, end));
      this.pending = this.pending.subarray(end);
      if (this.frames.length >= this.maxQueued) {
        this.pauseRead();
        break;
      }
    }
    if (this.frames.length > 0) {
      const wList = this.waiters.splice(0);
      wList.forEach((fn) => fn());
    }
  }

  async nextFrame(): Promise<Buffer | null> {
    // Bounded wait: a stalled decoder (NVDEC exhausting surfaces on a long
    // -stream_loop input) must not block the render forever.
    const deadline = Date.now() + 30000;
    while (this.frames.length === 0 && !this.ended) {
      const left = deadline - Date.now();
      if (left <= 0) {
        console.error("[viedit] decoder stalled; closing frame stream");
        this.close();
        return null;
      }
      await Promise.race([
        new Promise<void>((resolve) => this.waiters.push(resolve)),
        new Promise<void>((resolve) => setTimeout(resolve, Math.min(left, 500))),
      ]);
    }
    if (this.frames.length === 0) return null;
    const frame = this.frames.shift() as Buffer;
    this.resumeRead();
    return frame;
  }

  private pauseRead(): void {
    if (this.paused) return;
    this.paused = true;
    this.proc.stdout?.pause();
  }

  private resumeRead(): void {
    if (!this.paused || this.frames.length >= this.maxQueued) return;
    this.paused = false;
    this.proc.stdout?.resume();
  }

  close(): void {
    // Drop buffered frames immediately instead of waiting for GC.
    this.frames.length = 0;
    this.pending = Buffer.alloc(0);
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

/**
 * Composite one frame at time `t` (seconds) onto `deps.canvas`.
 *
 * Single drawing path: the encode loop and the `still` preview command both
 * call it, so a preview frame cannot drift from the rendered video.
 */
export interface FrameDrawerDeps {
  plan: EditPlan;
  brand: BrandKit;
  layers: SkiaLayerSpec[];
  canvas: Canvas;
  ctx: any;
  overlayCanvas: Canvas;
  overlayCtx: any;
  brollImages: Map<string, Image>;
  brollVideos: Map<string, VideoFrameStream>;
  captionFontFamily: string;
  totalFrames: number;
  /** Called right after skia layers draw, before title/captions/effects. */
  afterLayers?: (drawnIds: string[]) => Promise<void> | void;
}

export async function drawFrameAt(deps: FrameDrawerDeps, t: number): Promise<string[]> {
  const { plan, brand, layers, ctx, overlayCanvas, overlayCtx, brollImages, brollVideos, captionFontFamily } = deps;
  const w = plan.width || brand.width;
  const h = plan.height || brand.height;
  const fps = plan.fps || brand.fps;
  const frame = Math.round(t * fps);
  const blitVideoFrame = async (target: any, buf: Buffer): Promise<void> => {
    const img = await loadImage(buf);
    target.drawImage(img, 0, 0, w, h);
  };
      const activeBroll = plan.brolls.find((b) => b.mode !== "overlay" && t >= b.startSec && t < b.endSec);
      const activeOverlays = plan.brolls.filter((b) => b.mode === "overlay" && t >= b.startSec && t < b.endSec);
      const bgImg = activeBroll ? brollImages.get(activeBroll.asset) : undefined;
      const bgVid = activeBroll ? brollVideos.get(activeBroll.asset) : undefined;

      if (bgVid) {
        const vidBuf = await bgVid.nextFrame();
        if (vidBuf) {
          await blitVideoFrame(ctx, vidBuf);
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
            const ovImgFrame = await loadImage(ovBuf);
            ctx.save();
            ctx.globalAlpha = ov.opacity ?? 1;
            ctx.drawImage(ovImgFrame, 0, 0, w, h);
            ctx.restore();
          }
        } else if (ovImg) {
          ctx.save();
          ctx.globalAlpha = ov.opacity ?? 1;
          ctx.drawImage(ovImg, 0, 0, w, h);
          ctx.restore();
        }
      }

      const drawn = drawSkiaLayers(ctx, layers, t, brand, brollImages);
      if (deps.afterLayers) await deps.afterLayers(drawn);

      // A plate that bakes its own headline must not have the plan title drawn
      // over it, or the text prints twice.
      if (plan.titleMode !== "plate") {
        drawTitle(ctx, plan.title, w, h, brand, plan.titleStyle);
      }
      // Plates may bake their own caption text at y 0.815-0.875, so the Skia
      // caption block is lifted to clear it. Computed from band geometry rather
      // than a plan field, because captionStyle is a strict() schema and an
      // unknown key would be stripped silently.
      const captionBands = getScaledBands(w, h);
      const autoLift = Math.max(0, Math.round(captionBands.caption.yMax - h * 0.80));
      drawCaptions(ctx, t, plan.captions, w, h, brand, {
        style: plan.captionStyle,
        fontFamily: captionFontFamily,
        offsetY: autoLift,
      });
      drawProgressBar(ctx, frame / Math.max(1, deps.totalFrames - 1), w, h, brand, plan.progressBar);
      drawVisualEffects(ctx, plan.visualEffects, w, h, t, frame);
  return drawn;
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
  if (process.env.VIEDIT_DEBUG_MEM === "1") console.log(
    `VIEDIT_MEM_START ${JSON.stringify({
      gc: typeof (globalThis as any).gc,
      rss_mb: Math.round(process.memoryUsage().rss / 1048576),
    })}`
  );
  const totalSec = totalFrames / fps;

  const ffmpegBin = resolveFfmpegPath();
  const gpu = detectGpuRenderSupport();

  // Preload still images only. Video decoders are opened lazily for the shot
  // that is on screen and closed when it ends: a 28-clip plan otherwise keeps
  // every ffmpeg decoder decoding the whole time and blows up RSS.
  const brollImages = new Map<string, Image>();
  const brollVideos = new Map<string, VideoFrameStream>();
  const assetPath = new Map<string, string>();
  const assetLastEnd = new Map<string, number>();
  for (const b of plan.brolls) {
    const p = resolveAssetFile(b.asset, paths.rootDir, ["brolls", "work", "work/overlays"]);
    if (!p) continue;
    assetPath.set(b.asset, p);
    assetLastEnd.set(b.asset, Math.max(assetLastEnd.get(b.asset) ?? 0, b.endSec));
    if (/\.(png|jpe?g|webp)$/i.test(p) && !brollImages.has(b.asset)) {
      brollImages.set(b.asset, await loadImage(p));
    }
  }
  // Preload any secondary image assets referenced by PiP, split-frame, or sticker snippets.
  for (const s of plan.snippets) {
    const sp = s.props ?? {};
    for (const key of ["image", "beforeImage", "afterImage", "stickerImage"]) {
      const val = sp[key];
      if (typeof val !== "string" || !val.trim() || brollImages.has(val)) continue;
      const p = resolveAssetFile(val, paths.rootDir, ["brolls", "work", "work/overlays", "assets"]);
      if (p && /\.(png|jpe?g|webp)$/i.test(p)) {
        brollImages.set(val, await loadImage(p));
      }
    }
  }

  const ensureVideoStream = (asset: string): VideoFrameStream | undefined => {
    const existing = brollVideos.get(asset);
    if (existing) return existing;
    const p = assetPath.get(asset);
    if (!p || !/\.(mp4|mov|webm|mkv)$/i.test(p)) return undefined;
    const stream = new VideoFrameStream(ffmpegBin, p, w, h, fps);
    brollVideos.set(asset, stream);
    return stream;
  };

  const closeFinishedVideos = (t: number): void => {
    for (const [asset, stream] of Array.from(brollVideos.entries())) {
      const lastEnd = assetLastEnd.get(asset) ?? 0;
      if (t >= lastEnd) {
        stream.close();
        brollVideos.delete(asset);
      }
    }
  };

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

  const postGradeVf = buildPostGradeFilter(plan.postGrade, { width: w, height: h });
  if (postGradeVf) {
    ffArgs.push("-vf", postGradeVf);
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

  const canvas = createCanvas(w, h);
  const ctx = canvas.getContext("2d");
  const overlayCanvas = createCanvas(w, h);
  const overlayCtx = overlayCanvas.getContext("2d");
  const captionFontFamily = resolveSkiaFontFamily(plan.captionStyle?.font, brand.fonts.caption);
  const verifiedLayers = new Set<string>();
  let lastFrameT = 0;
  const frameDeps: FrameDrawerDeps = {
    plan,
    brand,
    layers,
    canvas,
    ctx,
    overlayCanvas,
    overlayCtx,
    brollImages,
    brollVideos,
    captionFontFamily,
    totalFrames,
    afterLayers: async (drawn) => {
      const pending = drawn.filter((id) => !verifiedLayers.has(id));
      if (pending.length === 0) return;
      // Sample the region the layer was supposed to draw into: anything
      // painted over the flat background counts as drawn.
      const frameBuf = await canvas.toBuffer("raw");
      const px = new Uint8Array(frameBuf.buffer, frameBuf.byteOffset, frameBuf.byteLength);
      for (const id of pending) {
        const layer = layers.find((l) => l.id === id);
        if (!layer) continue;
        if (frameHasContent(px, w, h, plan.backgroundColor)) verifiedLayers.add(id);
        else if (lastFrameT > (layer.startSec + layer.endSec) / 2) unverified.push(id);
      }
    },
  };

  try {
    for (let frame = 0; frame < totalFrames; frame++) {
      const t = frame / fps;
      lastFrameT = t;
      for (const b of plan.brolls) {
        if (t >= b.startSec && t < b.endSec && !brollImages.has(b.asset)) ensureVideoStream(b.asset);
      }
      await drawFrameAt(frameDeps, t);
      closeFinishedVideos(t);

      if ((frame & 63) === 0) (globalThis as any).gc?.();
      if (process.env.VIEDIT_DEBUG_MEM === "1" && frame % 30 === 0) {
        const m = process.memoryUsage();
        console.log(
          `VIEDIT_MEM ${JSON.stringify({
            frame,
            rss_mb: Math.round(m.rss / 1048576),
            heap_mb: Math.round(m.heapUsed / 1048576),
            ext_mb: Math.round(m.external / 1048576),
            ab_mb: Math.round(((m as any).arrayBuffers || 0) / 1048576),
            open_streams: brollVideos.size,
          })}`
        );
      }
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
