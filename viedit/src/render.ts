import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";
import * as remotionSfx from "@remotion/sfx";
import { detectGpuRenderSupport, normalizeClipAudio, probeMedia } from "./ffmpeg.js";
import { renderHyperframeScene } from "./hyperframes.js";
import { loadEditPlan, resolveProjectPaths } from "./project.js";
import { computeCutTimeline } from "./remotion/timeline.js";
import {
  formatSnippetAspectError,
  resolveOutputAspect,
  validateSnippetAspects,
} from "./snippetAspect.js";
import type { EditPlan } from "./types.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function resolveRemotionEntry(): string {
  const jsEntry = path.resolve(__dirname, "remotion", "index.js");
  if (fs.existsSync(jsEntry)) return jsEntry;
  const tsEntry = path.resolve(__dirname, "remotion", "index.ts");
  if (fs.existsSync(tsEntry)) return tsEntry;
  const srcFallback = path.resolve(process.cwd(), "src", "remotion", "index.ts");
  if (fs.existsSync(srcFallback)) return srcFallback;
  throw new Error("Could not locate Remotion entry (src/remotion/index.ts).");
}

function resolveClipPath(
  clipRef: string,
  clipsDir: string,
  rootDir: string
): string {
  if (path.isAbsolute(clipRef) && fs.existsSync(clipRef)) return clipRef;
  const inClips = path.join(clipsDir, clipRef);
  if (fs.existsSync(inClips)) return inClips;
  const inRoot = path.join(rootDir, clipRef);
  if (fs.existsSync(inRoot)) return inRoot;
  throw new Error(`Clip not found: ${clipRef}`);
}

function resolveBrollPath(
  assetRef: string,
  brollsDir: string,
  rootDir: string
): string {
  if (path.isAbsolute(assetRef) && fs.existsSync(assetRef)) return assetRef;
  const inBrolls = path.join(brollsDir, assetRef);
  if (fs.existsSync(inBrolls)) return inBrolls;
  const inRoot = path.join(rootDir, assetRef);
  if (fs.existsSync(inRoot)) return inRoot;
  throw new Error(`B-roll asset not found: ${assetRef}`);
}

export type RenderStage =
  | "preparing"
  | "hyperframes"
  | "bundling"
  | "composing"
  | "rendering"
  | "muxing"
  | "done";

export interface RenderProgressDetail {
  overallProgress: number;
  percent: number;
  stage: RenderStage;
  label: string;
  renderedFrames?: number;
  encodedFrames?: number;
  totalFrames?: number;
  etaMs?: number | null;
}

export interface RenderProjectOptions {
  outputPath?: string;
  onProgress?: (progress: number) => void;
  onDetailedProgress?: (detail: RenderProgressDetail) => void;
}

