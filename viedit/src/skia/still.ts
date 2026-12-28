import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { Canvas, loadImage, type Image } from "skia-canvas";
import { resolveFfmpegPath } from "../ffmpeg.js";
import { loadEditPlan, resolveProjectPaths } from "../project.js";
import { computeCutTimeline } from "../timeline.js";
import type { EditPlan } from "../types.js";
import { EditPlanSchema } from "../types.js";
import { loadBrandKit } from "./brandKit.js";
import { registerBundledSkiaFonts, resolveSkiaFontFamily } from "./layout.js";
import { createCanvas, drawFrameAt, resolveAssetFile, type FrameDrawerDeps } from "./renderer.js";
import { inferSkiaLayersFromPlan } from "./scenes.js";

export interface StillOptions {
  at: number[];
  outDir?: string;
  planPath?: string;
  scale?: number;
}

export interface StillFrame {
  atSec: number;
  path: string;
  width: number;
  height: number;
}

/**
 * Render preview stills at the given timestamps using the same `drawFrameAt`
 * the encoder uses, so a preview is pixel-identical to the corresponding video
 * frame. Images only: file brolls load directly, video brolls are seeked with
 * ffmpeg and cached per (asset, timestamp).
 */
export async function renderStills(
  projectDir: string,
  opts: StillOptions
): Promise<{ frames: StillFrame[]; durationSec: number; planSource: string }> {
  registerBundledSkiaFonts();
  const paths = resolveProjectPaths(projectDir);
  const brand = loadBrandKit(paths.rootDir);

  let plan: EditPlan;
  let planSource: string;
  if (opts.planPath) {
    const candidate = path.resolve(projectDir, opts.planPath);
    if (!candidate.startsWith(path.resolve(projectDir) + path.sep)) {
      throw new Error(`--plan must stay inside the project directory: ${opts.planPath}`);
    }
    const raw = JSON.parse(await fsp.readFile(candidate, "utf8"));
    plan = EditPlanSchema.parse(raw);
    planSource = candidate;
  } else {
    plan = await loadEditPlan(projectDir);
    planSource = path.join(paths.workDir ?? path.resolve(projectDir, "work"), "edit_plan.json");
  }

  const w = plan.width || brand.width;
  const h = plan.height || brand.height;
  const fps = plan.fps || brand.fps;
  const { totalFrames } = computeCutTimeline(plan);
  const durationSec = totalFrames / fps;
  const scale = Math.max(0.1, Math.min(1, opts.scale ?? 1));
  const outDir = path.resolve(projectDir, opts.outDir ?? path.join("work", "preview"));
  if (!outDir.startsWith(path.resolve(projectDir)) ) {
    throw new Error(`--out must stay inside the project directory: ${opts.outDir}`);
  }
  await fsp.mkdir(outDir, { recursive: true });

  const canvas = createCanvas(w, h);
  const ctx = canvas.getContext("2d");
  const overlayCanvas = createCanvas(w, h);
  const overlayCtx = overlayCanvas.getContext("2d");
  const layers = inferSkiaLayersFromPlan(plan);
  const captionFontFamily = resolveSkiaFontFamily(plan.captionStyle?.font, brand.fonts.caption);
  const ffmpegBin = resolveFfmpegPath();

  const outW = Math.max(2, Math.round(w * scale));
  const outH = Math.max(2, Math.round(h * scale));
  const frames: StillFrame[] = [];
  const seen = new Set<number>();
  const videoCache = new Map<string, Image>();
  const lastFrameSec = Math.max(0, durationSec - 1 / fps);

  for (const rawAt of opts.at) {
    const t = Math.min(Math.max(0, Number(rawAt) || 0), lastFrameSec);
    if (seen.has(t)) continue;
    seen.add(t);

    const brollImages = await buildImageMap(plan, paths.rootDir, t, ffmpegBin, w, h, videoCache);
    const deps: FrameDrawerDeps = {
      plan,
      brand,
      layers,
      canvas,
      ctx,
      overlayCanvas,
      overlayCtx,
      brollImages,
      brollVideos: new Map(),
      captionFontFamily,
      totalFrames,
    };
    await drawFrameAt(deps, t);

    let buf = await canvas.toBuffer("png");
    if (scale < 0.999) {
      const out = createCanvas(outW, outH);
      out.getContext("2d").drawImage(canvas, 0, 0, outW, outH);
      buf = await out.toBuffer("png");
    }
    const name = `frame_${String(frames.length).padStart(3, "0")}_${t.toFixed(2)}s.png`;
    const file = path.join(outDir, name);
    await fsp.writeFile(file, buf);
    frames.push({ atSec: Number(t.toFixed(3)), path: file, width: outW, height: outH });
  }

  return { frames, durationSec: Number(durationSec.toFixed(3)), planSource };
}

