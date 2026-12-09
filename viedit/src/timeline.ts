import type { EditPlan, TakeCut, TransitionConfig } from "./types.js";

export interface ScheduledCutItem {
  cut: TakeCut;
  index: number;
  startFrame: number;
  durationInFrames: number;
  incomingTransition?: TransitionConfig;
  incomingTransitionFrames: number;
}

export interface CutTimelineInfo {
  scheduledCuts: ScheduledCutItem[];
  totalCutFrames: number;
  transitionAtSecs: number[];
  speechIntervals: Array<{ startSec: number; endSec: number }>;
  ctaStartFrame: number;
  ctaDurationFrames: number;
  totalFrames: number;
}

export function computeCutTimeline(plan: EditPlan): CutTimelineInfo {
  const fps = plan.fps ?? 30;
  const rawDurations = plan.cuts.map((cut) => {
    const speed = cut.speed ?? 1;
    const rawSec = Math.max(0.05, (cut.endSec - cut.startSec) / speed);
    return Math.max(1, Math.round(rawSec * fps));
  });

  const scheduledCuts: ScheduledCutItem[] = [];
  const transitionAtSecs: number[] = [];
  let cursor = 0;

  for (let i = 0; i < plan.cuts.length; i++) {
    const cut = plan.cuts[i];
    const durationInFrames = rawDurations[i];
    let incomingTransition: TransitionConfig | undefined;
    let incomingTransitionFrames = 0;

    if (i > 0) {
      const cfg = cut.transition ?? plan.cutTransition;
      if (cfg && cfg.type !== "none") {
        const prevDur = rawDurations[i - 1];
        const maxSafe = Math.floor(Math.min(prevDur, durationInFrames) / 2);
        const requested = Math.max(1, Math.round(cfg.durationSec * fps));
        if (maxSafe >= 2) {
          incomingTransition = cfg;
          incomingTransitionFrames = Math.min(requested, maxSafe);
          cursor = Math.max(0, cursor - incomingTransitionFrames);
          const midFrame = cursor + Math.floor(incomingTransitionFrames / 2);
          transitionAtSecs.push(Number((midFrame / fps).toFixed(3)));
        }
      }
    }

    scheduledCuts.push({
      cut,
      index: i,
      startFrame: cursor,
      durationInFrames,
      incomingTransition,
      incomingTransitionFrames,
    });
    cursor += durationInFrames;
  }

  const totalCutFrames = cursor;
  const speechIntervals =
    scheduledCuts.length > 0
      ? scheduledCuts.map((item) => ({
          startSec: item.startFrame / fps,
          endSec: (item.startFrame + item.durationInFrames) / fps,
        }))
      : plan.captions.length > 0
        ? plan.captions.map((c) => ({
            startSec: c.startSec,
            endSec: c.endSec,
          }))
        : plan.voiceover?.durationSec
          ? [
              {
                startSec: plan.voiceover.startSec,
                endSec: plan.voiceover.startSec + plan.voiceover.durationSec,
              },
            ]
          : [];

  const maxOverlaySec = Math.max(
    0,
    ...plan.brolls.map((b) => b.endSec),
    ...plan.hyperframes.map((h) => h.endSec),
    ...plan.motionOverlays.map((m) => m.endSec),
    ...(plan.snippets ?? []).map((s) => s.endSec),
    ...plan.captions.map((c) => c.endSec),
    plan.voiceover?.durationSec
      ? plan.voiceover.startSec + plan.voiceover.durationSec
      : 0
  );
  const maxOverlayFrames = Math.round(maxOverlaySec * fps);
  const hasBaseContent = totalCutFrames > 0 || maxOverlayFrames > 0;
  const contentFrames = hasBaseContent
    ? Math.max(1, totalCutFrames, maxOverlayFrames)
    : 0;

  const ctaDurationFrames = plan.ctaEndCard
    ? Math.max(1, Math.round(plan.ctaEndCard.durationSec * fps))
    : 0;
  const ctaStartFrame = contentFrames;
  const totalFrames = Math.max(1, contentFrames + ctaDurationFrames);

  return {
    scheduledCuts,
    totalCutFrames,
    transitionAtSecs,
    speechIntervals,
    ctaStartFrame,
    ctaDurationFrames,
    totalFrames,
  };
}

export function computeTotalFrames(plan: EditPlan): number {
  return computeCutTimeline(plan).totalFrames;
}
