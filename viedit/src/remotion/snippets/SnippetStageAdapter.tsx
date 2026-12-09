import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import type { SnippetScene } from "../../types.js";
import { FAMILIES_COMPONENT_MAP } from "./familiesMap.js";
import { FAMILIES_DEFAULT_PROPS } from "./familiesRegistryData.js";
import { getSnippetAspect } from "./snippetAspectMap.js";
import { RVE_COMPONENT_MAP } from "./rveMap.js";

export const ALL_SNIPPETS_MAP: Record<string, React.ComponentType<any>> = {
  ...FAMILIES_COMPONENT_MAP,
  ...RVE_COMPONENT_MAP,
};

export interface SnippetStageAdapterProps {
  snippet: SnippetScene;
  fontFamily: string;
}

export const SnippetStageAdapter: React.FC<SnippetStageAdapterProps> = ({
  snippet,
  fontFamily,
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();

  const Comp = ALL_SNIPPETS_MAP[snippet.snippetId];
  if (!Comp) {
    return null;
  }

  const isRve = snippet.snippetId.startsWith("rve-");
  const isVertical = height > width;
  const snippetAspect = getSnippetAspect(snippet.snippetId);

  // Resolve automatic stage mode from snippet library + aspect + palette
  const paletteName =
    snippet.palette ??
    (typeof snippet.props?.paletteName === "string"
      ? snippet.props.paletteName
      : "parchment-cutout");

  let mode = snippet.stageMode ?? "auto";
  if (mode === "auto") {
    if (!isVertical) {
      mode = "fullscreen";
    } else if (isRve) {
      mode =
        snippet.placement === "fullscreen" || snippet.layer === "background"
          ? "fullscreen"
          : paletteName.includes("dark")
            ? "dark-card"
            : "cutout-floating";
    } else {
      mode =
        paletteName === "parchment-cutout"
          ? "cutout-floating"
          : paletteName.includes("dark")
            ? "dark-card"
            : "parchment-card";
    }
  }

  // Aspect lock: a snippet that natively matches the frame must fill it,
  // never sit inside a scaled 16:9 card. Callers that hand us a card mode for
  // a 9:16-native (or responsive) snippet get a full-bleed vertical stage.
  // Wide-native snippets in a 9:16 render are rejected by the renderer; the
  // card fallback here is only for previews of legacy plans.
  if (isVertical) {
    if (snippetAspect === "vertical" || snippetAspect === "responsive") {
      mode = "fullscreen";
    }
  } else if (snippetAspect === "wide" || snippetAspect === "responsive") {
    mode = "fullscreen";
  }

  const defaultProps = FAMILIES_DEFAULT_PROPS[snippet.snippetId] ?? {};
  const mergedProps: Record<string, any> = {
    ...defaultProps,
    ...(snippet.props ?? {}),
    paletteName,
    fontFamily,
    rtl: snippet.props?.rtl ?? true,
    transparent:
      snippet.props?.transparent ??
      (mode === "cutout-floating" ||
        paletteName === "parchment-cutout" ||
        paletteName === "parchment"),
  };

  // Smooth entrance & exit motion
  const enter = spring({
    frame,
    fps,
    config: { damping: 14, stiffness: 120, mass: 0.7 },
  });
  const exitOpacity = interpolate(
    frame,
    [Math.max(0, durationInFrames - 10), Math.max(1, durationInFrames)],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );
  const floatY = Math.sin(frame * 0.045) * 6;
  const baseOpacity =
    Math.min(1, Math.max(0, snippet.opacity ?? 1)) *
    Math.min(1, enter * 1.15) *
    exitOpacity;

  const placementTop =
    snippet.placement === "top"
      ? 150
      : snippet.placement === "bottom"
        ? 860
        : 470;

  if (mode === "fullscreen") {
    return (
      <AbsoluteFill
        dir="auto"
        style={{
          fontFamily,
          opacity: baseOpacity,
          pointerEvents: "none",
        }}
      >
        <Comp {...mergedProps} />
      </AbsoluteFill>
    );
  }

  // Scaled 16:9 stage inside 9:16 portrait safe area (above bottom captions ~y=1420)
  const cardWidth = 1008;
  const cardHeight = 567; // exact 16:9 for 1008px width
  const scale = isRve ? 1 : cardWidth / 1920;

  const isParchment = mode === "parchment-card" || mode === "cutout-floating";
  const stageHeader =
    snippet.stageTitle || snippet.stageKicker || snippet.stageSubtitle ? (
      <div
        dir="auto"
        style={{
          position: "absolute",
          left: 64,
          right: 64,
          top: Math.max(120, placementTop - 210),
          textAlign: "center",
          fontFamily,
          opacity: baseOpacity,
          transform: `translateY(${(1 - enter) * 18}px)`,
        }}
      >
        {snippet.stageKicker ? (
          <div
            style={{
              display: "inline-block",
              background: isParchment ? "#8B3A2B" : "#38BDF8",
              color: isParchment ? "#FFF9EC" : "#090D16",
              fontSize: 22,
              fontWeight: 800,
              padding: "7px 22px",
              borderRadius: 999,
              marginBottom: 12,
              boxShadow: "0 6px 14px rgba(31,24,18,0.22)",
            }}
          >
            {snippet.stageKicker}
          </div>
        ) : null}
        {snippet.stageTitle ? (
          <div
            style={{
              fontSize: 54,
              fontWeight: 900,
              lineHeight: 1.18,
              color: isParchment ? "#1F1812" : "#F8FAFC",
              textShadow: isParchment
                ? "0 2px 0 rgba(255,255,255,0.65)"
                : "0 4px 16px rgba(0,0,0,0.6)",
            }}
          >
            {snippet.stageTitle}
          </div>
        ) : null}
        {snippet.stageSubtitle ? (
          <div
            style={{
              fontSize: 28,
              fontWeight: 700,
              marginTop: 8,
              color: isParchment ? "#5C4D3C" : "#CBD5E1",
            }}
          >
            {snippet.stageSubtitle}
          </div>
        ) : null}
      </div>
    ) : null;

  const cardShellStyle: React.CSSProperties =
    mode === "parchment-card"
      ? {
          position: "absolute",
          left: (width - cardWidth) / 2,
          top: placementTop,
          width: cardWidth,
          height: cardHeight,
          borderRadius: 28,
          border: "3px solid #2A1F16",
          background: "linear-gradient(155deg, #FFF9EC 0%, #F4E6C8 100%)",
          boxShadow:
            "0 24px 42px rgba(31, 24, 18, 0.24), 0 8px 16px rgba(31, 24, 18, 0.14), inset 0 2px 0 rgba(255,255,255,0.8)",
          overflow: "hidden",
          opacity: baseOpacity,
          transform: `translateY(${(1 - enter) * 28 + floatY}px) scale(${0.94 + enter * 0.06})`,
        }
      : mode === "dark-card"
        ? {
            position: "absolute",
            left: (width - cardWidth) / 2,
            top: placementTop,
            width: cardWidth,
            height: cardHeight,
            borderRadius: 28,
            border: "2px solid rgba(56, 189, 248, 0.35)",
            background: "rgba(9, 13, 24, 0.84)",
            boxShadow: "0 24px 48px rgba(0, 0, 0, 0.48)",
            overflow: "hidden",
            opacity: baseOpacity,
            transform: `translateY(${(1 - enter) * 28 + floatY}px) scale(${0.94 + enter * 0.06})`,
          }
        : {
            // cutout-floating: no box border, 2.5D drop-shadow cutout over paper
            position: "absolute",
            left: (width - cardWidth) / 2,
            top: placementTop,
            width: cardWidth,
            height: cardHeight,
            overflow: "visible",
            filter: "drop-shadow(0 16px 22px rgba(31, 24, 18, 0.22))",
            opacity: baseOpacity,
            transform: `translateY(${(1 - enter) * 24 + floatY}px) scale(${0.96 + enter * 0.04})`,
          };

  return (
    <AbsoluteFill dir="auto" style={{ fontFamily, pointerEvents: "none" }}>
      {stageHeader}
      <div style={cardShellStyle}>
        {isRve ? (
          <div
            style={{
              width: "100%",
              height: "100%",
              position: "relative",
              fontFamily,
            }}
          >
            <Comp {...mergedProps} />
          </div>
        ) : (
          <div
            style={{
              width: 1920,
              height: 1080,
              transform: `scale(${scale})`,
              transformOrigin: "top left",
              position: "relative",
              fontFamily,
            }}
          >
            <Comp {...mergedProps} />
          </div>
        )}
      </div>
    </AbsoluteFill>
  );
};
