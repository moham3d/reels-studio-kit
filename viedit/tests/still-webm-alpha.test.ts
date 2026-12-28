import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import { resolveFfmpegPath } from "../src/ffmpeg.js";
import { renderStills } from "../src/skia/still.js";

describe("still.ts VP9-alpha .webm overlay decoding", () => {
  it("preserves alpha transparency when extracting a still from a VP9-alpha .webm overlay", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "viedit-webm-alpha-"));
    try {
      const workDir = path.join(tmpDir, "work");
      const workOverlays = path.join(workDir, "overlays");
      const workBrolls = path.join(workDir, "brolls");
      fs.mkdirSync(workOverlays, { recursive: true });
      fs.mkdirSync(workBrolls, { recursive: true });

      const ffmpegBin = resolveFfmpegPath();

      // Solid red background image (128x128)
      const bgPath = path.join(workBrolls, "bg.png");
      const bgRes = spawnSync(
        ffmpegBin,
        ["-y", "-f", "lavfi", "-i", "color=c=red:s=128x128:d=1", "-frames:v", "1", bgPath],
        { encoding: "utf8" }
      );
      expect(bgRes.status).toBe(0);

      // Transparent VP9-alpha .webm overlay with only a small opaque blue box in center
      const webmPath = path.join(workOverlays, "alpha_box.webm");
      const ovRes = spawnSync(
        ffmpegBin,
        [
          "-y",
          "-f", "lavfi",
          "-i", "color=c=black@0.0:s=128x128:d=1,format=rgba,drawbox=x=40:y=40:w=48:h=48:color=blue@1.0:t=fill:replace=1",
          "-r", "10",
          "-c:v", "libvpx-vp9",
          "-pix_fmt", "yuva420p",
          "-b:v", "0",
          "-crf", "24",
          "-auto-alt-ref", "0",
          webmPath,
        ],
        { encoding: "utf8" }
      );
      expect(ovRes.status).toBe(0);

      const plan = {
        aspectRatio: "1:1",
        width: 128,
        height: 128,
        fps: 10,
        durationSec: 1.0,
        brolls: [
          { asset: "brolls/bg.png", startSec: 0, endSec: 1, mode: "fullscreen" },
          { asset: "overlays/alpha_box.webm", startSec: 0, endSec: 1, mode: "overlay" },
        ],
      };
      fs.writeFileSync(path.join(workDir, "edit_plan.json"), JSON.stringify(plan), "utf8");

      const res = await renderStills(tmpDir, { at: [0.3] });
      expect(res.frames.length).toBe(1);

      const rawRes = spawnSync(
        ffmpegBin,
        ["-v", "error", "-i", res.frames[0].path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
      );
      expect(rawRes.status).toBe(0);
      const rgb = rawRes.stdout as Buffer;
      expect(rgb.length).toBe(128 * 128 * 3);

      // Corner (4, 4) must reveal the red background (R > 200, G < 40, B < 40)
      const cIdx = (4 * 128 + 4) * 3;
      expect(rgb[cIdx]).toBeGreaterThan(200);
      expect(rgb[cIdx + 1]).toBeLessThan(40);
      expect(rgb[cIdx + 2]).toBeLessThan(40);

      // Center (64, 64) must show the blue overlay (B > 200, R < 40)
      const mIdx = (64 * 128 + 64) * 3;
      expect(rgb[mIdx + 2]).toBeGreaterThan(200);
      expect(rgb[mIdx]).toBeLessThan(40);
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
});
