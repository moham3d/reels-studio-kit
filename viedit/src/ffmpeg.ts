import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import ffmpegStatic from "ffmpeg-static";
import ffprobeStatic from "ffprobe-static";
import type { ColorPreset, CutTransitionType, PostGradeConfig, SpeechSegment, VideoEffectType } from "./types.js";

export interface ExecResult {
  code: number;
  stdout: string;
  stderr: string;
}

export interface GpuRenderSupport {
  hasGpu: boolean;
  hasNvenc: boolean;
  systemFfmpegPath: string | null;
  systemFfprobePath: string | null;
  binariesDirectory: string | null;
}

let cachedGpuSupport: GpuRenderSupport | null = null;

function findExecutableOnPath(name: string): string | null {
  const exe = process.platform === "win32" ? `${name}.exe` : name;
  const pathDirs = (process.env.PATH ?? "").split(path.delimiter).filter(Boolean);
  for (const dir of pathDirs) {
    const candidate = path.join(dir, exe);
    if (fs.existsSync(candidate)) return candidate;
  }
  if (process.platform !== "win32") {
    const usrBin = path.join("/usr/bin", exe);
    if (fs.existsSync(usrBin)) return usrBin;
  }
  return null;
}

function checkNvidiaGpu(): boolean {
  try {
    execFileSync("nvidia-smi", ["--query-gpu=name", "--format=csv,noheader"], {
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 2000,
      windowsHide: true,
    });
    return true;
  } catch {
    return false;
  }
}

function checkFfmpegNvenc(ffmpegBin: string): boolean {
  try {
    const out = execFileSync(ffmpegBin, ["-hide_banner", "-encoders"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 3000,
      windowsHide: true,
    });
    return /\bh264_nvenc\b/.test(out);
  } catch {
    return false;
  }
}

/**
 * Detects whether a hardware GPU (and NVENC-capable FFmpeg) is available.
 * Set VIEDIT_GPU=0|false|off|disable to force the CPU fallback path.
 */
export function detectGpuRenderSupport(forceRefresh = false): GpuRenderSupport {
  const disabled = /^(0|false|off|disable)$/i.test(
    process.env.VIEDIT_GPU?.trim() ?? ""
  );
  if (disabled) {
    return {
      hasGpu: false,
      hasNvenc: false,
      systemFfmpegPath: null,
      systemFfprobePath: null,
      binariesDirectory: null,
    };
  }
  if (cachedGpuSupport && !forceRefresh) return cachedGpuSupport;

  const hasGpu = checkNvidiaGpu();
  const envFfmpeg = process.env.VIEDIT_FFMPEG_PATH?.trim();
  const candidateFfmpeg =
    envFfmpeg && fs.existsSync(envFfmpeg)
      ? envFfmpeg
      : findExecutableOnPath("ffmpeg");
  const hasNvenc = Boolean(
    hasGpu && candidateFfmpeg && checkFfmpegNvenc(candidateFfmpeg)
  );

  let binariesDirectory: string | null = null;
  let systemFfprobePath: string | null = null;
  if (hasNvenc && candidateFfmpeg) {
    const dir = path.dirname(candidateFfmpeg);
    const probeExe = path.join(
      dir,
      process.platform === "win32" ? "ffprobe.exe" : "ffprobe"
    );
    if (fs.existsSync(probeExe)) {
      systemFfprobePath = probeExe;
      binariesDirectory = dir;
    } else {
      systemFfprobePath = findExecutableOnPath("ffprobe");
    }
  }

  cachedGpuSupport = {
    hasGpu,
    hasNvenc,
    systemFfmpegPath: hasNvenc ? candidateFfmpeg : null,
    systemFfprobePath: hasNvenc ? systemFfprobePath : null,
    binariesDirectory,
  };
  return cachedGpuSupport;
}

export function resolveFfmpegPath(): string {
  const envPath = process.env.VIEDIT_FFMPEG_PATH?.trim();
  if (envPath && fs.existsSync(envPath)) return envPath;
  const gpu = detectGpuRenderSupport();
  if (gpu.hasNvenc && gpu.systemFfmpegPath) {
    return gpu.systemFfmpegPath;
  }
  if (typeof ffmpegStatic === "string" && fs.existsSync(ffmpegStatic)) {
    return ffmpegStatic;
  }
  return "ffmpeg";
}

export function resolveFfprobePath(): string {
  const envPath = process.env.VIEDIT_FFPROBE_PATH?.trim();
  if (envPath && fs.existsSync(envPath)) return envPath;
  const gpu = detectGpuRenderSupport();
  if (gpu.hasNvenc && gpu.systemFfprobePath) {
    return gpu.systemFfprobePath;
  }
  if (ffprobeStatic?.path && fs.existsSync(ffprobeStatic.path)) {
    return ffprobeStatic.path;
  }
  return "ffprobe";
}

export function runBinary(
  bin: string,
  args: string[],
  cwd?: string
): Promise<ExecResult> {
  return new Promise((resolve, reject) => {
    const ffmpegPath = resolveFfmpegPath();
    const ffprobePath = resolveFfprobePath();
    const extraDirs = [
      path.dirname(ffmpegPath),
      path.dirname(ffprobePath),
    ].filter((d) => d && d !== ".");
    const pathKey =
      Object.keys(process.env).find((k) => k.toUpperCase() === "PATH") ?? "PATH";
    const currentPath = process.env[pathKey] ?? "";
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      [pathKey]: [...extraDirs, currentPath].filter(Boolean).join(path.delimiter),
    };
    const isWinCmd = process.platform === "win32" && /\.(cmd|bat)$/i.test(bin);
    const child = spawn(bin, args, {
      cwd,
      env,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
      shell: isWinCmd,
    });

    let stdout = "";
    let stderr = "";

    child.stdout.on("data", (chunk: Buffer) => {
      stdout += chunk.toString("utf8");
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderr += chunk.toString("utf8");
    });
    child.on("error", (err) => reject(err));
    child.on("close", (code) => {
      resolve({ code: code ?? 1, stdout, stderr });
    });
  });
}

