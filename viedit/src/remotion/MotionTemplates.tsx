import React from "react";
import {
  AbsoluteFill,
  Easing,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import type { MotionOverlay } from "../types.js";

// ---------- Deterministic Animation Primitives ----------

const easeOutExpo = Easing.bezier(0.16, 1, 0.3, 1);

const clampInterp = (
  frame: number,
  range: readonly number[],
  out: readonly number[]
): number =>
  interpolate(frame, range as number[], out as number[], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

const stagger = (
  i: number,
  n: number,
  start: number,
  end: number
): [number, number] => {
  const span = (end - start) / Math.max(1, n);
  return [start + i * span, start + i * span + span * 0.72];
};

const seededRand = (seed: number): number => {
  const x = Math.sin(seed * 127.1 + 311.7) * 43758.5453;
  return x - Math.floor(x);
};

const fitFontSize = (
  text: string | undefined,
  maximum: number,
  minimum: number,
  idealCharsPerLine: number
): number => {
  const length = Math.max(1, (text ?? "").trim().length);
  return Math.max(
    minimum,
    Math.min(maximum, Math.round((maximum * idealCharsPerLine) / length))
  );
};

const safeText: React.CSSProperties = {
  overflowWrap: "anywhere",
  wordBreak: "break-word",
};

const FadeEdges: React.FC<{
  children: React.ReactNode;
  inFrames?: number;
  outFrames?: number;
}> = ({ children, inFrames = 8, outFrames = 10 }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const fadeOutStart = Math.max(inFrames + 1, durationInFrames - outFrames);
  const opacity = Math.min(
    clampInterp(frame, [0, inFrames], [0, 1]),
    clampInterp(frame, [fadeOutStart, durationInFrames], [1, 0])
  );
  return <AbsoluteFill style={{ opacity }}>{children}</AbsoluteFill>;
};

// ---------- Theme & Layout Helpers ----------

const PALETTES = {
  editorial: {
    bg: "#EADBC0",
    card: "#F8EED8",
    ink: "#1F1812",
    accent: "#8B3A2B",
    secondary: "#4A7C9B",
    highlight: "#FDE047",
    border: "#2A1F16",
    gridLine: "rgba(42, 31, 22, 0.08)",
    muted: "#5C4D3C",
  },
  dark: {
    bg: "#0B1120",
    card: "rgba(15, 23, 42, 0.90)",
    ink: "#F8FAFC",
    accent: "#FACC15",
    secondary: "#38BDF8",
    highlight: "#FACC15",
    border: "rgba(56, 189, 248, 0.45)",
    gridLine: "rgba(148, 163, 184, 0.08)",
    muted: "#94A3B8",
  },
};

type ResolvedTheme = typeof PALETTES.editorial;

function resolveTheme(ov: MotionOverlay): ResolvedTheme {
  const base = ov.theme === "dark" ? PALETTES.dark : PALETTES.editorial;
  return {
    ...base,
    bg: ov.bgColor || base.bg,
    ink: ov.inkColor || base.ink,
    accent: ov.accentColor || base.accent,
  };
}

function getPlacementStyle(
  placement: MotionOverlay["placement"],
  isPortrait: boolean
): React.CSSProperties {
  if (placement === "top") {
    return { justifyContent: "flex-start", paddingTop: isPortrait ? 120 : 64 };
  }
  if (placement === "bottom") {
    return { justifyContent: "flex-end", paddingBottom: isPortrait ? 320 : 88 };
  }
  return { justifyContent: "center" };
}

const PARCHMENT_NOISE_SVG =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='260' height='260'%3E%3Cfilter id='p'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.72' numOctaves='3' seed='11' stitchTiles='stitch'/%3E%3CfeColorMatrix type='matrix' values='0 0 0 0 0.42  0 0 0 0 0.30  0 0 0 0 0.16  0 0 0 0.16 0'/%3E%3C/filter%3E%3Crect width='260' height='260' filter='url(%23p)'/%3E%3C/svg%3E\")";

const EditorialPaperShell: React.FC<{
  theme: ResolvedTheme;
  isEditorial: boolean;
  transparent?: boolean;
  isPortrait: boolean;
  children: React.ReactNode;
}> = ({ theme, isEditorial, transparent, isPortrait, children }) => {
  if (transparent) {
    return <>{children}</>;
  }
  const paperBg = isEditorial
    ? `radial-gradient(ellipse at 50% 42%, #F4E8CE 0%, ${theme.bg} 66%, #D7BE94 100%)`
    : theme.bg;
  const papyrusFibers = isEditorial
    ? `${PARCHMENT_NOISE_SVG}, repeating-linear-gradient(0deg, rgba(105,72,38,0.03) 0px, rgba(105,72,38,0.03) 1px, transparent 1px, transparent 5px), repeating-linear-gradient(90deg, rgba(105,72,38,0.025) 0px, rgba(105,72,38,0.025) 1px, transparent 1px, transparent 7px)`
    : `radial-gradient(circle at 82% 14%, ${theme.accent}1a, transparent 36%), linear-gradient(${theme.gridLine} 1px, transparent 1px), linear-gradient(90deg, ${theme.gridLine} 1px, transparent 1px)`;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: theme.bg,
        backgroundImage: paperBg,
        padding: isEditorial ? (isPortrait ? 34 : 28) : 24,
      }}
    >
      {/* Real paper / papyrus fiber grain & aged edge vignette */}
      <AbsoluteFill
        style={{
          backgroundImage: papyrusFibers,
          backgroundSize: isEditorial ? "260px 260px, 100% 100%, 100% 100%" : "100% 100%, 24px 24px, 24px 24px",
          boxShadow: isEditorial ? "inset 0 0 140px rgba(84, 52, 22, 0.28)" : undefined,
          pointerEvents: "none",
        }}
      />
      {isEditorial ? (
        <div
          style={{
            position: "relative",
            width: "100%",
            height: "100%",
            border: `4px solid ${theme.border}`,
            padding: 10,
            boxSizing: "border-box",
          }}
        >
          <div
            style={{
              width: "100%",
              height: "100%",
              border: `2px solid ${theme.border}`,
              padding: isPortrait ? "44px 38px" : "36px 56px",
              boxSizing: "border-box",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              position: "relative",
            }}
          >
            {children}
          </div>
        </div>
      ) : (
        <div
          style={{
            width: "100%",
            height: "100%",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          {children}
        </div>
      )}
    </AbsoluteFill>
  );
};

interface TemplateCtx {
  overlay: MotionOverlay;
  theme: ResolvedTheme;
  isEditorial: boolean;
  isPortrait: boolean;
  frame: number;
  fps: number;
  durationInFrames: number;
  enter: number;
  cardShadow: string;
  cardBorder: string;
  wrapStyle: React.CSSProperties;
}

const SectionHeader: React.FC<{
  ctx: TemplateCtx;
  align?: "center" | "start";
}> = ({ ctx, align = "center" }) => {
  const { overlay, theme, isEditorial, isPortrait } = ctx;
  if (!overlay.kicker && !overlay.title && !overlay.subtitle) return null;
  return (
    <div style={{ textAlign: align, marginBottom: isPortrait ? 26 : 18 }}>
      {overlay.kicker ? (
        <div
          style={{
            display: "inline-block",
            background: isEditorial ? theme.accent : `${theme.accent}22`,
            color: isEditorial ? "#FAF6EC" : theme.accent,
            border: isEditorial ? "none" : `1px solid ${theme.accent}66`,
            padding: "6px 16px",
            borderRadius: isEditorial ? 4 : 999,
            fontSize: isPortrait ? 22 : 18,
            fontWeight: 800,
            letterSpacing: "0.08em",
            marginBottom: 12,
          }}
        >
          {overlay.kicker}
        </div>
      ) : null}
      {overlay.title ? (
        <div
          style={{
            fontSize: fitFontSize(
              overlay.title,
              isPortrait ? 48 : 42,
              28,
              isPortrait ? 24 : 36
            ),
            fontWeight: 900,
            lineHeight: 1.25,
            ...safeText,
          }}
        >
          {overlay.title}
        </div>
      ) : null}
      {overlay.subtitle ? (
        <div
          style={{
            marginTop: 8,
            fontSize: isPortrait ? 26 : 22,
            color: theme.muted,
            fontWeight: 600,
            ...safeText,
          }}
        >
          {overlay.subtitle}
        </div>
      ) : null}
    </div>
  );
};

// ---------- Individual Template Renderers ----------

const GridBgTemplate: React.FC<TemplateCtx> = ({
  overlay,
  theme,
  isEditorial,
  isPortrait,
  frame,
}) => {
  const offset = (frame * 0.6) % 32;
  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={false}
      isPortrait={isPortrait}
    >
      <AbsoluteFill
        style={{
          backgroundImage: `linear-gradient(${theme.gridLine} 1px, transparent 1px), linear-gradient(90deg, ${theme.gridLine} 1px, transparent 1px)`,
          backgroundSize: "32px 32px",
          backgroundPosition: `${offset}px ${offset}px`,
          pointerEvents: "none",
        }}
      />
      {overlay.title ? (
        <div
          style={{
            textAlign: "center",
            color: theme.ink,
            fontSize: fitFontSize(overlay.title, 62, 34, 20),
            fontWeight: 900,
            padding: "0 48px",
            ...safeText,
          }}
        >
          {overlay.title}
        </div>
      ) : null}
    </EditorialPaperShell>
  );
};

