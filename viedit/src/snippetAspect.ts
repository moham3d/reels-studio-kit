import type { EditPlan, SnippetScene } from "./types.js";
import {
  getSnippetAspect,
  type SnippetAspectClass,
} from "./remotion/snippets/snippetAspectMap.js";

export type OutputAspect = "vertical" | "wide";

export interface SnippetAspectProblem {
  snippetId: string;
  aspectClass: SnippetAspectClass;
  outputAspect: OutputAspect;
  message: string;
}

export function resolveOutputAspect(
  plan: Pick<EditPlan, "width" | "height" | "aspectPreset">
): OutputAspect {
  const width = Number(plan.width || 0);
  const height = Number(plan.height || 0);
  if (width > 0 && height > 0) {
    return height > width ? "vertical" : "wide";
  }
  const preset = String(plan.aspectPreset || "").toLowerCase();
  if (preset === "16:9" || preset === "wide" || preset === "landscape") {
    return "wide";
  }
  // Reels/Shorts are the product default.
  return "vertical";
}

export function isSnippetAspectCompatible(
  snippetId: string,
  outputAspect: OutputAspect
): boolean {
  const aspectClass = getSnippetAspect(snippetId);
  if (aspectClass === "responsive" || aspectClass === "unknown") return true;
  return outputAspect === "vertical"
    ? aspectClass === "vertical"
    : aspectClass === "wide";
}

export function validateSnippetAspects(
  plan: Pick<EditPlan, "width" | "height" | "aspectPreset" | "snippets">
): SnippetAspectProblem[] {
  const outputAspect = resolveOutputAspect(plan);
  const problems: SnippetAspectProblem[] = [];
  for (const snippet of (plan.snippets ?? []) as SnippetScene[]) {
    const snippetId = String(snippet?.snippetId || "").trim();
    if (!snippetId) continue;
    if (isSnippetAspectCompatible(snippetId, outputAspect)) continue;
    const aspectClass = getSnippetAspect(snippetId);
    const message =
      outputAspect === "vertical"
        ? `"${snippetId}" is authored at ${aspectClass === "wide" ? "1920x1080 (wide)" : "a wide-native layout"} and cannot be used in a 9:16 reel. Use a 1080x1920-native or responsive snippet, or render the visual as a Stickman-Studio / Motion-Copy hyperframe.`
        : `"${snippetId}" is authored at ${aspectClass === "vertical" ? "1080x1920 (vertical)" : "a vertical-native layout"} and cannot be used in a 16:9 long video. Use a 1920x1080-native or responsive snippet.`;
    problems.push({ snippetId, aspectClass, outputAspect, message });
  }
  return problems;
}

export function formatSnippetAspectError(problems: SnippetAspectProblem[]): string {
  return [
    "Aspect-ratio mismatch in edit_plan.json snippets:",
    ...problems.map((problem) => `- ${problem.message}`),
  ].join("\n");
}
