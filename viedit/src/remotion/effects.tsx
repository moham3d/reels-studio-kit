import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
  Solid,
  Sequence,
  type EffectDescriptor,
} from "remotion";
import { LightLeak } from "@remotion/light-leaks";
import { noise2D } from "@remotion/noise";
import { chromaticAberration } from "@remotion/effects/chromatic-aberration";
import { duotone } from "@remotion/effects/duotone";
import { fisheye } from "@remotion/effects/fisheye";
import { lensBlur } from "@remotion/effects/lens-blur";
import { pixelate } from "@remotion/effects/pixelate";
import { rainFall } from "@remotion/effects/rain-fall";
import { scanlines } from "@remotion/effects/scanlines";
import { snowFall } from "@remotion/effects/snow-fall";
import { starburst } from "@remotion/effects/starburst";
import { thermalVision } from "@remotion/effects/thermal-vision";
import { whiteNoise } from "@remotion/effects/white-noise";
import { zoomBlur } from "@remotion/effects/zoom-blur";
import QRCode from "qrcode";
import type {
  BrandBadgeConfig,
  CameraMotionType,
  CtaEndCardConfig,
  ProgressBarConfig,
  VideoEffectType,
  VisualEffectsConfig,
} from "../types.js";

export function computeCameraMotionStyle(
  motion: CameraMotionType,
  frame: number,
  durationInFrames: number,
  fps: number,
  seedKey: string
): React.CSSProperties {
  if (motion === "none") return {};

  const maxF = Math.max(1, durationInFrames - 1);
  const progress = Math.min(1, Math.max(0, frame / maxF));
  const tSec = frame / fps;

  if (motion === "slow-zoom-in") {
    const scale = interpolate(progress, [0, 1], [1.0, 1.09]);
    return { transform: `scale(${scale.toFixed(4)})` };
  }

  if (motion === "slow-zoom-out") {
    const scale = interpolate(progress, [0, 1], [1.09, 1.0]);
    return { transform: `scale(${scale.toFixed(4)})` };
  }

  if (motion === "punch-in") {
    const pop = spring({
      frame,
      fps,
      config: { damping: 16, stiffness: 240, mass: 0.7 },
    });
    const scale = interpolate(pop, [0, 1], [1.0, 1.14]);
    return { transform: `scale(${scale.toFixed(4)})` };
  }

  if (motion === "ken-burns") {
    const scale = interpolate(progress, [0, 1], [1.04, 1.14]);
    const tx = interpolate(progress, [0, 1], [-1.8, 1.8]);
    const ty = interpolate(progress, [0, 1], [-1.2, 1.2]);
    return {
      transform: `translate(${tx.toFixed(2)}%, ${ty.toFixed(2)}%) scale(${scale.toFixed(4)})`,
    };
  }

  if (motion === "handheld") {
    const nx = noise2D(`${seedKey}-x`, tSec * 0.65, 0) * 1.4;
    const ny = noise2D(`${seedKey}-y`, 0, tSec * 0.65) * 1.1;
    const rot = noise2D(`${seedKey}-r`, tSec * 0.45, 1.5) * 0.7;
    return {
      transform: `translate(${nx.toFixed(2)}%, ${ny.toFixed(2)}%) rotate(${rot.toFixed(2)}deg) scale(1.05)`,
    };
  }

  if (motion === "impact-shake") {
    const decay = Math.exp(-tSec * 8.5);
    const sx = noise2D(`${seedKey}-sx`, tSec * 18, 0) * 3.2 * decay;
    const sy = noise2D(`${seedKey}-sy`, 0, tSec * 18) * 2.6 * decay;
    const scale = 1.06 - 0.04 * (1 - decay);
    return {
      transform: `translate(${sx.toFixed(2)}%, ${sy.toFixed(2)}%) scale(${scale.toFixed(4)})`,
    };
  }

  return {};
}

