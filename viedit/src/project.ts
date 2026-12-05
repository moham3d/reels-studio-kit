import fs from "node:fs";
import path from "node:path";
import {
  classifySpeechSegments,
  concatMp3Segments,
  detectSafeHookPlacement,
  detectSpeechSegments,
  extractAudioSegmentMp3,
  extractCutVerificationSheet,
  extractSpeechContactSheets,
  extractThumbnail,
  inspectFrameSubject,
  MIN_SUBSTANTIVE_TAKE_SEC,
  normalizeClipAudio,
  probeMedia,
  type HookPlacementSuggestion,
} from "./ffmpeg.js";
import {
  EditPlanSchema,
  type BrollAsset,
  type ClipMetadata,
  type CutVerificationItem,
  type CutVerificationReport,
  type EditPlan,
  type HybridPackReport,
  type ProjectPaths,
  type ProjectPrepReport,
  type TakeCut,
} from "./types.js";

const VIDEO_EXTS = new Set([".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"]);
const IMAGE_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp"]);

export function resolveProjectPaths(projectDir: string): ProjectPaths {
  const rootDir = path.resolve(projectDir);
  const workDir = path.join(rootDir, "work");
  const outputDir = path.join(rootDir, "output");
  return {
    rootDir,
    clipsDir: path.join(rootDir, "clips"),
    brollsDir: path.join(rootDir, "brolls"),
    scriptPath: path.join(rootDir, "script.txt"),
    workDir,
    overlaysDir: path.join(workDir, "overlays"),
    hyperframesDir: path.join(workDir, "hyperframes"),
    thumbsDir: path.join(workDir, "thumbs"),
    normalizedDir: path.join(workDir, "normalized"),
    editPlanPath: path.join(workDir, "edit_plan.json"),
    prepJsonPath: path.join(workDir, "prep.json"),
    hybridAudioPath: path.join(workDir, "hybrid_speech.mp3"),
    outputDir,
    outputVideoPath: path.join(outputDir, "final.mp4"),
  };
}

async function listFilesByExt(
  dir: string,
  allowedExts: Set<string>
): Promise<string[]> {
  if (!fs.existsSync(dir)) return [];
  const entries = await fs.promises.readdir(dir, { withFileTypes: true });
  return entries
    .filter((e) => e.isFile() && allowedExts.has(path.extname(e.name).toLowerCase()))
    .map((e) => path.join(dir, e.name))
    .sort((a, b) => a.localeCompare(b));
}

export async function discoverRawClips(paths: ProjectPaths): Promise<string[]> {
  const inClipsDir = await listFilesByExt(paths.clipsDir, VIDEO_EXTS);
  if (inClipsDir.length > 0) return inClipsDir;
  return listFilesByExt(paths.rootDir, VIDEO_EXTS);
}

export async function indexBrolls(brollsDir: string): Promise<BrollAsset[]> {
  const allExts = new Set([...VIDEO_EXTS, ...IMAGE_EXTS]);
  const files = await listFilesByExt(brollsDir, allExts);
  const assets: BrollAsset[] = [];

  for (const filePath of files) {
    const ext = path.extname(filePath).toLowerCase();
    const kind = VIDEO_EXTS.has(ext) ? "video" : "image";
    const probe = await probeMedia(filePath);
    assets.push({
      filename: path.basename(filePath),
      path: filePath,
      kind,
      durationSec: kind === "video" ? probe.durationSec : undefined,
      width: probe.width,
      height: probe.height,
    });
  }

  return assets;
}

export async function prepareProject(
  projectDir: string,
  options?: { normalizeAudio?: boolean }
): Promise<ProjectPrepReport> {
  const paths = resolveProjectPaths(projectDir);
  await fs.promises.mkdir(paths.workDir, { recursive: true });
  await fs.promises.mkdir(paths.outputDir, { recursive: true });

  const clipFiles = await discoverRawClips(paths);
  if (clipFiles.length === 0) {
    throw new Error(
      `No video clips found in ${paths.clipsDir} or ${paths.rootDir}`
    );
  }

  const clips: ClipMetadata[] = [];
  let totalSpeechSec = 0;

  for (const clipPath of clipFiles) {
    const probe = await probeMedia(clipPath);
    const rawSegments = probe.hasAudio
      ? await detectSpeechSegments(clipPath, probe.durationSec)
      : [{ startSec: 0, endSec: probe.durationSec }];
    const speechSegments = classifySpeechSegments(rawSegments);

    for (const seg of speechSegments) {
      totalSpeechSec += Math.max(0, seg.endSec - seg.startSec);
    }

    let finalClipPath = clipPath;
    if (options?.normalizeAudio && probe.hasAudio) {
      const normalizedPath = path.join(
        paths.normalizedDir,
        path.basename(clipPath)
      );
      await normalizeClipAudio(clipPath, normalizedPath);
      finalClipPath = normalizedPath;
    }

    clips.push({
      filename: path.basename(clipPath),
      path: finalClipPath,
      durationSec: probe.durationSec,
      width: probe.width,
      height: probe.height,
      fps: probe.fps,
      hasAudio: probe.hasAudio,
      speechSegments,
    });
  }

  const brolls = await indexBrolls(paths.brollsDir);
  const scriptText = fs.existsSync(paths.scriptPath)
    ? await fs.promises.readFile(paths.scriptPath, "utf8")
    : null;

  const report: ProjectPrepReport = {
    projectDir: paths.rootDir,
    clips,
    brolls,
    scriptText,
    totalSpeechSec: Number(totalSpeechSec.toFixed(2)),
  };

  await fs.promises.writeFile(
    paths.prepJsonPath,
    JSON.stringify(report, null, 2),
    "utf8"
  );

  return report;
}

