import type React from "react";
import R0 from "./rve/animated-list.js";
import R1 from "./rve/animated-text.js";
import R2 from "./rve/area-chart.js";
import R3 from "./rve/blinds-transition.js";
import R4 from "./rve/bokeh-circles.js";
import R5 from "./rve/bounce-text.js";
import R6 from "./rve/bubble-pop-text.js";
import R7 from "./rve/camera-shake.js";
import R8 from "./rve/card-flip.js";
import R9 from "./rve/chapter-title.js";
import R10 from "./rve/chart-animation.js";
import R11 from "./rve/cinematic-title-intro.js";
import R12 from "./rve/circular-progress.js";
import R13 from "./rve/clock-wipe.js";
import R14 from "./rve/comparison-chart.js";
import R15 from "./rve/countdown-intro.js";
import R16 from "./rve/countdown-timer.js";
import R17 from "./rve/credits-roll.js";
import R18 from "./rve/cross-dissolve.js";
import R19 from "./rve/donut-chart.js";
import R20 from "./rve/end-card.js";
import R21 from "./rve/fade-through-black.js";
import R22 from "./rve/film-burn.js";
import R23 from "./rve/floating-bubble-text.js";
import R24 from "./rve/gallery-grid.js";
import R25 from "./rve/geometric-patterns.js";
import R26 from "./rve/glitch-text.js";
import R27 from "./rve/gradient-shift.js";
import R28 from "./rve/grid-pulse.js";
import R29 from "./rve/image-carousel.js";
import R30 from "./rve/image-comparison-slider.js";
import R31 from "./rve/image-zoom-reveal.js";
import R32 from "./rve/iris-transition.js";
import R33 from "./rve/ken-burns.js";
import R34 from "./rve/letterbox-reveal.js";
import R35 from "./rve/line-chart.js";
import R36 from "./rve/liquid-wave.js";
import R37 from "./rve/logo-blur-reveal.js";
import R38 from "./rve/logo-bounce-drop.js";
import R39 from "./rve/logo-fade-reveal.js";
import R40 from "./rve/logo-glitch-reveal.js";
import R41 from "./rve/logo-scale-rotate.js";
import R42 from "./rve/logo-spin-reveal.js";
import R43 from "./rve/logo-split-reveal.js";
import R44 from "./rve/logo-stroke-draw.js";
import R45 from "./rve/logo-typewriter.js";
import R46 from "./rve/lower-third.js";
import R47 from "./rve/masonry-gallery.js";
import R48 from "./rve/matrix-rain.js";
import R49 from "./rve/morph-transition.js";
import R50 from "./rve/noise-grain.js";
import R51 from "./rve/notification-pop.js";
import R52 from "./rve/parallax-pan.js";
import R53 from "./rve/particle-explosion.js";
import R54 from "./rve/photo-stack.js";
import R55 from "./rve/picture-in-picture.js";
import R56 from "./rve/pie-chart.js";
import R57 from "./rve/pixel-transition.js";
import R58 from "./rve/polaroid-frame.js";
import R59 from "./rve/popping-text.js";
import R60 from "./rve/progress-bars.js";
import R61 from "./rve/progress-steps.js";
import R62 from "./rve/pulsing-text.js";
import R63 from "./rve/push-transition.js";
import R64 from "./rve/quote-card.js";
import R65 from "./rve/rotating-carousel.js";
import R66 from "./rve/slide-text.js";
import R67 from "./rve/slide-wipe.js";
import R68 from "./rve/sound-wave.js";
import R69 from "./rve/split-screen.js";
import R70 from "./rve/spotlight-reveal.js";
import R71 from "./rve/starfield.js";
import R72 from "./rve/stat-counter.js";
import R73 from "./rve/subscribe-reminder.js";
import R74 from "./rve/text-highlight.js";
import R75 from "./rve/title-split.js";
import R76 from "./rve/typewriter-subtitle.js";
import R77 from "./rve/vignette-pulse.js";
import R78 from "./rve/whip-pan.js";
import R79 from "./rve/zoom-pulse.js";
import R80 from "./rve/zoom-through.js";

export const RVE_COMPONENT_MAP: Record<string, React.ComponentType<any>> = {
  "rve-animated-list": R0,
  "rve-animated-text": R1,
  "rve-area-chart": R2,
  "rve-blinds-transition": R3,
  "rve-bokeh-circles": R4,
  "rve-bounce-text": R5,
  "rve-bubble-pop-text": R6,
  "rve-camera-shake": R7,
  "rve-card-flip": R8,
  "rve-chapter-title": R9,
  "rve-chart-animation": R10,
  "rve-cinematic-title-intro": R11,
  "rve-circular-progress": R12,
  "rve-clock-wipe": R13,
  "rve-comparison-chart": R14,
  "rve-countdown-intro": R15,
  "rve-countdown-timer": R16,
  "rve-credits-roll": R17,
  "rve-cross-dissolve": R18,
  "rve-donut-chart": R19,
  "rve-end-card": R20,
  "rve-fade-through-black": R21,
  "rve-film-burn": R22,
  "rve-floating-bubble-text": R23,
  "rve-gallery-grid": R24,
  "rve-geometric-patterns": R25,
  "rve-glitch-text": R26,
  "rve-gradient-shift": R27,
  "rve-grid-pulse": R28,
  "rve-image-carousel": R29,
  "rve-image-comparison-slider": R30,
  "rve-image-zoom-reveal": R31,
  "rve-iris-transition": R32,
  "rve-ken-burns": R33,
  "rve-letterbox-reveal": R34,
  "rve-line-chart": R35,
  "rve-liquid-wave": R36,
  "rve-logo-blur-reveal": R37,
  "rve-logo-bounce-drop": R38,
  "rve-logo-fade-reveal": R39,
  "rve-logo-glitch-reveal": R40,
  "rve-logo-scale-rotate": R41,
  "rve-logo-spin-reveal": R42,
  "rve-logo-split-reveal": R43,
  "rve-logo-stroke-draw": R44,
  "rve-logo-typewriter": R45,
  "rve-lower-third": R46,
  "rve-masonry-gallery": R47,
  "rve-matrix-rain": R48,
  "rve-morph-transition": R49,
  "rve-noise-grain": R50,
  "rve-notification-pop": R51,
  "rve-parallax-pan": R52,
  "rve-particle-explosion": R53,
  "rve-photo-stack": R54,
  "rve-picture-in-picture": R55,
  "rve-pie-chart": R56,
  "rve-pixel-transition": R57,
  "rve-polaroid-frame": R58,
  "rve-popping-text": R59,
  "rve-progress-bars": R60,
  "rve-progress-steps": R61,
  "rve-pulsing-text": R62,
  "rve-push-transition": R63,
  "rve-quote-card": R64,
  "rve-rotating-carousel": R65,
  "rve-slide-text": R66,
  "rve-slide-wipe": R67,
  "rve-sound-wave": R68,
  "rve-split-screen": R69,
  "rve-spotlight-reveal": R70,
  "rve-starfield": R71,
  "rve-stat-counter": R72,
  "rve-subscribe-reminder": R73,
  "rve-text-highlight": R74,
  "rve-title-split": R75,
  "rve-typewriter-subtitle": R76,
  "rve-vignette-pulse": R77,
  "rve-whip-pan": R78,
  "rve-zoom-pulse": R79,
  "rve-zoom-through": R80,
};