export function buildVideoEffects(
  effectType: VideoEffectType,
  frame: number,
  fps: number
): EffectDescriptor<unknown>[] {
  if (effectType === "none") return [];
  const t = frame / fps;

  switch (effectType) {
    case "chromatic-aberration":
      return [
        chromaticAberration({
          amount: 5.5 + Math.sin(t * 4) * 2.5,
          angle: 0,
        }),
      ];
    case "zoom-blur":
      return [
        zoomBlur({
          amount: 24,
          center: [0.5, 0.5],
          samples: 20,
        }),
      ];
    case "lens-blur":
      return [
        lensBlur({
          radius: 10,
          irisShape: "hexagon",
          samples: 48,
        }),
      ];
    case "fisheye":
      return [
        fisheye({
          fieldOfView: 2.0,
          zoom: 1.06,
        }),
      ];
    case "duotone":
      return [
        duotone({
          darkColor: "#0F172A",
          lightColor: "#FACC15",
          threshold: 0.46,
        }),
      ];
    case "thermal-vision":
      return [thermalVision({ amount: 0.9 })];
    case "pixelate":
      return [pixelate({ blockSize: 16 })];
    case "crt-glitch":
      return [
        scanlines({ amount: 0.25, spacing: 4, thickness: 1, offset: frame * 0.5 }),
        chromaticAberration({ amount: 5, angle: 0 }),
        whiteNoise({ amount: 0.08, seed: frame }),
      ];
    default:
      return [];
  }
}

