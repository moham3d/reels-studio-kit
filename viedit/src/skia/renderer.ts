import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Canvas, ImageData, loadImage, type Image } from "skia-canvas";
import {
  buildPostGradeFilter,
  detectGpuRenderSupport,
  extractAudioRmsEnvelope,
  resolveFfmpegPath,
} from "../ffmpeg.js";
import { loadEditPlan, resolveProjectPaths } from "../project.js";
import { computeCutTimeline } from "../timeline.js";
import type { BrollOverlay, EditPlan } from "../types.js";
import { loadBrandKit, type BrandKit } from "./brandKit.js";
import { drawVisualEffects } from "./effects.js";
import {
  computeKenBurnsRect,
  drawBackground,
  drawBandScrims,
  drawBrandBadge,
  drawCaptions,
  drawProgressBar,
  drawTitle,
  getScaledBands,
  registerBundledSkiaFonts,
  resolveSkiaFontFamily,
} from "./layout.js";
import { drawSkiaLayers, inferSkiaLayersFromPlan, type SkiaLayerSpec } from "./scenes.js";
import { compositeBrollTransition, computeCameraTransform } from "./transitions.js";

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
    // NVDEC decode when available for opaque streams. Alpha streams (ProRes 4444
    // .mov / VP9 .webm) must decode on CPU to preserve straight RGBA alpha.
    const hwaccel =
      alpha || process.env.VIEDIT_HWACCEL === "0" ? [] : ["-hwaccel", "cuda"];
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
/** Compute overlay opacity envelope at timeline timestamp `t` (honors fadeInSec/fadeOutSec & enterAnim/exitAnim). */
export function computeOverlayAlpha(
  ov: {
    startSec: number;
    endSec: number;
    opacity?: number;
    fadeInSec?: number;
    fadeOutSec?: number;
    enterAnim?: string;
    exitAnim?: string;
  },
  t: number
): number {
  const base = ov.opacity ?? 1;
  const localT = Math.max(0, t - ov.startSec);
  const remT = Math.max(0, ov.endSec - t);
  const fadeIn =
    typeof ov.fadeInSec === "number" && ov.fadeInSec > 0
      ? ov.fadeInSec
      : ov.enterAnim === "fade"
        ? 0.35
        : 0;
  const fadeOut =
    typeof ov.fadeOutSec === "number" && ov.fadeOutSec > 0
      ? ov.fadeOutSec
      : ov.exitAnim === "fade"
        ? 0.35
        : 0;
  let env = 1;
  if (fadeIn > 0 && localT < fadeIn) {
    env = Math.min(env, Math.max(0, localT / fadeIn));
  }
  if (fadeOut > 0 && remT < fadeOut) {
    env = Math.min(env, Math.max(0, remT / fadeOut));
  }
  return Math.max(0, Math.min(1, base * env));
}

export interface FrameDrawerDeps {
  plan: EditPlan;
  brand: BrandKit;
  layers: SkiaLayerSpec[];
  canvas: Canvas;
  ctx: any;
  overlayCanvas: Canvas;
  overlayCtx: any;
  transFromCanvas?: Canvas;
  transToCanvas?: Canvas;
  brollImages: Map<string, Image>;
  brollVideos: Map<string, VideoFrameStream>;
  captionFontFamily: string;
  totalFrames: number;
  audioEnvelope?: Float32Array | null;
  /** Called right after skia layers draw, before title/captions/effects. */
  afterLayers?: (drawnIds: string[]) => Promise<void> | void;
}

export function brollStreamKey(asset: string, alpha: boolean): string {
  return alpha ? `${asset}::alpha` : asset;
}

function getTransitionForBroll(
  plan: EditPlan,
  broll: BrollOverlay
): { type: NonNullable<EditPlan["brollTransition"]>["type"]; durationSec: number } | null {
  const cfg = broll.transition ?? plan.brollTransition;
  if (!cfg || cfg.type === "none") return null;
  return {
    type: cfg.type,
    durationSec: Math.max(0.08, Math.min(2.0, cfg.durationSec ?? 0.45)),
  };
}

