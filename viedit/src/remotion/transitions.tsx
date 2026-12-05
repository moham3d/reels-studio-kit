import React from "react";
import { AbsoluteFill, interpolate } from "remotion";
import {
  linearTiming,
  springTiming,
  type TransitionPresentation,
  type TransitionPresentationComponentProps,
  type TransitionTiming,
} from "@remotion/transitions";
import { clockWipe } from "@remotion/transitions/clock-wipe";
import { cube } from "@remotion/transitions/cube";
import { fade } from "@remotion/transitions/fade";
import { flip } from "@remotion/transitions/flip";
import { iris } from "@remotion/transitions/iris";
import { none } from "@remotion/transitions/none";
import { pushCut } from "@remotion/transitions/push-cut";
import { slide } from "@remotion/transitions/slide";
import { wipe } from "@remotion/transitions/wipe";
import type { CutTransitionType, TransitionConfig } from "../types.js";

const WhipBlurComponent: React.FC<
  TransitionPresentationComponentProps<Record<string, unknown>>
> = ({ children, presentationDirection, presentationProgress }) => {
  const isEntering = presentationDirection === "entering";
  const tx = isEntering
    ? interpolate(presentationProgress, [0, 1], [100, 0])
    : interpolate(presentationProgress, [0, 1], [0, -100]);
  const blurPx = Math.sin(presentationProgress * Math.PI) * 18;
  const scale = isEntering
    ? interpolate(presentationProgress, [0, 1], [1.06, 1])
    : interpolate(presentationProgress, [0, 1], [1, 0.96]);

  return (
    <AbsoluteFill
      style={{
        transform: `translateX(${tx.toFixed(2)}%) scale(${scale.toFixed(4)})`,
        filter: blurPx > 0.25 ? `blur(${blurPx.toFixed(2)}px)` : "none",
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

const ZoomCrossfadeComponent: React.FC<
  TransitionPresentationComponentProps<Record<string, unknown>>
> = ({ children, presentationDirection, presentationProgress }) => {
  const isEntering = presentationDirection === "entering";
  const scale = isEntering
    ? interpolate(presentationProgress, [0, 1], [1.18, 1])
    : interpolate(presentationProgress, [0, 1], [1, 0.9]);
  const opacity = isEntering
    ? interpolate(presentationProgress, [0, 1], [0, 1])
    : interpolate(presentationProgress, [0, 1], [1, 0]);
  const blurPx = Math.sin(presentationProgress * Math.PI) * 6;

  return (
    <AbsoluteFill
      style={{
        opacity,
        transform: `scale(${scale.toFixed(4)})`,
        filter: blurPx > 0.2 ? `blur(${blurPx.toFixed(2)}px)` : "none",
      }}
    >
      {children}
    </AbsoluteFill>
  );
};

const FlashCutComponent: React.FC<
  TransitionPresentationComponentProps<Record<string, unknown>>
> = ({ children, presentationDirection, presentationProgress }) => {
  const isEntering = presentationDirection === "entering";
  const showEntering = presentationProgress >= 0.5;
  const visible = isEntering ? showEntering : !showEntering;
  const flashOpacity = Math.pow(Math.sin(presentationProgress * Math.PI), 2) * 0.9;

  return (
    <AbsoluteFill style={{ opacity: visible ? 1 : 0 }}>
      {children}
      {isEntering && flashOpacity > 0.02 ? (
        <AbsoluteFill
          style={{
            background:
              "radial-gradient(circle at 50% 50%, rgba(255,255,255,1) 0%, rgba(250,204,21,0.65) 100%)",
            opacity: flashOpacity,
            pointerEvents: "none",
          }}
        />
      ) : null}
    </AbsoluteFill>
  );
};

export function resolveTransitionTiming(
  config: TransitionConfig,
  durationInFrames: number
): TransitionTiming {
  if (config.timing === "linear") {
    return linearTiming({ durationInFrames });
  }
  return springTiming({
    config: { damping: 18, stiffness: 220, mass: 0.75 },
    durationInFrames,
  });
}

const asPresentation = <T extends Record<string, unknown>>(
  p: TransitionPresentation<T>
): TransitionPresentation<Record<string, unknown>> =>
  p as unknown as TransitionPresentation<Record<string, unknown>>;

export function resolveTransitionPresentation(
  type: CutTransitionType,
  width: number,
  height: number
): TransitionPresentation<Record<string, unknown>> {
  const map: Record<
    CutTransitionType,
    () => TransitionPresentation<Record<string, unknown>>
  > = {
    none: () => asPresentation(none()),
    fade: () => asPresentation(fade()),
    "slide-left": () => asPresentation(slide({ direction: "from-right" })),
    "slide-right": () => asPresentation(slide({ direction: "from-left" })),
    "slide-up": () => asPresentation(slide({ direction: "from-bottom" })),
    "slide-down": () => asPresentation(slide({ direction: "from-top" })),
    "wipe-left": () => asPresentation(wipe({ direction: "from-right" })),
    "wipe-right": () => asPresentation(wipe({ direction: "from-left" })),
    "wipe-up": () => asPresentation(wipe({ direction: "from-bottom" })),
    "wipe-down": () => asPresentation(wipe({ direction: "from-top" })),
    "flip-left": () => asPresentation(flip({ direction: "from-right" })),
    "flip-right": () => asPresentation(flip({ direction: "from-left" })),
    "cube-left": () => asPresentation(cube({ direction: "from-right" })),
    "cube-right": () => asPresentation(cube({ direction: "from-left" })),
    "clock-wipe": () => asPresentation(clockWipe({ width, height })),
    iris: () => asPresentation(iris({ width, height })),
    "push-cut": () =>
      asPresentation(
        pushCut({
          flashColor: "#FFFFFF",
          flashOpacity: 0.25,
          flashFrames: 2,
        })
      ),
    "whip-blur": () => ({
      component: WhipBlurComponent,
      props: {},
    }),
    "zoom-crossfade": () => ({
      component: ZoomCrossfadeComponent,
      props: {},
    }),
    "flash-cut": () => ({
      component: FlashCutComponent,
      props: {},
    }),
  };

  return (map[type] ?? map.none)();
}
