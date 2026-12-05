export type MotionCopyPreset =
  | "whip-blur"
  | "morph-orbit"
  | "node-journey"
  | "blobs-reveal"
  | "glass-card"
  | "word-bars"
  | "liquid-shape"
  | "scramble-title"
  | "end-card"
  | "manifesto-reel";

export interface MotionCopyOptions {
  preset: MotionCopyPreset;
  title: string;
  subtitle?: string;
  kicker?: string;
  items?: string[];
  url?: string;
  metric?: string;
  progressPct?: number;
  transparent?: boolean;
  placement?: "top" | "center" | "bottom-above-captions";
  durationSec?: number;
  width?: number;
  height?: number;
  fps?: number;
  rtl?: boolean;
  accentColor?: string;
  bgColor?: string;
  inkColor?: string;
}

export interface MotionMoveRecipe {
  id: string;
  title: string;
  category: "entrance" | "typography" | "shape" | "camera" | "polish";
  rule: string;
  snippet: string;
}

/**
 * Browser console helper (absorbed from motion-copy/tools/frame-sheet-browser.js)
 * for sampling cross-origin embedded videos as timestamped contact sheets.
 */
export const BROWSER_FRAME_SHEET_SNIPPET = `const v = document.querySelector("video");
v.pause(); v.muted = true;
window.sheet = async (t0 = 0, step = 0.25, n = 16, cols = 4) => {
  let c = document.getElementById("sheet");
  if (!c) {
    c = document.createElement("canvas"); c.id = "sheet";
    Object.assign(c.style, { position: "fixed", left: "0", top: "0", zIndex: "100000", background: "#000" });
    document.body.appendChild(c);
  }
  const W = innerWidth, rows = Math.ceil(n / cols), tw = Math.floor(W / cols), th = Math.round(tw * v.videoHeight / v.videoWidth);
  c.width = W; c.height = rows * th; c.style.width = W + "px"; c.style.height = rows * th + "px";
  const g = c.getContext("2d"); g.font = "bold 13px sans-serif";
  for (let i = 0; i < n; i++) {
    const t = t0 + i * step; v.currentTime = t;
    await new Promise((r) => v.addEventListener("seeked", r, { once: true }));
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const x = (i % cols) * tw, y = Math.floor(i / cols) * th;
    g.drawImage(v, x, y, tw - 2, th - 2);
    g.fillStyle = "#f0f"; g.fillText(t.toFixed(2), x + 4, y + 14);
  }
  return { size: v.videoWidth + "x" + v.videoHeight, duration: v.duration };
};`;

/**
 * Deterministic GSAP/SVG/CSS motion recipes absorbed from motion-copy & system-project
 * so custom HyperFrames scenes replicate pro motion-design moves without plugins.
 */
export const MOTION_COPY_MOVES: MotionMoveRecipe[] = [
  {
    id: "whip-motion-blur",
    title: "Whip with Directional Motion Blur",
    category: "entrance",
    rule: "Keep SVG filter region wide (x='-60%' width='220%') so directional blur does not clip into a box.",
    snippet: `<filter id="mb" x="-60%" y="-30%" width="220%" height="160%"><feGaussianBlur id="mb-g" stdDeviation="0 0"/></filter>\ntl.fromTo("#el", { x: -1600 }, { x: 0, duration: 0.24, ease: "expo.out" }, t);\ntl.fromTo("#mb-g", { attr: { stdDeviation: "90 0" } }, { attr: { stdDeviation: "0 0" }, duration: 0.26, ease: "power2.out" }, t);`,
  },
  {
    id: "difference-invert",
    title: "Text Inverting Over Silhouette",
    category: "typography",
    rule: "Put mix-blend-mode: difference directly on the moving element; parent transforms isolate the blend.",
    snippet: `.dif { mix-blend-mode: difference; color: #fff; }`,
  },
  {
    id: "draw-line-1000",
    title: "Pixel-Accurate SVG Line Draw & Travelling Wire",
    category: "shape",
    rule: "Always use pathLength='1000' with stroke-dasharray='1000 1500' and stroke-dashoffset='1250' so GSAP rounding never jumps.",
    snippet: `<path d="..." pathLength="1000" stroke-dasharray="1000 1500" stroke-dashoffset="1250" stroke-linecap="round"/>\ntl.to(path, { strokeDashoffset: 0, duration: 0.9, ease: "power2.inOut" }, t);`,
  },
  {
    id: "four-cubic-morph",
    title: "Circle -> Squircle -> Star Morph (No Plugin)",
    category: "shape",
    rule: "Author shapes with the exact same 4 cubic Bezier segments so GSAP tweens attr:{d} smoothly.",
    snippet: `const circle = r => \`M 0 \${-r} C \${r*.5523} \${-r} \${r} \${-r*.5523} \${r} 0 ...\`;\ntl.to("#ring", { attr: { d: star(300) }, duration: 0.25, ease: "power2.out" }, t);`,
  },
  {
    id: "eight-cubic-liquid",
    title: "8-Segment Liquid Shape Morph",
    category: "shape",
    rule: "Parameterize puddle/card/pill/dot as 8 cubic segments and land forms with elastic.out(1, 0.45).",
    snippet: `tl.to(".shape", { attr: { d: targetPath }, duration: 0.45, ease: "elastic.out(1, 0.45)" }, t);`,
  },
  {
    id: "camera-ride-node-graph",
    title: "Camera Riding Dotted Path Between Cards",
    category: "camera",
    rule: "Tween the outer #world container x/y while a dot samples getPointAtLength on a masked dotted path.",
    snippet: `const pt = el.getPointAtLength(p.v * el.getTotalLength()); dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y);`,
  },
  {
    id: "arabic-blobs-reveal",
    title: "Blobs Sweep & Arabic-Safe Clip Reveal",
    category: "typography",
    rule: "Animate clip-path inset(0 0 0 100% -> 0%) for RTL Arabic so ligatures remain joined.",
    snippet: `tl.fromTo("#txt", { clipPath: "inset(-20% 0 -20% 100%)" }, { clipPath: "inset(-20% 0 -20% 0%)", duration: 0.9, ease: "sine.inOut" }, t);`,
  },
  {
    id: "real-glass-rim",
    title: "Frosted Iridescent Glass Card",
    category: "polish",
    rule: "Pair backdrop-filter: blur(26px) saturate(170%) with a conic-gradient masked rim and diagonal sheen.",
    snippet: `.glass { backdrop-filter: blur(26px) saturate(170%); } .rim { mask-composite: exclude; background: conic-gradient(...); }`,
  },
  {
    id: "rotation-layer-isolation",
    title: "Motion-Blur-Safe Rotating Div Wrapper",
    category: "polish",
    rule: "Set data-motion-blur='off' on spinning/3D-scaled HTML wrappers around SVGs to avoid bounding-box blur artifacts.",
    snippet: `<div id="ring" data-motion-blur="off" style="position:absolute;inset:0"><svg>...</svg></div>`,
  },
  {
    id: "deterministic-scramble",
    title: "Deterministic Word Scramble",
    category: "typography",
    rule: "Hardcode scramble frames via tl.set instead of Math.random() so seeks and frame renders stay identical.",
    snippet: `tl.set("#w", { textContent: "K#V%A" }, t).set("#w", { textContent: "Title" }, t + 0.08);`,
  },
  {
    id: "seek-safe-counter",
    title: "Seek-Safe Timeline-Driven Counter",
    category: "typography",
    rule: "Tween a numeric proxy object inside tl or evaluate tl.time() in onUpdate rather than setInterval.",
    snippet: `const c = { v: 0 }; tl.to(c, { v: 12480, duration: 0.8, onUpdate: () => el.textContent = Math.round(c.v).toLocaleString() }, t);`,
  },
];

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function circlePath(r: number, k = 0.5523): string {
  return `M 0 ${-r} C ${r * k} ${-r} ${r} ${-r * k} ${r} 0 C ${r} ${r * k} ${r * k} ${r} 0 ${r} C ${-r * k} ${r} ${-r} ${r * k} ${-r} 0 C ${-r} ${-r * k} ${-r * k} ${-r} 0 ${-r} Z`;
}

