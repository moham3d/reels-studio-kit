import { Application, Container, Graphics, Sprite, Texture } from "pixi.js";
import { AdvancedBloomFilter, GodrayFilter, OldFilmFilter, ShockwaveFilter } from "pixi-filters";
import { mulberry32, numProp, strProp, type OverlayController, type OverlayInitOptions } from "./types.js";

function hexToInt(hex: string, fallback: number): number {
  const clean = hex.replace(/^#/, "").trim();
  const parsed = Number.parseInt(clean, 16);
  return Number.isFinite(parsed) ? parsed : fallback;
}

async function createTransparentPixiApp(opts: OverlayInitOptions): Promise<Application> {
  const app = new Application();
  await app.init({
    width: opts.width,
    height: opts.height,
    backgroundAlpha: 0,
    antialias: true,
    preserveDrawingBuffer: true,
    autoStart: false,
    resolution: 1,
  });
  opts.container.appendChild(app.canvas);
  return app;
}

function createSoftRadialTexture(
  width: number,
  height: number,
  cx: number,
  cy: number,
  radius: number,
  hexColor: string,
  peakAlpha: number
): Texture {
  const c = document.createElement("canvas");
  c.width = width;
  c.height = height;
  const ctx = c.getContext("2d");
  if (ctx) {
    const clean = hexColor.replace(/^#/, "").trim();
    const r = Number.parseInt(clean.slice(0, 2), 16) || 245;
    const g = Number.parseInt(clean.slice(2, 4), 16) || 158;
    const b = Number.parseInt(clean.slice(4, 6), 16) || 11;
    const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius);
    grad.addColorStop(0, `rgba(${r},${g},${b},${peakAlpha})`);
    grad.addColorStop(0.35, `rgba(${r},${g},${b},${(peakAlpha * 0.55).toFixed(3)})`);
    grad.addColorStop(0.7, `rgba(${r},${g},${b},${(peakAlpha * 0.16).toFixed(3)})`);
    grad.addColorStop(1, `rgba(${r},${g},${b},0)`);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, width, height);
  }
  return Texture.from(c);
}

/**
 * 1. pixi-god-rays: Volumetric golden god rays + bloom over the upper-center art band,
 * with soft radial feathering so there is no rectangular bounding box and outer margins stay alpha=0.
 */
export async function createPixiGodRays(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const colorHex = strProp(props, "color", "#F59E0B");
  const color = hexToInt(colorHex, 0xf59e0b);
  const gain = numProp(props, "gain", 0.42);
  const angle = numProp(props, "angle", 28);

  const root = new Container();
  root.filterArea = app.screen;

  // Soft feathered radial glow (no hard circle edge)
  const glowTex = createSoftRadialTexture(
    width,
    height,
    width * 0.5,
    height * 0.28,
    Math.min(width, height) * 0.52,
    colorHex,
    0.34
  );
  const glowSprite = new Sprite(glowTex);

  // Soft volumetric light shafts fanning downward from upper-center
  const rays = new Graphics();
  for (let i = 0; i < 9; i++) {
    const spread = (i - 4) * (width * 0.085);
    const halfW = 28 + (i % 3) * 14;
    rays.moveTo(width * 0.5 + spread * 0.18, height * 0.10);
    rays.lineTo(width * 0.5 + spread - halfW, height * 0.78);
    rays.lineTo(width * 0.5 + spread + halfW, height * 0.78);
    rays.closePath();
    rays.fill({ color, alpha: 0.11 });
  }

  // Soft feathered alpha mask so GodrayFilter output fades smoothly to transparent at all edges
  const maskTex = createSoftRadialTexture(
    width,
    height,
    width * 0.5,
    height * 0.36,
    Math.min(width, height) * 0.58,
    "#FFFFFF",
    1.0
  );
  const maskSprite = new Sprite(maskTex);

  const filtered = new Container();
  filtered.filterArea = app.screen;
  filtered.addChild(glowSprite);
  filtered.addChild(rays);

  const godray = new GodrayFilter({
    angle,
    gain,
    lacunarity: 2.4,
    parallel: false,
    center: { x: width * 0.5, y: height * 0.12 },
    time: 0,
  });
  const bloom = new AdvancedBloomFilter({
    threshold: 0.25,
    bloomScale: 0.7,
    brightness: 1.08,
    blur: 8,
  });
  filtered.filters = [godray, bloom];
  filtered.mask = maskSprite;

  root.addChild(filtered);
  root.addChild(maskSprite);
  app.stage.addChild(root);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      const env = Math.sin(Math.min(1, p / 0.15) * (Math.PI / 2)) * Math.sin(Math.min(1, (1 - p) / 0.15) * (Math.PI / 2));
      godray.time = timeSec * 0.75;
      root.alpha = Math.max(0.05, env);
      rays.rotation = Math.sin(timeSec * 0.6) * 0.015;
      app.render();
    },
    destroy() {
      glowTex.destroy(true);
      maskTex.destroy(true);
      app.destroy(true);
    },
  };
}