async function startLocalMediaServer(
  fileMap: Record<string, string>
): Promise<{ urlMap: Record<string, string>; close: () => Promise<void> }> {
  const entries = Object.entries(fileMap);
  const idToPath = new Map<string, string>();
  const keyToRoute = new Map<string, string>();

  entries.forEach(([key, filePath], idx) => {
    const id = `${idx}`;
    idToPath.set(id, filePath);
    keyToRoute.set(key, `/asset/${id}/${encodeURIComponent(path.basename(filePath))}`);
  });

  const server = http.createServer((req, res) => {
    const reqUrl = (req.url ?? "").split("?")[0];
    const match = reqUrl.match(/^\/asset\/(\d+)\//);
    const filePath = match ? idToPath.get(match[1]) : undefined;
    if (!filePath || !fs.existsSync(filePath)) {
      res.statusCode = 404;
      res.end("Not found");
      return;
    }

    const stat = fs.statSync(filePath);
    const total = stat.size;
    const ext = path.extname(filePath).toLowerCase();
    const mime =
      ext === ".mp4" || ext === ".mov"
        ? "video/mp4"
        : ext === ".webm"
          ? "video/webm"
          : ext === ".ttf"
            ? "font/ttf"
            : ext === ".woff2"
              ? "font/woff2"
              : ext === ".wav"
                ? "audio/wav"
                : ext === ".mp3"
                  ? "audio/mpeg"
                  : ext === ".m4a"
                    ? "audio/mp4"
                    : ext === ".ogg"
                      ? "audio/ogg"
                      : ext === ".png"
                    ? "image/png"
                    : ext === ".jpg" || ext === ".jpeg"
                      ? "image/jpeg"
                      : ext === ".webp"
                        ? "image/webp"
                        : "application/octet-stream";

    const range = req.headers.range;
    res.setHeader("Access-Control-Allow-Origin", "*");
    res.setHeader("Accept-Ranges", "bytes");
    res.setHeader("Content-Type", mime);

    if (range) {
      const [startStr, endStr] = range.replace(/bytes=/, "").split("-");
      const start = parseInt(startStr, 10) || 0;
      const end = endStr ? Math.min(parseInt(endStr, 10), total - 1) : total - 1;
      res.statusCode = 206;
      res.setHeader("Content-Range", `bytes ${start}-${end}/${total}`);
      res.setHeader("Content-Length", end - start + 1);
      if (req.method === "HEAD") {
        res.end();
        return;
      }
      fs.createReadStream(filePath, { start, end }).pipe(res);
      return;
    }

    res.statusCode = 200;
    res.setHeader("Content-Length", total);
    if (req.method === "HEAD") {
      res.end();
      return;
    }
    fs.createReadStream(filePath).pipe(res);
  });

  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const addr = server.address();
  const port = typeof addr === "object" && addr ? addr.port : 0;
  const urlMap: Record<string, string> = {};
  for (const [key, route] of keyToRoute.entries()) {
    urlMap[key] = `http://127.0.0.1:${port}${route}`;
  }

  return {
    urlMap,
    close: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}

function resolveBrowserExecutable(): string | undefined {
  const envExe = process.env.REMOTION_BROWSER_EXECUTABLE?.trim();
  if (envExe && fs.existsSync(envExe)) return envExe;

  const exeName =
    process.platform === "win32"
      ? "chrome-headless-shell.exe"
      : "chrome-headless-shell";
  const roots = [
    path.resolve(__dirname, "..", ".remotion", "chrome-headless-shell"),
    path.resolve(
      __dirname,
      "..",
      "node_modules",
      ".remotion",
      "chrome-headless-shell"
    ),
  ];

  for (const root of roots) {
    if (!fs.existsSync(root)) continue;
    const stack = [root];
    while (stack.length > 0) {
      const dir = stack.pop()!;
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          stack.push(full);
        } else if (entry.name === exeName) {
          return full;
        }
      }
    }
  }
  return undefined;
}

function resolveBundledFonts(): Record<string, string> {
  const fontsDir = path.resolve(__dirname, "..", "assets", "fonts");
  const candidates: Record<string, string> = {
    playpen: path.join(fontsDir, "PlaypenSansArabic[wght].ttf"),
    cairo: path.join(fontsDir, "cairo-arabic.woff2"),
    markazi: path.join(fontsDir, "MarkaziText[wght].ttf"),
    amiri: path.join(fontsDir, "Amiri-Bold.ttf"),
    tajawal: path.join(fontsDir, "Tajawal-Bold.ttf"),
    "ibm-plex": path.join(fontsDir, "IBMPlexSansArabic-Bold.ttf"),
    changa: path.join(fontsDir, "Changa-Variable.ttf"),
    lalezar: path.join(fontsDir, "Lalezar-Regular.ttf"),
  };
  const out: Record<string, string> = {};
  for (const [key, p] of Object.entries(candidates)) {
    if (fs.existsSync(p)) out[key] = p;
  }
  if (fs.existsSync(fontsDir)) {
    for (const fn of fs.readdirSync(fontsDir)) {
      if (!/\.(ttf|otf|woff2|woff)$/i.test(fn)) continue;
      const key = fn.replace(/\.(ttf|otf|woff2|woff)$/i, "");
      if (!out[key]) out[key] = path.join(fontsDir, fn);
    }
  }
  return out;
}

function resolveSfxPath(asset: string, rootDir: string): string | null {
  if (path.isAbsolute(asset) && fs.existsSync(asset)) return asset;
  const sfxDir = path.resolve(__dirname, "..", "assets", "sfx");
  const candidates = [
    path.join(rootDir, asset),
    path.join(rootDir, "sfx", asset),
    path.join(rootDir, "audio", asset),
    path.join(sfxDir, asset),
    path.join(sfxDir, `${asset}.wav`),
    path.join(sfxDir, `${asset}.mp3`),
  ];
  return candidates.find((p) => fs.existsSync(p)) ?? null;
}

export const REMOTION_SFX_PRESETS = remotionSfx as Record<string, string>;

function resolveSfxSource(
  asset: string,
  rootDir: string
): { kind: "file"; path: string } | { kind: "url"; url: string } | null {
  if (/^https?:\/\//i.test(asset)) {
    return { kind: "url", url: asset };
  }
  if (asset.startsWith("remotion:")) {
    const key = asset.slice("remotion:".length).trim();
    const url = REMOTION_SFX_PRESETS[key];
    return typeof url === "string" ? { kind: "url", url } : null;
  }
  const localPath = resolveSfxPath(asset, rootDir);
  if (localPath) return { kind: "file", path: localPath };
  const directRemotion = REMOTION_SFX_PRESETS[asset];
  if (typeof directRemotion === "string") {
    return { kind: "url", url: directRemotion };
  }
  return null;
}