export interface RawMediaProbe {
  durationSec: number;
  width: number;
  height: number;
  fps: number;
  hasAudio: boolean;
}

export function parseFps(rateStr: string | undefined): number {
  if (!rateStr) return 30;
  const parts = rateStr.split("/");
  if (parts.length === 2) {
    const num = Number(parts[0]);
    const den = Number(parts[1]);
    if (den > 0 && Number.isFinite(num / den)) {
      return Math.round((num / den) * 100) / 100;
    }
  }
  const val = Number(rateStr);
  return Number.isFinite(val) && val > 0 ? val : 30;
}

export async function probeMedia(filePath: string): Promise<RawMediaProbe> {
  const ffprobe = resolveFfprobePath();
  const res = await runBinary(ffprobe, [
    "-v",
    "quiet",
    "-print_format",
    "json",
    "-show_format",
    "-show_streams",
    filePath,
  ]);

  if (res.code !== 0) {
    throw new Error(`ffprobe failed for ${filePath}: ${res.stderr}`);
  }

  const parsed = JSON.parse(res.stdout) as {
    format?: { duration?: string };
    streams?: Array<{
      codec_type?: string;
      width?: number;
      height?: number;
      avg_frame_rate?: string;
      r_frame_rate?: string;
      duration?: string;
    }>;
  };

  const streams = parsed.streams ?? [];
  const video = streams.find((s) => s.codec_type === "video");
  const audio = streams.find((s) => s.codec_type === "audio");

  const durationSec = Number(
    parsed.format?.duration ?? video?.duration ?? audio?.duration ?? 0
  );

  return {
    durationSec: Number.isFinite(durationSec) ? durationSec : 0,
    width: video?.width ?? 0,
    height: video?.height ?? 0,
    fps: parseFps(video?.avg_frame_rate ?? video?.r_frame_rate),
    hasAudio: Boolean(audio),
  };
}

export function parseSilenceDetectOutput(
  stderr: string,
  totalDurationSec: number,
  paddingSec = 0.08
): SpeechSegment[] {
  if (totalDurationSec <= 0) return [];

  const silenceStarts: number[] = [];
  const silenceEnds: number[] = [];

  for (const line of stderr.split(/\r?\n/)) {
    const startMatch = line.match(/silence_start:\s*([0-9.]+)/);
    if (startMatch) {
      silenceStarts.push(Number(startMatch[1]));
    }
    const endMatch = line.match(/silence_end:\s*([0-9.]+)/);
    if (endMatch) {
      silenceEnds.push(Number(endMatch[1]));
    }
  }

  if (silenceStarts.length === 0 && silenceEnds.length === 0) {
    return [{ startSec: 0, endSec: totalDurationSec }];
  }

  const silences: Array<{ start: number; end: number }> = [];
  for (let i = 0; i < silenceStarts.length; i++) {
    const start = silenceStarts[i];
    const end = silenceEnds[i] ?? totalDurationSec;
    if (end > start) {
      silences.push({ start, end });
    }
  }

  const speech: SpeechSegment[] = [];
  let cursor = 0;

  for (const s of silences) {
    if (s.start > cursor) {
      const startSec = Math.max(0, cursor - paddingSec);
      const endSec = Math.min(totalDurationSec, s.start + paddingSec);
      if (endSec - startSec >= 0.15) {
        speech.push({
          startSec: Number(startSec.toFixed(3)),
          endSec: Number(endSec.toFixed(3)),
        });
      }
    }
    cursor = Math.max(cursor, s.end);
  }

  if (cursor < totalDurationSec) {
    const startSec = Math.max(0, cursor - paddingSec);
    if (totalDurationSec - startSec >= 0.15) {
      speech.push({
        startSec: Number(startSec.toFixed(3)),
        endSec: Number(totalDurationSec.toFixed(3)),
      });
    }
  }

  return mergeOverlappingSegments(speech);
}

export function mergeOverlappingSegments(
  segments: SpeechSegment[],
  gapThresholdSec = 0.15
): SpeechSegment[] {
  if (segments.length === 0) return [];
  const sorted = [...segments].sort((a, b) => a.startSec - b.startSec);
  const merged: SpeechSegment[] = [{ ...sorted[0] }];

  for (let i = 1; i < sorted.length; i++) {
    const prev = merged[merged.length - 1];
    const curr = sorted[i];
    if (curr.startSec <= prev.endSec + gapThresholdSec) {
      prev.endSec = Math.max(prev.endSec, curr.endSec);
    } else {
      merged.push({ ...curr });
    }
  }
  return merged;
}

export async function detectSpeechSegments(
  filePath: string,
  durationSec: number,
  options?: { noiseDb?: number; minSilenceSec?: number; paddingSec?: number }
): Promise<SpeechSegment[]> {
  const ffmpeg = resolveFfmpegPath();
  const noiseDb = options?.noiseDb ?? -32;
  const minSilenceSec = options?.minSilenceSec ?? 0.35;
  const paddingSec = options?.paddingSec ?? 0.08;

  const res = await runBinary(ffmpeg, [
    "-i",
    filePath,
    "-af",
    `silencedetect=noise=${noiseDb}dB:d=${minSilenceSec}`,
    "-f",
    "null",
    "-",
  ]);

  if (res.code !== 0 && !res.stderr.includes("silence_")) {
    return [{ startSec: 0, endSec: durationSec }];
  }

  return parseSilenceDetectOutput(res.stderr, durationSec, paddingSec);
}