function squirclePath(r: number): string {
  return `M 0 ${-r} C ${r * 0.82} ${-r} ${r} ${-r * 0.82} ${r} 0 C ${r} ${r * 0.82} ${r * 0.82} ${r} 0 ${r} C ${-r * 0.82} ${r} ${-r} ${r * 0.82} ${-r} 0 C ${-r} ${-r * 0.82} ${-r * 0.82} ${-r} 0 ${-r} Z`;
}

function starPath(r: number): string {
  return `M 0 ${-r} C ${r * 0.12} ${-r * 0.2} ${r * 0.2} ${-r * 0.12} ${r} 0 C ${r * 0.2} ${r * 0.12} ${r * 0.12} ${r * 0.2} 0 ${r} C ${-r * 0.12} ${r * 0.2} ${-r * 0.2} ${r * 0.12} ${-r} 0 C ${-r * 0.2} ${-r * 0.12} ${-r * 0.12} ${-r * 0.2} 0 ${-r} Z`;
}

function roundedRect8Cubic(w: number, h: number, r: number, j = 0): string {
  const hw = w / 2;
  const hh = h / 2;
  const cr = Math.min(r, hw, hh);
  const k = 0.5523;
  const c = cr * k;
  return [
    `M ${-hw + cr} ${-hh}`,
    `C ${-hw * 0.35} ${-hh - j} ${hw * 0.35} ${-hh + j} ${hw - cr} ${-hh}`,
    `C ${hw - cr + c} ${-hh} ${hw} ${-hh + cr - c} ${hw} ${-hh + cr}`,
    `C ${hw + j} ${-hh * 0.35} ${hw - j} ${hh * 0.35} ${hw} ${hh - cr}`,
    `C ${hw} ${hh - cr + c} ${hw - cr + c} ${hh} ${hw - cr} ${hh}`,
    `C ${hw * 0.35} ${hh + j} ${-hw * 0.35} ${hh - j} ${-hw + cr} ${hh}`,
    `C ${-hw + cr - c} ${hh} ${-hw} ${hh - cr + c} ${-hw} ${hh - cr}`,
    `C ${-hw - j} ${hh * 0.35} ${-hw + j} ${-hh * 0.35} ${-hw + cr} ${-hh}`,
    "Z",
  ].join(" ");
}

function deterministicScrambles(target: string): [string, string, string] {
  const glyphs = "#%&*@+=?/";
  const chars = [...target];
  const make = (seedOffset: number, revealRatio: number) =>
    chars
      .map((ch, idx) => {
        if (/\s/.test(ch)) return ch;
        if (idx < Math.floor(chars.length * revealRatio)) return ch;
        return glyphs[(idx * 7 + seedOffset) % glyphs.length];
      })
      .join("");
  return [make(1, 0), make(4, 0.45), target];
}

