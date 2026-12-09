import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  OffthreadVideo,
  Sequence,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Video as MediaVideo } from "@remotion/media";
import { TransitionSeries } from "@remotion/transitions";
import type {
  CameraMotionType,
  ColorPreset,
  EditPlan,
  TakeCut,
  VideoEffectType,
} from "../types.js";
import { Captions, resolveFontFamily } from "./Captions.js";
import { MotionOverlayRenderer } from "./MotionTemplates.js";
import { SnippetStageAdapter } from "./snippets/SnippetStageAdapter.js";
import {
  BrandBadgeOverlay,
  buildVideoEffects,
  computeCameraMotionStyle,
  CtaEndCardScene,
  ProgressBarOverlay,
  QrSvgCode,
  VisualEffectsLayer,
} from "./effects.js";
import { computeCutTimeline } from "./timeline.js";
import {
  resolveTransitionPresentation,
  resolveTransitionTiming,
} from "./transitions.js";

export interface ResolvedSfx {
  url: string;
  atSec: number;
  volume: number;
}

export interface VieditCompositionProps {
  plan: EditPlan;
  resolvedClips: Record<string, string>;
  resolvedBrolls: Record<string, string>;
  resolvedHyperframes: Record<string, string>;
  resolvedSfx?: ResolvedSfx[];
  resolvedVoiceover?: {
    url: string;
    startSec: number;
    volume: number;
  } | null;
  resolvedAudioTrack?: {
    url: string;
    startSec: number;
    volume: number;
    duckDuringSpeech?: boolean;
    duckVolume?: number;
  } | null;
  fontUrls?: Record<string, string>;
}

const COLOR_FILTERS: Record<ColorPreset, string> = {
  none: "none",
  clean: "contrast(1.06) saturate(1.08) brightness(1.02)",
  warm: "sepia(0.12) saturate(1.12) brightness(1.03)",
  cinematic: "contrast(1.14) saturate(0.94) brightness(0.98)",
  crisp: "contrast(1.18) saturate(1.05)",
  bw: "grayscale(1) contrast(1.22)",
  vibrant: "contrast(1.10) saturate(1.28) brightness(1.03)",
  moody: "contrast(1.20) saturate(0.82) brightness(0.92)",
  "teal-orange": "contrast(1.14) saturate(1.18) hue-rotate(-6deg)",
  vintage: "sepia(0.24) contrast(0.95) saturate(0.88) brightness(1.02)",
};

const IMAGE_EXTS = [".png", ".jpg", ".jpeg", ".webp"];

function isImagePath(p: string): boolean {
  const lower = p.toLowerCase();
  return IMAGE_EXTS.some((ext) => lower.endsWith(ext));
}

const CutVideoLayer: React.FC<{
  cut: TakeCut;
  src: string;
  index: number;
  durationInFrames: number;
  motion: CameraMotionType;
  videoEffect: VideoEffectType;
}> = ({ cut, src, index, durationInFrames, motion, videoEffect }) => {
  const localFrame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const motionStyle = computeCameraMotionStyle(
    motion,
    localFrame,
    durationInFrames,
    fps,
    `cut-${index}`
  );

  const startFrame = Math.round(cut.startSec * fps);
  const endFrame = Math.round(cut.endSec * fps);

  if (videoEffect !== "none") {
    const effects = buildVideoEffects(videoEffect, localFrame, fps);
    return (
      <AbsoluteFill style={{ overflow: "hidden" }}>
        <AbsoluteFill style={motionStyle}>
          <MediaVideo
            src={src}
            trimBefore={startFrame}
            trimAfter={endFrame}
            playbackRate={cut.speed}
            volume={cut.volume}
            objectFit="cover"
            effects={effects}
            style={{ width: "100%", height: "100%" }}
          />
        </AbsoluteFill>
      </AbsoluteFill>
    );
  }

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill style={motionStyle}>
        <OffthreadVideo
          src={src}
          startFrom={startFrame}
          endAt={endFrame}
          playbackRate={cut.speed}
          volume={cut.volume}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
          }}
        />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