/**
 * Noise-reduce and master clip audio to -14 LUFS using two-pass loudnorm plus
 * an oversampled true-peak limiter (-1.6 dBFS) to prevent AAC inter-sample clipping.
 */
export async function normalizeClipAudio(
  inputPath: string,
  outputPath: string
): Promise<void> {
  await fs.promises.mkdir(path.dirname(outputPath), { recursive: true });
  const ffmpeg = resolveFfmpegPath();

  const pass1 = await runBinary(ffmpeg, [
    "-y",
    "-i",
    inputPath,
    "-vn",
    "-af",
    "afftdn=nf=-25,loudnorm=I=-14:TP=-1.2:LRA=11:print_format=json",
    "-f",
    "null",
    "-",
  ]);

  let loudnormFilter = "loudnorm=I=-14:TP=-1.2:LRA=11";
  const jsonMatch = pass1.stderr.match(/\{[\s\S]*?"input_i"[\s\S]*?\}/);
  if (jsonMatch) {
    try {
      const m = JSON.parse(jsonMatch[0]) as Record<string, string>;
      const fields = [
        m.input_i,
        m.input_tp,
        m.input_lra,
        m.input_thresh,
        m.target_offset,
      ].map(Number);
      if (fields.every((n) => Number.isFinite(n))) {
        loudnormFilter = `loudnorm=I=-14:TP=-1.2:LRA=11:measured_I=${m.input_i}:measured_TP=${m.input_tp}:measured_LRA=${m.input_lra}:measured_thresh=${m.input_thresh}:offset=${m.target_offset}:linear=true`;
      }
    } catch {
      // Fallback to single-pass loudnorm
    }
  }

  const af = `afftdn=nf=-25,${loudnormFilter},aresample=192000,alimiter=limit=0.8318:attack=10:release=200:level=disabled:latency=1,aresample=48000`;
  const res = await runBinary(ffmpeg, [
    "-y",
    "-i",
    inputPath,
    "-c:v",
    "copy",
    "-af",
    af,
    "-c:a",
    "aac",
    "-b:a",
    "192k",
    outputPath,
  ]);
  if (res.code !== 0) {
    throw new Error(`Audio normalization failed for ${inputPath}: ${res.stderr}`);
  }
}

export async function extractThumbnail(
  inputPath: string,
  timeSec: number,
  outputPath: string
): Promise<void> {
  await fs.promises.mkdir(path.dirname(outputPath), { recursive: true });
  const ffmpeg = resolveFfmpegPath();
  const res = await runBinary(ffmpeg, [
    "-y",
    "-ss",
    String(Math.max(0, timeSec)),
    "-i",
    inputPath,
    "-frames:v",
    "1",
    "-vf",
    "scale=360:-2",
    "-q:v",
    "4",
    outputPath,
  ]);
  if (res.code !== 0) {
    throw new Error(`Thumbnail extraction failed for ${inputPath}: ${res.stderr}`);
  }
}

export interface HookPlacementSuggestion {
  recommendedPlacement: "top" | "bottom-above-captions";
  topSubjectScore: number;
  bottomSubjectScore: number;
}

export interface FrameSubjectMetrics {
  upperCenterScore: number;
  midCenterScore: number;
  subjectScore: number;
  isOffCamera: boolean;
  headDownRisk: boolean;
}

async function sampleRgbFrame(
  inputPath: string,
  timeSec: number,
  w = 108,
  h = 192
): Promise<Buffer> {
  const ffmpeg = resolveFfmpegPath();
  return new Promise<Buffer>((resolve, reject) => {
    const child = spawn(
      ffmpeg,
      [
        "-y",
        "-ss",
        String(Math.max(0, timeSec)),
        "-i",
        inputPath,
        "-frames:v",
        "1",
        "-vf",
        `scale=${w}:${h}:force_original_aspect_ratio=increase,crop=${w}:${h}`,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
      ],
      { stdio: ["ignore", "pipe", "pipe"], windowsHide: true }
    );
    const chunks: Buffer[] = [];
    child.stdout.on("data", (c: Buffer) => chunks.push(c));
    child.on("error", reject);
    child.on("close", () => resolve(Buffer.concat(chunks)));
  });
}

function scoreRgbBand(
  buf: Buffer,
  w: number,
  yStart: number,
  yEnd: number,
  xStart = 21,
  xEnd = 87
): number {
  let score = 0;
  let count = 0;
  for (let y = yStart; y < yEnd; y++) {
    for (let x = xStart; x < xEnd; x++) {
      const idx = (y * w + x) * 3;
      const r = buf[idx];
      const g = buf[idx + 1];
      const b = buf[idx + 2];
      const isSkin =
        r > 95 &&
        g > 40 &&
        b > 20 &&
        Math.max(r, g, b) - Math.min(r, g, b) > 15 &&
        Math.abs(r - g) > 15 &&
        r > g &&
        r > b;
      const nextIdx = (y * w + Math.min(w - 1, x + 1)) * 3;
      const edge =
        Math.abs(r - buf[nextIdx]) +
        Math.abs(g - buf[nextIdx + 1]) +
        Math.abs(b - buf[nextIdx + 2]);
      score += (isSkin ? 2.5 : 0) + Math.min(1, edge / 90) * 0.6;
      count++;
    }
  }
  return count > 0 ? +(score / count).toFixed(4) : 0;
}

