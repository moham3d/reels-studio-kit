import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import {
  buildPostGradeFilter,
  concatClipsWithXfade,
  detectLibplaceboSupport,
  mapCutTransitionToXfade,
  resolveFfmpegPath,
  runBinary,
} from "../src/ffmpeg.js";

describe("Phase 2 FFmpeg libplacebo & xfade integration", () => {
  it("builds libplacebo GPU filter and CPU fallback cleanly", () => {
    const gpuVf = buildPostGradeFilter(
      {
        enabled: true,
        contrast: 1.08,
        saturation: 1.12,
        brightness: 0.02,
        paperGrain: 0.15,
        chromaticAberration: 1,
      },
      { width: 1080, height: 1920, usePlacebo: true }
    );
    expect(gpuVf).toContain("libplacebo=");
    expect(gpuVf).toContain("rgbashift=rh=1:bh=-1");
    expect(gpuVf).toContain("noise=");

    const cpuVf = buildPostGradeFilter(
      {
        enabled: true,
        contrast: 1.08,
        saturation: 1.12,
        brightness: 0.02,
        paperGrain: 0.15,
        chromaticAberration: 1,
      },
      { width: 1080, height: 1920, usePlacebo: false }
    );
    expect(cpuVf).not.toContain("libplacebo=");
    expect(cpuVf).toContain("eq=contrast=1.080");
  });

  it("maps CutTransitionType values to valid FFmpeg xfade transitions", () => {
    expect(mapCutTransitionToXfade("fade")).toBe("fade");
    expect(mapCutTransitionToXfade("wipe-left")).toBe("wipeleft");
    expect(mapCutTransitionToXfade("iris")).toBe("circleopen");
    expect(mapCutTransitionToXfade("zoom-crossfade")).toBe("zoomin");
  });

  it("executes FFmpeg xfade concat and libplacebo smoke test", async () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "viedit-xfade-"));
    try {
      const ffmpeg = resolveFfmpegPath();
      const c1 = path.join(tmp, "c1.mp4");
      const c2 = path.join(tmp, "c2.mp4");
      const out = path.join(tmp, "out.mp4");

      const r1 = await runBinary(ffmpeg, [
        "-y", "-f", "lavfi", "-i", "color=c=0xEADBC0:s=160x160:d=1.0:r=25",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", c1,
      ]);
      const r2 = await runBinary(ffmpeg, [
        "-y", "-f", "lavfi", "-i", "color=c=0xB45309:s=160x160:d=1.0:r=25",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", c2,
      ]);
      expect(r1.code).toBe(0);
      expect(r2.code).toBe(0);

      await concatClipsWithXfade([c1, c2], [1.0, 1.0], out, "fade", 0.3);
      expect(fs.existsSync(out)).toBe(true);
      expect(fs.statSync(out).size).toBeGreaterThan(1000);

      if (detectLibplaceboSupport()) {
        const vf = buildPostGradeFilter(
          { enabled: true, contrast: 1.05, saturation: 1.05, brightness: 0, paperGrain: 0.1, chromaticAberration: 0 },
          { width: 160, height: 160, usePlacebo: true }
        );
        const graded = path.join(tmp, "graded.mp4");
        const rg = await runBinary(ffmpeg, ["-y", "-i", out, "-vf", vf!, "-c:v", "libx264", "-pix_fmt", "yuv420p", graded]);
        expect(rg.code).toBe(0);
        expect(fs.existsSync(graded)).toBe(true);
      }
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
});