async function buildImageMap(
  plan: EditPlan,
  rootDir: string,
  t: number,
  ffmpegBin: string,
  w: number,
  h: number,
  cache: Map<string, Image>
): Promise<Map<string, Image>> {
  const map = new Map<string, Image>();
  for (const b of plan.brolls) {
    const p = resolveAssetFile(b.asset, rootDir, ["brolls", "work", "work/overlays"]);
    if (!p) continue;
    if (/\.(png|jpe?g|webp)$/i.test(p)) {
      map.set(b.asset, await loadImage(p));
      continue;
    }
    if (/\.(mp4|mov|webm|mkv)$/i.test(p)) {
      const local = Math.max(0, Math.min(t - b.startSec, Math.max(0, b.endSec - b.startSec - 0.05)));
      const key = `${p}@${local.toFixed(2)}:${b.mode === "overlay" ? "rgba" : "rgb"}`;
      let img = cache.get(key);
      if (!img) {
        const stamp = crypto.createHash("sha1").update(key).digest("hex").slice(0, 12);
        const tmp = path.join(os.tmpdir(), `viedit_still_${stamp}.png`);
        const pixArgs = b.mode === "overlay" ? ["-pix_fmt", "rgba"] : [];
        const decoderArgs =
          b.mode === "overlay" && p.toLowerCase().endsWith(".webm")
            ? ["-c:v", "libvpx-vp9"]
            : [];
        const res = spawnSync(
          ffmpegBin,
          ["-y", ...decoderArgs, "-ss", local.toFixed(3), "-i", p, "-frames:v", "1", "-vf", `scale=${w}:${h}`, "-f", "image2", "-vcodec", "png", ...pixArgs, tmp],
          { encoding: "utf8", timeout: 60000 }
        );
        if (res.status !== 0 || !fs.existsSync(tmp)) {
          throw new Error(
            `Could not extract a still from video broll '${b.asset}': ${(res.stderr || "").slice(-300)}`
          );
        }
        img = await loadImage(tmp);
        try { fs.unlinkSync(tmp); } catch { /* best effort */ }
        cache.set(key, img);
      }
      map.set(b.asset, img);
    }
    if (b.fgCutoutAsset && !map.has(b.fgCutoutAsset)) {
      const fgP = resolveAssetFile(b.fgCutoutAsset, rootDir, ["brolls", "work", "work/overlays", "work/gpu"]);
      if (fgP && /\.(png|jpe?g|webp)$/i.test(fgP)) {
        map.set(b.fgCutoutAsset, await loadImage(fgP));
      }
    }
  }
  for (const s of plan.snippets) {
    const sp = s.props ?? {};
    for (const key of ["image", "beforeImage", "afterImage", "stickerImage"]) {
      const val = sp[key];
      if (typeof val !== "string" || !val.trim() || map.has(val)) continue;
      const p = resolveAssetFile(val, rootDir, ["brolls", "work", "work/overlays", "assets"]);
      if (p && /\.(png|jpe?g|webp)$/i.test(p)) {
        map.set(val, await loadImage(p));
      }
    }
  }
  return map;
}