/**
 * Sample a 108x192 RGB frame and compare skin-tone + edge density in the top band
 * (6%-28%) vs the lower-third band above captions (60%-78%) to avoid covering faces.
 */
export async function detectSafeHookPlacement(
  inputPath: string,
  timeSec: number
): Promise<HookPlacementSuggestion> {
  const w = 108;
  const h = 192;
  const buf = await sampleRgbFrame(inputPath, timeSec, w, h);

  if (buf.length < w * h * 3) {
    return {
      recommendedPlacement: "bottom-above-captions",
      topSubjectScore: 0,
      bottomSubjectScore: 0,
    };
  }

  const topSubjectScore = scoreRgbBand(buf, w, 12, 54);
  const bottomSubjectScore = scoreRgbBand(buf, w, 115, 150);
  const recommendedPlacement =
    topSubjectScore >= bottomSubjectScore * 0.95
      ? "bottom-above-captions"
      : "top";

  return { recommendedPlacement, topSubjectScore, bottomSubjectScore };
}

/**
 * Evaluate whether a speaker is visible on-camera and upright at the given timestamp,
 * flagging off-camera frames and lowered-head / script-reading postures.
 */
export async function inspectFrameSubject(
  inputPath: string,
  timeSec: number
): Promise<FrameSubjectMetrics> {
  const w = 108;
  const h = 192;
  const buf = await sampleRgbFrame(inputPath, timeSec, w, h);
  if (buf.length < w * h * 3) {
    return {
      upperCenterScore: 0,
      midCenterScore: 0,
      subjectScore: 0,
      isOffCamera: true,
      headDownRisk: false,
    };
  }

  const upperCenterScore = scoreRgbBand(buf, w, 14, 76, 20, 88);
  const midCenterScore = scoreRgbBand(buf, w, 76, 132, 20, 88);
  const subjectScore = scoreRgbBand(buf, w, 14, 144, 18, 90);
  const isOffCamera = subjectScore < 0.08;
  const headDownRisk =
    !isOffCamera &&
    upperCenterScore < 0.14 &&
    midCenterScore > Math.max(0.25, upperCenterScore * 2.2);

  return {
    upperCenterScore,
    midCenterScore,
    subjectScore,
    isOffCamera,
    headDownRisk,
  };
}

export const MIN_SUBSTANTIVE_TAKE_SEC = 0.75;

/**
 * Tag speech segments with duration, usability, and retake-cluster endings so
 * short cues/stumbles are separated from substantive on-camera acting takes.
 */
export function classifySpeechSegments(
  segments: SpeechSegment[],
  minDurationSec = MIN_SUBSTANTIVE_TAKE_SEC,
  clusterGapSec = 2.25
): SpeechSegment[] {
  const enriched: SpeechSegment[] = segments.map((seg) => {
    const durationSec = Number(Math.max(0, seg.endSec - seg.startSec).toFixed(3));
    const isShort = durationSec < minDurationSec;
    return {
      ...seg,
      durationSec,
      usable: !isShort,
      skipReason: isShort ? "short_fragment" : seg.skipReason,
      isLastInCluster: false,
    };
  });

  const substantiveIndices = enriched
    .map((s, idx) => (s.usable ? idx : -1))
    .filter((idx) => idx >= 0);

  for (let i = 0; i < substantiveIndices.length; i++) {
    const currIdx = substantiveIndices[i];
    const nextIdx = substantiveIndices[i + 1];
    if (
      nextIdx === undefined ||
      enriched[nextIdx].startSec - enriched[currIdx].endSec > clusterGapSec
    ) {
      enriched[currIdx].isLastInCluster = true;
    }
  }

  return enriched;
}

interface LabeledFrameSample {
  timeSec: number;
  label: string;
  zoomUpperBody?: boolean;
}

function buildDrawtextPrefix(
  textExpr: string,
  options?: { fontSize?: number; fontColor?: string; useExpression?: boolean }
): string | null {
  const winArial = "C:/Windows/Fonts/arial.ttf";
  if (process.platform === "win32" && !fs.existsSync(winArial)) {
    return null;
  }
  const fontArg =
    process.platform === "win32" ? `fontfile='C\\:/Windows/Fonts/arial.ttf':` : "";
  const size = options?.fontSize ?? 20;
  const color = options?.fontColor ?? "white";
  const textPart = options?.useExpression
    ? `text='${textExpr}'`
    : `text='${textExpr.replace(/[':]/g, "")}'`;
  return `drawtext=${fontArg}${textPart}:fontcolor=${color}:fontsize=${size}:box=1:boxcolor=black@0.78:boxborderw=4:x=8:y=8`;
}