export async function prepareHybridPack(
  projectDir: string
): Promise<HybridPackReport> {
  const paths = resolveProjectPaths(projectDir);
  const prep = await prepareProject(projectDir, { normalizeAudio: false });

  const tempAudioDir = path.join(paths.workDir, "hybrid_segments");
  await fs.promises.mkdir(tempAudioDir, { recursive: true });
  await fs.promises.mkdir(paths.thumbsDir, { recursive: true });

  const segmentMp3s: string[] = [];
  const thumbnails: string[] = [];
  const contactSheets: string[] = [];
  let hookPlacement: HookPlacementSuggestion | undefined;

  for (const clip of prep.clips) {
    const stem = path.parse(clip.filename).name;
    const midpoint = clip.durationSec / 2;
    const thumbPath = path.join(paths.thumbsDir, `${stem}.jpg`);
    await extractThumbnail(clip.path, midpoint, thumbPath);
    thumbnails.push(thumbPath);

    if (clip.speechSegments.length > 0) {
      for (const seg of clip.speechSegments) {
        if (seg.usable === false) continue;
        const mid = (seg.startSec + seg.endSec) / 2;
        const metrics = await inspectFrameSubject(clip.path, mid);
        seg.subjectScore = metrics.subjectScore;
        seg.upperFaceScore = metrics.upperCenterScore;
        if (metrics.isOffCamera) {
          seg.usable = false;
          seg.skipReason = "no_subject";
        } else if (metrics.headDownRisk) {
          seg.usable = false;
          seg.skipReason = "head_down_or_reading";
        }
      }

      // Recompute cluster endings only across usable acting candidates
      const usableIdxs = clip.speechSegments
        .map((s, idx) => (s.usable !== false ? idx : -1))
        .filter((idx) => idx >= 0);
      for (const s of clip.speechSegments) {
        s.isLastInCluster = false;
      }
      for (let i = 0; i < usableIdxs.length; i++) {
        const curr = usableIdxs[i];
        const next = usableIdxs[i + 1];
        if (
          next === undefined ||
          clip.speechSegments[next].startSec - clip.speechSegments[curr].endSec > 2.25
        ) {
          clip.speechSegments[curr].isLastInCluster = true;
        }
      }

      const sheets = await extractSpeechContactSheets(
        clip.path,
        clip.speechSegments,
        paths.thumbsDir,
        stem
      );
      contactSheets.push(...sheets);
    }

    if (!hookPlacement) {
      const firstUsable = clip.speechSegments.find((s) => s.usable !== false);
      const hookTime = firstUsable?.startSec ?? clip.speechSegments[0]?.startSec ?? midpoint;
      hookPlacement = await detectSafeHookPlacement(clip.path, hookTime);
    }

    if (!clip.hasAudio) continue;

    for (let idx = 0; idx < clip.speechSegments.length; idx++) {
      const seg = clip.speechSegments[idx];
      const segPath = path.join(tempAudioDir, `${stem}_seg${idx}.mp3`);
      await extractAudioSegmentMp3(clip.path, seg.startSec, seg.endSec, segPath);
      segmentMp3s.push(segPath);
    }
  }

  if (segmentMp3s.length > 0) {
    await concatMp3Segments(segmentMp3s, paths.hybridAudioPath);
  }
  await fs.promises.rm(tempAudioDir, { recursive: true, force: true });

  await fs.promises.writeFile(
    paths.prepJsonPath,
    JSON.stringify(prep, null, 2),
    "utf8"
  );

  return {
    prep,
    hybridAudioPath: paths.hybridAudioPath,
    thumbnails,
    contactSheets,
    hookPlacement,
  };
}

function resolveCutClipFile(clipRef: string, paths: ProjectPaths): string | null {
  if (path.isAbsolute(clipRef) && fs.existsSync(clipRef)) return clipRef;
  const inClips = path.join(paths.clipsDir, clipRef);
  if (fs.existsSync(inClips)) return inClips;
  const inRoot = path.join(paths.rootDir, clipRef);
  if (fs.existsSync(inRoot)) return inRoot;
  return null;
}

