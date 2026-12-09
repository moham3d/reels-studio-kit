import type { CanvasRenderingContext2D } from "skia-canvas";
import type { BrandKit } from "./brandKit.js";
import {
  clamp01,
  drawGlassCard,
  drawKicker,
  drawRoundedRect,
  drawWrappedBlock,
  easeOutCubic,
  easeOutExpo,
  isRtlText,
} from "./layout.js";

export type SkiaSceneKind =
  | "hero"
  | "stat-counter"
  | "split-compare"
  | "quote-highlight"
  | "recap-list"
  | "steps"
  | "image-beat"
  | "cta-end";

export interface SkiaSceneSpec {
  id: string;
  kind: SkiaSceneKind;
  startSec: number;
  endSec: number;
  kicker?: string;
  title?: string;
  subtitle?: string;
  value?: number;
  prefix?: string;
  suffix?: string;
  leftLabel?: string;
  leftValue?: string;
  leftSub?: string;
  rightLabel?: string;
  rightValue?: string;
  rightSub?: string;
  quote?: string;
  highlightText?: string;
  items?: string[];
  badge?: string;
}

function sceneEnvelope(localT: number, durationSec: number, brand: BrandKit): number {
  const enter = easeOutCubic(localT / Math.max(0.05, brand.motion.enterSec));
  const exit = easeOutCubic((durationSec - localT) / Math.max(0.05, brand.motion.exitSec));
  return Math.min(enter, exit);
}

