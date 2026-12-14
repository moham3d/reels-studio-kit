import lottie, { type AnimationItem } from "lottie-web";
import { Mesh, Program, Renderer, Triangle } from "ogl";
import { mulberry32, numProp, strProp, type OverlayController, type OverlayInitOptions } from "./types.js";

/**
 * 5. ogl-paper-fold: Custom WebGL GLSL fragment shader (via `ogl`) rendering a generative
 * ink-wash & parchment-fold reveal wave centered in the art band (strict alpha=0 at edges).
 */
export async function createOglPaperFold(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;

  const renderer = new Renderer({
    width,
    height,
    alpha: true,
    premultipliedAlpha: false,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  const gl = renderer.gl;
  gl.clearColor(0, 0, 0, 0);
  container.appendChild(gl.canvas);

  const vertex = /* glsl */ `
    attribute vec2 uv;
    attribute vec2 position;
    varying vec2 vUv;
    void main() {
      vUv = uv;
      gl_Position = vec4(position, 0.0, 1.0);
    }
  `;

  const fragment = /* glsl */ `
    precision highp float;
    uniform float uTime;
    uniform vec2 uResolution;
    varying vec2 vUv;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }
    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      vec2 u = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
        u.y
      );
    }

    void main() {
      vec2 centered = (vUv - 0.5) * vec2(uResolution.x / uResolution.y, 1.0);
      float dist = length(centered);
      float n = noise(vUv * 7.5 + vec2(uTime * 0.4, -uTime * 0.25)) * 0.5
              + noise(vUv * 16.0 - vec2(uTime * 0.3, uTime * 0.5)) * 0.25;
      float fold = sin((vUv.x * 10.0 + vUv.y * 4.0) + uTime * 2.2 + n * 4.0) * 0.5 + 0.5;
      // Soft radial mask strictly zero at outer border and (0,0)
      float mask = smoothstep(0.42, 0.12, dist + (n - 0.35) * 0.18);
      vec3 ochre = vec3(0.76, 0.33, 0.06);
      vec3 indigo = vec3(0.12, 0.23, 0.38);
      vec3 col = mix(indigo, ochre, fold);
      float alpha = mask * (0.35 + 0.45 * fold);
      gl_FragColor = vec4(col, alpha);
    }
  `;

  const geometry = new Triangle(gl);
  const program = new Program(gl, {
    vertex,
    fragment,
    transparent: true,
    uniforms: {
      uTime: { value: 0 },
      uResolution: { value: [width, height] },
    },
  });
  const mesh = new Mesh(gl, { geometry, program });

  const speed = numProp(props, "speed", 1.0);
  return {
    seekFrame(_frame, timeSec) {
      program.uniforms.uTime.value = timeSec * speed;
      gl.clear(gl.COLOR_BUFFER_BIT);
      renderer.render({ scene: mesh });
    },
  };
}

/**
 * 6. lottie-accent: Deterministic frame-seeked Lottie overlay (`lottie-web`).
 * Loads `lottieUrl` or `animationData` JSON, or falls back to a built-in golden seal pulse.
 */
export async function createLottieAccent(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;

  let animData: any = props.animationData;
  const lottieUrl = strProp(props, "lottieUrl", "");
  if (!animData && lottieUrl) {
    const resp = await fetch(lottieUrl);
    animData = await resp.json();
  }
  if (!animData) {
    // Minimal built-in golden compass ring pulse Lottie JSON (strictly centered, alpha=0 at 0,0)
    animData = {
      v: "5.7.4",
      fr: 30,
      ip: 0,
      op: 90,
      w: width,
      h: height,
      nm: "GoldenPulse",
      ddd: 0,
      assets: [],
      layers: [
        {
          ddd: 0,
          ind: 1,
          ty: 4,
          nm: "Ring",
          sr: 1,
          ks: {
            o: { a: 0, k: 90 },
            r: {
              a: 1,
              k: [
                { t: 0, s: [0], e: [180], i: { x: [0.5], y: [1] }, o: { x: [0.5], y: [0] } },
                { t: 90, s: [180] },
              ],
            },
            p: { a: 0, k: [width * 0.5, height * 0.48, 0] },
            a: { a: 0, k: [0, 0, 0] },
            s: {
              a: 1,
              k: [
                { t: 0, s: [75, 75, 100], e: [115, 115, 100], i: { x: [0.5, 0.5, 0.5], y: [1, 1, 1] }, o: { x: [0.5, 0.5, 0.5], y: [0, 0, 0] } },
                { t: 90, s: [115, 115, 100] },
              ],
            },
          },
          shapes: [
            {
              ty: "gr",
              nm: "RingGroup",
              it: [
                {
                  ty: "el",
                  p: { a: 0, k: [0, 0] },
                  s: { a: 0, k: [240, 240] },
                  nm: "Ellipse",
                },
                {
                  ty: "st",
                  c: { a: 0, k: [0.85, 0.46, 0.02, 1] },
                  o: { a: 0, k: 100 },
                  w: { a: 0, k: 14 },
                  lc: 2,
                  lj: 2,
                  nm: "Stroke",
                },
                {
                  ty: "tr",
                  p: { a: 0, k: [0, 0] },
                  a: { a: 0, k: [0, 0] },
                  s: { a: 0, k: [100, 100] },
                  r: { a: 0, k: 0 },
                  o: { a: 0, k: 100 },
                },
              ],
            },
          ],
          ip: 0,
          op: 90,
          st: 0,
        },
      ],
    };
  }

  const host = document.createElement("div");
  host.style.width = `${width}px`;
  host.style.height = `${height}px`;
  container.appendChild(host);

  const anim: AnimationItem = lottie.loadAnimation({
    container: host,
    renderer: "svg",
    loop: false,
    autoplay: false,
    animationData: animData,
  });

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      const targetFrame = p * Math.max(1, anim.totalFrames - 1);
      anim.goToAndStop(targetFrame, true);
    },
    destroy() {
      anim.destroy();
    },
  };
}

