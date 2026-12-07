import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { CaptionSegment, CaptionStyle } from "../types.js";

const ARABIC_RE = /[\u0600-\u06FF]/;

export const FONT_FAMILIES: Record<string, string> = {
  playpen: "'Playpen Sans Arabic', 'Cairo', system-ui, sans-serif",
  cairo: "'Cairo', 'Playpen Sans Arabic', system-ui, sans-serif",
  markazi: "'Markazi Text', 'Cairo', serif",
  amiri: "'Amiri', 'Markazi Text', serif",
  tajawal: "'Tajawal', 'Cairo', system-ui, sans-serif",
  "ibm-plex": "'IBM Plex Sans Arabic', 'Cairo', system-ui, sans-serif",
  changa: "'Changa', 'Cairo', system-ui, sans-serif",
  lalezar: "'Lalezar', 'Cairo', system-ui, sans-serif",
  system: "'Segoe UI', 'Tahoma', system-ui, sans-serif",
};

export function resolveFontFamily(font?: string): string {
  const key = font ?? "cairo";
  if (FONT_FAMILIES[key]) return FONT_FAMILIES[key];
  return `'${key}', 'Cairo', system-ui, sans-serif`;
}

export interface CaptionsProps {
  captions: CaptionSegment[];
  captionStyle?: CaptionStyle;
  fontUrls?: Record<string, string>;
}

