import fs from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import type { ElevenLabs, ElevenLabsClient } from "@elevenlabs/elevenlabs-js";
import { probeMedia, resolveFfmpegPath, runBinary } from "./ffmpeg.js";
import { resolveProjectPaths } from "./project.js";
import type { CaptionSegment, CaptionWord } from "./types.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

const VIDEO_EXTS = new Set([".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"]);
const ARABIC_RE = /[\u0600-\u06FF]/;
const SENTENCE_END_RE = /[.!?؟!。]$/;
const CLAUSE_BREAK_RE = /[,،;؛:]$/;

export const POPULAR_ELEVENLABS_VOICES = [
  {
    voiceId: "JBFqnCBsd6RMkjVDRZzb",
    name: "George",
    gender: "male",
    style: "narrative",
  },
  {
    voiceId: "EXAVITQu4vr4xnSDxMaL",
    name: "Sarah",
    gender: "female",
    style: "soft",
  },
  {
    voiceId: "onwK4e9ZLuTAKqWW03F9",
    name: "Daniel",
    gender: "male",
    style: "authoritative",
  },
] as const;

export const DEFAULT_ELEVENLABS_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb";

/**
 * Parse `.env` key=value lines without mutating `process.env`.
 */
export function parseEnvContent(content: string): Record<string, string> {
  const result: Record<string, string> = {};
  for (const rawLine of content.split(/\r?\n/)) {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const withoutExport = trimmed.startsWith("export ")
      ? trimmed.slice("export ".length).trim()
      : trimmed;
    const eqIdx = withoutExport.indexOf("=");
    if (eqIdx <= 0) continue;
    const key = withoutExport.slice(0, eqIdx).trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;

    let value = withoutExport.slice(eqIdx + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"') && value.length >= 2) ||
      (value.startsWith("'") && value.endsWith("'") && value.length >= 2)
    ) {
      value = value.slice(1, -1);
    } else {
      const commentIdx = value.indexOf(" #");
      if (commentIdx >= 0) {
        value = value.slice(0, commentIdx).trim();
      }
    }
    result[key] = value;
  }
  return result;
}

/**
 * Load `.env` / `.env.local` files into `process.env` without overwriting
 * variables already present in the shell or higher-priority env files.
 */
export function loadElevenLabsEnv(projectDir?: string): void {
  const candidateFiles: string[] = [];
  const dirs = [
    projectDir ? path.resolve(projectDir) : null,
    process.cwd(),
    REPO_ROOT,
  ].filter((d): d is string => Boolean(d));

  const seenDirs = new Set<string>();
  for (const dir of dirs) {
    const normalized = path.normalize(dir).toLowerCase();
    if (seenDirs.has(normalized)) continue;
    seenDirs.add(normalized);
    candidateFiles.push(path.join(dir, ".env.local"));
    candidateFiles.push(path.join(dir, ".env"));
  }

  for (const filePath of candidateFiles) {
    if (!fs.existsSync(filePath)) continue;
    try {
      const parsed = parseEnvContent(fs.readFileSync(filePath, "utf8"));
      for (const [k, v] of Object.entries(parsed)) {
        if (process.env[k] === undefined && v !== "") {
          process.env[k] = v;
        }
      }
    } catch {
      // Ignore unreadable env files; key check below surfaces actionable guidance.
    }
  }
}

export async function createElevenLabsClient(
  projectDir?: string
): Promise<ElevenLabsClient> {
  loadElevenLabsEnv(projectDir);
  const apiKey = process.env.ELEVENLABS_API_KEY?.trim();
  if (!apiKey) {
    throw new Error(
      "ELEVENLABS_API_KEY is not set. Add ELEVENLABS_API_KEY=... to .env or run `npx -y @elevenlabs/cli@latest onboard check`."
    );
  }
  const { ElevenLabsClient: ClientCtor } = await import(
    "@elevenlabs/elevenlabs-js"
  );
  return new ClientCtor({ apiKey });
}