async function renderLabeledStripGrid(
  samplesByRow: Array<{ clipPath: string; frames: LabeledFrameSample[] }>,
  tempDir: string,
  outPaths: (sheetIdx: number) => string,
  rowsPerSheet = 5
): Promise<string[]> {
  if (samplesByRow.length === 0) return [];
  const ffmpeg = resolveFfmpegPath();
  const cols = samplesByRow[0].frames.length;
  const sheets: string[] = [];

  for (let r = 0; r < samplesByRow.length; r += rowsPerSheet) {
    const batch = samplesByRow.slice(r, r + rowsPerSheet);
    const batchDir = path.join(tempDir, `batch_${r}`);
    await fs.promises.mkdir(batchDir, { recursive: true });

    let tileIdx = 0;
    for (const row of batch) {
      for (const frame of row.frames) {
        const framePath = path.join(
          batchDir,
          `img_${String(tileIdx).padStart(2, "0")}.jpg`
        );
        // Zoom into upper torso + head + hands so phone/script reading is unmistakable
        const baseFilter = frame.zoomUpperBody
          ? "crop=iw*0.72:ih*0.56:iw*0.14:ih*0.12,scale=320:426:force_original_aspect_ratio=increase,crop=320:426"
          : "scale=320:426:force_original_aspect_ratio=increase,crop=320:426";
        const dt = buildDrawtextPrefix(frame.label);
        const vf = dt ? `${baseFilter},${dt}` : baseFilter;
        const res = await runBinary(ffmpeg, [
          "-y",
          "-ss",
          String(Math.max(0, frame.timeSec)),
          "-i",
          row.clipPath,
          "-frames:v",
          "1",
          "-vf",
          vf,
          "-q:v",
          "4",
          framePath,
        ]);
        if (res.code === 0 && fs.existsSync(framePath)) {
          tileIdx++;
        }
      }
    }

    if (tileIdx === 0) continue;
    const sheetIdx = Math.floor(r / rowsPerSheet) + 1;
    const sheetPath = outPaths(sheetIdx);
    await fs.promises.mkdir(path.dirname(sheetPath), { recursive: true });
    const rows = Math.ceil(tileIdx / cols);
    const res = await runBinary(ffmpeg, [
      "-y",
      "-i",
      path.join(batchDir, "img_%02d.jpg"),
      "-vf",
      `tile=${cols}x${rows}:padding=4:color=black`,
      "-q:v",
      "4",
      sheetPath,
    ]);
    if (res.code === 0 && fs.existsSync(sheetPath)) {
      sheets.push(sheetPath);
    }
  }

  return sheets;
}

function buildThreePointFrames(
  startSec: number,
  endSec: number,
  startLabel: string
): LabeledFrameSample[] {
  const dur = Math.max(0.1, endSec - startSec);
  const pad = Math.min(0.15, dur * 0.15);
  const tStart = startSec + pad;
  const tMid = (startSec + endSec) / 2;
  const tEnd = Math.max(tStart, endSec - pad);
  return [
    { timeSec: tStart, label: startLabel },
    { timeSec: tMid, label: `ZOOM (${dur.toFixed(1)}s)`, zoomUpperBody: true },
    { timeSec: tEnd, label: "END" },
  ];
}

/**
 * Render [START | ZOOM | END] 3-frame contact sheets for substantive speech takes
 * so multimodal AI planners reject script-reading, phone-glancing, and off-camera takes.
 */
export async function extractSpeechContactSheets(
  inputPath: string,
  segments: SpeechSegment[],
  outputDir: string,
  stem: string
): Promise<string[]> {
  if (segments.length === 0) return [];
  const indexed = segments.map((seg, origIdx) => ({ seg, origIdx }));
  const substantive = indexed.filter(
    ({ seg }) =>
      seg.usable !== false &&
      seg.endSec - seg.startSec >= MIN_SUBSTANTIVE_TAKE_SEC
  );
  const candidates = substantive.length > 0 ? substantive : indexed;

  const tempDir = path.join(outputDir, `_sheet_tmp_${stem}`);
  await fs.promises.mkdir(tempDir, { recursive: true });

  try {
    const rows = candidates.map(({ seg, origIdx }) => {
      const tag = seg.isLastInCluster ? "*" : "";
      const startLabel = `#${origIdx}${tag} ${seg.startSec.toFixed(1)}-${seg.endSec.toFixed(1)}s`;
      return {
        clipPath: inputPath,
        frames: buildThreePointFrames(seg.startSec, seg.endSec, startLabel),
      };
    });

    return await renderLabeledStripGrid(
      rows,
      tempDir,
      (sheetIdx) => path.join(outputDir, `${stem}_sheet_${sheetIdx}.jpg`),
      5
    );
  } finally {
    await fs.promises.rm(tempDir, { recursive: true, force: true });
  }
}

/**
 * Render a [START | ZOOM | END] verification strip for every chosen cut in an EditPlan.
 */
export async function extractCutVerificationSheet(
  cuts: Array<{ clipPath: string; startSec: number; endSec: number }>,
  outputPath: string
): Promise<string | null> {
  if (cuts.length === 0) return null;
  const tempDir = path.join(path.dirname(outputPath), "_verify_cuts_tmp");
  await fs.promises.mkdir(tempDir, { recursive: true });

  try {
    const rows = cuts.map((c, idx) => ({
      clipPath: c.clipPath,
      frames: buildThreePointFrames(
        c.startSec,
        c.endSec,
        `Cut#${idx + 1} ${c.startSec.toFixed(1)}-${c.endSec.toFixed(1)}s`
      ),
    }));

    const rendered = await renderLabeledStripGrid(
      rows,
      tempDir,
      (sheetIdx) =>
        sheetIdx === 1
          ? outputPath
          : outputPath.replace(/(\.[^.]+)$/, `_${sheetIdx}$1`),
      12
    );
    return rendered[0] ?? null;
  } finally {
    await fs.promises.rm(tempDir, { recursive: true, force: true });
  }
}

export async function extractAudioSegmentMp3(
  inputPath: string,
  startSec: number,
  endSec: number,
  outputPath: string
): Promise<void> {
  await fs.promises.mkdir(path.dirname(outputPath), { recursive: true });
  const ffmpeg = resolveFfmpegPath();
  const res = await runBinary(ffmpeg, [
    "-y",
    "-ss",
    String(startSec),
    "-to",
    String(endSec),
    "-i",
    inputPath,
    "-vn",
    "-ac",
    "1",
    "-ar",
    "16000",
    "-b:a",
    "48k",
    outputPath,
  ]);
  if (res.code !== 0) {
    throw new Error(`Audio segment extraction failed: ${res.stderr}`);
  }
}

