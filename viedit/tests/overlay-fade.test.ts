import { describe, expect, it } from "vitest";
import { computeOverlayAlpha } from "../src/skia/renderer.js";

describe("overlay fadeInSec / fadeOutSec (F-12)", () => {
  it("ramps alpha in and out smoothly across fadeInSec and fadeOutSec", () => {
    const ov = { startSec: 44.0, endSec: 48.0, fadeInSec: 1.0, fadeOutSec: 1.0, opacity: 1.0 };
    expect(computeOverlayAlpha(ov, 44.0)).toBeCloseTo(0.0, 3);
    expect(computeOverlayAlpha(ov, 44.5)).toBeCloseTo(0.5, 3);
    expect(computeOverlayAlpha(ov, 45.9)).toBeCloseTo(1.0, 3);
    expect(computeOverlayAlpha(ov, 47.3)).toBeCloseTo(0.7, 3);
    expect(computeOverlayAlpha(ov, 48.0)).toBeCloseTo(0.0, 3);
  });

  it("scales by base opacity and falls back to enterAnim/exitAnim='fade' (0.35s)", () => {
    const ov = { startSec: 10.0, endSec: 12.0, opacity: 0.8, enterAnim: "fade", exitAnim: "fade" };
    expect(computeOverlayAlpha(ov, 10.175)).toBeCloseTo(0.4, 3);
    expect(computeOverlayAlpha(ov, 11.0)).toBeCloseTo(0.8, 3);
    expect(computeOverlayAlpha(ov, 11.825)).toBeCloseTo(0.4, 3);
  });
});
