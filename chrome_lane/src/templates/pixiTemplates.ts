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

function createSoftBeamTexture(
  width: number,
  height: number,
  hexColor: string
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
    // Horizontally feathered shaft (0 -> 1 -> 0) and vertically faded from top to bottom
    const hGrad = ctx.createLinearGradient(0, 0, width, 0);
    hGrad.addColorStop(0.0, `rgba(${r},${g},${b},0)`);
    hGrad.addColorStop(0.28, `rgba(${r},${g},${b},0.22)`);
    hGrad.addColorStop(0.5, `rgba(255,244,214,0.42)`);
    hGrad.addColorStop(0.72, `rgba(${r},${g},${b},0.22)`);
    hGrad.addColorStop(1.0, `rgba(${r},${g},${b},0)`);
    ctx.fillStyle = hGrad;
    ctx.fillRect(0, 0, width, height);

    // Multiply by vertical fade so top and bottom edges are 100% smooth
    ctx.globalCompositeOperation = "destination-in";
    const vGrad = ctx.createLinearGradient(0, 0, 0, height);
    vGrad.addColorStop(0.0, "rgba(255,255,255,0)");
    vGrad.addColorStop(0.14, "rgba(255,255,255,1)");
    vGrad.addColorStop(0.68, "rgba(255,255,255,0.45)");
    vGrad.addColorStop(1.0, "rgba(255,255,255,0)");
    ctx.fillStyle = vGrad;
    ctx.fillRect(0, 0, width, height);
  }
  return Texture.from(c);
}

/**
 * 1. pixi-god-rays: Clean, premultiplied-safe volumetric golden sunbeams over the upper-center
 * art band. Uses feathered radial/linear gradient textures (no shader alpha-overflow or box edges)
 * so ProRes 4444 straight-alpha compositing is spotless and fast.
 */
export async function createPixiGodRays(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const colorHex = strProp(props, "color", "#F59E0B");
  const gain = Math.min(1.0, Math.max(0.15, numProp(props, "gain", 0.42)));
  const baseAngleRad = ((numProp(props, "angle", 18) - 18) * Math.PI) / 180;

  const root = new Container();

  // Soft warm atmospheric glow centered in upper art band
  const glowTex = createSoftRadialTexture(
    width,
    height,
    width * 0.5,
    height * 0.26,
    Math.min(width, height) * 0.48,
    colorHex,
    0.26 * (gain / 0.42)
  );
  const glowSprite = new Sprite(glowTex);
  root.addChild(glowSprite);

  // 7 softly feathered volumetric light beams fanning gently from upper-center
  const beamTex = createSoftBeamTexture(180, Math.round(height * 0.64), colorHex);
  const beams: Array<{ sprite: Sprite; baseRot: number; phase: number; baseAlpha: number }> = [];
  const beamCount = 7;
  for (let i = 0; i < beamCount; i++) {
    const t = (i / (beamCount - 1)) * 2 - 1; // -1 .. +1
    const sp = new Sprite(beamTex);
    sp.anchor.set(0.5, 0.0);
    sp.position.set(width * 0.5 + t * width * 0.10, height * 0.08);
    sp.scale.set(0.75 + (1 - Math.abs(t)) * 0.65, 0.85 + (i % 2) * 0.16);
    const rot = baseAngleRad + t * 0.34;
    sp.rotation = rot;
    const baseAlpha = (0.34 - Math.abs(t) * 0.14) * (gain / 0.42);
    sp.alpha = baseAlpha;
    root.addChild(sp);
    beams.push({ sprite: sp, baseRot: rot, phase: i * 1.17, baseAlpha });
  }

  // Subtle floating warm dust motes inside the sunbeams
  const rng = mulberry32(4848);
  const moteTex = createSoftRadialTexture(32, 32, 16, 16, 14, "#FFF6D6", 0.75);
  const motes: Array<{ sprite: Sprite; x0: number; y0: number; vx: number; vy: number; phase: number }> = [];
  for (let i = 0; i < 24; i++) {
    const sp = new Sprite(moteTex);
    sp.anchor.set(0.5);
    const sc = 0.25 + rng() * 0.45;
    sp.scale.set(sc);
    const x0 = width * (0.22 + rng() * 0.56);
    const y0 = height * (0.16 + rng() * 0.52);
    sp.position.set(x0, y0);
    root.addChild(sp);
    motes.push({
      sprite: sp,
      x0,
      y0,
      vx: (rng() - 0.5) * 14,
      vy: -8 - rng() * 14,
      phase: rng() * Math.PI * 2,
    });
  }

  app.stage.addChild(root);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      const env = Math.sin(Math.min(1, p / 0.15) * (Math.PI / 2)) * Math.sin(Math.min(1, (1 - p) / 0.15) * (Math.PI / 2));
      root.alpha = Math.max(0.05, env);
      glowSprite.alpha = 0.88 + 0.12 * Math.sin(timeSec * 1.4);
      for (const b of beams) {
        b.sprite.rotation = b.baseRot + Math.sin(timeSec * 0.75 + b.phase) * 0.025;
        b.sprite.alpha = b.baseAlpha * (0.72 + 0.28 * Math.sin(timeSec * 1.3 + b.phase));
      }
      for (const m of motes) {
        m.sprite.position.set(
          m.x0 + m.vx * timeSec + Math.sin(timeSec * 1.5 + m.phase) * 8,
          m.y0 + m.vy * timeSec
        );
        m.sprite.alpha = 0.28 + 0.35 * (0.5 + 0.5 * Math.sin(timeSec * 2.2 + m.phase));
      }
      app.render();
    },
    destroy() {
      glowTex.destroy(true);
      beamTex.destroy(true);
      moteTex.destroy(true);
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

/**
 * 4. pixi-ember-burst: Warm rising fire embers & soft torchlight flicker glow
 * centered in the lower/middle art band (strict alpha=0 at outer edges).
 */
export async function createPixiEmberBurst(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const colorHex = strProp(props, "color", "#F97316");
  const sparkHex = strProp(props, "sparkColor", "#FDE047");
  const count = Math.max(24, Math.min(180, Math.round(numProp(props, "count", 80))));
  const seed = Math.round(numProp(props, "seed", 9021));

  const root = new Container();

  // Warm breathing torchlight bottom-center radial glow (feathered to 0 well inside edges)
  const glowTex = createSoftRadialTexture(
    width,
    height,
    width * 0.5,
    height * 0.68,
    Math.min(width, height) * 0.44,
    colorHex,
    0.34
  );
  const glowSprite = new Sprite(glowTex);
  root.addChild(glowSprite);

  const emberTex = createSoftRadialTexture(28, 28, 14, 14, 12, colorHex, 0.92);
  const sparkTex = createSoftRadialTexture(24, 24, 12, 12, 10, sparkHex, 0.95);
  const rng = mulberry32(seed);
  const margin = 48;

  const embers = Array.from({ length: count }, (_, i) => {
    const sp = new Sprite(i % 3 === 0 ? sparkTex : emberTex);
    sp.anchor.set(0.5);
    const sc = 0.25 + rng() * 0.7;
    sp.scale.set(sc);
    root.addChild(sp);
    return {
      sprite: sp,
      x0: margin + rng() * (width - margin * 2),
      y0: height * 0.22 + rng() * (height * 0.66),
      vy: 85 + rng() * 175,
      swayAmp: 14 + rng() * 36,
      swayFreq: 1.4 + rng() * 2.2,
      phase: rng() * Math.PI * 2,
      baseAlpha: 0.45 + rng() * 0.5,
    };
  });

  app.stage.addChild(root);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      const env =
        Math.sin(Math.min(1, p / 0.14) * (Math.PI / 2)) *
        Math.sin(Math.min(1, (1 - p) / 0.14) * (Math.PI / 2));
      root.alpha = Math.max(0.05, env);
      glowSprite.alpha = 0.72 + 0.28 * Math.sin(timeSec * 6.4) * Math.cos(timeSec * 2.7);
      const spanY = height * 0.72;
      const topY = height * 0.14;
      for (const e of embers) {
        const y = topY + ((((e.y0 - topY - e.vy * timeSec) % spanY) + spanY) % spanY);
        const x = Math.max(
          margin,
          Math.min(width - margin, e.x0 + Math.sin(timeSec * e.swayFreq + e.phase) * e.swayAmp)
        );
        const yFade = Math.sin(((y - topY) / spanY) * Math.PI);
        const flicker = 0.6 + 0.4 * Math.abs(Math.sin(timeSec * 8.5 + e.phase));
        e.sprite.position.set(x, y);
        e.sprite.alpha = e.baseAlpha * flicker * Math.max(0, yFade);
      }
      app.render();
    },
    destroy() {
      glowTex.destroy(true);
      emberTex.destroy(true);
      sparkTex.destroy(true);
      app.destroy(true);
    },
  };
}