export function slugifyAudioFilename(
  name: string,
  fallback: string,
  ext = ".mp3"
): string {
  const parsed = path.parse(name.trim());
  const base = (parsed.name || fallback)
    .replace(/[^a-zA-Z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 64);
  const safeBase = base || fallback;
  const targetExt = parsed.ext || ext;
  return `${safeBase}${targetExt.startsWith(".") ? targetExt : `.${targetExt}`}`;
}

function formatAssetRef(rootDir: string, filePath: string): string {
  const rel = path.relative(rootDir, filePath).replace(/\\/g, "/");
  return rel && !rel.startsWith("..") ? rel : filePath;
}

function resolveInputMediaPath(inputRef: string, projectDir: string): string {
  if (path.isAbsolute(inputRef) && fs.existsSync(inputRef)) return inputRef;
  const paths = resolveProjectPaths(projectDir);
  const candidates = [
    path.join(paths.rootDir, inputRef),
    path.join(paths.clipsDir, inputRef),
    path.join(paths.rootDir, "audio", inputRef),
    path.join(paths.rootDir, "sfx", inputRef),
    path.join(paths.brollsDir, inputRef),
    path.join(paths.workDir, inputRef),
  ];
  const found = candidates.find((p) => fs.existsSync(p));
  if (!found) {
    throw new Error(`Input audio/video file not found: ${inputRef}`);
  }
  return found;
}

async function writeBinaryStreamToFile(
  stream: unknown,
  outputPath: string
): Promise<void> {
  await fs.promises.mkdir(path.dirname(outputPath), { recursive: true });

  if (stream instanceof Uint8Array || Buffer.isBuffer(stream)) {
    await fs.promises.writeFile(outputPath, stream);
    return;
  }

  if (
    stream &&
    typeof (stream as ReadableStream<Uint8Array>).getReader === "function"
  ) {
    const nodeStream = Readable.fromWeb(
      stream as unknown as import("node:stream/web").ReadableStream<Uint8Array>
    );
    await pipeline(nodeStream, fs.createWriteStream(outputPath));
    return;
  }

  if (stream && typeof (stream as NodeJS.ReadableStream).pipe === "function") {
    await pipeline(
      stream as NodeJS.ReadableStream,
      fs.createWriteStream(outputPath)
    );
    return;
  }

  if (
    stream &&
    typeof (stream as AsyncIterable<Uint8Array>)[Symbol.asyncIterator] ===
      "function"
  ) {
    const chunks: Buffer[] = [];
    for await (const chunk of stream as AsyncIterable<Uint8Array>) {
      chunks.push(Buffer.from(chunk));
    }
    await fs.promises.writeFile(outputPath, Buffer.concat(chunks));
    return;
  }

  throw new Error("Unsupported ElevenLabs audio stream response type.");
}

async function extractMonoAudioForUpload(
  inputPath: string,
  tempAudioPath: string
): Promise<void> {
  await fs.promises.mkdir(path.dirname(tempAudioPath), { recursive: true });
  const ffmpeg = resolveFfmpegPath();
  const res = await runBinary(ffmpeg, [
    "-y",
    "-i",
    inputPath,
    "-vn",
    "-ac",
    "1",
    "-ar",
    "16000",
    "-b:a",
    "64k",
    tempAudioPath,
  ]);
  if (res.code !== 0 || !fs.existsSync(tempAudioPath)) {
    throw new Error(`FFmpeg audio extraction failed: ${res.stderr}`);
  }
}

async function muxCleanAudioOntoVideo(
  videoPath: string,
  cleanAudioPath: string,
  outputVideoPath: string
): Promise<void> {
  await fs.promises.mkdir(path.dirname(outputVideoPath), { recursive: true });
  const ffmpeg = resolveFfmpegPath();
  const res = await runBinary(ffmpeg, [
    "-y",
    "-i",
    videoPath,
    "-i",
    cleanAudioPath,
    "-c:v",
    "copy",
    "-map",
    "0:v:0",
    "-map",
    "1:a:0",
    "-c:a",
    "aac",
    "-b:a",
    "192k",
    "-shortest",
    outputVideoPath,
  ]);
  if (res.code !== 0 || !fs.existsSync(outputVideoPath)) {
    throw new Error(`FFmpeg audio mux failed: ${res.stderr}`);
  }
}

export interface GenerateVoiceoverOptions {
  text: string;
  voiceId?: string;
  modelId?: string;
  languageCode?: string;
  outputFormat?: ElevenLabs.TextToSpeechConvertRequestOutputFormat;
  stability?: number;
  similarityBoost?: number;
  style?: number;
  speed?: number;
  useSpeakerBoost?: boolean;
  applyTextNormalization?: "auto" | "on" | "off";
  previousText?: string;
  nextText?: string;
  outputName?: string;
  outputPath?: string;
}

export interface GeneratedAudioResult {
  outputPath: string;
  assetRef: string;
  durationSec: number;
  modelId: string;
  voiceId?: string;
}

export async function generateElevenlabsVoiceover(
  projectDir: string,
  opts: GenerateVoiceoverOptions
): Promise<GeneratedAudioResult> {
  const paths = resolveProjectPaths(projectDir);
  const client = await createElevenLabsClient(projectDir);
  const voiceId =
    opts.voiceId?.trim() ||
    process.env.ELEVENLABS_DEFAULT_VOICE_ID?.trim() ||
    DEFAULT_ELEVENLABS_VOICE_ID;
  const modelId = opts.modelId?.trim() || "eleven_v4";
  const filename = slugifyAudioFilename(
    opts.outputName ?? "voiceover",
    "voiceover",
    ".mp3"
  );
  const outputPath = opts.outputPath
    ? path.resolve(opts.outputPath)
    : path.join(paths.rootDir, "audio", filename);

  const isV4 = modelId === "eleven_v4" || modelId === "eleven_v4_turbo";
  const voiceSettings: ElevenLabs.VoiceSettings | undefined =
    opts.stability !== undefined ||
    opts.similarityBoost !== undefined ||
    (!isV4 &&
      (opts.style !== undefined ||
        opts.speed !== undefined ||
        opts.useSpeakerBoost !== undefined))
      ? {
          ...(opts.stability !== undefined ? { stability: opts.stability } : {}),
          ...(opts.similarityBoost !== undefined
            ? { similarityBoost: opts.similarityBoost }
            : {}),
          ...(!isV4 && opts.style !== undefined ? { style: opts.style } : {}),
          ...(!isV4 && opts.speed !== undefined ? { speed: opts.speed } : {}),
          ...(!isV4 && opts.useSpeakerBoost !== undefined
            ? { useSpeakerBoost: opts.useSpeakerBoost }
            : {}),
        }
      : undefined;

  const languageCode =
    modelId === "eleven_multilingual_v2" ? undefined : opts.languageCode;

  const audioStream = await client.textToSpeech.convert(voiceId, {
    text: opts.text,
    modelId,
    outputFormat: opts.outputFormat ?? "mp3_44100_128",
    languageCode,
    voiceSettings,
    applyTextNormalization: opts.applyTextNormalization,
    previousText: opts.previousText,
    nextText: opts.nextText,
  });

  await writeBinaryStreamToFile(audioStream, outputPath);
  const probe = await probeMedia(outputPath);

  return {
    outputPath,
    assetRef: formatAssetRef(paths.rootDir, outputPath),
    durationSec: Number(probe.durationSec.toFixed(3)),
    modelId,
    voiceId,
  };
}

export interface GenerateSfxOptions {
  text: string;
  modelId?: ElevenLabs.SfxModelId;
  durationSeconds?: number;
  promptInfluence?: number;
  loop?: boolean;
  outputFormat?: ElevenLabs.TextToSoundEffectsConvertRequestOutputFormat;
  outputName?: string;
  outputPath?: string;
}

export async function generateElevenlabsSfx(
  projectDir: string,
  opts: GenerateSfxOptions
): Promise<GeneratedAudioResult> {
  const paths = resolveProjectPaths(projectDir);
  const client = await createElevenLabsClient(projectDir);
  const modelId: ElevenLabs.SfxModelId =
    opts.modelId ?? "eleven_text_to_sound_v3";
  const filename = slugifyAudioFilename(
    opts.outputName ?? opts.text.slice(0, 32),
    "sfx",
    ".mp3"
  );
  const outputPath = opts.outputPath
    ? path.resolve(opts.outputPath)
    : path.join(paths.rootDir, "sfx", filename);

  const audioStream = await client.textToSoundEffects.convert({
    text: opts.text,
    modelId,
    durationSeconds: opts.durationSeconds,
    promptInfluence: opts.promptInfluence,
    loop: opts.loop,
    outputFormat: opts.outputFormat ?? "mp3_44100_128",
  });

  await writeBinaryStreamToFile(audioStream, outputPath);
  const probe = await probeMedia(outputPath);

  return {
    outputPath,
    assetRef: formatAssetRef(paths.rootDir, outputPath),
    durationSec: Number(probe.durationSec.toFixed(3)),
    modelId,
  };
}

export interface GenerateMusicOptions {
  prompt: string;
  musicLengthMs?: number;
  modelId?: ElevenLabs.MusicModelId;
  forceInstrumental?: boolean;
  outputFormat?: ElevenLabs.MusicComposeRequestOutputFormat;
  outputName?: string;
  outputPath?: string;
}

export async function generateElevenlabsMusic(
  projectDir: string,
  opts: GenerateMusicOptions
): Promise<GeneratedAudioResult> {
  const paths = resolveProjectPaths(projectDir);
  const client = await createElevenLabsClient(projectDir);
  const modelId: ElevenLabs.MusicModelId = opts.modelId ?? "music_v2_5";
  const filename = slugifyAudioFilename(
    opts.outputName ?? "music",
    "music",
    ".mp3"
  );
  const outputPath = opts.outputPath
    ? path.resolve(opts.outputPath)
    : path.join(paths.rootDir, "audio", filename);

  const audioStream = await client.music.compose({
    prompt: opts.prompt,
    musicLengthMs: opts.musicLengthMs,
    modelId,
    forceInstrumental: opts.forceInstrumental ?? true,
    outputFormat: opts.outputFormat ?? "auto",
  });

  await writeBinaryStreamToFile(audioStream, outputPath);
  const probe = await probeMedia(outputPath);

  return {
    outputPath,
    assetRef: formatAssetRef(paths.rootDir, outputPath),
    durationSec: Number(probe.durationSec.toFixed(3)),
    modelId,
  };
}

export interface IsolateVoiceOptions {
  inputPath: string;
  fileFormat?: "other" | "pcm_s16le_16";
  applyToVideo?: boolean;
  outputPath?: string;
  outputVideoPath?: string;
}

export interface IsolateVoiceResult {
  audioPath: string;
  assetRef: string;
  videoPath: string | null;
  durationSec: number;
}

async function withAudioForMedia<T>(
  projectDir: string,
  inputRef: string,
  tempPrefix: string,
  fn: (ctx: {
    resolvedInput: string;
    uploadPath: string;
    isVideo: boolean;
    stem: string;
  }) => Promise<T>
): Promise<T> {
  const paths = resolveProjectPaths(projectDir);
  const resolvedInput = resolveInputMediaPath(inputRef, projectDir);
  const stem = path.parse(resolvedInput).name;
  const isVideo = VIDEO_EXTS.has(path.extname(resolvedInput).toLowerCase());

  let uploadPath = resolvedInput;
  let tempAudioPath: string | null = null;
  if (isVideo) {
    tempAudioPath = path.join(
      paths.workDir,
      `${tempPrefix}_${stem}_${Date.now()}.mp3`
    );
    await extractMonoAudioForUpload(resolvedInput, tempAudioPath);
    uploadPath = tempAudioPath;
  }

  try {
    return await fn({ resolvedInput, uploadPath, isVideo, stem });
  } finally {
    if (tempAudioPath) {
      await fs.promises.rm(tempAudioPath, { force: true });
    }
  }
}

async function saveMediaAudioTransform(
  projectDir: string,
  opts: {
    inputPath: string;
    tempPrefix: string;
    audioOutPath: string;
    applyToVideo?: boolean;
    defaultVideoOutSubdir: string;
    outputVideoPath?: string;
    transform: (uploadPath: string) => Promise<unknown>;
  }
): Promise<IsolateVoiceResult> {
  const paths = resolveProjectPaths(projectDir);
  return withAudioForMedia(
    projectDir,
    opts.inputPath,
    opts.tempPrefix,
    async ({ resolvedInput, uploadPath, isVideo, stem }) => {
      const audioStream = await opts.transform(uploadPath);
      await writeBinaryStreamToFile(audioStream, opts.audioOutPath);

      let videoPath: string | null = null;
      if (opts.applyToVideo && isVideo) {
        const outVid = opts.outputVideoPath
          ? path.resolve(opts.outputVideoPath)
          : path.join(paths.workDir, opts.defaultVideoOutSubdir, `${stem}.mp4`);
        await muxCleanAudioOntoVideo(resolvedInput, opts.audioOutPath, outVid);
        videoPath = outVid;
      }

      const probe = await probeMedia(opts.audioOutPath);
      return {
        audioPath: opts.audioOutPath,
        assetRef: formatAssetRef(paths.rootDir, opts.audioOutPath),
        videoPath,
        durationSec: Number(probe.durationSec.toFixed(3)),
      };
    }
  );
}

export async function isolateElevenlabsVoice(
  projectDir: string,
  opts: IsolateVoiceOptions
): Promise<IsolateVoiceResult> {
  const paths = resolveProjectPaths(projectDir);
  const client = await createElevenLabsClient(projectDir);
  const resolvedInput = resolveInputMediaPath(opts.inputPath, projectDir);
  const stem = path.parse(resolvedInput).name;
  const audioOutPath = opts.outputPath
    ? path.resolve(opts.outputPath)
    : path.join(paths.rootDir, "audio", `${stem}_isolated.mp3`);

  return saveMediaAudioTransform(projectDir, {
    inputPath: resolvedInput,
    tempPrefix: "_isolate_src",
    audioOutPath,
    applyToVideo: opts.applyToVideo,
    defaultVideoOutSubdir: "isolated",
    outputVideoPath: opts.outputVideoPath,
    transform: (uploadPath) =>
      client.audioIsolation.convert({
        audio: fs.createReadStream(uploadPath),
        fileFormat: opts.fileFormat ?? "other",
      }),
  });
}

export interface ScribeWordToken {
  text: string;
  start?: number;
  end?: number;
  type: string;
  speakerId?: string;
}

export interface TranscriptCaptionOptions {
  maxWordsPerCaption?: number;
  maxCaptionDurationSec?: number;
  gapSplitSec?: number;
  rtl?: boolean;
}

/**
 * Convert ElevenLabs Scribe word-level tokens into Viedit `CaptionSegment[]`
 * with exact per-word timings and automatic RTL detection.
 */
export function transcriptWordsToCaptions(
  tokens: ScribeWordToken[],
  options?: TranscriptCaptionOptions
): CaptionSegment[] {
  const maxWords = Math.max(1, options?.maxWordsPerCaption ?? 6);
  const maxDur = Math.max(0.5, options?.maxCaptionDurationSec ?? 3.0);
  const gapSplit = Math.max(0.15, options?.gapSplitSec ?? 0.45);

  const spokenWords = tokens.filter(
    (t) =>
      t.type === "word" &&
      t.text.trim().length > 0 &&
      typeof t.start === "number" &&
      typeof t.end === "number"
  );
  if (spokenWords.length === 0) return [];

  const captions: CaptionSegment[] = [];
  let bucket: CaptionWord[] = [];
  let currentSpeaker: string | undefined;

  const flushBucket = () => {
    if (bucket.length === 0) return;
    const text = bucket.map((w) => w.text).join(" ").trim();
    const startSec = bucket[0].startSec;
    const endSec = Math.max(startSec + 0.1, bucket[bucket.length - 1].endSec);
    const rtl = options?.rtl ?? ARABIC_RE.test(text);
    captions.push({
      startSec: Number(startSec.toFixed(3)),
      endSec: Number(endSec.toFixed(3)),
      text,
      rtl,
      words: bucket,
    });
    bucket = [];
  };

  for (const tok of spokenWords) {
    const startSec = Number((tok.start ?? 0).toFixed(3));
    const endSec = Number(Math.max(startSec + 0.04, tok.end ?? startSec).toFixed(3));
    const cleanText = tok.text.trim();
    const prev = bucket[bucket.length - 1];

    const speakerChanged =
      bucket.length > 0 &&
      tok.speakerId !== undefined &&
      currentSpeaker !== undefined &&
      tok.speakerId !== currentSpeaker;
    const gapExceeded = prev ? startSec - prev.endSec > gapSplit : false;
    const durExceeded =
      bucket.length > 0 ? endSec - bucket[0].startSec > maxDur : false;
    const countExceeded = bucket.length >= maxWords;

    if (speakerChanged || gapExceeded || durExceeded || countExceeded) {
      flushBucket();
    }

    currentSpeaker = tok.speakerId;
    bucket.push({ text: cleanText, startSec, endSec });

    if (SENTENCE_END_RE.test(cleanText) || (CLAUSE_BREAK_RE.test(cleanText) && bucket.length >= 3)) {
      flushBucket();
    }
  }

  flushBucket();
  return captions;
}

export interface TranscribeAudioOptions {
  inputPath: string;
  modelId?: "scribe_v3" | "scribe_v2" | "scribe_v2_medical";
  languageCode?: string;
  secondaryLanguageCodes?: string[];
  diarize?: boolean;
  numSpeakers?: number;
  keyterms?: string[];
  noVerbatim?: boolean;
  tagAudioEvents?: boolean;
  maxWordsPerCaption?: number;
  maxCaptionDurationSec?: number;
  saveJsonPath?: string;
}

export interface TranscribeAudioResult {
  text: string;
  languageCode: string | null;
  languageProbability: number | null;
  audioDurationSec: number | null;
  wordsCount: number;
  captions: CaptionSegment[];
  transcriptPath: string;
}

export async function transcribeElevenlabsAudio(
  projectDir: string,
  opts: TranscribeAudioOptions
): Promise<TranscribeAudioResult> {
  const paths = resolveProjectPaths(projectDir);
  const client = await createElevenLabsClient(projectDir);

  return withAudioForMedia(
    projectDir,
    opts.inputPath,
    "_stt_src",
    async ({ uploadPath, stem }) => {
      const response = await client.speechToText.convert({
        file: fs.createReadStream(uploadPath),
        modelId: opts.modelId ?? "scribe_v3",
        languageCode: opts.languageCode,
        secondaryLanguageCodes: opts.secondaryLanguageCodes,
        timestampsGranularity: "word",
        diarize: opts.diarize,
        numSpeakers: opts.numSpeakers,
        keyterms: opts.keyterms,
        noVerbatim: opts.noVerbatim,
        tagAudioEvents: opts.tagAudioEvents,
      });

      const respAny = response as {
        text?: string;
        languageCode?: string | null;
        languageProbability?: number | null;
        audioDurationSecs?: number | null;
        words?: ScribeWordToken[];
        transcripts?: Array<{
          text?: string;
          languageCode?: string | null;
          languageProbability?: number | null;
          audioDurationSecs?: number | null;
          words?: ScribeWordToken[];
        }>;
      };
      const single =
        typeof respAny.text === "string"
          ? respAny
          : Array.isArray(respAny.transcripts)
            ? respAny.transcripts[0]
            : undefined;

      const text = single?.text ?? "";
      const rawWords = (single?.words ?? []) as ScribeWordToken[];
      const captions = transcriptWordsToCaptions(rawWords, {
        maxWordsPerCaption: opts.maxWordsPerCaption,
        maxCaptionDurationSec: opts.maxCaptionDurationSec,
      });

      const transcriptPath = opts.saveJsonPath
        ? path.resolve(opts.saveJsonPath)
        : path.join(paths.workDir, `${stem}_transcript.json`);
      await fs.promises.mkdir(path.dirname(transcriptPath), {
        recursive: true,
      });
      await fs.promises.writeFile(
        transcriptPath,
        JSON.stringify(
          {
            text,
            languageCode: single?.languageCode ?? null,
            languageProbability: single?.languageProbability ?? null,
            audioDurationSecs: single?.audioDurationSecs ?? null,
            captions,
            words: rawWords,
          },
          null,
          2
        ),
        "utf8"
      );

      return {
        text,
        languageCode: single?.languageCode ?? null,
        languageProbability: single?.languageProbability ?? null,
        audioDurationSec: single?.audioDurationSecs ?? null,
        wordsCount: rawWords.filter((w) => w.type === "word").length,
        captions,
        transcriptPath,
      };
    }
  );
}

export interface ChangeVoiceOptions {
  inputPath: string;
  voiceId?: string;
  modelId?: "eleven_multilingual_sts_v2" | "eleven_english_sts_v2";
  removeBackgroundNoise?: boolean;
  outputFormat?: ElevenLabs.SpeechToSpeechConvertRequestOutputFormat;
  applyToVideo?: boolean;
  outputName?: string;
  outputPath?: string;
  outputVideoPath?: string;
}

export async function changeElevenlabsVoice(
  projectDir: string,
  opts: ChangeVoiceOptions
): Promise<IsolateVoiceResult & { voiceId: string; modelId: string }> {
  const paths = resolveProjectPaths(projectDir);
  const client = await createElevenLabsClient(projectDir);
  const resolvedInput = resolveInputMediaPath(opts.inputPath, projectDir);
  const stem = path.parse(resolvedInput).name;
  const voiceId =
    opts.voiceId?.trim() ||
    process.env.ELEVENLABS_DEFAULT_VOICE_ID?.trim() ||
    DEFAULT_ELEVENLABS_VOICE_ID;
  const modelId = opts.modelId ?? "eleven_multilingual_sts_v2";

  const filename = slugifyAudioFilename(
    opts.outputName ?? `${stem}_revoiced`,
    "revoiced",
    ".mp3"
  );
  const audioOutPath = opts.outputPath
    ? path.resolve(opts.outputPath)
    : path.join(paths.rootDir, "audio", filename);

  const result = await saveMediaAudioTransform(projectDir, {
    inputPath: resolvedInput,
    tempPrefix: "_sts_src",
    audioOutPath,
    applyToVideo: opts.applyToVideo,
    defaultVideoOutSubdir: "revoiced",
    outputVideoPath: opts.outputVideoPath,
    transform: (uploadPath) =>
      client.speechToSpeech.convert(voiceId, {
        audio: fs.createReadStream(uploadPath),
        modelId,
        removeBackgroundNoise: opts.removeBackgroundNoise,
        outputFormat: opts.outputFormat ?? "mp3_44100_128",
      }),
  });

  return {
    ...result,
    voiceId,
    modelId,
  };
}

export interface ListVoicesOptions {
  search?: string;
  category?: string;
  voiceType?: string;
  pageSize?: number;
}

export async function listElevenlabsVoices(
  projectDir?: string,
  opts?: ListVoicesOptions
) {
  const client = await createElevenLabsClient(projectDir);
  const res = await client.voices.search({
    search: opts?.search,
    category: opts?.category,
    voiceType: opts?.voiceType,
    pageSize: opts?.pageSize ?? 30,
  });
  return {
    voices: res.voices.map((v) => ({
      voiceId: v.voiceId,
      name: v.name,
      category: v.category ?? null,
      labels: v.labels ?? {},
      previewUrl: v.previewUrl ?? null,
    })),
    hasMore: res.hasMore ?? false,
    totalCount: res.totalCount ?? res.voices.length,
  };
}
