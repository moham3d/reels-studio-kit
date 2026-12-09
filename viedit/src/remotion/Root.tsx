import React from "react";
import { Composition } from "remotion";
import type { EditPlan } from "../types.js";
import {
  VieditComposition,
  type VieditCompositionProps,
} from "./Composition.js";
import { computeCutTimeline } from "./timeline.js";

const DEFAULT_PLAN: EditPlan = {
  width: 1080,
  height: 1920,
  fps: 30,
  backgroundColor: "#000000",
  colorPreset: "none",
  normalizeAudio: true,
  cameraMotion: "none",
  videoEffect: "none",
  cuts: [{ clip: "sample.mp4", startSec: 0, endSec: 5, volume: 1, speed: 1 }],
  brolls: [],
  hyperframes: [],
  motionOverlays: [],
  snippets: [],
  captions: [],
  sfx: [],
};

export function computeTotalFrames(plan: EditPlan): number {
  return computeCutTimeline(plan).totalFrames;
}

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="VieditMain"
      component={
        VieditComposition as unknown as React.ComponentType<
          Record<string, unknown>
        >
      }
      durationInFrames={150}
      fps={30}
      width={1080}
      height={1920}
      defaultProps={
        {
          plan: DEFAULT_PLAN,
          resolvedClips: {},
          resolvedBrolls: {},
          resolvedHyperframes: {},
          resolvedSfx: [],
          resolvedVoiceover: null,
          fontUrls: {},
        } satisfies VieditCompositionProps
      }
      calculateMetadata={({ props }) => {
        const typed = props as unknown as VieditCompositionProps;
        const plan = typed.plan ?? DEFAULT_PLAN;
        return {
          durationInFrames: computeTotalFrames(plan),
          fps: plan.fps,
          width: plan.width,
          height: plan.height,
        };
      }}
    />
  );
};