export const VieditComposition: React.FC<VieditCompositionProps> = ({
  plan,
  resolvedClips,
  resolvedBrolls,
  resolvedHyperframes,
  resolvedSfx = [],
  resolvedVoiceover = null,
  resolvedAudioTrack = null,
  fontUrls = {},
}) => {
  const { fps, width, height } = useVideoConfig();
  const timeline = computeCutTimeline(plan);
  const filterCss = COLOR_FILTERS[plan.colorPreset] ?? "none";

  const hasAnyTransition = timeline.scheduledCuts.some(
    (item) => item.incomingTransitionFrames > 0
  );

  const computeAudioTrackVolume = (frame: number): number => {
    if (!resolvedAudioTrack) return 0;
    const base = resolvedAudioTrack.volume;
    if (!resolvedAudioTrack.duckDuringSpeech || timeline.speechIntervals.length === 0) {
      return base;
    }
    const nowSec = frame / fps;
    const rampSec = 0.2;
    const duckRatio = resolvedAudioTrack.duckVolume ?? 0.18;
    const isSpeaking = timeline.speechIntervals.some(
      (iv) => nowSec >= iv.startSec - rampSec && nowSec <= iv.endSec + rampSec
    );
    return isSpeaking ? base * duckRatio : base;
  };

  const renderMotionLayer = (
    layer: "background" | "below-captions" | "above-captions"
  ) =>
    plan.motionOverlays
      .filter((m) => (m.layer ?? "below-captions") === layer)
      .map((mo, idx) => {
        const from = Math.max(0, Math.round(mo.startSec * fps));
        const durationInFrames = Math.max(
          1,
          Math.round((mo.endSec - mo.startSec) * fps)
        );
        return (
          <Sequence
            key={`motion-${layer}-${idx}-${mo.template}`}
            from={from}
            durationInFrames={durationInFrames}
          >
            <MotionOverlayRenderer
              overlay={mo}
              fontFamily={resolveFontFamily(mo.font ?? plan.captionStyle?.font ?? "cairo")}
            />
          </Sequence>
        );
      });

  const renderSnippetLayer = (
    layer: "background" | "below-captions" | "above-captions"
  ) =>
    (plan.snippets ?? [])
      .filter((sn) => (sn.layer ?? "below-captions") === layer)
      .map((sn, idx) => {
        const from = Math.max(0, Math.round(sn.startSec * fps));
        const durationInFrames = Math.max(
          1,
          Math.round((sn.endSec - sn.startSec) * fps)
        );
        return (
          <Sequence
            key={`snippet-${layer}-${idx}-${sn.snippetId}`}
            from={from}
            durationInFrames={durationInFrames}
          >
            <SnippetStageAdapter
              snippet={sn}
              fontFamily={resolveFontFamily(
                sn.font ?? plan.captionStyle?.font ?? "tajawal"
              )}
            />
          </Sequence>
        );
      });

  return (
    <AbsoluteFill style={{ background: plan.backgroundColor ?? "#000000" }}>
      {/* Native Remotion motion templates & modular snippets (background layer) */}
      {renderMotionLayer("background")}
      {renderSnippetLayer("background")}

      {/* Main talking-head cuts (supports @remotion/transitions & camera motion) */}
      {timeline.scheduledCuts.length > 0 ? (
        <AbsoluteFill style={{ filter: filterCss }}>
          {hasAnyTransition ? (
            <TransitionSeries>
              {timeline.scheduledCuts.map((item) => {
                const src = resolvedClips[item.cut.clip] ?? item.cut.clip;
                const motion = item.cut.motion ?? plan.cameraMotion ?? "none";
                const vfx = item.cut.videoEffect ?? plan.videoEffect ?? "none";
                const nodes: React.ReactNode[] = [];

                if (
                  item.incomingTransition &&
                  item.incomingTransitionFrames > 0
                ) {
                  nodes.push(
                    <TransitionSeries.Transition
                      key={`tr-${item.index}`}
                      presentation={resolveTransitionPresentation(
                        item.incomingTransition.type,
                        width,
                        height
                      )}
                      timing={resolveTransitionTiming(
                        item.incomingTransition,
                        item.incomingTransitionFrames
                      )}
                    />
                  );
                }

                nodes.push(
                  <TransitionSeries.Sequence
                    key={`cut-${item.index}-${item.cut.clip}`}
                    durationInFrames={item.durationInFrames}
                  >
                    <CutVideoLayer
                      cut={item.cut}
                      src={src}
                      index={item.index}
                      durationInFrames={item.durationInFrames}
                      motion={motion}
                      videoEffect={vfx}
                    />
                  </TransitionSeries.Sequence>
                );

                return nodes;
              })}
            </TransitionSeries>
          ) : (
            timeline.scheduledCuts.map((item) => {
              const src = resolvedClips[item.cut.clip] ?? item.cut.clip;
              const motion = item.cut.motion ?? plan.cameraMotion ?? "none";
              const vfx = item.cut.videoEffect ?? plan.videoEffect ?? "none";
              return (
                <Sequence
                  key={`cut-${item.index}-${item.cut.clip}`}
                  from={item.startFrame}
                  durationInFrames={item.durationInFrames}
                >
                  <CutVideoLayer
                    cut={item.cut}
                    src={src}
                    index={item.index}
                    durationInFrames={item.durationInFrames}
                    motion={motion}
                    videoEffect={vfx}
                  />
                </Sequence>
              );
            })
          )}
        </AbsoluteFill>
      ) : null}

      {/* B-roll overlays */}
      {plan.brolls.map((broll, idx) => {
        const from = Math.max(0, Math.round(broll.startSec * fps));
        const durationInFrames = Math.max(
          1,
          Math.round((broll.endSec - broll.startSec) * fps)
        );
        const src = resolvedBrolls[broll.asset] ?? broll.asset;
        const isPip = broll.mode === "pip";

        const containerStyle: React.CSSProperties = isPip
          ? {
              position: "absolute",
              top: 120,
              right: 48,
              width: "42%",
              height: "28%",
              borderRadius: 24,
              overflow: "hidden",
              boxShadow: "0 18px 40px rgba(0, 0, 0, 0.55)",
              border: "3px solid rgba(255, 255, 255, 0.25)",
              opacity: broll.opacity,
            }
          : {
              width: "100%",
              height: "100%",
              opacity: broll.opacity,
            };

        return (
          <Sequence
            key={`broll-${idx}-${broll.asset}`}
            from={from}
            durationInFrames={durationInFrames}
          >
            <div style={containerStyle}>
              {isImagePath(src) ? (
                <Img
                  src={src}
                  style={{ width: "100%", height: "100%", objectFit: "cover" }}
                />
              ) : (
                <OffthreadVideo
                  src={src}
                  muted
                  style={{ width: "100%", height: "100%", objectFit: "cover" }}
                />
              )}
            </div>
          </Sequence>
        );
      })}

      {/* Global Remotion atmospheric & optical finishing effects */}
      <VisualEffectsLayer visualEffects={plan.visualEffects} />

      {/* HyperFrames overlays (below captions) */}
      {plan.hyperframes
        .filter((h) => h.layer !== "above")
        .map((hf, idx) => {
          const src = hf.renderedPath ?? resolvedHyperframes[hf.sceneId];
          if (!src) return null;
          const from = Math.max(0, Math.round(hf.startSec * fps));
          const durationInFrames = Math.max(
            1,
            Math.round((hf.endSec - hf.startSec) * fps)
          );
          return (
            <Sequence
              key={`hf-below-${idx}-${hf.sceneId}`}
              from={from}
              durationInFrames={durationInFrames}
            >
              <OffthreadVideo
                src={src}
                transparent
                muted
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
            </Sequence>
          );
        })}

      {/* Native Remotion motion templates & modular snippets (below captions) */}
      {renderMotionLayer("below-captions")}
      {renderSnippetLayer("below-captions")}

      {/* Captions */}
      <Captions
        captions={plan.captions}
        captionStyle={plan.captionStyle}
        fontUrls={fontUrls}
      />

      {/* Native Remotion motion templates & modular snippets (above captions) */}
      {renderMotionLayer("above-captions")}
      {renderSnippetLayer("above-captions")}

      {/* HyperFrames overlays (above captions) */}
      {plan.hyperframes
        .filter((h) => h.layer === "above")
        .map((hf, idx) => {
          const src = hf.renderedPath ?? resolvedHyperframes[hf.sceneId];
          if (!src) return null;
          const from = Math.max(0, Math.round(hf.startSec * fps));
          const durationInFrames = Math.max(
            1,
            Math.round((hf.endSec - hf.startSec) * fps)
          );
          return (
            <Sequence
              key={`hf-above-${idx}-${hf.sceneId}`}
              from={from}
              durationInFrames={durationInFrames}
            >
              <OffthreadVideo
                src={src}
                transparent
                muted
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
            </Sequence>
          );
        })}

      {/* Creator finishing kit: brand badge, standalone QR, retention progress bar */}
      <BrandBadgeOverlay config={plan.brandBadge} />
      {plan.qrUrl && !plan.ctaEndCard ? (
        <div style={{ position: "absolute", bottom: 42, right: 36 }}>
          <QrSvgCode url={plan.qrUrl} size={132} />
        </div>
      ) : null}
      <ProgressBarOverlay config={plan.progressBar} />

      {/* Optional CTA End Card */}
      {plan.ctaEndCard && timeline.ctaDurationFrames > 0 ? (
        <Sequence
          from={timeline.ctaStartFrame}
          durationInFrames={timeline.ctaDurationFrames}
        >
          <CtaEndCardScene config={plan.ctaEndCard} qrUrl={plan.qrUrl} />
        </Sequence>
      ) : null}

      {/* Optional voiceover track (e.g. ElevenLabs TTS narration) */}
      {resolvedVoiceover ? (
        <Sequence
          from={Math.max(0, Math.round(resolvedVoiceover.startSec * fps))}
        >
          <Audio src={resolvedVoiceover.url} volume={resolvedVoiceover.volume} />
        </Sequence>
      ) : null}

      {/* Optional full audio track with automatic speech ducking */}
      {resolvedAudioTrack ? (
        <Sequence
          from={Math.max(0, Math.round(resolvedAudioTrack.startSec * fps))}
        >
          <Audio src={resolvedAudioTrack.url} volume={computeAudioTrackVolume} />
        </Sequence>
      ) : null}

      {/* Sound effects (hooks, B-rolls, cut transitions, custom) */}
      {resolvedSfx.map((fx, idx) => {
        const from = Math.max(0, Math.round(fx.atSec * fps));
        return (
          <Sequence key={`sfx-${idx}-${fx.atSec}`} from={from}>
            <Audio src={fx.url} volume={fx.volume} />
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};