const BokehBgTemplate: React.FC<TemplateCtx> = ({
  theme,
  isEditorial,
  isPortrait,
  frame,
}) => {
  const dots = Array.from({ length: 14 }, (_, i) => {
    const r1 = seededRand(i * 3 + 1);
    const r2 = seededRand(i * 3 + 2);
    const r3 = seededRand(i * 3 + 3);
    const baseX = 8 + r1 * 84;
    const baseY = 8 + r2 * 84;
    const dx = Math.sin(frame / (22 + i * 2) + i) * 28;
    const dy = Math.cos(frame / (26 + i * 2) + i * 1.3) * 24;
    const size = 90 + r3 * 130;
    return { x: baseX, y: baseY, dx, dy, size, i };
  });

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={false}
      isPortrait={isPortrait}
    >
      <AbsoluteFill style={{ overflow: "hidden", pointerEvents: "none" }}>
        {dots.map((d) => (
          <div
            key={d.i}
            style={{
              position: "absolute",
              left: `${d.x}%`,
              top: `${d.y}%`,
              width: d.size,
              height: d.size,
              borderRadius: "50%",
              transform: `translate(${d.dx}px, ${d.dy}px)`,
              background:
                d.i % 2 === 0
                  ? `${theme.accent}${isEditorial ? "16" : "24"}`
                  : `${theme.secondary}${isEditorial ? "18" : "24"}`,
              filter: "blur(26px)",
            }}
          />
        ))}
      </AbsoluteFill>
    </EditorialPaperShell>
  );
};