export async function concatMp3Segments(
  segmentPaths: string[],
  outputPath: string
): Promise<void> {
  if (segmentPaths.length === 0) {
    throw new Error("No audio segments to concatenate.");
  }
  await fs.promises.mkdir(path.dirname(outputPath), { recursive: true });
  const listPath = `${outputPath}.concat.txt`;
  const lines = segmentPaths.map(
    (p) => `file '${p.replace(/\\/g, "/").replace(/'/g, "'\\''")}'`
  );
  await fs.promises.writeFile(listPath, lines.join("\n"), "utf8");

  const ffmpeg = resolveFfmpegPath();
  const res = await runBinary(ffmpeg, [
    "-y",
    "-f",
    "concat",
    "-safe",
    "0",
    "-i",
    listPath,
    "-c",
    "copy",
    outputPath,
  ]);
  await fs.promises.rm(listPath, { force: true });

  if (res.code !== 0) {
    throw new Error(`MP3 concatenation failed: ${res.stderr}`);
  }
}

export interface FrameSheetOptions {
  startSec?: number;
  stepSec?: number;
  cols?: number;
  rows?: number;
  tileWidth?: number;
}

export interface FrameSheetResult {
  outputPath: string;
  startSec: number;
  stepSec: number;
  cols: number;
  rows: number;
  framesCount: number;
}

/**
 * Extract a timestamped contact sheet grid (absorbed from motion-copy frame-sheet.sh)
 * for frame-by-frame motion analysis or reference-vs-render comparison.
 */
export async function extractFrameSheet(
  inputPath: string,
  outputPath: string,
  options?: FrameSheetOptions
): Promise<FrameSheetResult> {
  const startSec = Math.max(0, options?.startSec ?? 0);
  const stepSec = Math.max(0.02, options?.stepSec ?? 0.2);
  const cols = Math.max(1, Math.min(10, Math.round(options?.cols ?? 4)));
  const rows = Math.max(1, Math.min(10, Math.round(options?.rows ?? 4)));
  const tileWidth = Math.max(120, Math.min(1080, Math.round(options?.tileWidth ?? 360)));
  const framesCount = cols * rows;
  const sampleFps = Number((1 / stepSec).toFixed(4));

  await fs.promises.mkdir(path.dirname(outputPath), { recursive: true });
  const ffmpeg = resolveFfmpegPath();
  const baseFilters = [`fps=${sampleFps}`, `scale=${tileWidth}:-2`];
  const dt = buildDrawtextPrefix(`%{pts\\:hms\\:${startSec}}`, {
    fontSize: 18,
    fontColor: "magenta",
    useExpression: true,
  });
  if (dt) baseFilters.push(dt);
  baseFilters.push(`tile=${cols}x${rows}:padding=4:color=black`);

  const res = await runBinary(ffmpeg, [
    "-y",
    "-ss",
    String(startSec),
    "-i",
    inputPath,
    "-frames:v",
    String(framesCount),
    "-vf",
    baseFilters.join(","),
    "-frames:v",
    "1",
    "-q:v",
    "3",
    outputPath,
  ]);

  if (res.code !== 0 || !fs.existsSync(outputPath)) {
    throw new Error(`Frame sheet extraction failed: ${res.stderr}`);
  }

  return { outputPath, startSec, stepSec, cols, rows, framesCount };
}

let cachedLibplacebo: boolean | null = null;

/**
 * Probes whether the resolved FFmpeg binary includes Vulkan-backed `libplacebo`.
 * Returns false when VIEDIT_GPU=0|false|off|disable.
 */
export function detectLibplaceboSupport(forceRefresh = false): boolean {
  if (/^(0|false|off|disable)$/i.test(process.env.VIEDIT_GPU?.trim() ?? "")) {
    return false;
  }
  if (cachedLibplacebo !== null && !forceRefresh) return cachedLibplacebo;
  try {
    const ffmpeg = resolveFfmpegPath();
    const out = execFileSync(ffmpeg, ["-hide_banner", "-filters"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 3000,
    });
    cachedLibplacebo = /\blibplacebo\b/.test(out);
  } catch {
    cachedLibplacebo = false;
  }
  return cachedLibplacebo;
}

