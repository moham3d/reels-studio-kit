import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { runBinary } from "./ffmpeg.js";
import { resolveProjectPaths } from "./project.js";

export interface HyperframeSceneOptions {
  width?: number;
  height?: number;
  fps?: number;
  durationSec?: number;
  html?: string;
}

export function buildStarterHyperframeHtml(
  sceneId: string,
  options?: HyperframeSceneOptions
): string {
  const width = options?.width ?? 1080;
  const height = options?.height ?? 1920;
  const fps = options?.fps ?? 30;
  const durationSec = options?.durationSec ?? 3;

  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${width}, initial-scale=1.0" />
  <title>${sceneId}</title>
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: ${width}px;
      height: ${height}px;
      overflow: hidden;
      background: transparent;
      font-family: system-ui, -apple-system, sans-serif;
    }
    .card {
      position: absolute;
      left: 50%;
      bottom: 240px;
      transform: translateX(-50%);
      padding: 28px 44px;
      border-radius: 24px;
      background: rgba(15, 23, 42, 0.88);
      color: #f8fafc;
      border: 2px solid rgba(56, 189, 248, 0.55);
      font-size: 46px;
      font-weight: 700;
      text-align: center;
      backdrop-filter: blur(12px);
    }
  </style>
</head>
<body data-fps="${fps}" data-duration="${durationSec}">
  <div data-composition-id="${sceneId}" data-width="${width}" data-height="${height}" data-duration="${durationSec}" style="position:relative;width:${width}px;height:${height}px;">
    <div class="card" data-start="0" data-duration="${durationSec}">
      ${sceneId}
    </div>
  </div>
  <script>
    const tl = gsap.timeline();
    tl.from(".card", { y: 40, opacity: 0, duration: 0.45, ease: "power3.out" });
    window.__timelines = window.__timelines || {};
    window.__timelines[${JSON.stringify(sceneId)}] = tl;
  </script>
</body>
</html>
`;
}

export type StickmanIcon =
  | "bottle"
  | "shredder"
  | "pot"
  | "shorts"
  | "chart"
  | "check"
  | "alert"
  | "spark";

export interface StickmanBeat {
  label: string;
  stepText?: string;
  icon?: StickmanIcon;
}

export interface StickmanBrollOptions {
  title: string;
  beats: StickmanBeat[];
  placement?: "top" | "bottom-above-captions";
  durationSec?: number;
  width?: number;
  height?: number;
  fps?: number;
  rtl?: boolean;
  accentColor?: string;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderBeatGlyph(icon: StickmanIcon, cx: number, accent: string): string {
  switch (icon) {
    case "bottle":
      return `<g transform="translate(${cx - 14}, 72)">
        <rect x="6" y="0" width="16" height="9" rx="2" fill="#38BDF8" />
        <path d="M 4 9 L 24 9 L 28 22 L 28 60 Q 28 66 22 66 L 6 66 Q 0 66 0 60 L 0 22 Z" fill="rgba(56, 189, 248, 0.35)" stroke="#7DD3FC" stroke-width="3" />
      </g>`;
    case "shredder":
      return `<g transform="translate(${cx - 40}, 126)">
        <polygon points="6,0 74,0 64,26 16,26" fill="none" stroke="${accent}" stroke-width="3.5" stroke-linejoin="round" />
        <rect x="12" y="26" width="56" height="56" rx="8" fill="rgba(245, 158, 11, 0.14)" stroke="${accent}" stroke-width="3.5" />
        <circle cx="28" cy="54" r="9" fill="none" stroke="#FDE68A" stroke-width="3" stroke-dasharray="6 4" />
        <circle cx="52" cy="54" r="9" fill="none" stroke="#FDE68A" stroke-width="3" stroke-dasharray="6 4" />
      </g>`;
    case "pot":
      return `<g>
        <path d="M ${cx - 58} 120 L ${cx + 58} 120 L ${cx + 48} 188 Q ${cx + 44} 202 ${cx} 202 Q ${cx - 44} 202 ${cx - 48} 188 Z" fill="rgba(249, 115, 22, 0.25)" stroke="#FB923C" stroke-width="4" stroke-linejoin="round" />
        <path d="M ${cx - 32} 214 Q ${cx - 20} 194 ${cx - 12} 214 Q ${cx} 188 ${cx + 12} 214 Q ${cx + 24} 194 ${cx + 34} 214" fill="none" stroke="#F97316" stroke-width="4" stroke-linecap="round" />
      </g>`;
    case "shorts":
      return `<g transform="translate(${cx - 54}, 96)">
        <rect x="6" y="0" width="96" height="18" rx="4" fill="${accent}" stroke="#FFFBEB" stroke-width="3" />
        <path d="M 6 18 L 102 18 L 112 96 L 62 96 L 54 64 L 46 96 L -4 96 Z" fill="rgba(250, 204, 21, 0.25)" stroke="#FFFBEB" stroke-width="4" stroke-linejoin="round" />
      </g>`;
    case "chart":
      return `<g>
        <rect x="${cx - 44}" y="148" width="22" height="58" rx="4" fill="rgba(250,204,21,0.3)" stroke="${accent}" stroke-width="3" />
        <rect x="${cx - 11}" y="114" width="22" height="92" rx="4" fill="rgba(250,204,21,0.5)" stroke="${accent}" stroke-width="3" />
        <rect x="${cx + 22}" y="82" width="22" height="124" rx="4" fill="${accent}" stroke="#FFFBEB" stroke-width="3" />
      </g>`;
    case "check":
      return `<g>
        <circle cx="${cx}" cy="136" r="46" fill="rgba(34,197,94,0.22)" stroke="#4ADE80" stroke-width="4" />
        <path d="M ${cx - 20} 138 L ${cx - 5} 154 L ${cx + 24} 118" fill="none" stroke="#4ADE80" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" />
      </g>`;
    case "alert":
      return `<g>
        <polygon points="${cx},84 ${cx + 48},176 ${cx - 48},176" fill="rgba(239,68,68,0.22)" stroke="#F87171" stroke-width="4" stroke-linejoin="round" />
        <line x1="${cx}" y1="116" x2="${cx}" y2="146" stroke="#FEF08A" stroke-width="5" stroke-linecap="round" />
        <circle cx="${cx}" cy="160" r="3.5" fill="#FEF08A" />
      </g>`;
    default:
      return `<path d="M ${cx} 84 L ${cx + 12} 124 L ${cx + 50} 136 L ${cx + 12} 148 L ${cx} 188 L ${cx - 12} 148 L ${cx - 50} 136 L ${cx - 12} 124 Z" fill="rgba(250,204,21,0.32)" stroke="${accent}" stroke-width="4" stroke-linejoin="round" />`;
  }
}

export function buildStickmanBrollHtml(
  sceneId: string,
  options: StickmanBrollOptions
): string {
  const width = options.width ?? 1080;
  const height = options.height ?? 1920;
  const fps = options.fps ?? 30;
  const durationSec = Math.max(1.5, options.durationSec ?? 4.5);
  const accent = options.accentColor ?? "#FACC15";
  const isRtl = options.rtl ?? /[\u0600-\u06FF]/.test(options.title);
  const beats = options.beats.slice(0, 3);
  while (beats.length < 3) {
    beats.push(beats[beats.length - 1] ?? { label: options.title, icon: "spark" });
  }
  const posCss =
    options.placement === "bottom-above-captions" ? "bottom: 380px;" : "top: 90px;";

  const centers = isRtl ? [720, 440, 165] : [180, 460, 735];
  const stickX1 = isRtl ? 808 : 92;
  const stickX2 = isRtl ? 78 : 822;
  const arrow1 = isRtl
    ? "M 625 135 L 555 135 M 570 123 L 555 135 L 570 147"
    : "M 275 135 L 345 135 M 330 123 L 345 135 L 330 147";
  const arrow2 = isRtl
    ? "M 345 135 L 275 135 M 290 123 L 275 135 L 290 147"
    : "M 555 135 L 625 135 M 610 123 L 625 135 L 610 147";

  const t1 = +(durationSec * 0.3).toFixed(2);
  const t2 = +(durationSec * 0.62).toFixed(2);
  const tOut = +Math.max(0.5, durationSec - 0.36).toFixed(2);

  return `<!DOCTYPE html>