const ChapterTitleTemplate: React.FC<TemplateCtx> = (ctx) => {
  const { overlay, theme, isEditorial, isPortrait, frame, enter, wrapStyle } =
    ctx;
  const lineWidth = clampInterp(frame, [4, 24], [0, 100]);
  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div
        style={{
          ...wrapStyle,
          textAlign: "center",
          transform: `translateY(${(1 - enter) * 32}px)`,
          opacity: enter,
        }}
      >
        {overlay.kicker ? (
          <div
            style={{
              display: "inline-block",
              background: theme.accent,
              color: "#FAF6EC",
              padding: "8px 22px",
              borderRadius: isEditorial ? 4 : 999,
              fontSize: isPortrait ? 24 : 20,
              fontWeight: 800,
              letterSpacing: "0.08em",
              marginBottom: 22,
            }}
          >
            {overlay.kicker}
          </div>
        ) : null}
        {overlay.title ? (
          <div
            style={{
              fontSize: fitFontSize(
                overlay.title,
                isPortrait ? 64 : 58,
                34,
                isPortrait ? 18 : 28
              ),
              fontWeight: 900,
              lineHeight: 1.22,
              ...safeText,
            }}
          >
            {overlay.title}
          </div>
        ) : null}
        <div
          style={{
            width: `${lineWidth}%`,
            maxWidth: 260,
            height: 5,
            background: theme.accent,
            margin: "22px auto",
            borderRadius: 4,
          }}
        />
        {overlay.subtitle ? (
          <div
            style={{
              fontSize: isPortrait ? 32 : 26,
              color: theme.muted,
              fontWeight: 600,
              lineHeight: 1.4,
              ...safeText,
            }}
          >
            {overlay.subtitle}
          </div>
        ) : null}
      </div>
    </EditorialPaperShell>
  );
};

const EditorialCoverTemplate: React.FC<TemplateCtx> = ({
  overlay,
  theme,
  isEditorial,
  isPortrait,
  frame,
  enter,
  wrapStyle,
}) => {
  const ruleScale = clampInterp(frame, [2, 22], [0, 1]);
  const rise = clampInterp(frame, [4, 22], [44, 0]);
  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div
        style={{
          ...wrapStyle,
          width: "92%",
          maxWidth: isPortrait ? 900 : 1280,
          opacity: enter,
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontSize: isPortrait ? 20 : 18,
            fontWeight: 800,
            letterSpacing: "0.14em",
            color: theme.muted,
            marginBottom: 14,
          }}
        >
          <span>{overlay.kicker || "تحقيق خاص"}</span>
          <span>{overlay.metric || "EDITION 01"}</span>
        </div>
        <div
          style={{
            height: 3,
            width: "100%",
            background: theme.ink,
            transform: `scaleX(${ruleScale})`,
            transformOrigin: overlay.rtl ? "right" : "left",
          }}
        />
        <div
          style={{
            marginTop: isPortrait ? 36 : 24,
            transform: `translateY(${rise}px)`,
          }}
        >
          {overlay.title ? (
            <div
              style={{
                fontSize: fitFontSize(
                  overlay.title,
                  isPortrait ? 72 : 66,
                  36,
                  isPortrait ? 16 : 26
                ),
                fontWeight: 900,
                lineHeight: 1.15,
                color: theme.ink,
                ...safeText,
              }}
            >
              {overlay.title}
            </div>
          ) : null}
          {overlay.subtitle ? (
            <div
              style={{
                marginTop: 20,
                fontSize: isPortrait ? 30 : 25,
                lineHeight: 1.45,
                color: theme.muted,
                fontWeight: 600,
                ...safeText,
              }}
            >
              {overlay.subtitle}
            </div>
          ) : null}
        </div>
        <div
          style={{
            marginTop: isPortrait ? 40 : 28,
            height: 6,
            width: `${ruleScale * 42}%`,
            background: theme.accent,
          }}
        />
      </div>
    </EditorialPaperShell>
  );
};

const StatCounterTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    durationInFrames,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const target = overlay.values?.[0] ?? 46;
  const countEnd = Math.min(48, Math.max(18, Math.round(durationInFrames * 0.55)));
  const progress = interpolate(frame, [4, countEnd], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: easeOutExpo,
  });
  const current = Math.round(target * progress);
  const suffix = overlay.metric ?? "%";
  const ringRatio = Math.min(1, Math.max(0.1, target <= 100 ? target / 100 : progress));
  const r = 66;
  const circ = 2 * Math.PI * r;

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, transform: `scale(${0.92 + enter * 0.08})`, opacity: enter }}>
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 28,
            padding: isPortrait ? "44px 36px" : "36px 52px",
            textAlign: "center",
          }}
        >
          {overlay.kicker ? (
            <div style={{ fontSize: 22, fontWeight: 800, color: theme.accent, marginBottom: 14 }}>
              {overlay.kicker}
            </div>
          ) : null}
          <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 28 }}>
            <svg width={156} height={156} viewBox="0 0 156 156">
              <circle
                cx={78}
                cy={78}
                r={r}
                fill="none"
                stroke={theme.gridLine}
                strokeWidth={12}
              />
              <circle
                cx={78}
                cy={78}
                r={r}
                fill="none"
                stroke={theme.accent}
                strokeWidth={12}
                strokeLinecap="round"
                strokeDasharray={circ}
                strokeDashoffset={circ * (1 - ringRatio * progress)}
                transform="rotate(-90 78 78)"
              />
              <text
                x="78"
                y="88"
                textAnchor="middle"
                fill={theme.ink}
                fontSize="36"
                fontWeight="900"
              >
                {current}
                {suffix}
              </text>
            </svg>
          </div>
          {overlay.title ? (
            <div
              style={{
                fontSize: fitFontSize(overlay.title, 40, 26, 22),
                fontWeight: 800,
                marginTop: 18,
                ...safeText,
              }}
            >
              {overlay.title}
            </div>
          ) : null}
          {overlay.subtitle ? (
            <div style={{ fontSize: 24, color: theme.muted, marginTop: 10, ...safeText }}>
              {overlay.subtitle}
            </div>
          ) : null}
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const ComparisonChartTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const labels = overlay.items?.length
    ? overlay.items
    : ["الاستخدام السريع", "الجلوس الطويل"];
  const vals = overlay.values?.length ? overlay.values : [12, 46];
  const suffix = overlay.metric ?? "%";
  const maxVal = Math.max(...vals, 1);

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <SectionHeader ctx={ctx} />
        <div
          style={{
            display: "flex",
            gap: 24,
            alignItems: "stretch",
            justifyContent: "center",
            flexDirection: isPortrait ? "row" : "row",
          }}
        >
          {[0, 1].map((idx) => {
            const [s, e] = stagger(idx, 2, 4, 30);
            const prog = clampInterp(frame, [s, e], [0, 1]);
            const v = Math.round((vals[idx] ?? 0) * prog);
            const isDanger = idx === 1;
            const col = isDanger ? theme.accent : theme.secondary;
            const pct = Math.round(((vals[idx] ?? 0) / maxVal) * 100);
            return (
              <div
                key={idx}
                style={{
                  flex: 1,
                  background: theme.card,
                  border: `3px solid ${isDanger ? theme.accent : theme.border}`,
                  boxShadow: cardShadow,
                  borderRadius: isEditorial ? 8 : 24,
                  padding: "32px 20px",
                  textAlign: "center",
                  transform: `translateY(${(1 - prog) * 28}px)`,
                }}
              >
                <div
                  style={{
                    fontSize: isPortrait ? 72 : 62,
                    fontWeight: 900,
                    color: col,
                    lineHeight: 1.05,
                  }}
                >
                  {v}
                  {suffix}
                </div>
                <div
                  style={{
                    marginTop: 14,
                    height: 10,
                    background: theme.gridLine,
                    borderRadius: 6,
                    overflow: "hidden",
                  }}
                >
                  <div
                    style={{
                      width: `${pct * prog}%`,
                      height: "100%",
                      background: col,
                    }}
                  />
                </div>
                <div
                  style={{
                    fontSize: 26,
                    fontWeight: 800,
                    marginTop: 16,
                    ...safeText,
                  }}
                >
                  {labels[idx] ?? ""}
                </div>
              </div>
            );
          })}
        </div>
        {overlay.subtitle ? (
          <div
            style={{
              marginTop: 22,
              textAlign: "center",
              fontSize: 26,
              fontWeight: 700,
              color: theme.muted,
              ...safeText,
            }}
          >
            {overlay.subtitle}
          </div>
        ) : null}
      </div>
    </EditorialPaperShell>
  );
};

const BarChartTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const labels = overlay.items?.length
    ? overlay.items
    : ["5 د", "10 د", "15 د", "20+ د"];
  const vals = overlay.values?.length ? overlay.values : [12, 22, 34, 46];
  const maxVal = Math.max(...vals, 1);
  const suffix = overlay.metric ?? "%";
  const chartH = isPortrait ? 280 : 220;

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 26,
            padding: "36px 28px",
          }}
        >
          <SectionHeader ctx={ctx} />
          <div
            style={{
              display: "flex",
              alignItems: "flex-end",
              justifyContent: "space-around",
              height: chartH + 80,
              gap: 16,
              paddingTop: 24,
              borderBottom: `2px solid ${theme.border}`,
            }}
          >
            {vals.map((val, idx) => {
              const [s, e] = stagger(idx, vals.length, 4, 34);
              const grow = clampInterp(frame, [s, e], [0, 1]);
              const h = Math.max(16, (val / maxVal) * chartH * grow);
              const isPeak = idx === vals.length - 1;
              return (
                <div
                  key={idx}
                  style={{
                    flex: 1,
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    justifyContent: "flex-end",
                    height: "100%",
                  }}
                >
                  <div
                    style={{
                      fontSize: 28,
                      fontWeight: 900,
                      color: isPeak ? theme.accent : theme.ink,
                      marginBottom: 8,
                    }}
                  >
                    {Math.round(val * grow)}
                    {suffix}
                  </div>
                  <div
                    style={{
                      width: "72%",
                      height: h,
                      background: isPeak ? theme.accent : theme.secondary,
                      borderRadius: "8px 8px 0 0",
                      border: isEditorial ? `2px solid ${theme.border}` : "none",
                      borderBottom: "none",
                    }}
                  />
                  <div
                    style={{
                      marginTop: 12,
                      marginBottom: 8,
                      fontSize: 22,
                      fontWeight: 800,
                      textAlign: "center",
                      ...safeText,
                    }}
                  >
                    {labels[idx] ?? ""}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const DonutChartTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const pct = Math.min(100, Math.max(0, overlay.values?.[0] ?? 46));
  const suffix = overlay.metric ?? "%";
  const radius = 112;
  const circumference = 2 * Math.PI * radius;
  const progress = interpolate(frame, [4, 38], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: easeOutExpo,
  });
  const drawn = (pct / 100) * circumference * progress;

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter, transform: `scale(${0.92 + enter * 0.08})` }}>
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 28,
            padding: "40px 28px",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
          }}
        >
          <SectionHeader ctx={ctx} />
          <div style={{ position: "relative", width: 280, height: 280 }}>
            <svg width={280} height={280} viewBox="0 0 280 280">
              <circle
                cx={140}
                cy={140}
                r={radius}
                fill="none"
                stroke={theme.gridLine}
                strokeWidth={28}
              />
              <circle
                cx={140}
                cy={140}
                r={radius}
                fill="none"
                stroke={theme.accent}
                strokeWidth={28}
                strokeLinecap="round"
                strokeDasharray={`${drawn} ${circumference}`}
                transform="rotate(-90 140 140)"
              />
            </svg>
            <div
              style={{
                position: "absolute",
                inset: 0,
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <div style={{ fontSize: 68, fontWeight: 900, color: theme.accent }}>
                {Math.round(pct * progress)}
                {suffix}
              </div>
            </div>
          </div>
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const ProgressStepsTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const steps = overlay.items?.length
    ? overlay.items
    : ["اترك الموبايل بره", "اقعد صح", "خلص في 5 دقايق"];

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <SectionHeader ctx={ctx} />
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {steps.map((step, idx) => {
            const [s, e] = stagger(idx, steps.length, 4, 34);
            const prog = clampInterp(frame, [s, e], [0, 1]);
            return (
              <div
                key={idx}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 20,
                  background: theme.card,
                  border: cardBorder,
                  boxShadow: cardShadow,
                  borderRadius: isEditorial ? 8 : 20,
                  padding: "20px 26px",
                  transform: `translateX(${(1 - prog) * (overlay.rtl ? 56 : -56)}px)`,
                  opacity: prog,
                }}
              >
                <div
                  style={{
                    width: 52,
                    height: 52,
                    borderRadius: "50%",
                    background: theme.accent,
                    color: "#FAF6EC",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontSize: 26,
                    fontWeight: 900,
                    flexShrink: 0,
                  }}
                >
                  {idx + 1}
                </div>
                <div style={{ fontSize: 30, fontWeight: 800, lineHeight: 1.35, ...safeText }}>
                  {step}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const QuoteHighlightTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const text = overlay.title || "";
  const hl = overlay.highlightText || "";
  const parts = hl && text.includes(hl) ? text.split(hl) : [text];
  const markScale = clampInterp(frame, [10, 28], [0, 1]);

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter, transform: `translateY(${(1 - enter) * 26}px)` }}>
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 24,
            padding: "44px 36px",
            position: "relative",
          }}
        >
          <div
            style={{
              fontSize: 80,
              lineHeight: 0.5,
              color: theme.accent,
              fontWeight: 900,
              marginBottom: 18,
            }}
          >
            “
          </div>
          <div
            style={{
              fontSize: fitFontSize(text, 44, 28, 22),
              fontWeight: 800,
              lineHeight: 1.48,
              ...safeText,
            }}
          >
            {parts.length > 1 ? (
              <>
                {parts[0]}
                <span style={{ position: "relative", display: "inline-block", padding: "0 8px" }}>
                  <span
                    style={{
                      position: "absolute",
                      inset: "12% 0 6% 0",
                      background: theme.highlight,
                      borderRadius: 6,
                      transform: `scaleX(${markScale})`,
                      transformOrigin: overlay.rtl ? "right" : "left",
                      zIndex: 0,
                    }}
                  />
                  <span style={{ position: "relative", zIndex: 1, color: "#1A1612" }}>
                    {hl}
                  </span>
                </span>
                {parts.slice(1).join(hl)}
              </>
            ) : (
              text
            )}
          </div>
          {overlay.subtitle ? (
            <div style={{ marginTop: 20, fontSize: 24, color: theme.muted, fontWeight: 700 }}>
              — {overlay.subtitle}
            </div>
          ) : null}
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const SubscribeCtaTemplate: React.FC<TemplateCtx> = ({
  overlay,
  theme,
  isEditorial,
  isPortrait,
  frame,
  enter,
  cardShadow,
  wrapStyle,
}) => {
  const pulseScale = 1 + Math.sin(frame / 6) * 0.035;
  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent ?? true}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, transform: `scale(${enter * pulseScale})`, opacity: enter }}>
        <div
          style={{
            background: theme.accent,
            color: "#FAF6EC",
            border: `4px solid ${theme.border}`,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 12 : 999,
            padding: "24px 48px",
            textAlign: "center",
          }}
        >
          <div style={{ fontSize: 42, fontWeight: 900, ...safeText }}>{overlay.title}</div>
          {overlay.subtitle ? (
            <div style={{ fontSize: 26, fontWeight: 700, opacity: 0.92, marginTop: 6 }}>
              {overlay.subtitle}
            </div>
          ) : null}
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const TimelineEraTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const rawItems = overlay.items?.length
    ? overlay.items
    : ["0 د | بداية الجلسة", "10 د | زيادة الضغط", "20+ د | خطر +46%"];
  const parsed = rawItems.map((item, i) => {
    const parts = item.split("|").map((s) => s.trim());
    return parts.length >= 2
      ? { date: parts[0], label: parts.slice(1).join(" · ") }
      : { date: `#${i + 1}`, label: item };
  });
  const trackProg = clampInterp(frame, [4, 34], [0, 100]);

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <SectionHeader ctx={ctx} />
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 24,
            padding: "36px 28px",
            position: "relative",
          }}
        >
          <div
            style={{
              position: "relative",
              display: "flex",
              flexDirection: "column",
              gap: 26,
              paddingInlineStart: 36,
            }}
          >
            <div
              style={{
                position: "absolute",
                insetInlineStart: 12,
                top: 10,
                bottom: 10,
                width: 4,
                background: theme.gridLine,
              }}
            >
              <div
                style={{
                  width: "100%",
                  height: `${trackProg}%`,
                  background: theme.accent,
                }}
              />
            </div>
            {parsed.map((ev, idx) => {
              const [s, e] = stagger(idx, parsed.length, 6, 36);
              const prog = clampInterp(frame, [s, e], [0, 1]);
              return (
                <div
                  key={idx}
                  style={{
                    position: "relative",
                    opacity: prog,
                    transform: `translateY(${(1 - prog) * 18}px)`,
                  }}
                >
                  <div
                    style={{
                      position: "absolute",
                      insetInlineStart: -33,
                      top: 8,
                      width: 20,
                      height: 20,
                      borderRadius: "50%",
                      background: theme.accent,
                      border: `4px solid ${theme.card}`,
                    }}
                  />
                  <div style={{ fontSize: 22, fontWeight: 900, color: theme.accent }}>
                    {ev.date}
                  </div>
                  <div style={{ fontSize: 28, fontWeight: 800, marginTop: 4, ...safeText }}>
                    {ev.label}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const FunnelChartTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const labels = overlay.items?.length
    ? overlay.items
    : ["إجمالي المشاهدين", "استمرار 15 ثانية", "تفاعل كامل"];
  const vals = overlay.values?.length ? overlay.values : [100, 62, 34];
  const maxVal = Math.max(...vals, 1);
  const suffix = overlay.metric ?? "%";

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 26,
            padding: "36px 28px",
          }}
        >
          <SectionHeader ctx={ctx} />
          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 14 }}>
            {vals.map((val, idx) => {
              const [s, e] = stagger(idx, vals.length, 4, 34);
              const prog = clampInterp(frame, [s, e], [0, 1]);
              const widthPct = Math.max(32, (val / maxVal) * 100);
              const bg = idx === vals.length - 1 ? theme.accent : theme.secondary;
              return (
                <div
                  key={idx}
                  style={{
                    width: `${widthPct * prog}%`,
                    background: bg,
                    color: "#FAF6EC",
                    border: isEditorial ? `2px solid ${theme.border}` : "none",
                    borderRadius: isEditorial ? 6 : 14,
                    padding: "16px 20px",
                    textAlign: "center",
                    fontWeight: 900,
                    fontSize: 26,
                    opacity: prog,
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                  }}
                >
                  {labels[idx] ?? ""} · {Math.round(val * prog)}
                  {suffix}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const BulletChartTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const labels = overlay.items?.length
    ? overlay.items
    : ["بدون موبايل", "مع الموبايل"];
  const vals = overlay.values?.length ? overlay.values : [20, 46];
  const targetVal = overlay.values?.[2] ?? Math.round(Math.max(...vals, 1) * 0.75);
  const maxVal = Math.max(...vals, targetVal, 1);
  const suffix = overlay.metric ?? "%";

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <div
          style={{
            background: theme.card,
            border: cardBorder,
            boxShadow: cardShadow,
            borderRadius: isEditorial ? 8 : 26,
            padding: "36px 28px",
          }}
        >
          <SectionHeader ctx={ctx} />
          <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
            {labels.map((label, idx) => {
              const v = vals[idx] ?? 0;
              const [s, e] = stagger(idx, labels.length, 4, 34);
              const prog = clampInterp(frame, [s, e], [0, 1]);
              const pct = (v / maxVal) * 100 * prog;
              const targetPct = (targetVal / maxVal) * 100;
              return (
                <div key={idx}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      fontSize: 24,
                      fontWeight: 800,
                      marginBottom: 8,
                    }}
                  >
                    <span>{label}</span>
                    <span style={{ color: theme.accent }}>
                      {Math.round(v * prog)}
                      {suffix}
                    </span>
                  </div>
                  <div
                    style={{
                      height: 28,
                      background: theme.gridLine,
                      borderRadius: 14,
                      position: "relative",
                      overflow: "hidden",
                    }}
                  >
                    <div
                      style={{
                        width: `${pct}%`,
                        height: "100%",
                        background: idx === labels.length - 1 ? theme.accent : theme.secondary,
                        borderRadius: 14,
                      }}
                    />
                    <div
                      style={{
                        position: "absolute",
                        insetInlineStart: `${targetPct}%`,
                        top: 0,
                        bottom: 0,
                        width: 5,
                        background: theme.ink,
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const ExplainerFlowTemplate: React.FC<TemplateCtx> = (ctx) => {
  const {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    enter,
    cardShadow,
    cardBorder,
    wrapStyle,
  } = ctx;
  const nodes = overlay.items?.length
    ? overlay.items.slice(0, 4)
    : ["إدخال المعلومة", "المعالجة", "النتيجة"];

  return (
    <EditorialPaperShell
      theme={theme}
      isEditorial={isEditorial}
      transparent={overlay.transparent}
      isPortrait={isPortrait}
    >
      <div style={{ ...wrapStyle, opacity: enter }}>
        <SectionHeader ctx={ctx} />
        <div
          style={{
            display: "flex",
            flexDirection: isPortrait ? "column" : "row",
            alignItems: "center",
            justifyContent: "center",
            gap: 14,
          }}
        >
          {nodes.map((node, idx) => {
            const [s, e] = stagger(idx, nodes.length, 4, 34);
            const prog = clampInterp(frame, [s, e], [0, 1]);
            const isLast = idx === nodes.length - 1;
            return (
              <React.Fragment key={idx}>
                <div
                  style={{
                    width: isPortrait ? "100%" : "auto",
                    flex: isPortrait ? undefined : 1,
                    background: isLast ? theme.accent : theme.card,
                    color: isLast ? "#FAF6EC" : theme.ink,
                    border: cardBorder,
                    boxShadow: cardShadow,
                    borderRadius: isEditorial ? 8 : 18,
                    padding: "20px 24px",
                    textAlign: "center",
                    fontSize: 28,
                    fontWeight: 900,
                    opacity: prog,
                    transform: `scale(${0.88 + prog * 0.12})`,
                    ...safeText,
                  }}
                >
                  {node}
                </div>
                {!isLast ? (
                  <div
                    style={{
                      fontSize: 30,
                      fontWeight: 900,
                      color: theme.accent,
                      opacity: prog,
                    }}
                  >
                    {isPortrait ? "↓" : overlay.rtl ? "←" : "→"}
                  </div>
                ) : null}
              </React.Fragment>
            );
          })}
        </div>
      </div>
    </EditorialPaperShell>
  );
};

const LowerThirdTemplate: React.FC<TemplateCtx> = ({
  overlay,
  theme,
  isEditorial,
  isPortrait,
  enter,
  cardShadow,
  cardBorder,
  wrapStyle,
}) => (
  <EditorialPaperShell
    theme={theme}
    isEditorial={isEditorial}
    transparent={overlay.transparent ?? true}
    isPortrait={isPortrait}
  >
    <div
      style={{
        ...wrapStyle,
        alignSelf: overlay.rtl ? "flex-end" : "flex-start",
        width: isPortrait ? "88%" : "62%",
        opacity: enter,
        transform: `translateX(${(1 - enter) * (overlay.rtl ? 80 : -80)}px)`,
      }}
    >
      <div
        style={{
          background: theme.card,
          border: cardBorder,
          boxShadow: cardShadow,
          borderRadius: isEditorial ? 6 : 16,
          padding: "18px 26px",
          borderInlineStart: `10px solid ${theme.accent}`,
        }}
      >
        {overlay.title ? (
          <div style={{ fontSize: 32, fontWeight: 900, ...safeText }}>
            {overlay.title}
          </div>
        ) : null}
        {overlay.subtitle ? (
          <div style={{ fontSize: 22, color: theme.muted, fontWeight: 700, marginTop: 4 }}>
            {overlay.subtitle}
          </div>
        ) : null}
      </div>
    </div>
  </EditorialPaperShell>
);

const TEMPLATE_RENDERERS: Record<
  MotionOverlay["template"],
  React.FC<TemplateCtx>
> = {
  "grid-bg": GridBgTemplate,
  "bokeh-bg": BokehBgTemplate,
  "chapter-title": ChapterTitleTemplate,
  "editorial-cover": EditorialCoverTemplate,
  "stat-counter": StatCounterTemplate,
  "comparison-chart": ComparisonChartTemplate,
  "bar-chart": BarChartTemplate,
  "donut-chart": DonutChartTemplate,
  "progress-steps": ProgressStepsTemplate,
  "quote-highlight": QuoteHighlightTemplate,
  "subscribe-cta": SubscribeCtaTemplate,
  "timeline-era": TimelineEraTemplate,
  "funnel-chart": FunnelChartTemplate,
  "bullet-chart": BulletChartTemplate,
  "explainer-flow": ExplainerFlowTemplate,
  "lower-third": LowerThirdTemplate,
};

// ---------- Public Renderer ----------

export const MotionOverlayRenderer: React.FC<{
  overlay: MotionOverlay;
  fontFamily?: string;
}> = ({ overlay, fontFamily = '"Cairo", "Noto Sans Arabic", sans-serif' }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();
  const isPortrait = height > width;
  const theme = resolveTheme(overlay);
  const isEditorial = overlay.theme !== "dark";
  const enter = spring({
    frame,
    fps,
    config: { damping: 16, stiffness: 120, mass: 0.8 },
  });

  const ctx: TemplateCtx = {
    overlay,
    theme,
    isEditorial,
    isPortrait,
    frame,
    fps,
    durationInFrames,
    enter,
    cardShadow: isEditorial
      ? `8px 8px 0px ${theme.border}`
      : "0 20px 50px rgba(0,0,0,0.45)",
    cardBorder: `3px solid ${theme.border}`,
    wrapStyle: {
      width: "100%",
      maxWidth: isPortrait ? 900 : 1240,
      direction: overlay.rtl ? "rtl" : "ltr",
      fontFamily,
      color: theme.ink,
    },
  };

  const Renderer = TEMPLATE_RENDERERS[overlay.template] ?? ChapterTitleTemplate;
  const isBg =
    overlay.template === "grid-bg" || overlay.template === "bokeh-bg";

  if (isBg) {
    return (
      <FadeEdges inFrames={6} outFrames={8}>
        <Renderer {...ctx} />
      </FadeEdges>
    );
  }

  return (
    <FadeEdges inFrames={6} outFrames={8}>
      <AbsoluteFill
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          paddingLeft: 56,
          paddingRight: 56,
          pointerEvents: "none",
          ...getPlacementStyle(overlay.placement, isPortrait),
        }}
      >
        <Renderer {...ctx} />
      </AbsoluteFill>
    </FadeEdges>
  );
};