function escapeFilterPath(p: string): string {
  return p.replace(/\\/g, "/").replace(/:/g, "\\:").replace(/'/g, "\\'");
}

/**
 * Maps a named `colorPreset` into an FFmpeg filter expression (eq / colorbalance / curves).
 */
export function buildColorPresetFilter(preset: ColorPreset | undefined): string | null {
  switch (preset) {
    case "clean":
      return "eq=contrast=1.04:saturation=1.05:brightness=0.01";
    case "warm":
      return "eq=contrast=1.05:saturation=1.10:brightness=0.01,colorbalance=rs=0.06:gs=0.02:bs=-0.06:rm=0.04:bm=-0.04";
    case "cinematic":
      return "eq=contrast=1.10:saturation=0.94:brightness=-0.01,colorbalance=rs=-0.04:bs=0.06:rh=0.05:bh=-0.04";
    case "crisp":
      return "eq=contrast=1.12:saturation=1.08,unsharp=5:5:0.45:5:5:0.0";
    case "bw":
      return "hue=s=0,eq=contrast=1.15";
    case "vibrant":
      return "eq=contrast=1.08:saturation=1.28";
    case "moody":
      return "eq=contrast=1.14:saturation=0.82:brightness=-0.04,colorbalance=bs=0.07:rs=-0.03";
    case "teal-orange":
      return "eq=contrast=1.08:saturation=1.12,colorbalance=rs=-0.08:gs=0.02:bs=0.09:rh=0.09:gh=0.02:bh=-0.07";
    case "vintage":
      return "eq=contrast=1.04:saturation=0.84:brightness=0.02,colorbalance=rs=0.08:gs=0.04:bs=-0.07:rh=0.05:bh=-0.06";
    case "parchment-warm":
      return "eq=contrast=1.06:saturation=1.06:brightness=0.01,colorbalance=rs=0.05:gs=0.03:bs=-0.05:rh=0.04:gh=0.02:bh=-0.04";
    case "cinematic-sepia":
      return "eq=contrast=1.11:saturation=0.88:brightness=-0.01,colorbalance=rs=0.07:gs=0.03:bs=-0.06:rm=0.04:bm=-0.05";
    case "ancient-gold":
      return "eq=contrast=1.09:saturation=1.14:brightness=0.01,colorbalance=rs=0.07:gs=0.05:bs=-0.08:rh=0.08:gh=0.05:bh=-0.06";
    case "indigo-mystery":
      return "eq=contrast=1.12:saturation=0.92:brightness=-0.02,colorbalance=rs=-0.04:gs=-0.01:bs=0.09:rh=0.04:bh=-0.03";
    case "film-print":
      return "eq=contrast=1.08:saturation=0.96,colorbalance=rs=0.03:gs=0.01:bs=-0.02:rh=0.03:bh=-0.02,unsharp=3:3:0.25:3:3:0.0";
    default:
      return null;
  }
}

/**
 * Maps a named `videoEffect` into an FFmpeg filter expression.
 */
export function buildVideoEffectFilter(effect: VideoEffectType | undefined): string | null {
  switch (effect) {
    case "chromatic-aberration":
      return "rgbashift=rh=3:bh=-3";
    case "zoom-blur":
      return "gblur=sigma=1.6";
    case "lens-blur":
      return "boxblur=2:1";
    case "fisheye":
      return "lenscorrection=k1=-0.18:k2=0.04";
    case "duotone":
      return "hue=s=0,colorbalance=rs=0.14:gs=0.06:bs=-0.12:rh=0.18:gh=0.10:bh=-0.10";
    case "thermal-vision":
      return "hue=h=140:s=2.2,eq=contrast=1.25";
    case "pixelate":
      return "scale=iw/8:ih/8:flags=neighbor,scale=iw*8:ih*8:flags=neighbor";
    case "crt-glitch":
      return "rgbashift=rh=4:bh=-4,noise=alls=10:allf=t";
    default:
      return null;
  }
}

/**
 * Extracts a normalized per-frame RMS audio envelope (values in 0..1) from an
 * audio file using FFmpeg PCM decoding. Returns null if extraction fails.
 */
export function extractAudioRmsEnvelope(
  audioPath: string,
  totalFrames: number,
  fps: number
): Float32Array | null {
  if (!audioPath || !fs.existsSync(audioPath) || totalFrames <= 0 || fps <= 0) {
    return null;
  }
  try {
    const sampleRate = 8000;
    const ffmpeg = resolveFfmpegPath();
    const res = execFileSync(
      ffmpeg,
      [
        "-v",
        "error",
        "-i",
        audioPath,
        "-ac",
        "1",
        "-ar",
        String(sampleRate),
        "-f",
        "s16le",
        "-",
      ],
      { maxBuffer: 64 * 1024 * 1024, timeout: 15000 }
    );
    const samplesPerFrame = Math.max(1, Math.floor(sampleRate / fps));
    const totalSamples = Math.floor(res.length / 2);
    const env = new Float32Array(totalFrames);
    let maxRms = 1e-4;
    for (let f = 0; f < totalFrames; f++) {
      const start = f * samplesPerFrame;
      const end = Math.min(totalSamples, start + samplesPerFrame);
      if (start >= end) break;
      let sumSq = 0;
      for (let s = start; s < end; s++) {
        const v = res.readInt16LE(s * 2) / 32768;
        sumSq += v * v;
      }
      const rms = Math.sqrt(sumSq / (end - start));
      env[f] = rms;
      if (rms > maxRms) maxRms = rms;
    }
    // Smooth and normalize to 0..1
    let smooth = 0;
    for (let f = 0; f < totalFrames; f++) {
      const norm = Math.min(1, env[f] / maxRms);
      smooth = smooth * 0.65 + norm * 0.35;
      env[f] = smooth;
    }
    return env;
  } catch {
    return null;
  }
}

/**
 * Builds an FFmpeg video filter chain for LUT grading, custom GLSL `.hook` shaders,
 * colorPreset looks, videoEffect, subtle paper grain, and chromatic aberration
 * using `libplacebo` (Vulkan) when available, with a clean CPU fallback (`eq`, `noise`, `rgbashift`).
 */
export function buildPostGradeFilter(
  grade: PostGradeConfig | undefined,
  opts?: {
    width?: number;
    height?: number;
    usePlacebo?: boolean;
    colorPreset?: ColorPreset;
    videoEffect?: VideoEffectType;
  }
): string | null {
  const chain: string[] = [];

  const presetFilter = buildColorPresetFilter(opts?.colorPreset);
  if (presetFilter) {
    chain.push(presetFilter);
  }

  const effectFilter = buildVideoEffectFilter(opts?.videoEffect);
  if (effectFilter) {
    chain.push(effectFilter);
  }

  if (grade && grade.enabled) {
    const usePlacebo = opts?.usePlacebo ?? detectLibplaceboSupport();

    const hasLut = Boolean(grade.lutPath && fs.existsSync(grade.lutPath));
    const hasShader = Boolean(grade.shaderPath && fs.existsSync(grade.shaderPath));
    const hasTone =
      Math.abs((grade.contrast ?? 1) - 1) > 0.005 ||
      Math.abs((grade.saturation ?? 1) - 1) > 0.005 ||
      Math.abs(grade.brightness ?? 0) > 0.005;

    if (usePlacebo && (hasLut || hasShader || hasTone)) {
      const pArgs: string[] = [];
      if (opts?.width && opts?.height) {
        pArgs.push(`w=${opts.width}`, `h=${opts.height}`);
      }
      if (hasLut && grade.lutPath) {
        pArgs.push(`lut='${escapeFilterPath(grade.lutPath)}'`);
      }
      if (hasShader && grade.shaderPath) {
        pArgs.push(`custom_shader_path='${escapeFilterPath(grade.shaderPath)}'`);
      }
      if (Math.abs((grade.contrast ?? 1) - 1) > 0.005) {
        pArgs.push(`contrast=${(grade.contrast ?? 1).toFixed(3)}`);
      }
      if (Math.abs((grade.saturation ?? 1) - 1) > 0.005) {
        pArgs.push(`saturation=${(grade.saturation ?? 1).toFixed(3)}`);
      }
      if (Math.abs(grade.brightness ?? 0) > 0.005) {
        pArgs.push(`brightness=${(grade.brightness ?? 0).toFixed(3)}`);
      }
      chain.push(`libplacebo=${pArgs.join(":")}`);
    } else {
      if (hasLut && grade.lutPath) {
        chain.push(`lut3d='${escapeFilterPath(grade.lutPath)}'`);
      }
      if (hasTone) {
        chain.push(
          `eq=contrast=${(grade.contrast ?? 1).toFixed(3)}:saturation=${(grade.saturation ?? 1).toFixed(3)}:brightness=${(grade.brightness ?? 0).toFixed(3)}`
        );
      }
    }

    if ((grade.chromaticAberration ?? 0) > 0.05) {
      const px = Math.max(1, Math.round(grade.chromaticAberration ?? 1));
      chain.push(`rgbashift=rh=${px}:bh=-${px}`);
    }

    if ((grade.paperGrain ?? 0) > 0.01) {
      const strength = Math.max(1, Math.min(30, Math.round((grade.paperGrain ?? 0) * 28)));
      chain.push(`noise=alls=${strength}:allf=t+u`);
    }
  }

  return chain.length > 0 ? chain.join(",") : null;
}

const XFADE_TRANSITION_MAP: Record<CutTransitionType, string> = {
  none: "fade",
  fade: "fade",
  "slide-left": "slideleft",
  "slide-right": "slideright",
  "slide-up": "slideup",
  "slide-down": "slidedown",
  "wipe-left": "wipeleft",
  "wipe-right": "wiperight",
  "wipe-up": "wipeup",
  "wipe-down": "wipedown",
  "flip-left": "horzopen",
  "flip-right": "horzclose",
  "cube-left": "smoothleft",
  "cube-right": "smoothright",
  "clock-wipe": "radial",
  iris: "circleopen",
  "push-cut": "smoothleft",
  "whip-blur": "fadefast",
  "zoom-crossfade": "zoomin",
  "flash-cut": "fadewhite",
};

export function mapCutTransitionToXfade(type: CutTransitionType): string {
  return XFADE_TRANSITION_MAP[type] ?? "fade";
}

/**
 * Concatenates 2+ equal-resolution video clips using FFmpeg's built-in `xfade` filter
 * with zero extra dependencies.
 */
export async function concatClipsWithXfade(
  clipPaths: string[],
  clipDurationsSec: number[],
  outputPath: string,
  transitionType: CutTransitionType = "fade",
  transitionDurationSec = 0.35
): Promise<string> {
  if (clipPaths.length < 2) {
    throw new Error("concatClipsWithXfade requires at least 2 clips.");
  }
  const ffmpeg = resolveFfmpegPath();
  const xfadeName = mapCutTransitionToXfade(transitionType);
  const dur = Math.max(0.08, Math.min(2.0, transitionDurationSec));

  const args: string[] = ["-y"];
  for (const p of clipPaths) {
    args.push("-i", p);
  }

  const filters: string[] = [];
  let prevLabel = "[0:v]";
  let runningOffset = Math.max(0.1, (clipDurationsSec[0] ?? 2.0) - dur);

  for (let i = 1; i < clipPaths.length; i++) {
    const outLabel = i === clipPaths.length - 1 ? "[vout]" : `[vx${i}]`;
    filters.push(
      `${prevLabel}[${i}:v]xfade=transition=${xfadeName}:duration=${dur.toFixed(3)}:offset=${runningOffset.toFixed(3)}${outLabel}`
    );
    prevLabel = outLabel;
    runningOffset += Math.max(0.1, (clipDurationsSec[i] ?? 2.0) - dur);
  }

  args.push(
    "-filter_complex",
    filters.join(";"),
    "-map",
    "[vout]",
    "-c:v",
    "libx264",
    "-preset",
    "fast",
    "-crf",
    "18",
    "-pix_fmt",
    "yuv420p",
    "-movflags",
    "+faststart",
    outputPath
  );

  const res = await runBinary(ffmpeg, args);
  if (res.code !== 0 || !fs.existsSync(outputPath)) {
    throw new Error(`FFmpeg xfade concat failed: ${res.stderr.slice(-500)}`);
  }
  return outputPath;
}