<html lang="${isRtl ? "ar" : "en"}" dir="${isRtl ? "rtl" : "ltr"}">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=${width}, initial-scale=1.0" />
<title>${escapeHtml(sceneId)}</title>
<style>
  @font-face {
    font-family: "Cairo";
    src: url("assets/fonts/cairo-arabic.woff2") format("woff2");
    font-weight: 200 1000;
    unicode-range: U+0600-06FF, U+FE70-FEFF, U+200C-200F;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${width}px;
    height: ${height}px;
    background: transparent;
    overflow: hidden;
    font-family: "Cairo", "Segoe UI", system-ui, sans-serif;
  }
  .comp { position: relative; width: ${width}px; height: ${height}px; }
  .broll-card {
    position: absolute;
    left: 90px;
    ${posCss}
    width: 900px;
    height: 310px;
    border-radius: 28px;
    background: linear-gradient(155deg, rgba(16, 15, 13, 0.92), rgba(28, 22, 14, 0.90));
    border: 2.5px solid ${accent};
    box-shadow: 0 24px 55px rgba(0, 0, 0, 0.55), 0 0 32px rgba(245, 158, 11, 0.22);
    overflow: hidden;
    opacity: 0;
    transform: translateY(-28px) scale(0.93);
  }
  .header {
    position: absolute;
    top: 16px;
    right: 26px;
    left: 26px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .pill {
    padding: 5px 18px;
    border-radius: 999px;
    background: linear-gradient(90deg, #F59E0B, ${accent});
    color: #1A1205;
    font-size: 22px;
    font-weight: 800;
  }
  .step-label { color: #FDE68A; font-size: 26px; font-weight: 800; }
  .scene-svg { position: absolute; left: 0; top: 48px; width: 900px; height: 256px; }
</style>
<script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
</head>
<body data-fps="${fps}" data-duration="${durationSec}">
  <div class="comp" data-composition-id="${escapeHtml(sceneId)}" data-width="${width}" data-height="${height}" data-duration="${durationSec}" data-motion-blur="on" data-motion-blur-shutter="180">
    <div class="broll-card" id="card" data-start="0" data-duration="${durationSec}">
      <div class="header">
        <div class="pill">${escapeHtml(options.title)}</div>
        <div class="step-label" id="stepText">${escapeHtml(beats[0].stepText ?? beats[0].label)}</div>
      </div>
      <svg class="scene-svg" viewBox="0 0 900 256">
        <path d="M 35 224 Q 450 220 865 224" fill="none" stroke="rgba(255,251,235,0.28)" stroke-width="3" stroke-linecap="round" />
        <path id="arr1" d="${arrow1}" fill="none" stroke="${accent}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" pathLength="1000" stroke-dasharray="1000 1500" stroke-dashoffset="1250" />
        <path id="arr2" d="${arrow2}" fill="none" stroke="${accent}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" pathLength="1000" stroke-dasharray="1000 1500" stroke-dashoffset="1250" />
        <g id="stage1">
          <g stroke="#FFFBEB" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none">
            <circle cx="${stickX1}" cy="78" r="20" fill="#181410" />
            <line x1="${stickX1}" y1="98" x2="${stickX1}" y2="162" />
            <line x1="${stickX1}" y1="162" x2="${stickX1 - 18}" y2="218" />
            <line x1="${stickX1}" y1="162" x2="${stickX1 + 20}" y2="218" />
            <path d="M ${stickX1} 118 L ${isRtl ? stickX1 - 42 : stickX1 + 42} 106" />
            <path d="M ${stickX1} 118 L ${isRtl ? stickX1 + 26 : stickX1 - 26} 146" />
          </g>
          ${renderBeatGlyph(beats[0].icon ?? "bottle", centers[0], accent)}
          <text x="${centers[0]}" y="246" text-anchor="middle" fill="#D6D3D1" font-size="22" font-weight="700">${escapeHtml(beats[0].label)}</text>
        </g>
        <g id="stage2" opacity="0">
          ${renderBeatGlyph(beats[1].icon ?? "pot", centers[1], accent)}
          <text x="${centers[1]}" y="246" text-anchor="middle" fill="#FDE68A" font-size="22" font-weight="700">${escapeHtml(beats[1].label)}</text>
        </g>
        <g id="stage3" opacity="0">
          ${renderBeatGlyph(beats[2].icon ?? "shorts", centers[2] + (isRtl ? 52 : -52), accent)}
          <g id="stick2" stroke="#FFFBEB" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none">
            <circle cx="${stickX2}" cy="84" r="20" fill="#181410" />
            <line x1="${stickX2}" y1="104" x2="${stickX2}" y2="164" />
            <line x1="${stickX2}" y1="164" x2="${stickX2 - 18}" y2="218" />
            <line x1="${stickX2}" y1="164" x2="${stickX2 + 20}" y2="218" />
            <path d="M ${stickX2} 122 L ${stickX2 - 30} 88" />
            <path d="M ${stickX2} 122 L ${stickX2 + 30} 88" />
          </g>
          <text x="${centers[2]}" y="246" text-anchor="middle" fill="#FEF08A" font-size="22" font-weight="700">${escapeHtml(beats[2].label)}</text>
        </g>
      </svg>
    </div>
  </div>
  <script>
    const tl = gsap.timeline();
    tl.to("#card", { opacity: 1, y: 0, scale: 1, duration: 0.35, ease: "back.out(1.4)" }, 0)
      .to("#arr1", { strokeDashoffset: 0, duration: 0.35, ease: "power2.out" }, ${Math.max(0.2, +(t1 - 0.2).toFixed(2))})
      .set("#stepText", { textContent: ${JSON.stringify(beats[1].stepText ?? beats[1].label)} }, ${t1})
      .to("#stage2", { opacity: 1, duration: 0.35, ease: "power2.out" }, ${t1})
      .to("#arr2", { strokeDashoffset: 0, duration: 0.35, ease: "power2.out" }, ${Math.max(0.4, +(t2 - 0.2).toFixed(2))})
      .set("#stepText", { textContent: ${JSON.stringify(beats[2].stepText ?? beats[2].label)} }, ${t2})
      .to("#stage3", { opacity: 1, duration: 0.35, ease: "back.out(1.5)" }, ${t2})
      .from("#stick2", { y: 24, duration: 0.35, ease: "back.out(1.8)" }, ${t2})
      .to("#card", { opacity: 0, y: -24, scale: 0.94, duration: 0.34, ease: "power2.in" }, ${tOut});
    window.__timelines = window.__timelines || {};
    window.__timelines[${JSON.stringify(sceneId)}] = tl;
  </script>
</body>
</html>
`;
}

export type VfxOverlayEffect = "rgb-glitch" | "holo-pixel" | "crt-retro";
export type VfxOverlayStyle = "boxed" | "unboxed";

export interface VfxOverlayOptions {
  title: string;
  kicker?: string;
  subtitle?: string;
  icon?: StickmanIcon;
  effect?: VfxOverlayEffect;
  style?: VfxOverlayStyle;
  placement?: "top" | "bottom-above-captions";
  durationSec?: number;
  width?: number;
  height?: number;
  fps?: number;
  rtl?: boolean;
  accentColor?: string;
}

function getVfxShaderConfig(effect: VfxOverlayEffect): {
  frag: string;
  uniformName: "uGlitch" | "uPixel" | "uCrt";
  overflow: number;
  startVal: number;
  midVal: number;
  endVal: number;
} {
  if (effect === "crt-retro") {
    return {
      uniformName: "uCrt",
      overflow: 28,
      startVal: 1.0,
      midVal: 0.45,
      endVal: 1.0,
      frag: `
      precision highp float;
      uniform sampler2D src;
      uniform vec2 resolution;
      uniform vec2 offset;
      uniform float uTime;
      uniform float uCrt;
      out vec4 outColor;

      void main() {
        vec2 uv = (gl_FragCoord.xy - offset) / resolution;
        float jitter = sin(uTime * 19.0 + uv.y * 28.0) * 0.004 * uCrt;
        float r = texture(src, uv + vec2(0.008 * uCrt + jitter, 0.0)).r;
        float g = texture(src, uv + vec2(jitter, 0.0)).g;
        float b = texture(src, uv - vec2(0.008 * uCrt - jitter, 0.0)).b;
        float a = max(max(texture(src, uv + vec2(0.008 * uCrt, 0.0)).a, texture(src, uv).a), texture(src, uv - vec2(0.008 * uCrt, 0.0)).a);

        float scan = 0.86 + 0.14 * sin(uv.y * 190.0 + uTime * 6.0);
        float grille = 0.92 + 0.08 * sin(uv.x * 240.0);
        vec3 warm = vec3(r * 1.06, g * 1.01, b * 0.95) * scan * grille;
        outColor = vec4(warm, a);
      }`,
    };
  }

  if (effect === "holo-pixel") {
    return {
      uniformName: "uPixel",
      overflow: 32,
      startVal: 1.0,
      midVal: 0.0,
      endVal: 0.85,
      frag: `
      precision highp float;
      uniform sampler2D src;
      uniform vec2 resolution;
      uniform vec2 offset;
      uniform float uTime;
      uniform float uPixel;
      out vec4 outColor;

      void main() {
        vec2 uv = (gl_FragCoord.xy - offset) / resolution;
        float cells = mix(172.0, 11.0, clamp(uPixel, 0.0, 1.0));
        vec2 puv = floor(uv * cells) / cells;
        vec4 col = texture(src, puv);

        float sweep = smoothstep(0.20, 0.0, abs((uv.x + uv.y * 0.6) - fract(uTime * 0.55) * 2.2 + 0.3));
        vec3 holo = col.rgb + vec3(0.30, 0.72, 1.0) * sweep * 0.65 * col.a;
        float scan = 0.92 + 0.08 * sin(uv.y * 140.0 + uTime * 8.0);
        outColor = vec4(holo * scan, col.a);
      }`,
    };
  }

  return {
    uniformName: "uGlitch",
    overflow: 40,
    startVal: 1.0,
    midVal: 0.2,
    endVal: 0.95,
    frag: `
      precision highp float;
      uniform sampler2D src;
      uniform vec2 resolution;
      uniform vec2 offset;
      uniform float uTime;
      uniform float uGlitch;
      out vec4 outColor;

      float hash(float n) { return fract(sin(n) * 43758.5453123); }

      void main() {
        vec2 uv = (gl_FragCoord.xy - offset) / resolution;
        float band = floor(uv.y * 18.0);
        float noise = hash(band + floor(uTime * 18.0));
        float burst = step(0.70, noise) * uGlitch;
        float shift = (hash(band * 3.1 + floor(uTime * 12.0)) - 0.5) * 0.09 * burst;
        float wave = sin(uv.y * 16.0 + uTime * 5.0) * 0.01;

        vec2 uvR = uv + vec2(shift + wave + 0.016 * uGlitch, 0.0);
        vec2 uvG = uv + vec2(shift + wave, 0.0);
        vec2 uvB = uv + vec2(shift + wave - 0.016 * uGlitch, 0.0);

        float r = texture(src, uvR).r;
        float g = texture(src, uvG).g;
        float b = texture(src, uvB).b;
        float a = max(max(texture(src, uvR).a, texture(src, uvG).a), texture(src, uvB).a);
        float scan = 0.90 + 0.10 * sin(uv.y * 150.0);
        outColor = vec4(vec3(r, g, b) * scan, a);
      }`,
  };
}

/**
 * Generates a transparent HyperFrames HTML scene combining GSAP timelines with
 * deterministic vfx-js WebGL shaders on an SVG visual, in either boxed or unboxed framing.
 */
export function buildVfxOverlayHtml(
  sceneId: string,
  options: VfxOverlayOptions
): string {
  const width = options.width ?? 1080;
  const height = options.height ?? 1920;
  const fps = options.fps ?? 30;
  const durationSec = Math.max(1.2, options.durationSec ?? 3.5);
  const effect: VfxOverlayEffect = options.effect ?? "rgb-glitch";
  const style: VfxOverlayStyle = options.style ?? "unboxed";
  const isBoxed = style === "boxed";
  const accent =
    options.accentColor ??
    (effect === "holo-pixel"
      ? "#38BDF8"
      : effect === "crt-retro"
        ? "#FB923C"
        : "#FACC15");
  const isRtl =
    options.rtl ??
    /[\u0600-\u06FF]/.test(
      `${options.title} ${options.kicker ?? ""} ${options.subtitle ?? ""}`
    );
  const posCss =
    options.placement === "bottom-above-captions"
      ? "bottom: 380px;"
      : isBoxed
        ? "top: 90px;"
        : "top: 56px;";

  const shaderCfg = getVfxShaderConfig(effect);
  const kickerText =
    options.kicker ??
    (effect === "holo-pixel"
      ? "HOLO SHADER"
      : effect === "crt-retro"
        ? "CRT PHOSPHOR"
        : "GLITCH OVERLAY");
  const tOut = +Math.max(0.5, durationSec - 0.35).toFixed(2);
  const tOutFx = +Math.max(0.35, durationSec - 0.65).toFixed(2);

  const containerCss = isBoxed
    ? `position: absolute;
      left: 84px;
      right: 84px;
      ${posCss}
      padding: 24px 34px;
      border-radius: 26px;
      background: ${effect === "holo-pixel" ? "linear-gradient(135deg, rgba(10, 18, 30, 0.90), rgba(15, 32, 48, 0.86))" : "linear-gradient(145deg, rgba(16, 15, 13, 0.90), rgba(34, 24, 14, 0.88))"};
      border: 2px solid ${accent};
      box-shadow: 0 22px 54px rgba(0, 0, 0, 0.55);`
    : `position: absolute;
      left: 72px;
      right: 72px;
      ${posCss}
      background: transparent;`;

  return `<!DOCTYPE html>
<html lang="${isRtl ? "ar" : "en"}" dir="${isRtl ? "rtl" : "ltr"}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${width}, initial-scale=1.0" />
  <title>${escapeHtml(sceneId)}</title>
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
  <style>
    @font-face {
      font-family: "Cairo";
      src: url("assets/fonts/cairo-arabic.woff2") format("woff2");
      font-weight: 200 1000;
      unicode-range: U+0600-06FF, U+FE70-FEFF, U+200C-200F;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: ${width}px;
      height: ${height}px;
      overflow: hidden;
      background: transparent;
      font-family: "Cairo", system-ui, -apple-system, sans-serif;
    }
    .comp { position: relative; width: ${width}px; height: ${height}px; }
    .overlay-wrap {
      ${containerCss}
      display: flex;
      align-items: center;
      gap: 28px;
      opacity: 0;
      transform: translateY(-20px) scale(0.94);
    }
    #vfx-target {
      width: 176px;
      height: 176px;
      flex-shrink: 0;
      display: block;
      filter: drop-shadow(0 12px 24px rgba(0, 0, 0, 0.72));
    }
    .meta { display: flex; flex-direction: column; gap: 6px; }
    .kicker {
      display: inline-block;
      align-self: flex-start;
      font-size: 20px;
      font-weight: 900;
      letter-spacing: 0.1em;
      text-transform: uppercase;
      ${isBoxed ? `padding: 5px 16px; border-radius: 999px; background: ${accent}; color: #0b111a;` : `color: ${accent}; text-shadow: 0 2px 10px rgba(0, 0, 0, 0.92), 0 0 20px rgba(0, 0, 0, 0.75);`}
    }
    .title {
      font-size: ${isBoxed ? 40 : 46}px;
      font-weight: 900;
      line-height: 1.15;
      color: #ffffff;
      ${isBoxed ? "" : "-webkit-text-stroke: 1.5px rgba(0, 0, 0, 0.55);"}
      text-shadow: 0 4px 18px rgba(0, 0, 0, 0.92), 0 2px 6px rgba(0, 0, 0, 0.95);
    }
    .sub {
      font-size: 24px;
      font-weight: 700;
      color: #e2e8f0;
      text-shadow: 0 2px 12px rgba(0, 0, 0, 0.95);
    }
  </style>
</head>
<body data-fps="${fps}" data-duration="${durationSec}">
  <div class="comp" data-composition-id="${escapeHtml(sceneId)}" data-width="${width}" data-height="${height}" data-duration="${durationSec}">
    <div class="overlay-wrap" id="wrap" data-start="0" data-duration="${durationSec}">
      <svg id="vfx-target" viewBox="20 55 180 175" xmlns="http://www.w3.org/2000/svg">
        <circle cx="110" cy="142" r="78" fill="${effect === "holo-pixel" ? "rgba(56,189,248,0.18)" : "rgba(250,204,21,0.18)"}" stroke="${accent}" stroke-width="3.5" stroke-dasharray="12 7" />
        ${renderBeatGlyph(options.icon ?? "spark", 110, accent)}
      </svg>
      <div class="meta">
        <div class="kicker">${escapeHtml(kickerText)}</div>
        <div class="title">${escapeHtml(options.title)}</div>
        ${options.subtitle ? `<div class="sub">${escapeHtml(options.subtitle)}</div>` : ""}
      </div>
    </div>
  </div>
  <script type="module">
    import { VFX } from "./assets/vendor/vfx-core/index.js";

    const state = { uTime: 0, fx: ${shaderCfg.startVal} };
    const frag = ${JSON.stringify(shaderCfg.frag)};

    const vfx = new VFX();
    const target = document.getElementById("vfx-target");
    vfx.add(target, {
      shader: frag,
      overflow: ${shaderCfg.overflow},
      uniforms: {
        uTime: () => state.uTime,
        ${shaderCfg.uniformName}: () => state.fx,
      },
    });

    const tl = gsap.timeline({
      onUpdate: () => {
        state.uTime = tl.time();
        try { vfx.update(target); } catch {}
      },
    });

    tl.to("#wrap", { opacity: 1, y: 0, scale: 1, duration: 0.35, ease: "back.out(1.4)" }, 0)
      .to(state, { fx: ${shaderCfg.midVal}, duration: 0.65, ease: "power2.out" }, 0.08)
      .to(state, { fx: ${shaderCfg.endVal}, duration: 0.28, ease: "power2.in" }, ${tOutFx})
      .to("#wrap", { opacity: 0, y: -18, scale: 0.95, duration: 0.35, ease: "power2.in" }, ${tOut});

    window.__timelines = window.__timelines || {};
    window.__timelines[${JSON.stringify(sceneId)}] = tl;
  </script>
</body>
</html>
`;
}

export type MotionBrollKind = "stat-counter" | "split-compare" | "quote-highlight";

export interface MotionBrollOptions {
  kind: MotionBrollKind;
  title: string;
  style?: VfxOverlayStyle;
  placement?: "top" | "center" | "bottom-above-captions";
  durationSec?: number;
  width?: number;
  height?: number;
  fps?: number;
  rtl?: boolean;
  accentColor?: string;
  sourceTag?: string;
  // stat-counter fields
  value?: number;
  prefix?: string;
  suffix?: string;
  decimals?: number;
  // split-compare fields
  leftLabel?: string;
  leftValue?: string;
  rightLabel?: string;
  rightValue?: string;
  // quote-highlight fields
  quote?: string;
  highlightText?: string;
}

/**
 * Generates documentary-grade motion B-roll & scratch-scene HTML overlays
 * (rolling stat counters, split comparisons, and evidence highlight sweeps).
 */
export function buildMotionBrollHtml(
  sceneId: string,
  options: MotionBrollOptions
): string {
  const width = options.width ?? 1080;
  const height = options.height ?? 1920;
  const fps = options.fps ?? 30;
  const durationSec = Math.max(1.8, options.durationSec ?? 4.0);
  const style: VfxOverlayStyle = options.style ?? "boxed";
  const isBoxed = style === "boxed";
  const accent = options.accentColor ?? "#FACC15";
  const sampleText = [
    options.title,
    options.sourceTag,
    options.leftLabel,
    options.rightLabel,
    options.quote,
    options.highlightText,
  ]
    .filter(Boolean)
    .join(" ");
  const isRtl = options.rtl ?? /[\u0600-\u06FF]/.test(sampleText);

  const posCss =
    options.placement === "center"
      ? "top: 50%; transform: translateY(-50%) scale(0.95);"
      : options.placement === "bottom-above-captions"
        ? "bottom: 380px;"
        : "top: 86px;";

  const cardBg = isBoxed
    ? "background: linear-gradient(145deg, rgba(15, 20, 30, 0.92), rgba(22, 26, 38, 0.88)); border: 2px solid rgba(250, 204, 21, 0.55); box-shadow: 0 24px 60px rgba(0,0,0,0.58); border-radius: 28px; padding: 28px 36px;"
    : "background: transparent; padding: 12px 18px;";

  const tOut = +Math.max(0.6, durationSec - 0.35).toFixed(2);
  let bodyMarkup = "";
  let animScript = "";

  if (options.kind === "stat-counter") {
    const targetVal = options.value ?? 90;
    const decimals = options.decimals ?? (Number.isInteger(targetVal) ? 0 : 1);
    const prefix = escapeHtml(options.prefix ?? "");
    const suffix = escapeHtml(options.suffix ?? "");
    bodyMarkup = `
      <div class="stat-row">
        <div class="stat-num" id="statNum">${prefix}0${suffix}</div>
        <div class="stat-meta">
          ${options.sourceTag ? `<div class="source-chip">${escapeHtml(options.sourceTag)}</div>` : ""}
          <div class="stat-label">${escapeHtml(options.title)}</div>
        </div>
      </div>`;
    animScript = `
      const ctr = { v: 0 };
      const el = document.getElementById("statNum");
      tl.to(ctr, {
        v: ${targetVal},
        duration: 0.72,
        ease: "power3.out",
        onUpdate: () => {
          el.textContent = ${JSON.stringify(prefix)} + ctr.v.toFixed(${decimals}) + ${JSON.stringify(suffix)};
        }
      }, 0.12);`;
  } else if (options.kind === "split-compare") {
    const lLabel = escapeHtml(options.leftLabel ?? "Before");
    const lVal = escapeHtml(options.leftValue ?? "0%");
    const rLabel = escapeHtml(options.rightLabel ?? "After");
    const rVal = escapeHtml(options.rightValue ?? "100%");
    bodyMarkup = `
      <div class="split-title">${escapeHtml(options.title)}</div>
      <div class="split-grid">
        <div class="half bad" id="halfBad">
          <div class="half-tag">${lLabel}</div>
          <div class="half-val">${lVal}</div>
        </div>
        <div class="divider" id="divider"></div>
        <div class="half good" id="halfGood">
          <div class="half-tag">${rLabel}</div>
          <div class="half-val">${rVal}</div>
        </div>
      </div>`;
    animScript = `
      tl.from("#divider", { scaleY: 0, duration: 0.32, ease: "power2.out" }, 0.12)
        .from("#halfBad", { x: ${isRtl ? 32 : -32}, opacity: 0, duration: 0.36, ease: "power3.out" }, 0.2)
        .from("#halfGood", { x: ${isRtl ? -32 : 32}, opacity: 0, duration: 0.36, ease: "power3.out" }, 0.32);`;
  } else {
    const rawQuote = options.quote ?? options.title;
    const hl = options.highlightText?.trim();
    let quoteHtml = escapeHtml(rawQuote);
    if (hl && rawQuote.includes(hl)) {
      const idx = rawQuote.indexOf(hl);
      const before = escapeHtml(rawQuote.slice(0, idx));
      const mid = escapeHtml(hl);
      const after = escapeHtml(rawQuote.slice(idx + hl.length));
      quoteHtml = `${before}<span class="hl-wrap"><span class="hl-bar" id="hlBar"></span><span class="hl-text" id="hlText">${mid}</span></span>${after}`;
    } else {
      quoteHtml = `<span class="hl-wrap"><span class="hl-bar" id="hlBar"></span><span class="hl-text" id="hlText">${quoteHtml}</span></span>`;
    }
    bodyMarkup = `
      <div class="quote-head">
        <span class="quote-title">${escapeHtml(options.title)}</span>
        ${options.sourceTag ? `<span class="source-chip">${escapeHtml(options.sourceTag)}</span>` : ""}
      </div>
      <div class="quote-body">${quoteHtml}</div>`;
    animScript = `
      tl.to("#hlBar", { scaleX: 1, duration: 0.55, ease: "power2.out" }, 0.42)
        .to("#hlText", { color: "#0F172A", duration: 0.25 }, 0.52);`;
  }

  return `<!DOCTYPE html>
<html lang="${isRtl ? "ar" : "en"}" dir="${isRtl ? "rtl" : "ltr"}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${width}, initial-scale=1.0" />
  <title>${escapeHtml(sceneId)}</title>
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
  <style>
    @font-face {
      font-family: "Cairo";
      src: url("assets/fonts/cairo-arabic.woff2") format("woff2");
      font-weight: 200 1000;
      unicode-range: U+0600-06FF, U+FE70-FEFF, U+200C-200F;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: ${width}px;
      height: ${height}px;
      overflow: hidden;
      background: transparent;
      font-family: "Cairo", system-ui, -apple-system, sans-serif;
    }
    .comp { position: relative; width: ${width}px; height: ${height}px; }
    .card {
      position: absolute;
      left: 80px;
      right: 80px;
      ${posCss}
      ${cardBg}
      color: #F8FAFC;
      opacity: 0;
    }
    .source-chip {
      display: inline-block;
      align-self: flex-start;
      padding: 4px 14px;
      border-radius: 999px;
      background: ${accent};
      color: #0F172A;
      font-size: 20px;
      font-weight: 900;
    }
    .stat-row { display: flex; align-items: center; gap: 28px; }
    .stat-num {
      font-size: 96px;
      font-weight: 900;
      line-height: 1;
      color: ${accent};
      font-variant-numeric: tabular-nums;
      text-shadow: 0 6px 24px rgba(0,0,0,0.85);
      flex-shrink: 0;
    }
    .stat-meta { display: flex; flex-direction: column; gap: 8px; }
    .stat-label {
      font-size: 36px;
      font-weight: 800;
      line-height: 1.25;
      text-shadow: 0 3px 14px rgba(0,0,0,0.9);
    }
    .split-title {
      font-size: 30px;
      font-weight: 800;
      color: ${accent};
      margin-bottom: 16px;
      text-shadow: 0 2px 10px rgba(0,0,0,0.85);
    }
    .split-grid {
      display: flex;
      align-items: stretch;
      gap: 18px;
    }
    .half {
      flex: 1;
      border-radius: 20px;
      padding: 20px 22px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .half.bad {
      background: rgba(127, 29, 29, 0.55);
      border: 2px solid rgba(248, 113, 113, 0.7);
    }
    .half.good {
      background: rgba(20, 83, 45, 0.58);
      border: 2px solid rgba(74, 222, 128, 0.78);
    }
    .half-tag { font-size: 24px; font-weight: 700; color: #E2E8F0; }
    .half-val { font-size: 46px; font-weight: 900; color: #FFFFFF; }
    .divider {
      width: 4px;
      border-radius: 4px;
      background: ${accent};
      transform-origin: top center;
    }
    .quote-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      margin-bottom: 14px;
    }
    .quote-title { font-size: 26px; font-weight: 800; color: #CBD5E1; }
    .quote-body {
      font-size: 38px;
      font-weight: 800;
      line-height: 1.45;
      color: #F8FAFC;
      text-shadow: 0 3px 14px rgba(0,0,0,0.9);
    }
    .hl-wrap { position: relative; display: inline-block; padding: 0 8px; }
    .hl-bar {
      position: absolute;
      inset: 4px 0;
      background: ${accent};
      border-radius: 8px;
      transform: scaleX(0);
      transform-origin: ${isRtl ? "right center" : "left center"};
      z-index: 0;
    }
    .hl-text { position: relative; z-index: 1; }
  </style>
</head>
<body data-fps="${fps}" data-duration="${durationSec}">
  <div class="comp" data-composition-id="${escapeHtml(sceneId)}" data-width="${width}" data-height="${height}" data-duration="${durationSec}">
    <div class="card" id="card" data-start="0" data-duration="${durationSec}">
      ${bodyMarkup}
    </div>
  </div>
  <script>
    const tl = gsap.timeline();
    tl.fromTo("#card", { opacity: 0, y: -18 }, { opacity: 1, y: 0, duration: 0.35, ease: "back.out(1.4)" }, 0);
    ${animScript}
    tl.to("#card", { opacity: 0, y: -16, duration: 0.34, ease: "power2.in" }, ${tOut});
    window.__timelines = window.__timelines || {};
    window.__timelines[${JSON.stringify(sceneId)}] = tl;
  </script>
</body>
</html>
`;
}

async function copyJsTree(srcDir: string, destDir: string): Promise<void> {
  await fs.promises.mkdir(destDir, { recursive: true });
  const entries = await fs.promises.readdir(srcDir, { withFileTypes: true });
  for (const entry of entries) {
    const srcPath = path.join(srcDir, entry.name);
    const destPath = path.join(destDir, entry.name);
    if (entry.isDirectory()) {
      await copyJsTree(srcPath, destPath);
    } else if (entry.name.endsWith(".js")) {
      await fs.promises.copyFile(srcPath, destPath);
    }
  }
}

export async function scaffoldHyperframeScene(
  projectDir: string,
  sceneId: string,
  options?: HyperframeSceneOptions
): Promise<{ sceneDir: string; htmlPath: string }> {
  const paths = resolveProjectPaths(projectDir);
  const sceneDir = path.join(paths.hyperframesDir, sceneId);
  await fs.promises.mkdir(sceneDir, { recursive: true });

  const htmlPath = path.join(sceneDir, "index.html");
  const content =
    options?.html ?? buildStarterHyperframeHtml(sceneId, options);
  await fs.promises.writeFile(htmlPath, content, "utf8");

  const pkgRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const pkgFont = path.join(pkgRoot, "assets", "fonts", "cairo-arabic.woff2");
  if (fs.existsSync(pkgFont)) {
    const targetFont = path.join(sceneDir, "assets", "fonts", "cairo-arabic.woff2");
    await fs.promises.mkdir(path.dirname(targetFont), { recursive: true });
    await fs.promises.copyFile(pkgFont, targetFont);
  }

  const vfxEsmDir = path.join(pkgRoot, "node_modules", "@vfx-js", "core", "lib", "esm");
  if (fs.existsSync(vfxEsmDir)) {
    await copyJsTree(vfxEsmDir, path.join(sceneDir, "assets", "vendor", "vfx-core"));
  }

  const opuscarDir = path.join(pkgRoot, "assets", "vendor", "opuscar");
  if (fs.existsSync(opuscarDir)) {
    await copyJsTree(opuscarDir, path.join(sceneDir, "assets", "vendor", "opuscar"));
  }

  return { sceneDir, htmlPath };
}

function resolveHyperframesBinary(): { bin: string; baseArgs: string[] } {
  const packageMjs = path.resolve(
    path.dirname(fileURLToPath(import.meta.url)),
    "..",
    "node_modules",
    "hyperframes",
    "bin",
    "hyperframes.mjs"
  );
  if (fs.existsSync(packageMjs)) {
    return { bin: process.execPath, baseArgs: [packageMjs] };
  }
  const packageBin = path.resolve(
    path.dirname(fileURLToPath(import.meta.url)),
    "..",
    "node_modules",
    ".bin",
    process.platform === "win32" ? "hyperframes.cmd" : "hyperframes"
  );
  if (fs.existsSync(packageBin)) {
    return { bin: packageBin, baseArgs: [] };
  }
  const localCmd = path.resolve(
    process.cwd(),
    "node_modules",
    ".bin",
    process.platform === "win32" ? "hyperframes.cmd" : "hyperframes"
  );
  if (fs.existsSync(localCmd)) {
    return { bin: localCmd, baseArgs: [] };
  }
  const npxBin = process.platform === "win32" ? "npx.cmd" : "npx";
  return { bin: npxBin, baseArgs: ["hyperframes"] };
}

export async function renderHyperframeScene(
  projectDir: string,
  sceneId: string,
  options?: {
    htmlPath?: string;
    format?: "webm" | "mp4";
    vp9CpuUsed?: number;
  }
): Promise<{ outputPath: string; sceneDir: string }> {
  const paths = resolveProjectPaths(projectDir);
  const sceneDir = path.join(paths.hyperframesDir, sceneId);
  await fs.promises.mkdir(sceneDir, { recursive: true });
  await fs.promises.mkdir(paths.overlaysDir, { recursive: true });

  const targetHtml = path.join(sceneDir, "index.html");
  if (options?.htmlPath) {
    const resolvedSource = path.isAbsolute(options.htmlPath)
      ? options.htmlPath
      : path.resolve(projectDir, options.htmlPath);
    if (!fs.existsSync(resolvedSource)) {
      throw new Error(`HyperFrames HTML file not found: ${resolvedSource}`);
    }
    if (path.resolve(resolvedSource) !== path.resolve(targetHtml)) {
      await fs.promises.copyFile(resolvedSource, targetHtml);
    }
  } else if (!fs.existsSync(targetHtml)) {
    await scaffoldHyperframeScene(projectDir, sceneId);
  }

  const format = options?.format ?? "webm";
  const outputPath = path.join(paths.overlaysDir, `${sceneId}.${format}`);
  const { bin, baseArgs } = resolveHyperframesBinary();
  const extraArgs =
    format === "webm"
      ? ["--vp9-cpu-used", String(options?.vp9CpuUsed ?? 4)]
      : [];

  const res = await runBinary(
    bin,
    [...baseArgs, "render", "--format", format, ...extraArgs, "--output", outputPath],
    sceneDir
  );

  if (res.code !== 0) {
    throw new Error(
      `HyperFrames render failed for scene "${sceneId}": ${res.stderr || res.stdout}`
    );
  }

  return { outputPath, sceneDir };
}
