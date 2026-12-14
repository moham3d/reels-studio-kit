import {
  createPixiEmberBurst,
  createPixiGodRays,
  createPixiInkBleed,
  createPixiOldFilm,
  createPixiWaterCaustics,
} from "./templates/pixiTemplates.js";
import {
  createLottieAccent,
  createOglHeatShimmer,
  createOglInkWipe,
  createOglPaperFold,
  createParticlesSand,
} from "./templates/shaderAndMotionTemplates.js";
import { createThreeArtifactSpin, createThreeCompassRose } from "./templates/threeTemplates.js";
import type { OverlayController, OverlayTemplateFactory } from "./templates/types.js";

const TEMPLATES: Record<string, OverlayTemplateFactory> = {
  "pixi-god-rays": createPixiGodRays,
  "pixi-ink-bleed": createPixiInkBleed,
  "pixi-old-film": createPixiOldFilm,
  "pixi-ember-burst": createPixiEmberBurst,
  "pixi-water-caustics": createPixiWaterCaustics,
  "three-artifact-spin": createThreeArtifactSpin,
  "three-compass-rose": createThreeCompassRose,
  "ogl-paper-fold": createOglPaperFold,
  "ogl-heat-shimmer": createOglHeatShimmer,
  "ogl-ink-wipe": createOglInkWipe,
  "lottie-accent": createLottieAccent,
  "particles-sand": createParticlesSand,
};

let activeController: OverlayController | null = null;
let activeFps = 30;
let activeDuration = 3.0;

declare global {
  interface Window {
    __chromeLaneReady?: boolean;
    __listTemplates?: () => string[];
    __initOverlay?: (
      template: string,
      props: Record<string, unknown>,
      width: number,
      height: number,
      fps: number,
      durationSec: number
    ) => Promise<{ ok: boolean; template: string }>;
    __seekFrame?: (frameIndex: number) => Promise<void>;
  }
}

window.__listTemplates = () => Object.keys(TEMPLATES).sort();

window.__initOverlay = async (
  template: string,
  props: Record<string, unknown>,
  width: number,
  height: number,
  fps: number,
  durationSec: number
) => {
  if (activeController?.destroy) {
    activeController.destroy();
  }
  activeController = null;

  const stage = document.getElementById("stage");
  if (!stage) throw new Error("Missing #stage container");
  stage.innerHTML = "";

  const key = String(template || "").trim().toLowerCase();
  const factory = TEMPLATES[key];
  if (!factory) {
    throw new Error(`Unknown chrome_lane template '${key}'. Available: ${Object.keys(TEMPLATES).join(", ")}`);
  }

  activeFps = Math.max(1, fps || 30);
  activeDuration = Math.max(0.1, durationSec || 3.0);

  activeController = await factory({
    container: stage,
    width,
    height,
    fps: activeFps,
    durationSec: activeDuration,
    props: props || {},
  });
  return { ok: true, template: key };
};

window.__seekFrame = async (frameIndex: number) => {
  if (!activeController) throw new Error("Overlay not initialized");
  const t = frameIndex / activeFps;
  await activeController.seekFrame(frameIndex, t, activeDuration);
};

window.__chromeLaneReady = true;