function getPlacementY(
  placement: MotionCopyOptions["placement"],
  height: number
): string {
  if (placement === "bottom-above-captions") return `bottom: ${Math.round(height * 0.2)}px;`;
  if (placement === "center") return `top: 50%; transform: translateY(-50%);`;
  return `top: ${Math.round(height * 0.06)}px;`;
}

function wrapMotionHtml(params: {
  sceneId: string;
  width: number;
  height: number;
  fps: number;
  durationSec: number;
  isRtl: boolean;
  bgCss: string;
  extraCss: string;
  bodyHtml: string;
  scriptBody: string;
  motionBlur?: boolean;
}): string {
  const mbAttr =
    params.motionBlur !== false
      ? `data-motion-blur="on" data-motion-blur-shutter="200"`
      : "";
  return `<!DOCTYPE html>
<html lang="${params.isRtl ? "ar" : "en"}" dir="${params.isRtl ? "rtl" : "ltr"}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=${params.width}, initial-scale=1.0" />
  <title>${escapeHtml(params.sceneId)}</title>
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
      width: ${params.width}px;
      height: ${params.height}px;
      overflow: hidden;
      background: ${params.bgCss};
      font-family: "Cairo", system-ui, -apple-system, sans-serif;
    }
    .comp {
      position: relative;
      width: ${params.width}px;
      height: ${params.height}px;
      overflow: hidden;
    }
    ${params.extraCss}
  </style>
</head>
<body data-fps="${params.fps}" data-duration="${params.durationSec}">
  <div class="comp" data-composition-id="${escapeHtml(params.sceneId)}" data-width="${params.width}" data-height="${params.height}" data-duration="${params.durationSec}" ${mbAttr}>
    ${params.bodyHtml}
  </div>
  <script>
    const tl = gsap.timeline({ paused: true });
    ${params.scriptBody}
    window.__timelines = window.__timelines || {};
    window.__timelines[${JSON.stringify(params.sceneId)}] = tl;
  </script>
</body>
</html>
`;
}

/**
 * Build a deterministic HyperFrames HTML scene from the Motion-Copy / system-project
 * preset library, supporting both transparent overlays and full-screen scratch reels.
 */
