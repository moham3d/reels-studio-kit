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

/**
 * 1. pixi-god-rays: Volumetric golden god rays + bloom over the upper-center art band,
 * keeping top-left (0,0) and outer margins transparent.
 */
export async function createPixiGodRays(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const color = hexToInt(strProp(props, "color", "#F59E0B"), 0xf59e0b);
  const gain = numProp(props, "gain", 0.55);
  const angle = numProp(props, "angle", 28);

  const root = new Container();
  const maskGfx = new Graphics();
  // Centered radial glow cone well inside canvas so (0,0) stays alpha=0
  maskGfx.circle(width * 0.5, height * 0.42, Math.min(width, height) * 0.36);
  maskGfx.fill({ color, alpha: 0.48 });

  const rays = new Graphics();
  for (let i = 0; i < 7; i++) {
    const spread = (i - 3) * (width * 0.085);
    rays.moveTo(width * 0.5 + spread * 0.25, height * 0.14);
    rays.lineTo(width * 0.5 + spread - 36, height * 0.72);
    rays.lineTo(width * 0.5 + spread + 36, height * 0.72);
    rays.closePath();
    rays.fill({ color, alpha: 0.22 });
  }

  root.addChild(maskGfx);
  root.addChild(rays);

  const godray = new GodrayFilter({
    angle,
    gain,
    lacunarity: 2.4,
    parallel: false,
    center: { x: width * 0.5, y: height * 0.16 },
    time: 0,
  });
  const bloom = new AdvancedBloomFilter({
    threshold: 0.2,
    bloomScale: 0.9,
    brightness: 1.15,
    blur: 6,
  });
  root.filters = [godray, bloom];
  app.stage.addChild(root);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      const env = Math.sin(Math.min(1, p / 0.15) * (Math.PI / 2)) * Math.sin(Math.min(1, (1 - p) / 0.15) * (Math.PI / 2));
      godray.time = timeSec * 0.75;
      root.alpha = Math.max(0.05, env);
      rays.rotation = Math.sin(timeSec * 0.6) * 0.02;
      app.render();
    },
    destroy() {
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