/**
 * 7. particles-sand: Deterministic seeded sandstorm / golden dust motes / embers overlay
 * keeping top-left (0,0) strictly transparent.
 */
export async function createParticlesSand(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;
  const count = Math.max(20, Math.min(260, Math.round(numProp(props, "count", 110))));
  const seed = Math.round(numProp(props, "seed", 2026));
  const color = strProp(props, "color", "#D97706");
  const color2 = strProp(props, "color2", "#FDE68A");
  const wind = numProp(props, "wind", 1.0);

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  container.appendChild(canvas);
  const ctx = canvas.getContext("2d")!;

  const rand = mulberry32(seed);
  const margin = 36;
  const particles = Array.from({ length: count }, (_, i) => ({
    x0: margin + rand() * (width - margin * 2),
    y0: margin + rand() * (height - margin * 2),
    vx: (45 + rand() * 140) * wind,
    vy: -25 + rand() * 85,
    r: 2.2 + rand() * 6.5,
    phase: rand() * Math.PI * 2,
    alpha: 0.35 + rand() * 0.55,
    col: i % 3 === 0 ? color2 : color,
  }));

  return {
    seekFrame(_frame, timeSec) {
      ctx.clearRect(0, 0, width, height);
      const spanW = width - margin * 2;
      const spanH = height - margin * 2;
      for (const pt of particles) {
        const x = margin + (((pt.x0 - margin + pt.vx * timeSec) % spanW) + spanW) % spanW;
        const y =
          margin +
          ((((pt.y0 - margin + pt.vy * timeSec + Math.sin(timeSec * 2.1 + pt.phase) * 18) % spanH) + spanH) % spanH);
        const twinkle = 0.65 + 0.35 * Math.sin(timeSec * 3.2 + pt.phase);
        ctx.save();
        ctx.globalAlpha = pt.alpha * twinkle;
        ctx.fillStyle = pt.col;
        ctx.beginPath();
        ctx.arc(x, y, pt.r, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    },
  };
}

/**
 * 8. ogl-heat-shimmer: Custom WebGL GLSL shader rendering desert solar shimmer waves
 * and warm golden heat haze inside the art band (strict alpha=0 at outer border).
 */
export async function createOglHeatShimmer(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;

  const renderer = new Renderer({
    width,
    height,
    alpha: true,
    premultipliedAlpha: false,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  const gl = renderer.gl;
  gl.clearColor(0, 0, 0, 0);
  container.appendChild(gl.canvas);

  const vertex = /* glsl */ `
    attribute vec2 uv;
    attribute vec2 position;
    varying vec2 vUv;
    void main() {
      vUv = uv;
      gl_Position = vec4(position, 0.0, 1.0);
    }
  `;

  const fragment = /* glsl */ `
    precision highp float;
    uniform float uTime;
    uniform vec2 uResolution;
    varying vec2 vUv;

    void main() {
      vec2 centered = (vUv - vec2(0.5, 0.52)) * vec2(uResolution.x / uResolution.y, 1.0);
      float dist = length(centered);
      float wave1 = sin(vUv.y * 28.0 - uTime * 4.2 + sin(vUv.x * 12.0 + uTime * 1.4) * 1.8);
      float wave2 = cos(vUv.y * 42.0 - uTime * 5.8 + vUv.x * 16.0);
      float shimmer = clamp((wave1 * 0.55 + wave2 * 0.45) * 0.5 + 0.5, 0.0, 1.0);
      float edgeMask = smoothstep(0.45, 0.14, dist);
      vec3 sunGold = vec3(0.98, 0.78, 0.28);
      vec3 warmSand = vec3(0.92, 0.42, 0.10);
      vec3 col = mix(warmSand, sunGold, shimmer);
      float alpha = edgeMask * (0.12 + 0.28 * pow(shimmer, 2.0));
      gl_FragColor = vec4(col, alpha);
    }
  `;

  const geometry = new Triangle(gl);
  const program = new Program(gl, {
    vertex,
    fragment,
    transparent: true,
    uniforms: {
      uTime: { value: 0 },
      uResolution: { value: [width, height] },
    },
  });
  const mesh = new Mesh(gl, { geometry, program });
  const speed = numProp(props, "speed", 1.0);

  return {
    seekFrame(_frame, timeSec) {
      program.uniforms.uTime.value = timeSec * speed;
      gl.clear(gl.COLOR_BUFFER_BIT);
      renderer.render({ scene: mesh });
    },
  };
}

/**
 * 9. ogl-ink-wipe: Procedural watercolor ink-bleed transition overlay matte
 * expanding organically through the center and receding cleanly (alpha=0 at 0,0).
 */
export async function createOglInkWipe(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;

  const renderer = new Renderer({
    width,
    height,
    alpha: true,
    premultipliedAlpha: false,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  const gl = renderer.gl;
  gl.clearColor(0, 0, 0, 0);
  container.appendChild(gl.canvas);

  const vertex = /* glsl */ `
    attribute vec2 uv;
    attribute vec2 position;
    varying vec2 vUv;
    void main() {
      vUv = uv;
      gl_Position = vec4(position, 0.0, 1.0);
    }
  `;

  const fragment = /* glsl */ `
    precision highp float;
    uniform float uProgress;
    uniform vec2 uResolution;
    varying vec2 vUv;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
    }
    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      vec2 u = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
        u.y
      );
    }

    void main() {
      vec2 centered = (vUv - 0.5) * vec2(uResolution.x / uResolution.y, 1.0);
      float dist = length(centered);
      float n = noise(vUv * 8.0 + uProgress * 2.2) * 0.65 + noise(vUv * 18.0 - uProgress * 3.0) * 0.35;
      float bell = sin(clamp(uProgress, 0.0, 1.0) * 3.14159265);
      float radius = 0.08 + 0.34 * bell;
      float blob = smoothstep(radius + 0.06, radius - 0.08, dist + (n - 0.45) * 0.16);
      // Keep outer border strictly transparent so alpha verification always sees clean margins
      float borderClip = smoothstep(0.47, 0.36, dist);
      float alpha = blob * borderClip * (0.35 + 0.55 * bell);
      vec3 deepInk = vec3(0.14, 0.10, 0.07);
      vec3 burntOchre = vec3(0.76, 0.34, 0.08);
      vec3 col = mix(deepInk, burntOchre, smoothstep(0.2, 0.85, n));
      gl_FragColor = vec4(col, alpha);
    }
  `;

  const geometry = new Triangle(gl);
  const program = new Program(gl, {
    vertex,
    fragment,
    transparent: true,
    uniforms: {
      uProgress: { value: 0 },
      uResolution: { value: [width, height] },
    },
  });
  const mesh = new Mesh(gl, { geometry, program });
  const speed = numProp(props, "speed", 1.0);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      program.uniforms.uProgress.value = Math.min(1, (timeSec / Math.max(0.1, durationSec)) * speed);
      gl.clear(gl.COLOR_BUFFER_BIT);
      renderer.render({ scene: mesh });
    },
  };
}
