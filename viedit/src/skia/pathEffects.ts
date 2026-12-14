import flubber from "flubber";
import { Path2D, type CanvasRenderingContext2D } from "skia-canvas";
import { svgPathProperties } from "svg-path-properties";

const flubberInterpolate = flubber.interpolate;

export interface PartialStrokeStyle {
  strokeStyle: string;
  lineWidth?: number;
  lineCap?: CanvasLineCap;
  lineJoin?: CanvasLineJoin;
  dash?: number[];
}

export interface SampledPathPoint {
  x: number;
  y: number;
  tangentX: number;
  tangentY: number;
  angleRad: number;
  totalLength: number;
}

const propsCache = new Map<string, svgPathProperties>();
const morphCache = new Map<string, (t: number) => string>();

export function getSvgPathProperties(svgPath: string): svgPathProperties {
  const hit = propsCache.get(svgPath);
  if (hit) return hit;
  const instance = new svgPathProperties(svgPath);
  if (propsCache.size > 400) {
    const first = propsCache.keys().next().value;
    if (first) propsCache.delete(first);
  }
  propsCache.set(svgPath, instance);
  return instance;
}

/**
 * Samples a point and tangent angle along an SVG path at normalized progress `t` (0..1).
 */
export function sampleSvgPathAt(svgPath: string, t: number): SampledPathPoint {
  const clamped = Math.max(0, Math.min(1, t));
  const props = getSvgPathProperties(svgPath);
  const totalLength = props.getTotalLength();
  const len = totalLength * clamped;
  const pt = props.getPropertiesAtLength(len);
  return {
    x: pt.x,
    y: pt.y,
    tangentX: pt.tangentX,
    tangentY: pt.tangentY,
    angleRad: Math.atan2(pt.tangentY, pt.tangentX),
    totalLength,
  };
}

/**
 * Draws an SVG path partially from 0 to `progress` (0..1) using exact arc-length dash masking.
 */
export function drawPartialSvgPath(
  ctx: CanvasRenderingContext2D,
  svgPath: string,
  progress: number,
  style: PartialStrokeStyle
): SampledPathPoint | null {
  const p = Math.max(0, Math.min(1, progress));
  if (p <= 0.001 || !svgPath.trim()) return null;

  const props = getSvgPathProperties(svgPath);
  const totalLen = props.getTotalLength();
  if (!Number.isFinite(totalLen) || totalLen <= 0.01) return null;

  ctx.save();
  ctx.strokeStyle = style.strokeStyle;
  ctx.lineWidth = style.lineWidth ?? 4;
  ctx.lineCap = style.lineCap ?? "round";
  ctx.lineJoin = style.lineJoin ?? "round";

  if (p < 0.999) {
    const visible = Math.max(0.01, totalLen * p);
    ctx.setLineDash([visible, totalLen + 8]);
    ctx.lineDashOffset = 0;
  } else if (style.dash && style.dash.length > 0) {
    ctx.setLineDash(style.dash);
  }

  ctx.stroke(new Path2D(svgPath));
  ctx.restore();

  return sampleSvgPathAt(svgPath, p);
}

/**
 * Returns a memoized Flubber interpolator between two closed/open SVG paths.
 */
export function getShapeMorpher(
  fromPath: string,
  toPath: string,
  maxSegmentLength = 6
): (t: number) => string {
  const key = `${maxSegmentLength}|${fromPath}|${toPath}`;
  const hit = morphCache.get(key);
  if (hit) return hit;

  const fn = flubberInterpolate(fromPath, toPath, { maxSegmentLength });
  if (morphCache.size > 100) {
    const first = morphCache.keys().next().value;
    if (first) morphCache.delete(first);
  }
  morphCache.set(key, fn);
  return fn;
}

/**
 * Draws an interpolated shape between `fromPath` and `toPath` at normalized progress `t` (0..1).
 */
export function morphSvgPath(fromPath: string, toPath: string, t: number): Path2D {
  const clamped = Math.max(0, Math.min(1, t));
  const interp = getShapeMorpher(fromPath, toPath);
  return new Path2D(interp(clamped));
}