export function buildMotionCopySceneHtml(
  sceneId: string,
  options: MotionCopyOptions
): string {
  const width = options.width ?? 1080;
  const height = options.height ?? 1920;
  const fps = options.fps ?? 30;
  const durationSec = Math.max(
    1.5,
    options.durationSec ?? (options.preset === "manifesto-reel" ? 12.0 : 4.0)
  );
  const accent = options.accentColor ?? "#AD8330";
  const accentHi = "#F2D28A";
  const bg = options.bgColor ?? "#0D0C0A";
  const ink = options.inkColor ?? "#F8FAFC";
  const isSolidDefault =
    options.preset === "manifesto-reel" ||
    options.preset === "word-bars" ||
    options.preset === "node-journey";
  const transparent = options.transparent ?? !isSolidDefault;
  const bgCss = transparent ? "transparent" : bg;
  const sampleText = [
    options.title,
    options.subtitle,
    options.kicker,
    ...(options.items ?? []),
  ]
    .filter(Boolean)
    .join(" ");
  const isRtl = options.rtl ?? /[\u0600-\u06FF]/.test(sampleText);
  const cx = Math.round(width / 2);
  const cy = Math.round(height / 2);
  const posCss = getPlacementY(options.placement ?? "center", height);
  const tOut = +Math.max(0.6, durationSec - 0.36).toFixed(2);

  if (options.preset === "whip-blur") {
    const enterX = isRtl ? width + 400 : -(width + 400);
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      extraCss: `
        .wrap { position: absolute; left: 72px; right: 72px; ${posCss} text-align: center; }
        .kicker { display: inline-block; padding: 6px 18px; border-radius: 999px; background: ${accent}; color: #0D0C0A; font-size: 22px; font-weight: 900; margin-bottom: 14px; }
        .headline { font-size: 68px; font-weight: 900; color: ${ink}; line-height: 1.15; filter: url(#mb); text-shadow: 0 8px 30px rgba(0,0,0,0.75); }
        .sub { margin-top: 12px; font-size: 32px; font-weight: 600; color: ${accentHi}; text-shadow: 0 4px 16px rgba(0,0,0,0.8); }
      `,
      bodyHtml: `
        <svg width="0" height="0" style="position:absolute">
          <filter id="mb" x="-60%" y="-30%" width="220%" height="160%">
            <feGaussianBlur id="mb-g" stdDeviation="0 0" />
          </filter>
        </svg>
        <div class="wrap" id="wrap" data-start="0" data-duration="${durationSec}">
          ${options.kicker ? `<div class="kicker" id="kicker">${escapeHtml(options.kicker)}</div>` : ""}
          <div class="headline" id="headline">${escapeHtml(options.title)}</div>
          ${options.subtitle ? `<div class="sub" id="sub">${escapeHtml(options.subtitle)}</div>` : ""}
        </div>`,
      scriptBody: `
        tl.fromTo("#headline", { x: ${enterX}, opacity: 0 }, { x: 0, opacity: 1, duration: 0.28, ease: "expo.out" }, 0.05)
          .fromTo("#mb-g", { attr: { stdDeviation: "85 0" } }, { attr: { stdDeviation: "0 0" }, duration: 0.30, ease: "power2.out" }, 0.05)
          .from("#kicker", { scale: 0.7, opacity: 0, duration: 0.25, ease: "back.out(1.6)" }, 0.14)
          .from("#sub", { y: 18, opacity: 0, duration: 0.30, ease: "power2.out" }, 0.22)
          .to("#wrap", { x: ${-enterX}, opacity: 0, duration: 0.26, ease: "expo.in" }, ${tOut})
          .to("#mb-g", { attr: { stdDeviation: "70 0" }, duration: 0.22, ease: "power2.in" }, ${tOut});
      `,
    });
  }

  if (options.preset === "morph-orbit") {
    const r = Math.round(Math.min(width, height) * 0.23);
    const orbitDots = [45, 135, 225, 315]
      .map((deg, i) => {
        const rad = (deg * Math.PI) / 180;
        const x = (Math.cos(rad) * (r * 0.72)).toFixed(1);
        const y = (Math.sin(rad) * (r * 0.72)).toFixed(1);
        return `<circle id="dot${i}" cx="${x}" cy="${y}" r="11" fill="#ffffff" />`;
      })
      .join("");
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      extraCss: `
        .lyr { position: absolute; inset: 0; }
        .label-box { position: absolute; left: 72px; right: 72px; top: ${cy - 60}px; text-align: center; }
        .title { font-size: 60px; font-weight: 900; color: ${ink}; text-shadow: 0 6px 26px rgba(0,0,0,0.85); }
        .sub { margin-top: 8px; font-size: 30px; font-weight: 600; color: ${accentHi}; }
      `,
      bodyHtml: `
        <svg width="0" height="0" style="position:absolute">
          <defs>
            <linearGradient id="gArc" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stop-color="${accent}" />
              <stop offset="1" stop-color="${accentHi}" />
            </linearGradient>
            <filter id="fGlow" x="-50%" y="-50%" width="200%" height="200%">
              <feGaussianBlur stdDeviation="18" />
            </filter>
          </defs>
        </svg>
        <div id="rot" class="lyr" data-motion-blur="off" style="transform-origin:${cx}px ${cy}px">
          <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
            <g transform="translate(${cx} ${cy})">
              <path id="glow" d="${circlePath(r)}" fill="none" stroke="url(#gArc)" stroke-width="38" stroke-dasharray="480 620" filter="url(#fGlow)" opacity="0.85" />
              <path id="ring" d="${circlePath(r)}" fill="none" stroke="${ink}" stroke-width="3" />
            </g>
          </svg>
        </div>
        <div id="dots" class="lyr" data-motion-blur="off" style="transform-origin:${cx}px ${cy}px">
          <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
            <g transform="translate(${cx} ${cy})">${orbitDots}</g>
          </svg>
        </div>
        <div class="label-box" id="txt">
          <div class="title">${escapeHtml(options.title)}</div>
          ${options.subtitle ? `<div class="sub">${escapeHtml(options.subtitle)}</div>` : ""}
        </div>
      `,
      scriptBody: `
        const midT = ${(durationSec * 0.48).toFixed(2)};
        tl.fromTo("#rot", { rotation: -30, scale: 0.6, opacity: 0 }, { rotation: 165, scale: 1, opacity: 1, duration: ${durationSec.toFixed(2)}, ease: "none" }, 0)
          .fromTo("#dots", { rotation: 0 }, { rotation: -180, duration: ${durationSec.toFixed(2)}, ease: "none" }, 0)
          .fromTo("#txt", { opacity: 0, scale: 0.85 }, { opacity: 1, scale: 1, duration: 0.35, ease: "back.out(1.6)" }, 0.12)
          .to("#ring, #glow", { attr: { d: ${JSON.stringify(squirclePath(Math.round(r * 1.15)))} }, duration: 0.35, ease: "power2.inOut" }, ${(durationSec * 0.25).toFixed(2)})
          .to("#ring, #glow", { attr: { d: ${JSON.stringify(starPath(Math.round(r * 1.18)))} }, duration: 0.4, ease: "elastic.out(1, 0.5)" }, midT)
          .to("#rot, #dots, #txt", { scale: 0.25, opacity: 0, duration: 0.32, ease: "power3.in" }, ${tOut});
      `,
    });
  }

  if (options.preset === "node-journey") {
    const steps = (options.items?.length ? options.items : [options.title, options.subtitle ?? "الإيقاع", "النتيجة"]).slice(0, 3);
    while (steps.length < 3) steps.push(steps[steps.length - 1]);
    const nodes = [
      { x: cx, y: cy },
      { x: cx + 760, y: cy + 440 },
      { x: cx + 1520, y: cy - 80 },
    ];
    const line1 = `M ${nodes[0].x + 280} ${nodes[0].y} C ${nodes[0].x + 480} ${nodes[0].y}, ${nodes[1].x - 240} ${nodes[1].y - 160}, ${nodes[1].x} ${nodes[1].y - 90}`;
    const line2 = `M ${nodes[1].x} ${nodes[1].y + 90} C ${nodes[1].x + 260} ${nodes[1].y + 220}, ${nodes[2].x - 360} ${nodes[2].y + 180}, ${nodes[2].x} ${nodes[2].y + 90}`;
    const pillsHtml = steps
      .map(
        (label, idx) => `
      <div id="pill${idx}" class="pill" style="left:${nodes[idx].x - 300}px;top:${nodes[idx].y - 82}px;">
        <i class="gd"></i>
        <span>${escapeHtml(label)}</span>
      </div>`
      )
      .join("");
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss: transparent ? "transparent" : "#EEEBE3",
      extraCss: `
        #world { position: absolute; left: 0; top: 0; width: 3200px; height: 2600px; }
        .pill {
          position: absolute; width: 600px; height: 164px; border-radius: 82px;
          background: ${bg}; border: 2px solid ${accent};
          box-shadow: 0 20px 50px rgba(0,0,0,0.32);
          display: flex; align-items: center; justify-content: center;
          overflow: hidden; padding: 0 32px;
        }
        .pill span { position: relative; z-index: 2; font-size: 46px; font-weight: 800; color: ${ink}; text-align: center; }
        .pill .gd {
          position: absolute; inset: 0; border-radius: 82px;
          background: linear-gradient(90deg, #5A3E12, ${accent}, ${accentHi});
          opacity: 0;
        }
      `,
      bodyHtml: `
        <div id="world">
          <svg style="position:absolute;left:0;top:0;overflow:visible" width="3200" height="2600" viewBox="0 0 3200 2600">
            <defs>
              <mask id="m1"><path id="p1" d="${line1}" fill="none" stroke="#fff" stroke-width="14" stroke-linecap="round" pathLength="1000" stroke-dasharray="1000" stroke-dashoffset="1000"/></mask>
              <mask id="m2"><path id="p2" d="${line2}" fill="none" stroke="#fff" stroke-width="14" stroke-linecap="round" pathLength="1000" stroke-dasharray="1000" stroke-dashoffset="1000"/></mask>
            </defs>
            <path d="${line1}" fill="none" stroke="${accent}" stroke-width="4" stroke-dasharray="3 9" stroke-linecap="round" mask="url(#m1)" />
            <path d="${line2}" fill="none" stroke="${accent}" stroke-width="4" stroke-dasharray="3 9" stroke-linecap="round" mask="url(#m2)" />
            <circle id="dot" cx="${nodes[0].x + 280}" cy="${nodes[0].y}" r="11" fill="${accent}" />
          </svg>
          ${pillsHtml}
        </div>
      `,
      scriptBody: `
        const ride = (pid, t0, d) => {
          const p = { v: 0 };
          tl.fromTo("#" + pid, { strokeDashoffset: 1000 }, { strokeDashoffset: 0, duration: d, ease: "power1.inOut", immediateRender: false }, t0)
            .to(p, { v: 1, duration: d, ease: "power1.inOut", onUpdate: () => {
              const el = document.getElementById(pid), pt = el.getPointAtLength(p.v * el.getTotalLength());
              const dot = document.getElementById("dot");
              dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y);
            }}, t0);
        };
        const flash = (i, at) => {
          tl.fromTo("#pill" + i + " .gd", { opacity: 1, clipPath: "inset(0 0 0 100%)" }, { clipPath: "inset(0 0 0 0%)", duration: 0.22, ease: "power2.out", immediateRender: false }, at)
            .to("#pill" + i + " .gd", { opacity: 0, duration: 0.25 }, at + 0.30);
        };
        const d = ${durationSec.toFixed(2)};
        tl.fromTo("#pill0", { scale: 0.5, opacity: 0 }, { scale: 1, opacity: 1, duration: 0.3, ease: "back.out(1.4)" }, 0);
        flash(0, 0.28);
        tl.to("#world", { x: ${cx - nodes[1].x}, y: ${cy - nodes[1].y}, duration: d * 0.26, ease: "power2.inOut" }, d * 0.22);
        ride("p1", d * 0.22, d * 0.26);
        flash(1, d * 0.48);
        tl.to("#world", { x: ${cx - nodes[2].x}, y: ${cy - nodes[2].y}, duration: d * 0.26, ease: "power2.inOut" }, d * 0.56);
        ride("p2", d * 0.56, d * 0.26);
        flash(2, d * 0.82);
        tl.to("#world", { opacity: 0, duration: 0.3 }, ${tOut});
      `,
    });
  }

  if (options.preset === "blobs-reveal") {
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      motionBlur: false,
      extraCss: `
        .blob { position: absolute; border-radius: 50%; filter: blur(46px); mix-blend-mode: screen; }
        .headline {
          position: absolute; left: 72px; right: 72px; ${posCss}
          text-align: center; font-size: 64px; font-weight: 900; color: ${ink};
          text-shadow: 0 4px 20px rgba(0,0,0,0.65); z-index: 3;
        }
      `,
      bodyHtml: `
        <div id="b0" class="blob" style="left:${cx - 130}px;top:${cy - 130}px;width:260px;height:260px;background:${accent}"></div>
        <div id="b1" class="blob" style="left:${cx - 115}px;top:${cy - 115}px;width:230px;height:230px;background:#C9762C"></div>
        <div id="b2" class="blob" style="left:${cx - 105}px;top:${cy - 105}px;width:210px;height:210px;background:${accentHi}"></div>
        <div class="headline" id="txt">${escapeHtml(options.title)}</div>
      `,
      scriptBody: `
        const d = ${durationSec.toFixed(2)};
        const fromClip = ${JSON.stringify(isRtl ? "inset(-30% 0 -30% 100%)" : "inset(-30% 100% -30% 0)")};
        const toClip = "inset(-30% 0 -30% 0%)";
        const wipeClip = ${JSON.stringify(isRtl ? "inset(-30% 100% -30% 0%)" : "inset(-30% 0% -30% 100%)")};
        tl.fromTo("#b0, #b1, #b2", { scale: 0, opacity: 0, x: 180, y: -60 }, { scale: 0.85, opacity: 0.85, duration: 0.38, stagger: 0.06, ease: "power2.out" }, 0)
          .to("#b0, #b1, #b2", { x: ${isRtl ? -280 : 280}, duration: d * 0.42, stagger: 0.04, ease: "sine.inOut" }, 0.35)
          .fromTo("#txt", { clipPath: fromClip }, { clipPath: toClip, duration: d * 0.42, ease: "sine.inOut" }, 0.35)
          .to("#b0, #b1, #b2", { x: ${isRtl ? 280 : -280}, duration: d * 0.25, ease: "sine.inOut" }, d * 0.65)
          .to("#txt", { clipPath: wipeClip, duration: d * 0.25, ease: "sine.inOut" }, d * 0.65)
          .to("#b0, #b1, #b2", { scale: 0.2, opacity: 0, duration: 0.3, ease: "power3.out" }, ${tOut});
      `,
    });
  }

  if (options.preset === "glass-card") {
    const pct = Math.max(5, Math.min(100, options.progressPct ?? 88));
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      motionBlur: false,
      extraCss: `
        .glow-back {
          position: absolute; left: ${cx - 260}px; top: ${cy - 180}px; width: 520px; height: 360px;
          border-radius: 50%; background: radial-gradient(closest-side, ${accentHi}66, transparent); filter: blur(40px);
        }
        .glass {
          position: absolute; left: 88px; right: 88px; ${posCss}
          border-radius: 34px; padding: 34px 40px; overflow: hidden;
          background: linear-gradient(160deg, rgba(255,255,255,0.20), rgba(255,255,255,0.05) 46%, rgba(255,255,255,0.12));
          backdrop-filter: blur(26px) saturate(170%);
          box-shadow: inset 0 2px 0 rgba(255,255,255,0.55), 0 30px 90px rgba(0,0,0,0.5);
          opacity: 0;
        }
        .rim {
          position: absolute; inset: 0; border-radius: inherit; padding: 2.5px; pointer-events: none;
          background: conic-gradient(from 210deg, #fff6e4f2, ${accent}55, #ff804ed9, #aabeff8c, #fff6e4e6);
          -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
          -webkit-mask-composite: xor; mask-composite: exclude;
        }
        .sheen {
          position: absolute; inset: 0; pointer-events: none;
          background: linear-gradient(118deg, transparent 28%, rgba(255,255,255,0.16) 42%, transparent 56%);
        }
        .kicker { font-size: 22px; font-weight: 800; color: ${accentHi}; letter-spacing: 0.06em; }
        .title { font-size: 44px; font-weight: 900; color: ${ink}; margin-top: 6px; }
        .metric { font-size: 62px; font-weight: 900; color: ${accentHi}; margin-top: 8px; }
        .meter-track { margin-top: 18px; width: 100%; height: 18px; border-radius: 999px; background: rgba(255,255,255,0.14); overflow: hidden; }
        .meter-fill { width: 100%; height: 100%; border-radius: 999px; background: linear-gradient(90deg, ${accent}, ${accentHi}); transform-origin: ${isRtl ? "right center" : "left center"}; transform: scaleX(0); }
      `,
      bodyHtml: `
        <div class="glow-back" id="glowBack"></div>
        <div class="glass" id="card">
          <div class="rim"></div>
          <div class="sheen" id="sheen"></div>
          ${options.kicker ? `<div class="kicker">${escapeHtml(options.kicker)}</div>` : ""}
          <div class="title">${escapeHtml(options.title)}</div>
          ${options.metric ? `<div class="metric">${escapeHtml(options.metric)}</div>` : ""}
          <div class="meter-track"><div class="meter-fill" id="fill"></div></div>
        </div>
      `,
      scriptBody: `
        tl.fromTo("#card", { opacity: 0, y: 36, scale: 0.92 }, { opacity: 1, y: 0, scale: 1, duration: 0.42, ease: "back.out(1.4)" }, 0)
          .fromTo("#glowBack", { opacity: 0, scale: 0.6 }, { opacity: 1, scale: 1, duration: 0.5 }, 0)
          .to("#fill", { scaleX: ${(pct / 100).toFixed(2)}, duration: 0.9, ease: "power3.out" }, 0.25)
          .fromTo("#sheen", { x: -400 }, { x: 400, duration: 1.1, ease: "power1.inOut" }, 0.3)
          .to("#card, #glowBack", { opacity: 0, y: -24, duration: 0.34, ease: "power2.in" }, ${tOut});
      `,
    });
  }

  if (options.preset === "word-bars") {
    const words = (options.items?.length ? options.items : options.title.split(/\s+/)).slice(0, 5);
    const barW = Math.ceil(width / Math.max(1, words.length));
    const ordered = isRtl ? [...words].reverse() : words;
    const barsHtml = ordered
      .map((w, i) => {
        const isGold = i % 2 === 0;
        return `<div class="bar" id="bar${i}" style="left:${i * barW}px;width:${barW + 2}px;background:${isGold ? accentHi : bg};color:${isGold ? bg : ink};">
          <span id="bw${i}">${escapeHtml(w)}</span>
        </div>`;
      })
      .join("");
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss: transparent ? "transparent" : bg,
      extraCss: `
        .bar {
          position: absolute; top: 0; bottom: 0;
          display: flex; align-items: center; justify-content: center; overflow: hidden;
        }
        .bar span {
          display: inline-block; transform: rotate(-90deg);
          font-size: 72px; font-weight: 900; white-space: nowrap;
        }
      `,
      bodyHtml: barsHtml,
      scriptBody: `
        const count = ${ordered.length};
        for (let i = 0; i < count; i++) {
          const dir = i % 2 === 0 ? -${height} : ${height};
          tl.fromTo("#bar" + i, { y: dir }, { y: 0, duration: 0.42, ease: "expo.out" }, i * 0.11)
            .fromTo("#bw" + i, { y: i % 2 === 0 ? 120 : -120 }, { y: i % 2 === 0 ? -40 : 40, duration: ${(durationSec * 0.7).toFixed(2)}, ease: "none" }, i * 0.11);
        }
        tl.to(".bar", { y: -${height}, duration: 0.34, stagger: 0.04, ease: "power2.in" }, ${tOut});
      `,
    });
  }

  if (options.preset === "liquid-shape") {
    const sh1 = roundedRect8Cubic(320, 220, 110, 24);
    const sh2 = roundedRect8Cubic(780, 260, 48, 8);
    const sh3 = roundedRect8Cubic(760, 180, 90, 0);
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      extraCss: `
        .title { position: absolute; left: 140px; right: 140px; top: ${cy - 44}px; text-align: center; font-size: 46px; font-weight: 900; color: ${ink}; }
      `,
      bodyHtml: `
        <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
          <defs>
            <linearGradient id="liqGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stop-color="${accent}" stop-opacity="0.72" />
              <stop offset="1" stop-color="${accentHi}" stop-opacity="0.45" />
            </linearGradient>
          </defs>
          <g transform="translate(${cx} ${cy})">
            <path id="liqFill" d="${sh1}" fill="url(#liqGrad)" />
            <path id="liqRim" d="${sh1}" fill="none" stroke="${accentHi}" stroke-width="4" />
          </g>
        </svg>
        <div class="title" id="liqTxt">${escapeHtml(options.title)}</div>
      `,
      scriptBody: `
        tl.fromTo("#liqFill, #liqRim", { scale: 0.2, opacity: 0, svgOrigin: "${cx} ${cy}" }, { scale: 1, opacity: 1, duration: 0.35, ease: "back.out(1.6)" }, 0)
          .to("#liqFill, #liqRim", { attr: { d: ${JSON.stringify(sh2)} }, duration: 0.55, ease: "elastic.out(1, 0.48)" }, 0.35)
          .fromTo("#liqTxt", { opacity: 0, scale: 0.85 }, { opacity: 1, scale: 1, duration: 0.32, ease: "power2.out" }, 0.45)
          .to("#liqFill, #liqRim", { attr: { d: ${JSON.stringify(sh3)} }, duration: 0.45, ease: "power2.inOut" }, ${(durationSec * 0.58).toFixed(2)})
          .to("#liqFill, #liqRim, #liqTxt", { opacity: 0, scale: 0.4, duration: 0.32, ease: "power2.in" }, ${tOut});
      `,
    });
  }

  if (options.preset === "scramble-title") {
    const [s1, s2, s3] = deterministicScrambles(options.title);
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      extraCss: `
        .wrap { position: absolute; left: 72px; right: 72px; ${posCss} text-align: center; }
        .frame-box { display: inline-block; padding: 20px 36px; border: 2px dashed ${accentHi}; border-radius: 18px; background: rgba(13,12,10,0.78); }
        .title { font-size: 58px; font-weight: 900; color: ${ink}; }
        .sub { margin-top: 8px; font-size: 28px; color: ${accentHi}; font-weight: 700; }
      `,
      bodyHtml: `
        <div class="wrap" id="wrap">
          <div class="frame-box">
            <div class="title" id="word">${escapeHtml(s1)}</div>
            ${options.subtitle ? `<div class="sub">${escapeHtml(options.subtitle)}</div>` : ""}
          </div>
        </div>
      `,
      scriptBody: `
        tl.fromTo("#wrap", { opacity: 0, scale: 0.9 }, { opacity: 1, scale: 1, duration: 0.22, ease: "power2.out" }, 0)
          .set("#word", { textContent: ${JSON.stringify(s1)} }, 0.08)
          .set("#word", { textContent: ${JSON.stringify(s2)} }, 0.20)
          .set("#word", { textContent: ${JSON.stringify(s3)} }, 0.34)
          .to("#wrap", { opacity: 0, y: -20, duration: 0.32, ease: "power2.in" }, ${tOut});
      `,
    });
  }

  if (options.preset === "end-card") {
    return wrapMotionHtml({
      sceneId,
      width,
      height,
      fps,
      durationSec,
      isRtl,
      bgCss,
      motionBlur: false,
      extraCss: `
        .flash {
          position: absolute; left: ${cx - 300}px; top: ${cy - 300}px; width: 600px; height: 600px; border-radius: 50%;
          background: radial-gradient(closest-side, rgba(255,243,214,0.9), ${accentHi}55 48%, transparent 100%);
        }
        .end-wrap { position: absolute; left: 72px; right: 72px; top: ${cy - 110}px; text-align: center; }
        .brand { font-size: 76px; font-weight: 900; color: ${ink}; letter-spacing: 0.04em; text-shadow: 0 8px 34px rgba(0,0,0,0.85); }
        .url { margin-top: 16px; display: inline-block; padding: 10px 28px; border-radius: 999px; border: 2px solid ${accentHi}; background: rgba(13,12,10,0.72); font-size: 32px; font-weight: 700; color: ${accentHi}; }
      `,
      bodyHtml: `
        <div class="flash" id="flash"></div>
        <div class="end-wrap">
          <div class="brand" id="brand">${escapeHtml(options.title)}</div>
          ${options.url || options.subtitle ? `<div class="url" id="url">${escapeHtml(options.url ?? options.subtitle ?? "")}</div>` : ""}
        </div>
      `,
      scriptBody: `
        tl.fromTo("#flash", { scale: 0.2, opacity: 1 }, { scale: 1.9, opacity: 0, duration: 0.65, ease: "power2.out" }, 0)
          .fromTo("#brand", { opacity: 0, scale: 0.84, filter: "blur(12px)" }, { opacity: 1, scale: 1, filter: "blur(0px)", duration: 0.45, ease: "power2.out" }, 0.06)
          .fromTo("#url", { opacity: 0, y: 18 }, { opacity: 1, y: 0, duration: 0.35, ease: "power2.out" }, 0.32)
          .to("#brand, #url", { opacity: 0, duration: 0.3 }, ${tOut});
      `,
    });
  }

  // manifesto-reel: multi-scene showcase combining system-project's signature beats
  const lines = options.items?.length
    ? options.items
    : [options.title, options.subtitle ?? "بنظام واضح", "فكرة بتتحرك"];
  const l0 = lines[0] ?? options.title;
  const l1 = lines[1] ?? "بنظام واضح";
  const l2 = lines[2] ?? "فكرة بتتحرك";
  const seg = durationSec / 3;
  return wrapMotionHtml({
    sceneId,
    width,
    height,
    fps,
    durationSec,
    isRtl,
    bgCss: transparent ? "transparent" : bg,
    extraCss: `
      .scene { position: absolute; inset: 0; opacity: 0; }
      .ph { position: absolute; left: 72px; right: 72px; text-align: center; font-size: 60px; font-weight: 900; color: ${ink}; }
      .blob { position: absolute; border-radius: 50%; filter: blur(46px); mix-blend-mode: screen; }
      .pill { position: absolute; left: ${cx - 320}px; top: ${cy - 90}px; width: 640px; height: 180px; border-radius: 90px; background: #14120E; border: 2px solid ${accentHi}; display: flex; align-items: center; justify-content: center; }
      .pill span { font-size: 52px; font-weight: 800; color: ${ink}; }
    `,
    bodyHtml: `
      <div id="sc1" class="scene">
        <div id="sc1-ln" style="position:absolute;left:${cx - 1}px;top:${cy}px;width:2px;height:960px;background:${accentHi};transform-origin:50% 100%"></div>
        <div id="sc1-dot" style="position:absolute;left:${cx - 12}px;top:${cy - 12}px;width:24px;height:24px;border-radius:50%;background:#fff"></div>
        <div id="sc1-t" class="ph" style="top:${cy - 220}px">${escapeHtml(l0)}</div>
      </div>
      <div id="sc2" class="scene">
        <div id="sc2-rot" data-motion-blur="off" style="position:absolute;inset:0;transform-origin:${cx}px ${cy}px">
          <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
            <g transform="translate(${cx} ${cy})">
              <path id="sc2-ring" d="${circlePath(290)}" fill="none" stroke="${accentHi}" stroke-width="5" />
            </g>
          </svg>
        </div>
        <div id="sc2-t" class="ph" style="top:${cy - 40}px">${escapeHtml(l1)}</div>
      </div>
      <div id="sc3" class="scene">
        <div id="sc3-b0" class="blob" style="left:${cx - 120}px;top:${cy - 120}px;width:240px;height:240px;background:${accent}"></div>
        <div id="sc3-b1" class="blob" style="left:${cx - 100}px;top:${cy - 100}px;width:200px;height:200px;background:${accentHi}"></div>
        <div class="pill" id="sc3-pill"><span>${escapeHtml(l2)}</span></div>
      </div>
    `,
    scriptBody: `
      const s1 = 0, s2 = ${seg.toFixed(2)}, s3 = ${(seg * 2).toFixed(2)};
      tl.set("#sc1", { opacity: 1 }, s1)
        .fromTo("#sc1-ln", { scaleY: 0 }, { scaleY: 1, duration: 0.45, ease: "power2.out" }, s1)
        .fromTo("#sc1-dot", { y: 600 }, { y: 0, duration: 0.45, ease: "power2.out" }, s1)
        .fromTo("#sc1-t", { opacity: 0, y: 20 }, { opacity: 1, y: 0, duration: 0.35 }, s1 + 0.2)
        .to("#sc1", { opacity: 0, duration: 0.2 }, s2 - 0.2)
        .set("#sc2", { opacity: 1 }, s2)
        .fromTo("#sc2-rot", { rotation: -25, scale: 0.7 }, { rotation: 160, scale: 1, duration: ${seg.toFixed(2)}, ease: "none" }, s2)
        .to("#sc2-ring", { attr: { d: ${JSON.stringify(starPath(310))} }, duration: 0.45, ease: "elastic.out(1, 0.5)" }, s2 + ${(seg * 0.45).toFixed(2)})
        .fromTo("#sc2-t", { opacity: 0, scale: 0.9 }, { opacity: 1, scale: 1, duration: 0.3 }, s2 + 0.1)
        .to("#sc2", { opacity: 0, duration: 0.2 }, s3 - 0.2)
        .set("#sc3", { opacity: 1 }, s3)
        .fromTo("#sc3-pill", { scale: 0.5, opacity: 0 }, { scale: 1, opacity: 1, duration: 0.4, ease: "back.out(1.6)" }, s3)
        .to("#sc3-b0, #sc3-b1", { x: ${isRtl ? -240 : 240}, duration: ${(seg * 0.55).toFixed(2)}, ease: "sine.inOut" }, s3 + 0.15)
        .to("#sc3", { opacity: 0, duration: 0.3 }, ${tOut});
    `,
  });
}
