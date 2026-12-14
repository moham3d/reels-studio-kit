export interface OverlayInitOptions {
  container: HTMLElement;
  width: number;
  height: number;
  fps: number;
  durationSec: number;
  props: Record<string, unknown>;
}

export interface OverlayController {
  seekFrame: (frameIndex: number, timeSec: number, durationSec: number) => void | Promise<void>;
  destroy?: () => void;
}

export type OverlayTemplateFactory = (opts: OverlayInitOptions) => Promise<OverlayController>;

export function strProp(props: Record<string, unknown>, key: string, fallback: string): string {
  const v = props[key];
  return typeof v === "string" && v.trim() ? v.trim() : fallback;
}

export function numProp(props: Record<string, unknown>, key: string, fallback: number): number {
  const n = Number(props[key]);
  return Number.isFinite(n) ? n : fallback;
}

export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