/**
 * Inspect every planned cut across 3 points (start, mid, end), verify duration
 * and on-camera subject presence, warn on multi-take earlier-cluster segments,
 * and render work/thumbs/verify_cuts.jpg with zoomed upper-body frames.
 */
export async function verifyProjectCuts(
  projectDir: string,
  cuts: TakeCut[]
): Promise<CutVerificationReport> {
  const paths = resolveProjectPaths(projectDir);
  let prep: ProjectPrepReport | null = null;
  if (fs.existsSync(paths.prepJsonPath)) {
    try {
      prep = JSON.parse(
        await fs.promises.readFile(paths.prepJsonPath, "utf8")
      ) as ProjectPrepReport;
    } catch {
      prep = null;
    }
  }

  const resolvedRows: Array<{ clipPath: string; startSec: number; endSec: number }> = [];
  const itemResults: CutVerificationItem[] = [];
  const allErrors: string[] = [];
  const allWarnings: string[] = [];

  for (let i = 0; i < cuts.length; i++) {
    const cut = cuts[i];
    const durationSec = Number(Math.max(0, cut.endSec - cut.startSec).toFixed(3));
    const errors: string[] = [];
    const warnings: string[] = [];
    let minSubjectScore = 1;
    let minUpperFaceScore = 1;

    if (cut.endSec <= cut.startSec) {
      errors.push(`Cut #${i + 1}: endSec (${cut.endSec}) must exceed startSec (${cut.startSec}).`);
    } else if (durationSec < MIN_SUBSTANTIVE_TAKE_SEC && !cut.allowShortFragment) {
      errors.push(
        `Cut #${i + 1} (${durationSec}s) is shorter than ${MIN_SUBSTANTIVE_TAKE_SEC}s (likely a stumble/cue). Set allowShortFragment: true if intentional.`
      );
    }

    const clipPath = resolveCutClipFile(cut.clip, paths);
    if (!clipPath) {
      errors.push(`Cut #${i + 1}: clip "${cut.clip}" not found in clips/ or project root.`);
    } else {
      resolvedRows.push({ clipPath, startSec: cut.startSec, endSec: cut.endSec });
      const pad = Math.min(0.15, Math.max(0.05, durationSec * 0.15));
      const sampleTimes = [
        cut.startSec + pad,
        (cut.startSec + cut.endSec) / 2,
        Math.max(cut.startSec + pad, cut.endSec - pad),
      ];
      for (const t of sampleTimes) {
        const m = await inspectFrameSubject(clipPath, t);
        minSubjectScore = Math.min(minSubjectScore, m.subjectScore);
        minUpperFaceScore = Math.min(minUpperFaceScore, m.upperCenterScore);
        if (m.isOffCamera && !cut.allowOffCamera) {
          errors.push(
            `Cut #${i + 1} has no visible speaker at ${t.toFixed(2)}s (subjectScore=${m.subjectScore}). Set allowOffCamera: true if intentional.`
          );
          break;
        }
        if (m.headDownRisk) {
          const msg = `Cut #${i + 1} at ${t.toFixed(2)}s shows lowered head / reading posture risk (upper=${m.upperCenterScore}, mid=${m.midCenterScore}).`;
          if (!cut.performanceConfirmed) {
            errors.push(`${msg} Visually verify in verify_cuts.jpg and confirm performanceConfirmed: true only if actually acting.`);
          } else {
            warnings.push(msg);
          }
          break;
        }
      }
    }

    if (prep) {
      const clipPrep = prep.clips.find(
        (c) => c.filename === path.basename(cut.clip) || c.path === cut.clip
      );
      if (clipPrep) {
        const segments = clipPrep.speechSegments.some(
          (s) => s.isLastInCluster === undefined
        )
          ? classifySpeechSegments(clipPrep.speechSegments)
          : clipPrep.speechSegments;
        const overlapping = segments.filter(
          (s) => Math.min(cut.endSec, s.endSec) > Math.max(cut.startSec, s.startSec)
        );
        if (overlapping.some((s) => s.skipReason === "head_down_or_reading") && !cut.performanceConfirmed) {
          errors.push(
            `Cut #${i + 1} overlaps a segment flagged as head_down_or_reading in prep.json.`
          );
        }
        if (
          overlapping.length > 0 &&
          overlapping.every((s) => s.usable !== false && s.isLastInCluster === false)
        ) {
          warnings.push(
            `Cut #${i + 1} (${cut.startSec.toFixed(1)}-${cut.endSec.toFixed(1)}s) is an earlier take in a multi-take cluster (often phone/script reading before the final acted take). Confirm in verify_cuts.jpg.`
          );
        }
      }
    }

    allErrors.push(...errors);
    allWarnings.push(...warnings);
    itemResults.push({
      index: i + 1,
      clip: cut.clip,
      startSec: cut.startSec,
      endSec: cut.endSec,
      durationSec,
      ok: errors.length === 0,
      errors,
      warnings,
      minSubjectScore: Number(minSubjectScore.toFixed(4)),
      minUpperFaceScore: Number(minUpperFaceScore.toFixed(4)),
    });
  }

  const verifySheetPath =
    resolvedRows.length > 0
      ? await extractCutVerificationSheet(
          resolvedRows,
          path.join(paths.thumbsDir, "verify_cuts.jpg")
        )
      : null;

  return {
    ok: allErrors.length === 0,
    verifySheetPath,
    errors: allErrors,
    warnings: allWarnings,
    cuts: itemResults,
  };
}