export const VisualEffectsLayer: React.FC<{
  visualEffects?: VisualEffectsConfig;
}> = ({ visualEffects }) => {
  const frame = useCurrentFrame();
  const { width, height, fps, durationInFrames } = useVideoConfig();
  if (!visualEffects) return null;

  const t = frame / fps;

  const vigCfg =
    visualEffects.vignette === true
      ? { enabled: true, amount: 0.45, radius: 0.62 }
      : visualEffects.vignette && visualEffects.vignette.enabled !== false
        ? {
            enabled: true,
            amount: visualEffects.vignette.amount ?? 0.45,
            radius: visualEffects.vignette.radius ?? 0.62,
          }
        : null;

  const grainCfg =
    visualEffects.filmGrain === true
      ? { enabled: true, amount: 0.08 }
      : visualEffects.filmGrain && visualEffects.filmGrain.enabled !== false
        ? { enabled: true, amount: visualEffects.filmGrain.amount ?? 0.08 }
        : null;

  const scanCfg =
    visualEffects.scanlines === true
      ? { enabled: true, opacity: 0.22 }
      : visualEffects.scanlines && visualEffects.scanlines.enabled !== false
        ? { enabled: true, opacity: visualEffects.scanlines.opacity ?? 0.22 }
        : null;

  const leakCfg =
    visualEffects.lightLeak === true
      ? {
          enabled: true,
          seed: 1,
          hueShift: 0,
          opacity: 0.42,
          atSec: 0,
          durationSec: durationInFrames / fps,
        }
      : visualEffects.lightLeak && visualEffects.lightLeak.enabled !== false
        ? {
            enabled: true,
            seed: visualEffects.lightLeak.seed ?? 1,
            hueShift: visualEffects.lightLeak.hueShift ?? 0,
            opacity: visualEffects.lightLeak.opacity ?? 0.42,
            atSec: visualEffects.lightLeak.atSec ?? 0,
            durationSec:
              visualEffects.lightLeak.durationSec ?? durationInFrames / fps,
          }
        : null;

  const particles = visualEffects.particles ?? "none";

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      {particles === "snow" ? (
        <Solid
          width={width}
          height={height}
          color="transparent"
          effects={[
            snowFall({
              time: t,
              flakes: 2200,
              size: 3.5,
              speed: 110,
              opacity: 0.78,
              compositeWithOriginal: true,
            }),
          ]}
        />
      ) : null}

      {particles === "rain" ? (
        <Solid
          width={width}
          height={height}
          color="transparent"
          effects={[
            rainFall({
              time: t,
              drops: 12000,
              size: 1.3,
              speed: 3600,
              opacity: 0.35,
              appearance: "soft-solid",
              compositeWithOriginal: true,
            }),
          ]}
        />
      ) : null}

      {particles === "starburst" ? (
        <AbsoluteFill style={{ mixBlendMode: "screen", opacity: 0.16 }}>
          <Solid
            width={width}
            height={height}
            color="transparent"
            effects={[
              starburst({
                rays: 18,
                colors: ["#FACC15", "rgba(0,0,0,0)"],
                rotation: (t * 14) % 360,
                smoothness: 0.45,
              }),
            ]}
          />
        </AbsoluteFill>
      ) : null}

      {leakCfg ? (() => {
        const lw = Math.max(240, Math.round(width / 4));
        const lh = Math.max(135, Math.round(height / 4));
        return (
          <Sequence
            from={Math.max(0, Math.round(leakCfg.atSec * fps))}
            durationInFrames={Math.max(1, Math.round(leakCfg.durationSec * fps))}
          >
            <AbsoluteFill
              style={{ mixBlendMode: "screen", opacity: leakCfg.opacity }}
            >
              <div
                style={{
                  width: lw,
                  height: lh,
                  transform: `scale(${(width / lw).toFixed(4)}, ${(height / lh).toFixed(4)})`,
                  transformOrigin: "top left",
                }}
              >
                <LightLeak
                  seed={leakCfg.seed}
                  hueShift={leakCfg.hueShift}
                  width={lw}
                  height={lh}
                />
              </div>
            </AbsoluteFill>
          </Sequence>
        );
      })() : null}

      {scanCfg ? (
        <AbsoluteFill style={{ mixBlendMode: "multiply", opacity: scanCfg.opacity }}>
          <Solid
            width={width}
            height={height}
            color="#FFFFFF"
            effects={[
              scanlines({
                amount: 0.65,
                spacing: 5,
                thickness: 1.5,
                offset: frame * 0.4,
              }),
            ]}
          />
        </AbsoluteFill>
      ) : null}

      {grainCfg ? (() => {
        const gw = Math.max(320, Math.round(width / 2));
        const gh = Math.max(180, Math.round(height / 2));
        return (
          <AbsoluteFill
            style={{
              mixBlendMode: "overlay",
              opacity: Math.min(1, grainCfg.amount * 2.5),
            }}
          >
            <div
              style={{
                width: gw,
                height: gh,
                transform: `scale(${(width / gw).toFixed(4)}, ${(height / gh).toFixed(4)})`,
                transformOrigin: "top left",
              }}
            >
              <Solid
                width={gw}
                height={gh}
                color="#808080"
                effects={[whiteNoise({ amount: 0.35, seed: frame })]}
              />
            </div>
          </AbsoluteFill>
        );
      })() : null}

      {vigCfg ? (
        <AbsoluteFill
          style={{
            background: `radial-gradient(ellipse at 50% 50%, rgba(0,0,0,0) ${Math.round(vigCfg.radius * 72)}%, rgba(0,0,0,${vigCfg.amount}) 100%)`,
          }}
        />
      ) : null}
    </AbsoluteFill>
  );
};

export const ProgressBarOverlay: React.FC<{ config?: ProgressBarConfig }> = ({
  config,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  if (!config || config.enabled === false) return null;

  const pct = Math.min(100, Math.max(0, (frame / Math.max(1, durationInFrames - 1)) * 100));
  const posStyle: React.CSSProperties =
    config.position === "bottom" ? { bottom: 0 } : { top: 0 };

  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        height: config.heightPx,
        background: config.trackColor,
        pointerEvents: "none",
        ...posStyle,
      }}
    >
      <div
        style={{
          width: `${pct.toFixed(2)}%`,
          height: "100%",
          background: config.color,
          boxShadow: `0 0 12px ${config.color}`,
        }}
      />
    </div>
  );
};

