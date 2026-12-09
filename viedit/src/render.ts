import { renderSkiaProject } from "./skia/renderer.js";
import type { EditPlan } from "./types.js";

export const REMOTION_SFX_PRESETS: Record<string, string> = {};

export type RenderStage =
  | "preparing"
  | "hyperframes"
  | "bundling"
  | "composing"
  | "rendering"
  | "muxing"
  | "done";

export interface RenderProgressDetail {
  overallProgress: number;
  percent: number;
  stage: RenderStage;
  label: string;
  renderedFrames?: number;
  encodedFrames?: number;
  totalFrames?: number;
  etaMs?: number | null;
}

export interface RenderProjectOptions {
  outputPath?: string;
  engine?: "remotion" | "skia";
  onProgress?: (progress: number) => void;
  onDetailedProgress?: (detail: RenderProgressDetail) => void;
}

export async function renderProject(
  projectDir: string,
  options?: RenderProjectOptions
): Promise<{ outputPath: string; plan: EditPlan }> {
  return renderSkiaProject(projectDir, {
    outputPath: options?.outputPath,
    onProgress: (p) => {
      options?.onProgress?.(p);
      options?.onDetailedProgress?.({
        overallProgress: p,
        percent: Math.round(p * 100),
        stage: p >= 1 ? "done" : "rendering",
        label: p >= 1 ? "Render complete (100%)" : `Skia rendering (${Math.round(p * 100)}%)…`,
      });
    },
  });
}