const CJK_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;

/**
 * Compute minimum comfortable on-screen reading duration in seconds
 * (adapted from lemo-opuscar readcheck: CJK/4.5 + other non-space/15 + 1.0s pad).
 */
export function computeMinReadableSec(
  text: string,
  options?: { padSec?: number; minSec?: number }
): number {
  let cjk = 0;
  let other = 0;
  for (const ch of text) {
    if (/\s/.test(ch)) continue;
    if (CJK_RE.test(ch)) cjk++;
    else other++;
  }
  const padSec = options?.padSec ?? 1.0;
  const minSec = options?.minSec ?? 1.2;
  if (cjk === 0 && other === 0) return minSec;
  return Number(Math.max(minSec, cjk / 4.5 + other / 15 + padSec).toFixed(2));
}

export function checkPlanReadability(plan: EditPlan): string[] {
  const warnings: string[] = [];
  plan.captions.forEach((c, idx) => {
    const dur = c.endSec - c.startSec;
    const minNeeded = computeMinReadableSec(c.text, { padSec: 0.4, minSec: 0.8 });
    if (dur < minNeeded * 0.75) {
      warnings.push(
        `Caption #${idx + 1} (${dur.toFixed(2)}s) may flash too fast for "${c.text.slice(0, 28)}" (recommended >= ${minNeeded}s).`
      );
    }
  });
  return warnings;
}

export async function saveEditPlan(
  projectDir: string,
  rawPlan: unknown,
  options?: { strict?: boolean }
): Promise<{
  editPlanPath: string;
  plan: EditPlan;
  verification?: CutVerificationReport;
  readabilityWarnings: string[];
}> {
  const paths = resolveProjectPaths(projectDir);
  await fs.promises.mkdir(paths.workDir, { recursive: true });

  const plan = EditPlanSchema.parse(rawPlan);
  const rawClips = await discoverRawClips(paths);
  const shouldVerify =
    plan.cuts.length > 0 && (options?.strict ?? rawClips.length > 0);

  let verification: CutVerificationReport | undefined;
  if (shouldVerify) {
    verification = await verifyProjectCuts(projectDir, plan.cuts);
    const unconfirmed = plan.cuts
      .map((c, idx) => (!plan.cutsVerified && !c.performanceConfirmed ? idx + 1 : null))
      .filter((n): n is number => n !== null);

    if (!verification.ok || unconfirmed.length > 0) {
      const reasons: string[] = [...verification.errors];
      if (unconfirmed.length > 0) {
        reasons.push(
          `Acting verification missing for cut(s) #${unconfirmed.join(", #")}: visually inspect ${verification.verifySheetPath ?? "work/thumbs/verify_cuts.jpg"} (zoomed upper-body START | ZOOM | END) to confirm the actor is performing on-camera with eye contact (NOT holding a phone, reading a script, or rehearsing), then set performanceConfirmed: true on each verified cut or cutsVerified: true on the plan.`
        );
      }
      if (verification.warnings.length > 0) {
        reasons.push(`Warnings: ${verification.warnings.join(" | ")}`);
      }
      throw new Error(`Strict cut verification blocked saveEditPlan:\n- ${reasons.join("\n- ")}`);
    }
  }

  const readabilityWarnings = checkPlanReadability(plan);

  await fs.promises.writeFile(
    paths.editPlanPath,
    JSON.stringify(plan, null, 2),
    "utf8"
  );

  return { editPlanPath: paths.editPlanPath, plan, verification, readabilityWarnings };
}

export async function loadEditPlan(projectDir: string): Promise<EditPlan> {
  const paths = resolveProjectPaths(projectDir);
  if (!fs.existsSync(paths.editPlanPath)) {
    throw new Error(`EditPlan not found at ${paths.editPlanPath}`);
  }
  const raw = JSON.parse(await fs.promises.readFile(paths.editPlanPath, "utf8"));
  return EditPlanSchema.parse(raw);
}