export async function renderProject(
  projectDir: string,
  options?: RenderProjectOptions
): Promise<{ outputPath: string; plan: EditPlan }> {
  const paths = resolveProjectPaths(projectDir);
  const plan = await loadEditPlan(projectDir);

  // Aspect guard: a 9:16 reel must not use 16:9-native snippets (and vice
  // versa). This is the last line of defence before frames are rendered.
  const aspectProblems = validateSnippetAspects(plan);
  if (aspectProblems.length > 0) {
    throw new Error(formatSnippetAspectError(aspectProblems));
  }

  await fs.promises.mkdir(paths.outputDir, { recursive: true });

  let maxProgress = 0;
  const emitProgress = (
    stage: RenderStage,
    rawOverall: number,
    label: string,
    extra?: Partial<RenderProgressDetail>
  ) => {
    const clamped = Math.min(1, Math.max(maxProgress, rawOverall));
    maxProgress = clamped;
    const percent = Math.round(clamped * 100);
    options?.onDetailedProgress?.({
      overallProgress: clamped,
      percent,
      stage,
      label,
      ...extra,
    });
  };

  emitProgress("preparing", 0.02, "Preparing clips, audio & SFX…");

  // 1. Resolve and optionally normalize raw takes
  const resolvedClips: Record<string, string> = {};
  for (const cut of plan.cuts) {
    if (resolvedClips[cut.clip]) continue;
    const rawPath = resolveClipPath(cut.clip, paths.clipsDir, paths.rootDir);
    if (plan.normalizeAudio) {
      const normPath = path.join(paths.normalizedDir, path.basename(rawPath));
      if (!fs.existsSync(normPath)) {
        await normalizeClipAudio(rawPath, normPath);
      }
      resolvedClips[cut.clip] = normPath;
    } else {
      resolvedClips[cut.clip] = rawPath;
    }
  }

  // 2. Resolve B-rolls
  const resolvedBrolls: Record<string, string> = {};
  for (const broll of plan.brolls) {
    if (resolvedBrolls[broll.asset]) continue;
    resolvedBrolls[broll.asset] = resolveBrollPath(
      broll.asset,
      paths.brollsDir,
      paths.rootDir
    );
  }

  // 3. Render any HyperFrames scenes that haven't been rendered yet
  const unrenderedHyperframes = plan.hyperframes.filter((hf) => {
    if (hf.renderedPath && fs.existsSync(hf.renderedPath)) return false;
    const defaultWebm = path.join(paths.overlaysDir, `${hf.sceneId}.webm`);
    if (fs.existsSync(defaultWebm)) return false;
    return true;
  });
  let unrenderedIdx = 0;
  const resolvedHyperframes: Record<string, string> = {};
  for (const hf of plan.hyperframes) {
    if (hf.renderedPath && fs.existsSync(hf.renderedPath)) {
      resolvedHyperframes[hf.sceneId] = hf.renderedPath;
      continue;
    }
    const defaultWebm = path.join(paths.overlaysDir, `${hf.sceneId}.webm`);
    if (fs.existsSync(defaultWebm)) {
      resolvedHyperframes[hf.sceneId] = defaultWebm;
      continue;
    }
    const totalUnrendered = Math.max(1, unrenderedHyperframes.length);
    const frac = unrenderedIdx / totalUnrendered;
    emitProgress(
      "hyperframes",
      0.03 + frac * 0.07,
      `Rendering overlay scene ${unrenderedIdx + 1}/${totalUnrendered} (${hf.sceneId})…`
    );
    unrenderedIdx += 1;
    const rendered = await renderHyperframeScene(projectDir, hf.sceneId, {
      htmlPath: hf.htmlPath,
    });
    resolvedHyperframes[hf.sceneId] = rendered.outputPath;
  }

  // 3a. HyperFrame aspect guard: transparent overlays cannot be cover-cropped
  // safely, so their probed dimensions must match the output orientation.
  const outputAspect = resolveOutputAspect(plan);
  const hyperframeProblems: string[] = [];
  for (const [sceneId, src] of Object.entries(resolvedHyperframes)) {
    try {
      const probe = await probeMedia(src);
      if (!probe.width || !probe.height || probe.width === probe.height) continue;
      const assetVertical = probe.height > probe.width;
      if (assetVertical !== (outputAspect === "vertical")) {
        hyperframeProblems.push(
          `"${sceneId}" is ${probe.width}x${probe.height} but this render is ${outputAspect === "vertical" ? "9:16" : "16:9"}.`
        );
      }
    } catch {
      // Let the renderer surface a real probe failure later.
    }
  }
  if (hyperframeProblems.length > 0) {
    throw new Error(
      "Aspect-ratio mismatch in HyperFrame overlays:\n- " +
        hyperframeProblems.join("\n- ")
    );
  }

  // 3b. Collect SFX events (manual + autoSfx on hooks, B-rolls, and transitions)
  const timeline = computeCutTimeline(plan);
  const rawSfxEvents = [...(plan.sfx ?? [])];
  if (plan.autoSfx) {
    const vol = plan.autoSfx.volume ?? 0.35;
    for (const hf of plan.hyperframes) {
      if (plan.autoSfx.hookIn) {
        rawSfxEvents.push({ asset: plan.autoSfx.hookIn, atSec: hf.startSec, volume: vol });
      }
      if (plan.autoSfx.hookOut) {
        rawSfxEvents.push({
          asset: plan.autoSfx.hookOut,
          atSec: Math.max(0, hf.endSec - 0.25),
          volume: vol,
        });
      }
    }
    if (plan.autoSfx.brollIn) {
      for (const br of plan.brolls) {
        rawSfxEvents.push({ asset: plan.autoSfx.brollIn, atSec: br.startSec, volume: vol });
      }
    }
    if (plan.autoSfx.transition) {
      for (const tSec of timeline.transitionAtSecs) {
        rawSfxEvents.push({
          asset: plan.autoSfx.transition,
          atSec: Math.max(0, Number((tSec - 0.08).toFixed(3))),
          volume: vol,
        });
      }
    }
  }
  const sfxFileMap: Record<string, string> = {};
  const validSfx: Array<
    | { kind: "file"; key: string; atSec: number; volume: number }
    | { kind: "url"; url: string; atSec: number; volume: number }
  > = [];
  rawSfxEvents.forEach((ev, idx) => {
    const resolved = resolveSfxSource(ev.asset, paths.rootDir);
    if (!resolved) return;
    if (resolved.kind === "file") {
      const key = `sfx_${idx}`;
      sfxFileMap[key] = resolved.path;
      validSfx.push({ kind: "file", key, atSec: ev.atSec, volume: ev.volume });
    } else {
      validSfx.push({ kind: "url", url: resolved.url, atSec: ev.atSec, volume: ev.volume });
    }
  });

  let voiceoverConfig: {
    url?: string;
    key?: string;
    startSec: number;
    volume: number;
  } | null = null;
  if (plan.voiceover) {
    const resolvedVo = resolveSfxSource(plan.voiceover.asset, paths.rootDir);
    if (!resolvedVo) {
      throw new Error(`Voiceover track not found: ${plan.voiceover.asset}`);
    }
    if (resolvedVo.kind === "file") {
      sfxFileMap.voiceover_track = resolvedVo.path;
      voiceoverConfig = {
        key: "voiceover_track",
        startSec: plan.voiceover.startSec,
        volume: plan.voiceover.volume,
      };
    } else {
      voiceoverConfig = {
        url: resolvedVo.url,
        startSec: plan.voiceover.startSec,
        volume: plan.voiceover.volume,
      };
    }
  }

  let audioTrackConfig: {
    url?: string;
    key?: string;
    startSec: number;
    volume: number;
    duckDuringSpeech: boolean;
    duckVolume: number;
  } | null = null;
  if (plan.audioTrack) {
    const resolvedTrack = resolveSfxSource(plan.audioTrack.asset, paths.rootDir);
    if (!resolvedTrack) {
      throw new Error(`Audio track not found: ${plan.audioTrack.asset}`);
    }
    if (resolvedTrack.kind === "file") {
      sfxFileMap.audio_track = resolvedTrack.path;
      audioTrackConfig = {
        key: "audio_track",
        startSec: plan.audioTrack.startSec,
        volume: plan.audioTrack.volume,
        duckDuringSpeech: plan.audioTrack.duckDuringSpeech,
        duckVolume: plan.audioTrack.duckVolume,
      };
    } else {
      audioTrackConfig = {
        url: resolvedTrack.url,
        startSec: plan.audioTrack.startSec,
        volume: plan.audioTrack.volume,
        duckDuringSpeech: plan.audioTrack.duckDuringSpeech,
        duckVolume: plan.audioTrack.duckVolume,
      };
    }
  }

  // 4. Bundle & render with Remotion
  emitProgress("bundling", 0.1, "Bundling Remotion composition…");
  const entryPoint = resolveRemotionEntry();
  const serveUrl = await bundle({
    entryPoint,
    onProgress: (bundlePct) => {
      const frac = Math.min(
        1,
        Math.max(0, bundlePct > 1 ? bundlePct / 100 : bundlePct)
      );
      emitProgress(
        "bundling",
        0.1 + frac * 0.12,
        `Bundling Remotion studio (${Math.round(frac * 100)}%)…`
      );
    },
  });

  const clipServer = await startLocalMediaServer(resolvedClips);
  const brollServer = await startLocalMediaServer(resolvedBrolls);
  const hfServer = await startLocalMediaServer(resolvedHyperframes);
  const sfxServer = await startLocalMediaServer(sfxFileMap);
  const fontServer = await startLocalMediaServer(resolveBundledFonts());

  const inputProps = {
    plan,
    resolvedClips: clipServer.urlMap,
    resolvedBrolls: brollServer.urlMap,
    resolvedHyperframes: hfServer.urlMap,
    resolvedSfx: validSfx.map((s) => ({
      url: s.kind === "file" ? sfxServer.urlMap[s.key] : s.url,
      atSec: s.atSec,
      volume: s.volume,
    })),
    resolvedVoiceover: voiceoverConfig
      ? {
          url: voiceoverConfig.key
            ? sfxServer.urlMap[voiceoverConfig.key]
            : voiceoverConfig.url!,
          startSec: voiceoverConfig.startSec,
          volume: voiceoverConfig.volume,
        }
      : null,
    resolvedAudioTrack: audioTrackConfig
      ? {
          url: audioTrackConfig.key
            ? sfxServer.urlMap[audioTrackConfig.key]
            : audioTrackConfig.url!,
          startSec: audioTrackConfig.startSec,
          volume: audioTrackConfig.volume,
          duckDuringSpeech: audioTrackConfig.duckDuringSpeech,
          duckVolume: audioTrackConfig.duckVolume,
        }
      : null,
    fontUrls: fontServer.urlMap,
  };

  const browserExecutable = resolveBrowserExecutable();
  const gpu = detectGpuRenderSupport();
  const chromiumOptions = gpu.hasGpu ? { gl: "angle" as const } : undefined;

  try {
    emitProgress("composing", 0.24, "Loading composition & fonts…");
    const composition = await selectComposition({
      serveUrl,
      id: "VieditMain",
      inputProps,
      browserExecutable,
      ...(chromiumOptions ? { chromiumOptions } : {}),
    });
    const totalFrames = composition.durationInFrames;
    emitProgress("rendering", 0.25, `Starting render (${totalFrames} frames)…`, {
      renderedFrames: 0,
      encodedFrames: 0,
      totalFrames,
      etaMs: null,
    });

    const outputPath = options?.outputPath
      ? path.resolve(options.outputPath)
      : paths.outputVideoPath;

    await renderMedia({
      composition,
      serveUrl,
      codec: "h264",
      outputLocation: outputPath,
      inputProps,
      browserExecutable,
      concurrency: 2,
      timeoutInMilliseconds: 120000,
      ...(chromiumOptions ? { chromiumOptions } : {}),
      ...(gpu.hasNvenc
        ? { hardwareAcceleration: "if-possible" as const }
        : {}),
      onProgress: ({
        progress,
        renderedFrames,
        encodedFrames,
        stitchStage,
        renderEstimatedTime,
      }) => {
        options?.onProgress?.(progress);
        const p = Math.min(1, Math.max(0, progress || 0));
        const overall = 0.25 + p * 0.74;
        const stage: RenderStage =
          stitchStage === "muxing" ? "muxing" : "rendering";
        const label =
          stage === "muxing"
            ? `Muxing final MP4 (${encodedFrames}/${totalFrames} frames)…`
            : `Rendering frame ${renderedFrames}/${totalFrames}…`;
        emitProgress(stage, overall, label, {
          renderedFrames,
          encodedFrames,
          totalFrames,
          etaMs:
            typeof renderEstimatedTime === "number" &&
            Number.isFinite(renderEstimatedTime)
              ? Math.max(0, Math.round(renderEstimatedTime))
              : null,
        });
      },
    });

    emitProgress("done", 1, "Render complete (100%)", {
      renderedFrames: totalFrames,
      encodedFrames: totalFrames,
      totalFrames,
      etaMs: 0,
    });

    return { outputPath, plan };
  } finally {
    await Promise.all([
      clipServer.close(),
      brollServer.close(),
      hfServer.close(),
      sfxServer.close(),
      fontServer.close(),
    ]);
  }
}