export async function drawFrameAt(deps: FrameDrawerDeps, t: number): Promise<string[]> {
  const {
    plan,
    brand,
    layers,
    ctx,
    brollImages,
    brollVideos,
    captionFontFamily,
    audioEnvelope,
  } = deps;
  const w = plan.width || brand.width;
  const h = plan.height || brand.height;
  const fps = plan.fps || brand.fps;
  const frame = Math.round(t * fps);

  const renderSingleBroll = async (
    targetCtx: any,
    broll: BrollOverlay | undefined,
    atT: number
  ): Promise<Image | undefined> => {
    const bgImg = broll ? brollImages.get(broll.asset) : undefined;
    const bgVid = broll ? brollVideos.get(brollStreamKey(broll.asset, false)) : undefined;
    if (bgVid) {
      const vidBuf = await bgVid.nextFrame();
      if (vidBuf) {
        const img = await loadImage(vidBuf);
        targetCtx.drawImage(img, 0, 0, w, h);
        drawBandScrims(targetCtx, w, h, {
          title: Boolean(plan.title),
          caption: plan.captions.length > 0,
        });
        return undefined;
      }
      drawBackground(targetCtx, w, h, atT, brand, undefined, plan.backgroundColor);
      return undefined;
    }
    drawBackground(
      targetCtx,
      w,
      h,
      atT,
      brand,
      bgImg && broll
        ? {
            img: bgImg,
            localT: Math.max(0, atT - broll.startSec),
            durationSec: Math.max(0.1, broll.endSec - broll.startSec),
            kenBurns: broll.kenBurns,
            intensity: broll.kenBurnsIntensity,
            focusX: broll.focusX,
            focusY: broll.focusY,
          }
        : undefined,
      plan.backgroundColor,
      {
        title: Boolean(plan.title),
        caption: plan.captions.length > 0,
      }
    );
    return bgImg;
  };

  // Identify background b-rolls sorted by startSec so consecutive cuts can transition smoothly
  const bgBrolls = plan.brolls
    .filter((b) => b.mode !== "overlay")
    .sort((a, b) => a.startSec - b.startSec);
  const activeIdx = bgBrolls.findIndex((b) => t >= b.startSec && t < b.endSec);
  const activeBroll = activeIdx >= 0 ? bgBrolls[activeIdx] : undefined;

  // Check whether `t` falls inside a transition window between adjacent bgBrolls
  let transPair: {
    from: BrollOverlay;
    to: BrollOverlay;
    type: NonNullable<EditPlan["brollTransition"]>["type"];
    progress: number;
  } | null = null;
  for (let i = 1; i < bgBrolls.length; i++) {
    const prev = bgBrolls[i - 1];
    const next = bgBrolls[i];
    const gap = Math.abs(next.startSec - prev.endSec);
    if (gap > 0.15) continue;
    const tr = getTransitionForBroll(plan, next);
    if (!tr) continue;
    const half = Math.min(
      tr.durationSec / 2,
      (prev.endSec - prev.startSec) * 0.4,
      (next.endSec - next.startSec) * 0.4
    );
    if (half <= 0.02) continue;
    const boundary = next.startSec;
    if (t >= boundary - half && t <= boundary + half) {
      transPair = {
        from: prev,
        to: next,
        type: tr.type,
        progress: (t - (boundary - half)) / (2 * half),
      };
      break;
    }
  }

  // Compute global / shot camera motion + timed cameraImpacts
  const shotLocalT = activeBroll ? Math.max(0, t - activeBroll.startSec) : t;
  const shotDur = activeBroll
    ? Math.max(0.1, activeBroll.endSec - activeBroll.startSec)
    : Math.max(0.1, deps.totalFrames / fps);
  const cam = computeCameraTransform(
    t,
    shotLocalT,
    shotDur,
    w,
    h,
    activeBroll?.cameraMotion ?? plan.cameraMotion ?? "none",
    plan.cameraImpacts ?? []
  );

  // Optional backgroundFocusBlur when a foreground non-background layer is visible
  let bgBlurPx = 0;
  const focusCfg = plan.backgroundFocusBlur;
  const focusEnabled =
    focusCfg === true || (focusCfg && typeof focusCfg === "object" && focusCfg.enabled !== false);
  if (focusEnabled) {
    const maxBlur =
      typeof focusCfg === "object" && typeof focusCfg.maxBlurPx === "number"
        ? focusCfg.maxBlurPx
        : 6;
    const fgActive = layers.some(
      (l) =>
        l.layer !== "background" &&
        l.layer !== "between-bg-and-fg" &&
        t >= l.startSec &&
        t < l.endSec
    );
    if (fgActive && maxBlur > 0) bgBlurPx = maxBlur;
  }

  let activeBgImage: Image | undefined;
  ctx.save();
  if (cam.scale !== 1 || cam.dx !== 0 || cam.dy !== 0 || cam.rotRad !== 0) {
    ctx.translate(w / 2 + cam.dx, h / 2 + cam.dy);
    if (cam.rotRad !== 0) ctx.rotate(cam.rotRad);
    if (cam.scale !== 1) ctx.scale(cam.scale, cam.scale);
    ctx.translate(-w / 2, -h / 2);
  }
  if (bgBlurPx > 0.2) {
    (ctx as any).filter = `blur(${bgBlurPx.toFixed(1)}px)`;
  }

  if (transPair) {
    const fromC = deps.transFromCanvas ?? (deps.transFromCanvas = createCanvas(w, h));
    const toC = deps.transToCanvas ?? (deps.transToCanvas = createCanvas(w, h));
    await renderSingleBroll(fromC.getContext("2d"), transPair.from, Math.min(t, transPair.from.endSec));
    const toImg = await renderSingleBroll(
      toC.getContext("2d"),
      transPair.to,
      Math.max(t, transPair.to.startSec)
    );
    activeBgImage = toImg;
    compositeBrollTransition(ctx, fromC, toC, w, h, transPair.type, transPair.progress);
  } else {
    activeBgImage = await renderSingleBroll(ctx, activeBroll, t);
  }
  ctx.restore();

  const activeOverlays = plan.brolls.filter(
    (b) => b.mode === "overlay" && t >= b.startSec && t < b.endSec
  );
  const drawOverlayBucket = async (
    bucket: "background" | "between-bg-and-fg" | "below-captions" | "above-captions"
  ): Promise<void> => {
    for (const ov of activeOverlays) {
      const ovLayer = ov.layer ?? "below-captions";
      if (ovLayer !== bucket) continue;
      const ovAlpha = computeOverlayAlpha(ov, t);
      if (ovAlpha <= 0.001) continue;
      const ovVid =
        brollVideos.get(brollStreamKey(ov.asset, true)) ??
        brollVideos.get(brollStreamKey(ov.asset, false));
      const ovImg = brollImages.get(ov.asset);
      if (ovVid) {
        const ovBuf = await ovVid.nextFrame();
        if (ovBuf) {
          const ovImgFrame = await loadImage(ovBuf);
          ctx.save();
          ctx.globalAlpha = ovAlpha;
          if (ov.blendMode && ov.blendMode !== "source-over") {
            ctx.globalCompositeOperation = ov.blendMode;
          }
          ctx.drawImage(ovImgFrame, 0, 0, w, h);
          ctx.restore();
        }
      } else if (ovImg) {
        ctx.save();
        ctx.globalAlpha = ovAlpha;
        if (ov.blendMode && ov.blendMode !== "source-over") {
          ctx.globalCompositeOperation = ov.blendMode;
        }
        ctx.drawImage(ovImg, 0, 0, w, h);
        ctx.restore();
      }
    }
  };

  // 1. Background overlays & Skia background layers
  await drawOverlayBucket("background");
  const drawnBg = drawSkiaLayers(ctx, layers, t, brand, brollImages, {
    onlyLayers: ["background"],
    activeBgImage,
  });

  // 2. Behind-subject (2.5D depth sandwich) overlays & Skia layers
  await drawOverlayBucket("between-bg-and-fg");
  const drawnMid = drawSkiaLayers(ctx, layers, t, brand, brollImages, {
    onlyLayers: ["between-bg-and-fg"],
    activeBgImage,
  });

  // 3. Optional foreground cutout PNG (BiRefNet) drawn IN FRONT of between-bg-and-fg layers
  if (activeBroll?.fgCutoutAsset) {
    const fgImg = brollImages.get(activeBroll.fgCutoutAsset);
    if (fgImg) {
      const fgParallax = activeBroll.fgParallaxScale ?? 1.04;
      const rect = computeKenBurnsRect(w, h, {
        img: fgImg,
        localT: Math.max(0, t - activeBroll.startSec),
        durationSec: Math.max(0.1, activeBroll.endSec - activeBroll.startSec),
        kenBurns: activeBroll.kenBurns,
        intensity: (activeBroll.kenBurnsIntensity ?? 1.0) * fgParallax,
        focusX: activeBroll.focusX,
        focusY: activeBroll.focusY,
      });
      ctx.save();
      if (cam.scale !== 1 || cam.dx !== 0 || cam.dy !== 0 || cam.rotRad !== 0) {
        ctx.translate(w / 2 + cam.dx * fgParallax, h / 2 + cam.dy * fgParallax);
        if (cam.rotRad !== 0) ctx.rotate(cam.rotRad);
        if (cam.scale !== 1) ctx.scale(cam.scale, cam.scale);
        ctx.translate(-w / 2, -h / 2);
      }
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(fgImg, rect.dx, rect.dy, rect.dw, rect.dh);
      ctx.restore();
    }
  }

  // 4. Foreground below-captions overlays & Skia layers
  await drawOverlayBucket("below-captions");
  const drawnBelow = drawSkiaLayers(ctx, layers, t, brand, brollImages, {
    onlyLayers: ["below-captions"],
    activeBgImage,
  });

  const drawn = [...drawnBg, ...drawnMid, ...drawnBelow];
  if (deps.afterLayers) await deps.afterLayers(drawn);

  // 5. Title & Captions
  if (plan.titleMode !== "plate") {
    drawTitle(ctx, plan.title, w, h, brand, plan.titleStyle);
  }
  const captionBands = getScaledBands(w, h);
  const autoLift = Math.max(0, Math.round(captionBands.caption.yMax - h * 0.8));
  drawCaptions(ctx, t, plan.captions, w, h, brand, {
    style: plan.captionStyle,
    fontFamily: captionFontFamily,
    offsetY: autoLift,
  });

  // 6. Above-captions overlays & Skia layers (e.g. CTA end card)
  await drawOverlayBucket("above-captions");
  const drawnAbove = drawSkiaLayers(ctx, layers, t, brand, brollImages, {
    onlyLayers: ["above-captions"],
    activeBgImage,
  });
  drawn.push(...drawnAbove);

  // 7. Retention finishing: progressBar, brandBadge, visualEffects, camera flash
  drawProgressBar(ctx, frame / Math.max(1, deps.totalFrames - 1), w, h, brand, plan.progressBar);
  drawBrandBadge(ctx, w, h, brand, plan.brandBadge);
  drawVisualEffects(ctx, plan.visualEffects, w, h, t, frame, {
    audioLevel: audioEnvelope ? audioEnvelope[Math.min(frame, audioEnvelope.length - 1)] : undefined,
    backgroundColor: plan.backgroundColor,
  });

  if (cam.flashAlpha > 0.01) {
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    ctx.fillStyle = `rgba(255, 248, 224, ${cam.flashAlpha.toFixed(3)})`;
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
  }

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
    const isAlphaOverlay = b.mode === "overlay";
    const sKey = brollStreamKey(b.asset, isAlphaOverlay);
    const p = resolveAssetFile(b.asset, paths.rootDir, ["brolls", "work", "work/overlays"]);
    if (p) {
      assetPath.set(sKey, p);
      // Keep stream alive slightly past endSec so cross-broll transitions can sample it
      const pad = b.mode === "overlay" ? 0 : 1.05;
      assetLastEnd.set(sKey, Math.max(assetLastEnd.get(sKey) ?? 0, b.endSec + pad));
      if (/\.(png|jpe?g|webp)$/i.test(p) && !brollImages.has(b.asset)) {
        brollImages.set(b.asset, await loadImage(p));
      }
    }
    if (b.fgCutoutAsset && !brollImages.has(b.fgCutoutAsset)) {
      const fgP = resolveAssetFile(b.fgCutoutAsset, paths.rootDir, [
        "brolls",
        "work",
        "work/overlays",
        "work/gpu",
      ]);
      if (fgP && /\.(png|jpe?g|webp)$/i.test(fgP)) {
        brollImages.set(b.fgCutoutAsset, await loadImage(fgP));
      }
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

  const ensureVideoStream = (asset: string, alpha: boolean): VideoFrameStream | undefined => {
    const sKey = brollStreamKey(asset, alpha);
    const existing = brollVideos.get(sKey);
    if (existing) return existing;
    const p = assetPath.get(sKey);
    if (!p || !/\.(mp4|mov|webm|mkv)$/i.test(p)) return undefined;
    const stream = new VideoFrameStream(ffmpegBin, p, w, h, fps, { alpha });
    brollVideos.set(sKey, stream);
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

  // Wire plan.autoSfx (hookIn, hookOut, brollIn, transition, snippetIn)
  if (plan.autoSfx) {
    const autoVol = plan.autoSfx.volume ?? 0.35;
    const autoTimes: number[] = plan.sfx.map((s) => s.atSec);
    const pushAutoSfx = (assetName: string | undefined, atSec: number): void => {
      if (!assetName) return;
      if (autoTimes.some((existing) => Math.abs(existing - atSec) < 0.35)) return;
      const p = resolveAssetFile(assetName, paths.rootDir, ["work", "sfx", "audio"]);
      if (!p) return;
      audioInputs.push({ path: p, startSec: Math.max(0, atSec), volume: autoVol });
      autoTimes.push(atSec);
    };
    pushAutoSfx(plan.autoSfx.hookIn, 0.05);
    const bgSfxBrolls = plan.brolls
      .filter((b) => b.mode !== "overlay")
      .sort((a, b) => a.startSec - b.startSec);
    for (let i = 1; i < bgSfxBrolls.length; i++) {
      pushAutoSfx(plan.autoSfx.transition ?? plan.autoSfx.brollIn, bgSfxBrolls[i].startSec);
    }
    if (plan.autoSfx.snippetIn) {
      for (const sn of plan.snippets) {
        if (sn.layer !== "background") {
          pushAutoSfx(plan.autoSfx.snippetIn, sn.startSec);
        }
      }
    }
    if (plan.autoSfx.hookOut && totalSec > 0.8) {
      pushAutoSfx(plan.autoSfx.hookOut, totalSec - 0.45);
    }
  }

  // Optional audio-reactive RMS envelope when audioPulse is enabled
  const wantsAudioPulse =
    plan.visualEffects?.audioPulse === true ||
    (plan.visualEffects?.audioPulse &&
      typeof plan.visualEffects.audioPulse === "object" &&
      plan.visualEffects.audioPulse.enabled !== false);
  const primaryAudioPath = audioInputs[0]?.path;
  const audioEnvelope =
    wantsAudioPulse && primaryAudioPath
      ? extractAudioRmsEnvelope(primaryAudioPath, totalFrames, fps)
      : null;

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

  const postGradeVf = buildPostGradeFilter(plan.postGrade, {
    width: w,
    height: h,
    colorPreset: plan.colorPreset,
    videoEffect: plan.videoEffect,
  });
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
    audioEnvelope,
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
        const isAlpha = b.mode === "overlay";
        const prePad = isAlpha ? 0 : 1.05;
        if (t >= b.startSec - prePad && t < b.endSec + prePad && !brollImages.has(b.asset)) {
          ensureVideoStream(b.asset, isAlpha);
        }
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