/**
 * 5. pixi-water-caustics: Shimmering translucent water caustic ripples & drifting
 * aquatic light motes inside the art band (strict alpha=0 at outer edges).
 */
export async function createPixiWaterCaustics(opts: OverlayInitOptions): Promise<OverlayController> {
  const app = await createTransparentPixiApp(opts);
  const { width, height, props } = opts;
  const color = hexToInt(strProp(props, "color", "#BAE6FD"), 0xbae6fd);
  const accentHex = strProp(props, "accentColor", "#38BDF8");
  const speed = numProp(props, "speed", 1.0);

  const root = new Container();
  const glowTex = createSoftRadialTexture(
    width,
    height,
    width * 0.5,
    height * 0.45,
    Math.min(width, height) * 0.46,
    accentHex,
    0.22
  );
  const glowSprite = new Sprite(glowTex);
  root.addChild(glowSprite);

  const gfx = new Graphics();
  root.addChild(gfx);
  app.stage.addChild(root);

  const padX = Math.round(width * 0.08);
  const topY = Math.round(height * 0.16);
  const bandH = Math.round(height * 0.62);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      const env =
        Math.sin(Math.min(1, p / 0.15) * (Math.PI / 2)) *
        Math.sin(Math.min(1, (1 - p) / 0.15) * (Math.PI / 2));
      root.alpha = Math.max(0.05, env);
      glowSprite.alpha = 0.78 + 0.22 * Math.sin(timeSec * 1.5 * speed);

      gfx.clear();
      const ribbons = 9;
      for (let r = 0; r < ribbons; r++) {
        const yBase = topY + ((r + 0.5) / ribbons) * bandH;
        const alpha = (0.16 + 0.18 * (0.5 + 0.5 * Math.sin(timeSec * 1.7 * speed + r * 1.1))) * env;
        const steps = 28;
        for (let s = 0; s <= steps; s++) {
          const u = s / steps;
          const x = padX + u * (width - padX * 2);
          const edgeFade = Math.sin(u * Math.PI);
          const wave =
            (Math.sin(u * 10.5 + timeSec * 1.9 * speed + r * 1.4) * 26 +
              Math.cos(u * 17.0 - timeSec * 1.3 * speed + r * 2.1) * 14) *
            edgeFade;
          if (s === 0) gfx.moveTo(x, yBase + wave);
          else gfx.lineTo(x, yBase + wave);
        }
        gfx.stroke({ color, width: 3 + (r % 3) * 2, alpha });
      }
      app.render();
    },
    destroy() {
      glowTex.destroy(true);
      app.destroy(true);
    },
  };
}