export const BrandBadgeOverlay: React.FC<{ config?: BrandBadgeConfig }> = ({
  config,
}) => {
  if (!config) return null;

  const posMap: Record<BrandBadgeConfig["position"], React.CSSProperties> = {
    "top-left": { top: 44, left: 38 },
    "top-right": { top: 44, right: 38 },
    "bottom-left": { bottom: 44, left: 38 },
    "bottom-right": { bottom: 44, right: 38 },
  };

  return (
    <div
      style={{
        position: "absolute",
        padding: "10px 20px",
        borderRadius: 999,
        background: "rgba(10, 12, 18, 0.72)",
        border: `1.5px solid ${config.accentColor}`,
        backdropFilter: "blur(10px)",
        display: "flex",
        alignItems: "center",
        gap: 10,
        pointerEvents: "none",
        ...posMap[config.position],
      }}
    >
      <span
        style={{
          width: 10,
          height: 10,
          borderRadius: "50%",
          background: config.accentColor,
          display: "inline-block",
        }}
      />
      <span
        style={{
          color: "#FFFFFF",
          fontSize: 24,
          fontWeight: 800,
          fontFamily: "'Cairo', system-ui, sans-serif",
        }}
      >
        {config.text}
      </span>
      {config.subtext ? (
        <span
          style={{
            color: config.accentColor,
            fontSize: 20,
            fontWeight: 700,
            fontFamily: "'Cairo', system-ui, sans-serif",
          }}
        >
          {config.subtext}
        </span>
      ) : null}
    </div>
  );
};

export const QrSvgCode: React.FC<{ url: string; size?: number }> = ({
  url,
  size = 156,
}) => {
  const qr = QRCode.create(url, { errorCorrectionLevel: "M" });
  const modules = qr.modules;
  const count = modules.size;
  const cells: React.ReactNode[] = [];

  for (let r = 0; r < count; r++) {
    for (let c = 0; c < count; c++) {
      if (modules.get(r, c)) {
        cells.push(
          <rect key={`${r}-${c}`} x={c} y={r} width={1} height={1} fill="#0F172A" />
        );
      }
    }
  }

  return (
    <div
      style={{
        padding: 12,
        borderRadius: 18,
        background: "#FFFFFF",
        boxShadow: "0 12px 32px rgba(0,0,0,0.45)",
        display: "inline-flex",
      }}
    >
      <svg
        width={size}
        height={size}
        viewBox={`-2 -2 ${count + 4} ${count + 4}`}
        shapeRendering="crispEdges"
      >
        <rect x={-2} y={-2} width={count + 4} height={count + 4} fill="#FFFFFF" />
        {cells}
      </svg>
    </div>
  );
};

export const CtaEndCardScene: React.FC<{
  config: CtaEndCardConfig;
  qrUrl?: string;
}> = ({ config, qrUrl }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({
    frame,
    fps,
    config: { damping: 16, stiffness: 200, mass: 0.75 },
  });
  const scale = interpolate(s, [0, 1], [0.88, 1]);
  const opacity = Math.min(1, frame / 6);

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at 50% 42%, rgba(250,204,21,0.16), ${config.backgroundColor} 68%)`,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: 72,
        textAlign: "center",
      }}
    >
      <div
        style={{
          opacity,
          transform: `scale(${scale.toFixed(4)})`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 24,
        }}
      >
        <div
          style={{
            fontSize: 68,
            fontWeight: 900,
            color: "#FFFFFF",
            lineHeight: 1.2,
            fontFamily: "'Cairo', 'Playpen Sans Arabic', system-ui, sans-serif",
          }}
        >
          {config.title}
        </div>
        {config.subtitle ? (
          <div
            style={{
              fontSize: 38,
              fontWeight: 700,
              color: "#CBD5E1",
              fontFamily: "'Cairo', system-ui, sans-serif",
            }}
          >
            {config.subtitle}
          </div>
        ) : null}
        {qrUrl ? <QrSvgCode url={qrUrl} size={220} /> : null}
        {config.handle ? (
          <div
            style={{
              padding: "12px 34px",
              borderRadius: 999,
              background: config.accentColor,
              color: "#0F172A",
              fontSize: 34,
              fontWeight: 900,
              fontFamily: "'Cairo', system-ui, sans-serif",
            }}
          >
            {config.handle}
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};
