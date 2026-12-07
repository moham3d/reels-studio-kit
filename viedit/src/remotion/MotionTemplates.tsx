import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import type { MotionOverlay } from "../types.js";

const PALETTES = {
  editorial: {
    bg: "#EFE9D8",
    card: "#FAF6EC",
    ink: "#1A1612",
    accent: "#8B3A2B",
    secondary: "#4A7C9B",
    highlight: "#FDE047",
    border: "#1A1612",
    gridLine: "rgba(26, 22, 18, 0.06)",
    muted: "#574F45",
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

function resolveTheme(ov: MotionOverlay) {
  const base = ov.theme === "dark" ? PALETTES.dark : PALETTES.editorial;
  return {
    ...base,
    bg: ov.bgColor || base.bg,
    ink: ov.inkColor || base.ink,
    accent: ov.accentColor || base.accent,
  };
}

function getPlacementStyle(placement: MotionOverlay["placement"]): React.CSSProperties {
  if (placement === "top") {
    return { justifyContent: "flex-start", paddingTop: 120 };
  }
  if (placement === "bottom") {
    return { justifyContent: "flex-end", paddingBottom: 340 };
  }
  return { justifyContent: "center" };
}

const EditorialPaperShell: React.FC<{
  theme: ReturnType<typeof resolveTheme>;
  isEditorial: boolean;
  transparent?: boolean;
  children: React.ReactNode;
}> = ({ theme, isEditorial, transparent, children }) => {
  if (transparent) {
    return <>{children}</>;
  }
  return (
    <AbsoluteFill
      style={{
        backgroundColor: theme.bg,
        backgroundImage: `linear-gradient(${theme.gridLine} 1px, transparent 1px), linear-gradient(90deg, ${theme.gridLine} 1px, transparent 1px)`,
        backgroundSize: "24px 24px",
        padding: isEditorial ? 36 : 28,
      }}
    >
      {isEditorial ? (
        <div
          style={{
            width: "100%",
            height: "100%",
            border: `5px solid ${theme.border}`,
            padding: 10,
            boxSizing: "border-box",
          }}
        >
          <div
            style={{
              width: "100%",
              height: "100%",
              border: `2px solid ${theme.border}`,
              padding: "48px 42px",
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

export const MotionOverlayRenderer: React.FC<{
  overlay: MotionOverlay;
  fontFamily?: string;
}> = ({ overlay, fontFamily = '"Cairo", "Noto Sans Arabic", sans-serif' }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const theme = resolveTheme(overlay);
  const isEditorial = overlay.theme !== "dark";
  const dir = overlay.rtl !== false ? "rtl" : "ltr";

  const enter = spring({ frame, fps, config: { damping: 14, stiffness: 110 } });
  const exitFrames = Math.min(10, Math.floor(durationInFrames * 0.15));
  const exit =
    exitFrames > 0
      ? interpolate(
          frame,
          [durationInFrames - exitFrames, durationInFrames],
          [1, 0],
          { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
        )
      : 1;

  const cardShadow = isEditorial
    ? `10px 10px 0 ${theme.border}`
    : "0 20px 60px rgba(0,0,0,0.55)";

  const wrapStyle: React.CSSProperties = {
    fontFamily,
    direction: dir,
    color: theme.ink,
    opacity: exit,
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    width: "100%",
    height: "100%",
    padding: "0 48px",
    boxSizing: "border-box",
    ...getPlacementStyle(overlay.placement),
  };

  // 1. Background: Grid Pulse
  if (overlay.template === "grid-bg") {
    const pulse = interpolate(Math.sin((frame / fps) * 2.2), [-1, 1], [0.85, 1]);
    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={false}>
        <div style={{ opacity: pulse, width: "100%", height: "100%" }} />
      </EditorialPaperShell>
    );
  }

  // 2. Background: Bokeh Circles
  if (overlay.template === "bokeh-bg") {
    const dots = [0, 1, 2, 3, 4, 5];
    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <AbsoluteFill style={{ pointerEvents: "none", overflow: "hidden" }}>
          {dots.map((i) => {
            const dx = Math.sin(frame / 28 + i * 1.4) * 45;
            const dy = Math.cos(frame / 34 + i * 0.9) * 55;
            const size = 140 + (i % 3) * 80;
            return (
              <div
                key={i}
                style={{
                  position: "absolute",
                  left: `${12 + (i * 17) % 72}%`,
                  top: `${10 + (i * 23) % 70}%`,
                  width: size,
                  height: size,
                  borderRadius: "50%",
                  background: i % 2 === 0 ? theme.accent : theme.secondary,
                  opacity: isEditorial ? 0.1 : 0.16,
                  transform: `translate(${dx}px, ${dy}px)`,
                }}
              />
            );
          })}
        </AbsoluteFill>
      </EditorialPaperShell>
    );
  }

  // 3. Chapter Title
  if (overlay.template === "chapter-title") {
    const lineW = interpolate(enter, [0, 1], [0, 100]);
    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={{ ...wrapStyle, transform: `translateY(${(1 - enter) * 36}px)` }}>
          {overlay.kicker ? (
            <div
              style={{
                background: theme.secondary,
                color: "#FAF6EC",
                border: `3px solid ${theme.border}`,
                padding: "10px 28px",
                fontSize: 30,
                fontWeight: 800,
                marginBottom: 24,
              }}
            >
              {overlay.kicker}
            </div>
          ) : null}
          <div style={{ fontSize: 66, fontWeight: 900, textAlign: "center", lineHeight: 1.2 }}>
            {overlay.title}
          </div>
          <div
            style={{
              width: `${lineW * 0.55}%`,
              height: 6,
              background: theme.accent,
              marginTop: 22,
              borderRadius: 4,
            }}
          />
          {overlay.subtitle ? (
            <div
              style={{
                marginTop: 22,
                fontSize: 36,
                fontWeight: 700,
                color: theme.muted,
                textAlign: "center",
              }}
            >
              {overlay.subtitle}
            </div>
          ) : null}
        </div>
      </EditorialPaperShell>
    );
  }

  // 4. Stat Counter (with animated ring + comma count-up)
  if (overlay.template === "stat-counter") {
    const targetVal =
      overlay.values && overlay.values.length > 0
        ? overlay.values[0]
        : parseFloat(String(overlay.metric || "100").replace(/[^\d.-]/g, "")) || 100;
    const progress = interpolate(frame, [0, Math.min(45, durationInFrames * 0.65)], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const currentNum = Math.round(targetVal * progress);
    const displayStr = overlay.metric
      ? overlay.metric.replace(/[\d,.]+/, currentNum.toLocaleString("en-US"))
      : currentNum.toLocaleString("en-US");
    const ringCircum = 2 * Math.PI * 130;
    const ringOffset = ringCircum * (1 - Math.min(1, progress));

    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={{ ...wrapStyle, transform: `scale(${0.92 + 0.08 * enter})` }}>
          {overlay.kicker ? (
            <div
              style={{
                background: theme.accent,
                color: "#FAF6EC",
                border: `3px solid ${theme.border}`,
                padding: "10px 30px",
                fontSize: 30,
                fontWeight: 800,
                marginBottom: 26,
              }}
            >
              {overlay.kicker}
            </div>
          ) : null}
          <div
            style={{
              background: theme.card,
              border: `4px solid ${theme.border}`,
              boxShadow: cardShadow,
              borderRadius: isEditorial ? 8 : 28,
              padding: "44px 52px",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 18,
              width: "100%",
              maxWidth: 820,
            }}
          >
            <svg width={300} height={300} viewBox="0 0 300 300">
              <circle
                cx={150}
                cy={150}
                r={130}
                fill="none"
                stroke={theme.gridLine}
                strokeWidth={20}
              />
              <circle
                cx={150}
                cy={150}
                r={130}
                fill="none"
                stroke={theme.accent}
                strokeWidth={20}
                strokeDasharray={ringCircum}
                strokeDashoffset={ringOffset}
                strokeLinecap="round"
                transform="rotate(-90 150 150)"
              />
              <text
                x={150}
                y={166}
                textAnchor="middle"
                fontSize={72}
                fontWeight={900}
                fill={theme.accent}
              >
                {displayStr}
              </text>
            </svg>
            <div style={{ fontSize: 48, fontWeight: 900, textAlign: "center" }}>
              {overlay.title}
            </div>
            {overlay.subtitle ? (
              <div style={{ fontSize: 32, fontWeight: 700, color: theme.muted, textAlign: "center" }}>
                {overlay.subtitle}
              </div>
            ) : null}
          </div>
        </div>
      </EditorialPaperShell>
    );
  }

  // 5. Comparison Chart (Side-by-side animated bars)
  if (overlay.template === "comparison-chart") {
    const labels = overlay.items && overlay.items.length >= 2 ? overlay.items : ["بدون", "مع"];
    const vals = overlay.values && overlay.values.length >= 2 ? overlay.values : [50, 96];
    const maxV = Math.max(...vals, 1);
    const bar1 = spring({ frame: Math.max(0, frame - 4), fps, config: { damping: 14 } });
    const bar2 = spring({ frame: Math.max(0, frame - 14), fps, config: { damping: 14 } });

    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={wrapStyle}>
          <div style={{ fontSize: 52, fontWeight: 900, textAlign: "center", marginBottom: 32 }}>
            {overlay.title}
          </div>
          <div
            style={{
              width: "100%",
              maxWidth: 860,
              background: theme.card,
              border: `4px solid ${theme.border}`,
              boxShadow: cardShadow,
              borderRadius: isEditorial ? 8 : 24,
              padding: "40px 44px",
              display: "flex",
              flexDirection: "column",
              gap: 32,
            }}
          >
            {[0, 1].map((idx) => {
              const anim = idx === 0 ? bar1 : bar2;
              const pct = Math.max(8, (vals[idx] / maxV) * 100) * anim;
              const col = idx === 0 ? theme.secondary : theme.accent;
              return (
                <div key={idx} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 34, fontWeight: 800 }}>
                    <span>{labels[idx]}</span>
                    <span style={{ color: col }}>{Math.round(vals[idx] * anim)}%</span>
                  </div>
                  <div
                    style={{
                      width: "100%",
                      height: 46,
                      border: `3px solid ${theme.border}`,
                      background: theme.bg,
                    }}
                  >
                    <div style={{ width: `${pct}%`, height: "100%", background: col }} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </EditorialPaperShell>
    );
  }

  // 6. Bar Chart (Multi-item staggered bars)
  if (overlay.template === "bar-chart") {
    const labels = overlay.items && overlay.items.length > 0 ? overlay.items : ["A", "B", "C"];
    const vals =
      overlay.values && overlay.values.length >= labels.length
        ? overlay.values
        : labels.map((_, i) => 40 + i * 25);
    const maxV = Math.max(...vals, 1);

    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={wrapStyle}>
          <div style={{ fontSize: 52, fontWeight: 900, textAlign: "center", marginBottom: 30 }}>
            {overlay.title}
          </div>
          <div
            style={{
              width: "100%",
              maxWidth: 860,
              background: theme.card,
              border: `4px solid ${theme.border}`,
              boxShadow: cardShadow,
              borderRadius: isEditorial ? 8 : 24,
              padding: "36px 40px",
              display: "flex",
              alignItems: "flex-end",
              justifyContent: "space-around",
              height: 520,
              gap: 24,
            }}
          >
            {labels.slice(0, 5).map((lbl, idx) => {
              const s = spring({ frame: Math.max(0, frame - idx * 6), fps, config: { damping: 14 } });
              const h = Math.max(24, (vals[idx] / maxV) * 340 * s);
              return (
                <div
                  key={idx}
                  style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 12, flex: 1 }}
                >
                  <div style={{ fontSize: 32, fontWeight: 900, color: theme.accent }}>
                    {Math.round(vals[idx] * s)}
                  </div>
                  <div
                    style={{
                      width: "70%",
                      height: h,
                      background: idx % 2 === 0 ? theme.secondary : theme.accent,
                      border: `3px solid ${theme.border}`,
                    }}
                  />
                  <div style={{ fontSize: 26, fontWeight: 800, textAlign: "center" }}>{lbl}</div>
                </div>
              );
            })}
          </div>
        </div>
      </EditorialPaperShell>
    );
  }

  // 7. Donut Chart
  if (overlay.template === "donut-chart") {
    const pctVal = overlay.values && overlay.values.length > 0 ? Math.min(100, Math.max(0, overlay.values[0])) : 66;
    const anim = spring({ frame, fps, config: { damping: 16, stiffness: 90 } });
    const r = 150;
    const circ = 2 * Math.PI * r;
    const dashOffset = circ * (1 - (pctVal / 100) * anim);

    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={wrapStyle}>
          {overlay.kicker ? (
            <div
              style={{
                background: theme.secondary,
                color: "#FAF6EC",
                border: `3px solid ${theme.border}`,
                padding: "10px 28px",
                fontSize: 30,
                fontWeight: 800,
                marginBottom: 24,
              }}
            >
              {overlay.kicker}
            </div>
          ) : null}
          <div style={{ fontSize: 54, fontWeight: 900, textAlign: "center", marginBottom: 28 }}>
            {overlay.title}
          </div>
          <svg width={380} height={380} viewBox="0 0 380 380">
            <circle cx={190} cy={190} r={r} fill="none" stroke={theme.gridLine} strokeWidth={36} />
            <circle
              cx={190}
              cy={190}
              r={r}
              fill="none"
              stroke={theme.secondary}
              strokeWidth={36}
              strokeDasharray={circ}
              strokeDashoffset={dashOffset}
              transform="rotate(-90 190 190)"
            />
            <text x={190} y={208} textAnchor="middle" fontSize={82} fontWeight={900} fill={theme.accent}>
              {Math.round(pctVal * anim)}%
            </text>
          </svg>
          {overlay.subtitle ? (
            <div style={{ marginTop: 22, fontSize: 34, fontWeight: 800, textAlign: "center" }}>
              {overlay.subtitle}
            </div>
          ) : null}
        </div>
      </EditorialPaperShell>
    );
  }

  // 8. Progress Steps (Sequential nodes)
  if (overlay.template === "progress-steps") {
    const steps = overlay.items && overlay.items.length > 0 ? overlay.items : ["الخطوة 1", "الخطوة 2", "الخطوة 3"];
    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={wrapStyle}>
          <div style={{ fontSize: 54, fontWeight: 900, textAlign: "center", marginBottom: 32 }}>
            {overlay.title}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 22, width: "100%", maxWidth: 820 }}>
            {steps.map((st, idx) => {
              const s = spring({ frame: Math.max(0, frame - idx * 12), fps, config: { damping: 14 } });
              const isLast = idx === steps.length - 1;
              return (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 20,
                    background: isLast ? theme.accent : theme.card,
                    color: isLast ? "#FAF6EC" : theme.ink,
                    border: `4px solid ${theme.border}`,
                    boxShadow: cardShadow,
                    borderRadius: isEditorial ? 8 : 20,
                    padding: "24px 30px",
                    opacity: s,
                    transform: `translateX(${(1 - s) * (dir === "rtl" ? 40 : -40)}px)`,
                  }}
                >
                  <div
                    style={{
                      width: 52,
                      height: 52,
                      borderRadius: "50%",
                      background: isLast ? "#FAF6EC" : theme.secondary,
                      color: isLast ? theme.accent : "#FAF6EC",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      fontSize: 30,
                      fontWeight: 900,
                      flexShrink: 0,
                    }}
                  >
                    {idx + 1}
                  </div>
                  <div style={{ fontSize: 36, fontWeight: 800 }}>{st}</div>
                </div>
              );
            })}
          </div>
        </div>
      </EditorialPaperShell>
    );
  }

  // 9. Quote Highlight (Research paper card + animated yellow highlighter swipe!)
  if (overlay.template === "quote-highlight") {
    const hlProgress = interpolate(frame, [10, 38], [0, 100], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const text = overlay.title || "";
    const hl = overlay.highlightText || "";
    const parts = hl && text.includes(hl) ? text.split(hl) : [text];

    return (
      <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent}>
        <div style={{ ...wrapStyle, transform: `scale(${0.94 + 0.06 * enter})` }}>
          <div
            style={{
              width: "100%",
              maxWidth: 880,
              background: "#FFFFFF",
              color: "#111827",
              border: `4px solid ${theme.border}`,
              boxShadow: cardShadow,
              borderRadius: isEditorial ? 6 : 20,
              padding: "42px 46px",
              direction: dir,
              textAlign: dir === "rtl" ? "right" : "left",
            }}
          >
            {overlay.kicker ? (
              <div style={{ fontSize: 24, fontWeight: 800, color: "#4A7C9B", marginBottom: 14 }}>
                {overlay.kicker}
              </div>
            ) : null}
            <div style={{ fontSize: 38, fontWeight: 800, lineHeight: 1.5 }}>
              {parts.length > 1 ? (
                <>
                  {parts[0]}
                  <span
                    style={{
                      background: `linear-gradient(90deg, ${theme.highlight} ${hlProgress}%, transparent ${hlProgress}%)`,
                      padding: "2px 8px",
                      borderRadius: 6,
                    }}
                  >
                    {hl}
                  </span>
                  {parts.slice(1).join(hl)}
                </>
              ) : (
                text
              )}
            </div>
            {overlay.subtitle ? (
              <div style={{ marginTop: 18, fontSize: 24, color: "#475569", fontWeight: 700 }}>
                {overlay.subtitle}
              </div>
            ) : null}
          </div>
        </div>
      </EditorialPaperShell>
    );
  }

  // 10. Subscribe / Follow CTA Pill
  const pulseScale = 1 + Math.sin(frame / 6) * 0.04;
  return (
    <EditorialPaperShell theme={theme} isEditorial={isEditorial} transparent={overlay.transparent ?? true}>
      <div style={{ ...wrapStyle, transform: `scale(${enter * pulseScale})` }}>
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
          <div style={{ fontSize: 44, fontWeight: 900 }}>{overlay.title}</div>
          {overlay.subtitle ? (
            <div style={{ fontSize: 28, fontWeight: 700, opacity: 0.92, marginTop: 6 }}>
              {overlay.subtitle}
            </div>
          ) : null}
        </div>
      </div>
    </EditorialPaperShell>
  );
};