export function drawSkiaScene(
  ctx: CanvasRenderingContext2D,
  scene: SkiaSceneSpec,
  localT: number,
  durationSec: number,
  brand: BrandKit,
  hasBgImage: boolean
): void {
  const w = brand.width;
  const cx = w / 2;
  const env = sceneEnvelope(localT, durationSec, brand);
  const enter = easeOutCubic(localT / Math.max(0.05, brand.motion.enterSec));
  const slideY = (1 - enter) * 32;

  ctx.save();
  ctx.globalAlpha = env;
  ctx.translate(0, slideY);

  switch (scene.kind) {
    case "hero": {
      const topY = hasBgImage ? 150 : 280;
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      if (hasBgImage) {
        drawGlassCard(ctx, cardX, topY, cardW, 330, brand, {
          glowColor: brand.colors.glowPrimary,
        });
        if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY + 52, brand);
        let nextY = topY + (scene.kicker ? 92 : 54);
        if (scene.title) {
          nextY = drawWrappedBlock(
            ctx,
            scene.title,
            cx,
            nextY,
            cardW - 80,
            56,
            brand.fonts.headline,
            brand.colors.textPrimary,
            1.22
          );
        }
        if (scene.subtitle) {
          drawWrappedBlock(
            ctx,
            scene.subtitle,
            cx,
            nextY + 12,
            cardW - 80,
            34,
            brand.fonts.body,
            brand.colors.accentLight,
            1.25
          );
        }
      } else {
        if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY, brand);
        let nextY = topY + 60;
        if (scene.title) {
          nextY = drawWrappedBlock(
            ctx,
            scene.title,
            cx,
            nextY,
            cardW,
            78,
            brand.fonts.headline,
            brand.colors.textPrimary,
            1.22
          );
        }
        if (scene.subtitle) {
          drawWrappedBlock(
            ctx,
            scene.subtitle,
            cx,
            nextY + 20,
            cardW,
            44,
            brand.fonts.body,
            brand.colors.accentLight,
            1.3
          );
        }
        // Glowing Octopus-style emblem ring
        const orbY = 1040;
        const pulse = 1 + 0.04 * Math.sin(localT * 3);
        ctx.save();
        ctx.shadowColor = brand.colors.accent;
        ctx.shadowBlur = 45;
        ctx.beginPath();
        ctx.arc(cx, orbY, 175 * pulse, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(14, 165, 233, 0.16)";
        ctx.fill();
        ctx.lineWidth = 3;
        ctx.strokeStyle = brand.colors.accent;
        ctx.stroke();
        ctx.restore();

        if (scene.badge) {
          ctx.font = `700 32px ${brand.fonts.kicker}, sans-serif`;
          ctx.fillStyle = brand.colors.accentLight;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(scene.badge, cx, orbY);
        }
      }
      break;
    }

    case "stat-counter": {
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      const topY = hasBgImage ? 150 : 480;
      const cardH = hasBgImage ? 340 : 420;
      drawGlassCard(ctx, cardX, topY, cardW, cardH, brand, {
        glowColor: brand.colors.glowPrimary,
      });

      if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY + 52, brand);

      const countProg = easeOutExpo(localT / Math.min(1.6, durationSec * 0.55));
      const targetVal = scene.value ?? 0;
      const curVal = Math.round(targetVal * countProg);
      const formatted = curVal.toLocaleString("en-US");
      const display = `${scene.prefix ?? ""}${formatted}${scene.suffix ?? ""}`;

      ctx.save();
      ctx.font = `700 ${hasBgImage ? 92 : 108}px ${brand.fonts.headline}, sans-serif`;
      ctx.fillStyle = brand.colors.accentLight;
      ctx.shadowColor = brand.colors.glowPrimary;
      ctx.shadowBlur = 24;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.direction = isRtlText(display) ? "rtl" : "ltr";
      ctx.fillText(display, cx, topY + cardH * 0.45);
      ctx.restore();

      if (scene.title) {
        drawWrappedBlock(
          ctx,
          scene.title,
          cx,
          topY + cardH * 0.64,
          cardW - 80,
          hasBgImage ? 38 : 44,
          brand.fonts.body,
          brand.colors.textPrimary,
          1.25
        );
      }

      if (!hasBgImage && scene.items && scene.items.length >= 2) {
        const pillY = topY + cardH + 56;
        const gap = 24;
        const pillW = (cardW - gap) / 2;
        scene.items.slice(0, 2).forEach((item, idx) => {
          const px = cardX + idx * (pillW + gap);
          drawGlassCard(ctx, px, pillY, pillW, 130, brand, { radius: 22 });
          drawWrappedBlock(
            ctx,
            item,
            px + pillW / 2,
            pillY + 38,
            pillW - 40,
            34,
            brand.fonts.body,
            brand.colors.textPrimary,
            1.25
          );
        });
      }
      break;
    }

    case "split-compare": {
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      const topY = hasBgImage ? 145 : 440;
      if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY, brand);
      let headBottom = topY + (scene.kicker ? 42 : 0);
      if (scene.title) {
        headBottom = drawWrappedBlock(
          ctx,
          scene.title,
          cx,
          headBottom,
          cardW,
          hasBgImage ? 46 : 56,
          brand.fonts.headline,
          brand.colors.textPrimary,
          1.2
        );
      }

      const panelY = headBottom + 26;
      const panelH = hasBgImage ? 210 : 340;
      const gap = 28;
      const colW = (cardW - gap) / 2;

      // Left panel (warm contrast like Fe)
      drawGlassCard(ctx, cardX, panelY, colW, panelH, brand, {
        borderColor: "rgba(248, 113, 113, 0.45)",
        glowColor: "rgba(248, 113, 113, 0.20)",
      });
      // Right panel (cyan accent like Cu)
      drawGlassCard(ctx, cardX + colW + gap, panelY, colW, panelH, brand, {
        borderColor: brand.colors.cardBorder,
        glowColor: brand.colors.glowPrimary,
      });

      const drawCol = (x: number, label: string, val: string, color: string) => {
        drawWrappedBlock(
          ctx,
          label,
          x + colW / 2,
          panelY + 34,
          colW - 36,
          30,
          brand.fonts.body,
          brand.colors.textMuted,
          1.2
        );
        drawWrappedBlock(
          ctx,
          val,
          x + colW / 2,
          panelY + (hasBgImage ? 96 : 145),
          colW - 36,
          hasBgImage ? 48 : 60,
          brand.fonts.headline,
          color,
          1.15
        );
      };

      drawCol(cardX, scene.leftLabel ?? "", scene.leftValue ?? "", brand.colors.accentWarm);
      drawCol(
        cardX + colW + gap,
        scene.rightLabel ?? "",
        scene.rightValue ?? "",
        brand.colors.accentLight
      );

      // Center VS pill
      ctx.save();
      drawRoundedRect(ctx, cx - 32, panelY + panelH / 2 - 22, 64, 44, 22);
      ctx.fillStyle = "#081626";
      ctx.fill();
      ctx.strokeStyle = brand.colors.cardBorder;
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.font = `700 22px ${brand.fonts.body}, sans-serif`;
      ctx.fillStyle = brand.colors.textMuted;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("ضد", cx, panelY + panelH / 2);
      ctx.restore();

      if (!hasBgImage && scene.subtitle) {
        drawWrappedBlock(
          ctx,
          scene.subtitle,
          cx,
          panelY + panelH + 48,
          cardW,
          40,
          brand.fonts.body,
          brand.colors.accentLight,
          1.3
        );
      }
      break;
    }

    case "quote-highlight": {
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      const topY = hasBgImage ? 150 : 540;
      const cardH = hasBgImage ? 300 : 380;
      drawGlassCard(ctx, cardX, topY, cardW, cardH, brand, {
        glowColor: brand.colors.glowPrimary,
      });
      if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY + 52, brand);
      const quoteText = scene.quote ?? scene.title ?? "";
      drawWrappedBlock(
        ctx,
        quoteText,
        cx,
        topY + (scene.kicker ? 105 : 65),
        cardW - 84,
        hasBgImage ? 42 : 48,
        brand.fonts.headline,
        brand.colors.textPrimary,
        1.35
      );
      break;
    }

    case "recap-list":
    case "steps": {
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      const items = scene.items ?? [];
      const topY = hasBgImage ? 150 : 420;
      if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY, brand);
      let curY = topY + (scene.kicker ? 56 : 0);
      if (scene.title) {
        curY =
          drawWrappedBlock(
            ctx,
            scene.title,
            cx,
            curY,
            cardW,
            48,
            brand.fonts.headline,
            brand.colors.textPrimary,
            1.2
          ) + 28;
      }

      const rowH = hasBgImage ? 86 : 112;
      const gap = 20;
      items.slice(0, 4).forEach((item, idx) => {
        const delay = idx * 0.25;
        const p = easeOutCubic((localT - delay) / 0.35);
        if (p <= 0) return;
        ctx.save();
        ctx.globalAlpha *= p;
        ctx.translate(0, (1 - p) * 20);
        const ry = curY + idx * (rowH + gap);
        drawGlassCard(ctx, cardX, ry, cardW, rowH, brand, { radius: 22 });

        // Cyan bullet dot on right (RTL)
        ctx.beginPath();
        ctx.arc(cardX + cardW - 44, ry + rowH / 2, 8, 0, Math.PI * 2);
        ctx.fillStyle = brand.colors.accent;
        ctx.fill();

        ctx.font = `700 ${hasBgImage ? 34 : 40}px ${brand.fonts.headline}, sans-serif`;
        ctx.fillStyle = brand.colors.textPrimary;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.direction = isRtlText(item) ? "rtl" : "ltr";
        ctx.fillText(item, cx, ry + rowH / 2);
        ctx.restore();
      });
      break;
    }

    case "image-beat": {
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      const topY = 150;
      if (scene.kicker) drawKicker(ctx, scene.kicker, cx, topY, brand);
      if (scene.title) {
        drawWrappedBlock(
          ctx,
          scene.title,
          cx,
          topY + (scene.kicker ? 42 : 0),
          cardW,
          48,
          brand.fonts.headline,
          brand.colors.textPrimary,
          1.22
        );
      }
      break;
    }

    case "cta-end": {
      const cardW = w - brand.safeZone.side * 2;
      const cardX = brand.safeZone.side;
      const topY = hasBgImage ? 170 : 580;
      drawGlassCard(ctx, cardX, topY, cardW, 300, brand, {
        glowColor: brand.colors.glowPrimary,
      });
      drawKicker(ctx, brand.channelHandle, cx, topY + 54, brand);
      const nextY = drawWrappedBlock(
        ctx,
        scene.title ?? "عايز الحلقة الجاية عن إيه؟",
        cx,
        topY + 96,
        cardW - 80,
        46,
        brand.fonts.headline,
        brand.colors.textPrimary,
        1.25
      );
      if (scene.subtitle) {
        drawWrappedBlock(
          ctx,
          scene.subtitle,
          cx,
          nextY + 14,
          cardW - 80,
          34,
          brand.fonts.body,
          brand.colors.accentLight,
          1.25
        );
      }
      break;
    }
  }

  ctx.restore();
}