export const Captions: React.FC<CaptionsProps> = ({
  captions,
  captionStyle,
  fontUrls = {},
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const nowSec = frame / fps;

  const active = captions.find(
    (c) => nowSec >= c.startSec && nowSec <= c.endSec
  );

  const builtInKeys = new Set([
    "playpen",
    "cairo",
    "markazi",
    "amiri",
    "tajawal",
    "ibm-plex",
    "changa",
    "lalezar",
  ]);
  const customFontCss = Object.entries(fontUrls)
    .filter(([k]) => !builtInKeys.has(k))
    .map(([k, url]) => {
      const fmt = url.endsWith(".woff2")
        ? "woff2"
        : url.endsWith(".otf")
          ? "opentype"
          : "truetype";
      return `@font-face { font-family: '${k}'; src: url('${url}') format('${fmt}'); font-weight: 100 900; }`;
    });

  const fontCss = [
    fontUrls.playpen
      ? `@font-face { font-family: 'Playpen Sans Arabic'; src: url('${fontUrls.playpen}') format('truetype'); font-weight: 100 900; }`
      : "",
    fontUrls.cairo
      ? `@font-face { font-family: 'Cairo'; src: url('${fontUrls.cairo}') format('woff2'); font-weight: 200 1000; }`
      : "",
    fontUrls.markazi
      ? `@font-face { font-family: 'Markazi Text'; src: url('${fontUrls.markazi}') format('truetype'); font-weight: 400 700; }`
      : "",
    fontUrls.amiri
      ? `@font-face { font-family: 'Amiri'; src: url('${fontUrls.amiri}') format('truetype'); font-weight: 400 900; }`
      : "",
    fontUrls.tajawal
      ? `@font-face { font-family: 'Tajawal'; src: url('${fontUrls.tajawal}') format('truetype'); font-weight: 400 900; }`
      : "",
    fontUrls["ibm-plex"]
      ? `@font-face { font-family: 'IBM Plex Sans Arabic'; src: url('${fontUrls["ibm-plex"]}') format('truetype'); font-weight: 400 900; }`
      : "",
    fontUrls.changa
      ? `@font-face { font-family: 'Changa'; src: url('${fontUrls.changa}') format('truetype'); font-weight: 200 900; }`
      : "",
    fontUrls.lalezar
      ? `@font-face { font-family: 'Lalezar'; src: url('${fontUrls.lalezar}') format('truetype'); font-weight: 400 900; }`
      : "",
    ...customFontCss,
  ]
    .filter(Boolean)
    .join("\n");

  if (!active) {
    return fontCss ? <style>{fontCss}</style> : null;
  }

  const isRtl = active.rtl ?? ARABIC_RE.test(active.text);
  const styleCfg = {
    font: captionStyle?.font ?? "playpen",
    preset: captionStyle?.preset ?? "boxed",
    animation: captionStyle?.animation ?? "pop",
    position: captionStyle?.position ?? "bottom",
    fontSize: captionStyle?.fontSize ?? 54,
    textColor: captionStyle?.textColor ?? "#FFFFFF",
    highlightColor: captionStyle?.highlightColor ?? "#FACC15",
    keywordColor: captionStyle?.keywordColor ?? "#FF3030",
    highlightKeywords: captionStyle?.highlightKeywords ?? [],
    backgroundColor: captionStyle?.backgroundColor ?? "rgba(10, 12, 18, 0.72)",
    strokeColor: captionStyle?.strokeColor ?? "rgba(0, 0, 0, 0.88)",
    strokeWidth: captionStyle?.strokeWidth ?? 0,
    uppercase: captionStyle?.uppercase ?? false,
  };

  const escapeRegex = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const sortedKeywords = [...styleCfg.highlightKeywords]
    .map((k) => k.trim())
    .filter(Boolean)
    .sort((a, b) => b.length - a.length);
  const keywordRegex =
    sortedKeywords.length > 0
      ? new RegExp(`(?<![\\p{L}\\p{N}])(${sortedKeywords.map(escapeRegex).join("|")})(?![\\p{L}\\p{N}])`, "giu")
      : null;

  const renderKeywordText = (text: string) => {
    if (!keywordRegex) return <span>{text}</span>;
    const parts: React.ReactNode[] = [];
    let lastIndex = 0;
    keywordRegex.lastIndex = 0;
    let match: RegExpExecArray | null;
    let partIdx = 0;
    while ((match = keywordRegex.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parts.push(
          <span key={`t-${partIdx++}`}>{text.slice(lastIndex, match.index)}</span>
        );
      }
      parts.push(
        <span
          key={`kw-${partIdx++}`}
          style={{
            color: styleCfg.keywordColor,
            fontWeight: 900,
          }}
        >
          {match[0]}
        </span>
      );
      lastIndex = match.index + match[0].length;
    }
    if (lastIndex < text.length) {
      parts.push(<span key={`t-${partIdx++}`}>{text.slice(lastIndex)}</span>);
    }
    return parts.length > 0 ? <>{parts}</> : <span>{text}</span>;
  };

  const startFrame = Math.round(active.startSec * fps);
  const endFrame = Math.max(startFrame + 1, Math.round(active.endSec * fps));
  const localFrame = Math.max(0, frame - startFrame);
  const remainingFrames = Math.max(0, endFrame - frame);

  const exitOpacity = interpolate(remainingFrames, [0, 3], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  let animTransform = "none";
  let animOpacity = 1;

  if (styleCfg.animation === "pop" || styleCfg.animation === "karaoke-pill") {
    const s = spring({
      frame: localFrame,
      fps,
      config: { damping: 14, stiffness: 220, mass: 0.7 },
    });
    const scale = interpolate(s, [0, 1], [0.86, 1]);
    const y = interpolate(s, [0, 1], [16, 0]);
    animTransform = `translateY(${y.toFixed(2)}px) scale(${scale.toFixed(4)})`;
    animOpacity = Math.min(1, localFrame / 3) * exitOpacity;
  } else if (styleCfg.animation === "slide-up") {
    const s = spring({
      frame: localFrame,
      fps,
      config: { damping: 18, stiffness: 180, mass: 0.8 },
    });
    const y = interpolate(s, [0, 1], [28, 0]);
    animTransform = `translateY(${y.toFixed(2)}px)`;
    animOpacity = Math.min(1, localFrame / 4) * exitOpacity;
  } else if (styleCfg.animation === "bounce") {
    const s = spring({
      frame: localFrame,
      fps,
      config: { damping: 9, stiffness: 260, mass: 0.6 },
    });
    const scale = interpolate(s, [0, 1], [0.74, 1]);
    animTransform = `scale(${scale.toFixed(4)})`;
    animOpacity = Math.min(1, localFrame / 2) * exitOpacity;
  } else if (styleCfg.animation === "fade") {
    animOpacity = Math.min(1, localFrame / 5) * exitOpacity;
  } else if (styleCfg.animation === "typewriter") {
    animOpacity = exitOpacity;
  }

  const positionStyle: React.CSSProperties =
    styleCfg.position === "top"
      ? { top: 180 }
      : styleCfg.position === "center"
        ? { top: "50%", transform: "translateY(-50%)" }
        : { bottom: 180 };

  const isCleanShadow = styleCfg.preset === "clean-shadow";
  const isEditorial = styleCfg.preset === "editorial";
  const isWordPillPreset =
    styleCfg.preset === "word-pill" || styleCfg.animation === "karaoke-pill";
  const isNeon = styleCfg.preset === "neon";

  const containerBg =
    isCleanShadow || isEditorial || styleCfg.preset === "word-pill"
      ? "transparent"
      : styleCfg.backgroundColor;

  const textShadowCss = isNeon
    ? `0 0 18px ${styleCfg.highlightColor}, 0 3px 14px rgba(0,0,0,0.9)`
    : isEditorial
      ? `0 2px 8px ${styleCfg.strokeColor}`
      : isCleanShadow
        ? `0 4px 18px ${styleCfg.strokeColor}, 0 2px 6px rgba(0,0,0,0.95)`
        : "0 2px 10px rgba(0, 0, 0, 0.65)";

  const effectiveStrokeWidth =
    styleCfg.strokeWidth > 0 ? styleCfg.strokeWidth : isCleanShadow ? 2 : 0;

  const formatText = (t: string) => (styleCfg.uppercase ? t.toUpperCase() : t);
  const wordsToRender =
    active.words && active.words.length > 0
      ? active.words
      : active.text
          .split(/\s+/)
          .filter(Boolean)
          .map((t, i, arr) => {
            const total = Math.max(0.05, active.endSec - active.startSec);
            const slice = total / arr.length;
            return {
              text: t,
              startSec: active.startSec + i * slice,
              endSec: active.startSec + (i + 1) * slice,
            };
          });

  const useWordSpans =
    (active.words && active.words.length > 0) ||
    isWordPillPreset ||
    styleCfg.animation === "typewriter" ||
    styleCfg.animation === "bounce";

  return (
    <>
      {fontCss ? <style>{fontCss}</style> : null}
      <div
        style={{
          position: "absolute",
          left: 64,
          right: 64,
          display: "flex",
          justifyContent: "center",
          pointerEvents: "none",
          ...positionStyle,
        }}
      >
        <div
          dir={isRtl ? "rtl" : "ltr"}
          style={{
            background: containerBg,
            backdropFilter:
              containerBg === "transparent" ? undefined : "blur(8px)",
            borderRadius: 20,
            padding: containerBg === "transparent" ? "8px 14px" : "14px 26px",
            textAlign: "center",
            fontSize: styleCfg.fontSize,
            fontWeight: 800,
            lineHeight: 1.38,
            color: styleCfg.textColor,
            textShadow: textShadowCss,
            WebkitTextStroke:
              effectiveStrokeWidth > 0
                ? `${effectiveStrokeWidth}px ${styleCfg.strokeColor}`
                : undefined,
            paintOrder: "stroke fill",
            fontFamily: resolveFontFamily(styleCfg.font),
            maxWidth: "100%",
            wordBreak: "break-word",
            transform: animTransform,
            opacity: animOpacity,
          }}
        >
          {useWordSpans ? (
            wordsToRender.map((w, idx) => {
              const isHighlighted =
                nowSec >= w.startSec && nowSec <= w.endSec;
              const isVisible =
                styleCfg.animation !== "typewriter" || nowSec >= w.startSec;
              const isKeyword =
                keywordRegex !== null &&
                new RegExp(
                  `^(${sortedKeywords.map(escapeRegex).join("|")})$`,
                  "i"
                ).test(w.text.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ""));

              const wordScale =
                styleCfg.animation === "bounce" && isHighlighted
                  ? 1.12
                  : 1;

              return (
                <span
                  key={`${idx}-${w.text}`}
                  style={{
                    display: "inline-block",
                    marginInline: isWordPillPreset ? "4px" : "0px",
                    padding: isWordPillPreset && isHighlighted ? "2px 12px" : "0",
                    borderRadius: isWordPillPreset ? 12 : undefined,
                    background:
                      isWordPillPreset && isHighlighted
                        ? isKeyword
                          ? styleCfg.keywordColor
                          : styleCfg.highlightColor
                        : "transparent",
                    color:
                      isWordPillPreset && isHighlighted
                        ? "#0F172A"
                        : isKeyword
                          ? styleCfg.keywordColor
                          : isHighlighted
                            ? styleCfg.highlightColor
                            : styleCfg.textColor,
                    fontWeight: isKeyword ? 900 : 800,
                    textShadow:
                      isWordPillPreset && isHighlighted ? "none" : undefined,
                    WebkitTextStroke:
                      isWordPillPreset && isHighlighted ? "0px" : undefined,
                    transform:
                      wordScale !== 1 ? `scale(${wordScale})` : undefined,
                    opacity: isVisible ? 1 : 0,
                    transition: "color 60ms linear",
                  }}
                >
                  {formatText(w.text)}
                  {idx < wordsToRender.length - 1 ? " " : ""}
                </span>
              );
            })
          ) : (
            renderKeywordText(formatText(active.text))
          )}
        </div>
      </div>
    </>
  );
};