/**
 * 2. pixi-ink-bleed: Expanding shockwave / ink-ripple accent ring centered on focal anchor.
 */
export async function createPixiInkBleed(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const color = hexToInt(strProp(props, "color", "#C2410C"), 0xc2410c);
  const cx = width * numProp(props, "anchorX", 0.5);
  const cy = height * numProp(props, "anchorY", 0.48);

  const root = new Container();
  const rings = new Graphics();
  root.addChild(rings);

  const shock = new ShockwaveFilter({
    center: { x: cx, y: cy },
    amplitude: 24,
    wavelength: 120,
    brightness: 1.15,
    radius: Math.min(width, height) * 0.42,
    time: 0,
  });
  root.filters = [shock];
  app.stage.addChild(root);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      rings.clear();
      for (let i = 0; i < 4; i++) {
        const rp = Math.max(0, Math.min(1, (p - i * 0.12) / 0.65));
        if (rp <= 0.01) continue;
        const r = 36 + rp * Math.min(width, height) * 0.32;
        rings.circle(cx, cy, r);
        rings.stroke({ color, width: 10 * (1 - rp * 0.6), alpha: (1 - rp) * 0.85 });
      }
      shock.time = p * 1.4;
      app.render();
    },
    destroy() {
      app.destroy(true);
    },
  };
}

/**
 * 3. pixi-old-film: Vintage parchment dust specks & vertical scratch overlay with OldFilmFilter.
 */
export async function createPixiOldFilm(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const color = hexToInt(strProp(props, "color", "#5C4D3A"), 0x5c4d3a);
  const seed = Math.round(numProp(props, "seed", 1337));

  const root = new Container();
  const gfx = new Graphics();
  root.addChild(gfx);

  const film = new OldFilmFilter({
    sepia: 0.25,
    noise: 0.18,
    noiseSize: 1.5,
    scratch: 0.45,
    scratchDensity: 0.25,
    scratchWidth: 1.5,
    vignetting: 0.0,
    seed: 0.1,
  });
  root.filters = [film];
  app.stage.addChild(root);

  // Use a subtle off-edge anchor sprite so filter bounds stay strictly inside (margin >= 40px)
  const pad = 48;
  const boundsGfx = new Graphics();
  boundsGfx.rect(pad, pad, width - pad * 2, height - pad * 2);
  boundsGfx.fill({ color, alpha: 0.004 });
  root.addChild(boundsGfx);

  return {
    seekFrame(frameIndex) {
      const rand = mulberry32(seed + frameIndex * 97);
      gfx.clear();
      // Deterministic dust motes & scratches inside safe margin (never touching 0,0)
      for (let i = 0; i < 24; i++) {
        const x = pad + rand() * (width - pad * 2);
        const y = pad + rand() * (height - pad * 2);
        const r = 1.5 + rand() * 3.5;
        gfx.circle(x, y, r);
        gfx.fill({ color, alpha: 0.25 + rand() * 0.35 });
      }
      for (let s = 0; s < 3; s++) {
        const sx = pad + rand() * (width - pad * 2);
        gfx.moveTo(sx, pad + rand() * 120);
        gfx.lineTo(sx + (rand() - 0.5) * 8, height - pad - rand() * 120);
        gfx.stroke({ color, width: 1.5, alpha: 0.25 });
      }
      film.seed = (frameIndex * 0.137) % 1;
      app.render();
    },
    destroy() {
      app.destroy(true);
    },
  };
}
